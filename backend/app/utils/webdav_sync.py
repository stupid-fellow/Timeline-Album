"""WebDAV 客户端、增量数据+媒体同步引擎、远端恢复与后台自动同步调度器。"""
import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
from typing import AsyncIterator, Callable
from urllib.parse import quote

import httpx
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core import database as db_module
from app.models.location import Location
from app.models.moment import Moment
from app.models.photo import Photo
from app.models.trip import Trip
from app.models.webdav import WebDavConfig
from app.utils.storage import UnsafeStoredPath, validate_stored_path
from app.utils.webdav_crypto import decrypt_secret

logger = logging.getLogger(__name__)

WEBDAV_STREAM_CHUNK_SIZE = 256 * 1024  # 256KB 流式分块，上传大视频不占内存
WEBDAV_INLINE_MAX_BYTES = 8 * 1024 * 1024  # <=8MB 图片与缩略图直接定长 bytes 上传，规避部分 WebDAV 分块流兼容问题
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
SNAPSHOT_REL_PATH = "data/album_snapshot.json"
MANIFEST_REL_PATH = "data/sync_manifest.json"


def _extract_error_snippet(resp: httpx.Response, max_len: int = 180) -> str:
    """提取并清洗 WebDAV 服务端返回的错误摘要（去除 HTML 标签并折叠空白）。"""
    try:
        raw = resp.text or ""
    except Exception:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    return cleaned[:max_len] + ("..." if len(cleaned) > max_len else "")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso_dt_naive_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _parse_iso_date(raw: str | None) -> date:
    if not raw:
        return _utc_now().date()
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return _utc_now().date()


def normalize_rel_path(rel_path: str) -> str:
    cleaned = rel_path.strip().replace("\\", "/").strip("/")
    if not cleaned:
        return ""
    parts = [p for p in cleaned.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ValueError(f"非法相对路径: {rel_path}")
    return "/".join(parts)


async def _stream_file_chunks(path: Path) -> AsyncIterator[bytes]:
    with path.open("rb") as f:
        while True:
            chunk = f.read(WEBDAV_STREAM_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk


class WebDavClient:
    """兼容坚果云 / Alist / Nextcloud / 群晖 NAS 的异步 WebDAV 客户端。"""

    RETRY_DELAYS: tuple[float, ...] = (1.0, 2.5)

    def __init__(
        self,
        server_url: str,
        username: str,
        password: str,
        remote_path: str = "/时光相册",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = server_url.strip().rstrip("/")
        self.username = username
        self.password = password
        self.remote_root = normalize_rel_path(remote_path)
        self._transport = transport
        self._created_dirs: set[str] = set()
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "WebDavClient":
        auth = httpx.BasicAuth(self.username, self.password) if (self.username or self.password) else None
        kwargs: dict = {
            "auth": auth,
            "timeout": httpx.Timeout(connect=15.0, read=180.0, write=300.0, pool=15.0),
            "follow_redirects": True,
            "headers": {"User-Agent": "FootprintAlbum-WebDAV/1.0"},
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        self._client = httpx.AsyncClient(**kwargs)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("WebDavClient must be used as async context manager")
        return self._client

    def _encode_segments(self, rel_path: str) -> str:
        norm = normalize_rel_path(rel_path)
        if not norm:
            return ""
        return "/".join(quote(seg, safe="") for seg in norm.split("/"))

    def build_url(self, rel_path: str = "", include_root: bool = True) -> str:
        parts: list[str] = []
        if include_root and self.remote_root:
            parts.append(self._encode_segments(self.remote_root))
        enc = self._encode_segments(rel_path)
        if enc:
            parts.append(enc)
        if not parts:
            return self.base_url + "/"
        return self.base_url + "/" + "/".join(parts)

    async def _dir_exists(self, url: str) -> bool:
        for candidate in (url, url.rstrip("/") + "/"):
            probe = await self.client.request("PROPFIND", candidate, headers={"Depth": "0"})
            if probe.status_code in (200, 207):
                return True
        return False

    async def ensure_dir(self, rel_dir: str = "") -> None:
        """递归创建远端目录（含 remote_root），通过 PROPFIND 确认 405/409 目录真实存在。"""
        full_rel = "/".join(p for p in (self.remote_root, normalize_rel_path(rel_dir)) if p)
        if not full_rel or full_rel in self._created_dirs:
            return

        accum = ""
        for seg in full_rel.split("/"):
            accum = f"{accum}/{seg}" if accum else seg
            if accum in self._created_dirs:
                continue
            url = self.build_url(accum, include_root=False)
            resp = await self.client.request("MKCOL", url)
            if resp.status_code in (200, 201, 204):
                self._created_dirs.add(accum)
                continue
            if resp.status_code in (301, 302, 405, 409):
                # 405/409 既可能表示目录已存在，也可能是 Alist/OpenList 虚拟根目录禁止直接建目录——
                # 必须用 PROPFIND 二次核验目录是否真实存在，避免假阳性通过测试后 PUT 报 500
                if await self._dir_exists(url):
                    self._created_dirs.add(accum)
                    continue
                snippet = _extract_error_snippet(resp)
                detail = f"：{snippet}" if snippet else ""
                raise RuntimeError(
                    f"无法创建远端目录 /{accum} (HTTP {resp.status_code}{detail})。"
                    "若使用 Alist / OpenList，请将「远端同步目录」填写到已挂载存储路径下（例如 /网盘名称/时光相册）并确认账号具备写入权限"
                )
            if resp.status_code in (401, 403):
                raise PermissionError(f"WebDAV 鉴权失败或无创建目录权限 (HTTP {resp.status_code})")
            snippet = _extract_error_snippet(resp)
            detail = f"：{snippet}" if snippet else ""
            raise RuntimeError(f"创建远端目录 /{accum} 失败 (HTTP {resp.status_code}{detail})")

    async def test_connection(self) -> tuple[bool, str]:
        try:
            probe = await self.client.request(
                "PROPFIND",
                self.base_url + "/",
                headers={"Depth": "0"},
            )
            if probe.status_code in (401, 403):
                return False, f"账号或应用密码不正确（HTTP {probe.status_code}）"
            if probe.status_code == 405:
                probe = await self.client.request("OPTIONS", self.base_url + "/")
            if probe.status_code >= 400:
                snippet = _extract_error_snippet(probe)
                detail = f"：{snippet}" if snippet else ""
                return False, f"无法访问 WebDAV 服务（HTTP {probe.status_code}{detail}）"

            await self.ensure_dir("")
            # 做一次轻量写入并清理探针，确保目标目录真正可写（避免 Alist 只读/虚拟目录假通过）
            probe_rel = ".timeline_album_probe"
            await self.put_bytes(probe_rel, b"ok", content_type="text/plain")
            await self.delete_path(probe_rel)
            return True, f"连接与写入权限测试通过，远端目录 /{self.remote_root or ''} 已就绪"
        except PermissionError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"连接失败：{exc}"

    async def _put_with_retry(
        self,
        norm: str,
        build_content,
        headers: dict[str, str],
        action_label: str,
    ) -> None:
        url = self.build_url(norm)
        total_attempts = 1 + len(self.RETRY_DELAYS)
        last_err = ""
        for attempt in range(total_attempts):
            try:
                resp = await self.client.put(url, content=build_content(), headers=headers)
                if resp.status_code in (200, 201, 204):
                    return
                snippet = _extract_error_snippet(resp)
                detail = f" — {snippet}" if snippet else ""
                last_err = f"{action_label} {norm} 失败 (HTTP {resp.status_code}{detail})"
                if resp.status_code not in _RETRYABLE_STATUS_CODES or attempt >= len(self.RETRY_DELAYS):
                    raise RuntimeError(last_err)
            except httpx.TransportError as exc:
                last_err = f"{action_label} {norm} 网络错误：{exc}"
                if attempt >= len(self.RETRY_DELAYS):
                    raise RuntimeError(last_err) from exc
            delay = self.RETRY_DELAYS[attempt]
            if delay > 0:
                await asyncio.sleep(delay)
        raise RuntimeError(last_err or f"{action_label} {norm} 失败")

    async def put_bytes(self, rel_path: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        norm = normalize_rel_path(rel_path)
        parent = norm.rsplit("/", 1)[0] if "/" in norm else ""
        await self.ensure_dir(parent)
        await self._put_with_retry(
            norm,
            lambda: data,
            {"Content-Type": content_type, "Content-Length": str(len(data))},
            "上传",
        )

    async def put_file_stream(self, rel_path: str, local_path: Path, content_type: str | None = None) -> None:
        norm = normalize_rel_path(rel_path)
        parent = norm.rsplit("/", 1)[0] if "/" in norm else ""
        await self.ensure_dir(parent)
        size = local_path.stat().st_size
        ct = content_type or mimetypes.guess_type(local_path.name)[0] or "application/octet-stream"
        headers = {"Content-Type": ct, "Content-Length": str(size)}
        if size <= WEBDAV_INLINE_MAX_BYTES:
            # 小文件（缩略图与常规照片）直接以定长 bytes 上传，兼容所有 WebDAV 代理与重定向重试
            file_bytes = local_path.read_bytes()
            await self._put_with_retry(norm, lambda: file_bytes, headers, "上传")
        else:
            await self._put_with_retry(
                norm,
                lambda: _stream_file_chunks(local_path),
                headers,
                "流式上传",
            )

    async def get_bytes(self, rel_path: str) -> bytes | None:
        url = self.build_url(rel_path)
        resp = await self.client.get(url)
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise RuntimeError(f"下载 {rel_path} 失败 (HTTP {resp.status_code})")
        return resp.content

    async def download_file_stream(self, rel_path: str, dest_path: Path) -> bool:
        url = self.build_url(rel_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".webdav.tmp")
        try:
            async with self.client.stream("GET", url) as resp:
                if resp.status_code == 404:
                    return False
                if resp.status_code >= 400:
                    raise RuntimeError(f"下载媒体 {rel_path} 失败 (HTTP {resp.status_code})")
                with tmp_path.open("wb") as out:
                    async for chunk in resp.aiter_bytes(WEBDAV_STREAM_CHUNK_SIZE):
                        if chunk:
                            out.write(chunk)
            tmp_path.replace(dest_path)
            return True
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    async def delete_path(self, rel_path: str) -> bool:
        url = self.build_url(rel_path)
        resp = await self.client.delete(url)
        return resp.status_code in (200, 204, 404)


def _sanitize_path_segment(raw: str, fallback: str = "未命名", max_len: int = 80) -> str:
    """将日期/地点/文件名清洗为跨平台（Windows/Linux/Alist/坚果云）安全的单级路径名。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "-", (raw or "").strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = cleaned.strip(" .-")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .-") or fallback
    return cleaned


def _build_moment_folder_name(moment: Moment) -> str:
    dated_photos = [p.taken_at for p in moment.photos if p.taken_at is not None]
    if dated_photos:
        day_str = min(dated_photos).strftime("%Y-%m-%d")
    elif moment.happened_at is not None:
        day_str = moment.happened_at.strftime("%Y-%m-%d")
    else:
        day_str = "未知日期"

    loc_name = (moment.location_name or "").strip()
    city = (moment.city or "").strip()
    address = (moment.address or "").strip()
    province = (moment.province or "").strip()

    if loc_name:
        place = f"{city}-{loc_name}" if (city and city not in loc_name) else loc_name
    elif address:
        place = address[:40]
    elif city or province:
        place = city or province
    else:
        place = "未标记地点"

    return _sanitize_path_segment(f"{day_str}_{place}", fallback=day_str, max_len=80)


def _build_trip_location_folder_name(trip: Trip, loc: Location) -> str:
    dated_photos = [p.taken_at for p in loc.photos if p.taken_at is not None]
    if dated_photos:
        day_str = min(dated_photos).strftime("%Y-%m-%d")
    elif trip.start_date is not None:
        day_str = trip.start_date.isoformat()
    else:
        day_str = "未知日期"

    title = (trip.title or "").strip()
    loc_name = (loc.name or "").strip()
    city = (loc.city or "").strip()

    if title and loc_name and title not in loc_name:
        place = f"{title}-{loc_name}"
    else:
        place = loc_name or title or city or "未标记地点"

    return _sanitize_path_segment(f"{day_str}_{place}", fallback=day_str, max_len=80)


def _allocate_remote_filename(
    folder: str,
    file_name: str,
    original_path: str,
    used_paths: set[str],
) -> str:
    """为同一「日期_地点」子文件夹内的文件分配安全且不重名的远端相对路径。"""
    raw_name = (file_name or "").strip()
    orig_suffix = Path(original_path).suffix.lower() if original_path else ""
    if raw_name:
        stem = Path(raw_name).stem
        ext = Path(raw_name).suffix or orig_suffix
    else:
        stem = Path(original_path).stem or "media"
        ext = orig_suffix

    safe_stem = _sanitize_path_segment(stem, fallback="media", max_len=100)
    safe_ext = re.sub(r'[^A-Za-z0-9.]+', "", ext)[:12]
    if safe_ext and not safe_ext.startswith("."):
        safe_ext = "." + safe_ext

    candidate = f"photos/{folder}/{safe_stem}{safe_ext}"
    seq = 2
    while candidate.lower() in used_paths:
        candidate = f"photos/{folder}/{safe_stem}_{seq}{safe_ext}"
        seq += 1
    used_paths.add(candidate.lower())
    return candidate


def _serialize_photo_entry(
    photo: Photo,
    remote_path: str | None = None,
    remote_thumbnail_path: str | None = None,
) -> dict:
    entry = {
        "original_path": photo.original_path,
        "thumbnail_path": photo.thumbnail_path or "",
        "file_name": photo.file_name,
        "file_size": photo.file_size,
        "media_type": photo.media_type or "image",
        "mime_type": photo.mime_type or "image/jpeg",
        "duration": photo.duration,
        "taken_at": _iso_utc(photo.taken_at),
        "latitude": photo.latitude,
        "longitude": photo.longitude,
        "sort_order": photo.sort_order or 0,
        "created_at": _iso_utc(photo.created_at),
    }
    if remote_path:
        entry["remote_path"] = remote_path
    if remote_thumbnail_path:
        entry["remote_thumbnail_path"] = remote_thumbnail_path
    return entry


def _safe_upload_path(rel_path: str) -> Path:
    safe_rel = validate_stored_path(rel_path)
    base = settings.UPLOAD_DIR.resolve()
    target = (base / safe_rel).resolve()
    if not target.is_relative_to(base):
        raise UnsafeStoredPath(f"路径逃逸上传根目录: {rel_path}")
    return target


def build_album_snapshot(db: Session, user_id: int) -> tuple[dict, list[tuple[str, Path]]]:
    """打包当前用户的全部时光节点、旅行、地点与照片/视频元数据，
    并将原图/视频按「photos/日期_地点/原始文件名」组织、缩略图收纳至「thumbnails/」。"""
    moments = (
        db.query(Moment)
        .options(selectinload(Moment.photos))
        .filter(Moment.user_id == user_id)
        .order_by(Moment.happened_at.asc(), Moment.id.asc())
        .all()
    )
    trips = (
        db.query(Trip)
        .options(selectinload(Trip.locations).selectinload(Location.photos))
        .filter(Trip.user_id == user_id)
        .order_by(Trip.start_date.asc(), Trip.id.asc())
        .all()
    )

    # remote_rel_path -> local Path
    media_map: dict[str, Path] = {}
    used_remote_paths: set[str] = set()

    def _register_photo(photo: Photo, folder: str) -> dict:
        remote_orig: str | None = None
        remote_thumb: str | None = None

        if photo.original_path:
            try:
                norm_orig = normalize_rel_path(photo.original_path)
                resolved_orig = _safe_upload_path(norm_orig)
                if resolved_orig.is_file():
                    remote_orig = _allocate_remote_filename(
                        folder,
                        photo.file_name,
                        norm_orig,
                        used_remote_paths,
                    )
                    media_map[remote_orig] = resolved_orig
            except (UnsafeStoredPath, ValueError):
                pass

        if photo.thumbnail_path:
            try:
                norm_thumb = normalize_rel_path(photo.thumbnail_path)
                resolved_thumb = _safe_upload_path(norm_thumb)
                if resolved_thumb.is_file():
                    thumb_name = Path(norm_thumb).name
                    remote_thumb = f"thumbnails/{thumb_name}"
                    media_map[remote_thumb] = resolved_thumb
            except (UnsafeStoredPath, ValueError):
                pass

        return _serialize_photo_entry(photo, remote_path=remote_orig, remote_thumbnail_path=remote_thumb)

    serialized_moments: list[dict] = []
    for m in moments:
        folder = _build_moment_folder_name(m)
        serialized_photos = [
            _register_photo(p, folder)
            for p in sorted(m.photos, key=lambda x: (x.sort_order or 0, x.id))
        ]
        serialized_moments.append(
            {
                "happened_at": _iso_utc(m.happened_at),
                "location_name": m.location_name or "",
                "address": m.address or "",
                "city": m.city or "",
                "province": m.province or "",
                "latitude": m.latitude,
                "longitude": m.longitude,
                "note": m.note,
                "created_at": _iso_utc(m.created_at),
                "photos": serialized_photos,
            }
        )

    serialized_trips: list[dict] = []
    for t in trips:
        locs = []
        for loc in sorted(t.locations, key=lambda x: (x.sort_order or 0, x.id)):
            folder = _build_trip_location_folder_name(t, loc)
            serialized_photos = [
                _register_photo(p, folder)
                for p in sorted(loc.photos, key=lambda x: (x.sort_order or 0, x.id))
            ]
            locs.append(
                {
                    "name": loc.name,
                    "address": loc.address or "",
                    "longitude": loc.longitude,
                    "latitude": loc.latitude,
                    "city": loc.city or "",
                    "province": loc.province or "",
                    "note": loc.note,
                    "sort_order": loc.sort_order or 0,
                    "photos": serialized_photos,
                }
            )
        serialized_trips.append(
            {
                "title": t.title,
                "description": t.description,
                "start_date": t.start_date.isoformat() if t.start_date else None,
                "end_date": t.end_date.isoformat() if t.end_date else None,
                "locations": locs,
            }
        )

    snapshot = {
        "schema_version": 3,
        "exported_at": _iso_utc(_utc_now()),
        "moments": serialized_moments,
        "trips": serialized_trips,
    }
    return snapshot, sorted(media_map.items(), key=lambda pair: pair[0])


@dataclass
class SyncResult:
    status: str
    message: str
    uploaded_files: int = 0
    skipped_files: int = 0
    deleted_files: int = 0
    synced_moments: int = 0
    synced_trips: int = 0
    last_sync_at: datetime | None = None


@dataclass
class RestoreResult:
    status: str
    message: str
    restored_moments: int = 0
    restored_trips: int = 0
    restored_media_files: int = 0
    skipped_media_files: int = 0


ClientFactory = Callable[[str, str, str, str], WebDavClient]


def default_client_factory(server_url: str, username: str, password: str, remote_path: str) -> WebDavClient:
    return WebDavClient(
        server_url=server_url,
        username=username,
        password=password,
        remote_path=remote_path,
    )


_user_sync_locks: dict[int, asyncio.Lock] = {}


def _get_user_lock(user_id: int) -> asyncio.Lock:
    lock = _user_sync_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_sync_locks[user_id] = lock
    return lock


async def sync_user_to_webdav(
    db: Session,
    config: WebDavConfig,
    client_factory: ClientFactory = default_client_factory,
) -> SyncResult:
    """将指定用户的时光相册数据快照与照片/视频增量同步到 WebDAV。"""
    lock = _get_user_lock(config.user_id)
    async with lock:
        if not config.server_url:
            return SyncResult(status="error", message="请先配置 WebDAV 服务器地址")

        try:
            password = decrypt_secret(config.password_encrypted) if config.password_encrypted else ""
        except ValueError:
            return SyncResult(status="error", message="已保存的 WebDAV 密码无法解密（请重新输入并保存密码）")

        config.last_sync_status = "running"
        config.last_sync_message = "正在同步数据与媒体文件..."
        db.commit()

        try:
            prev_manifest: dict[str, dict] = json.loads(config.synced_manifest_json or "{}")
            if not isinstance(prev_manifest, dict):
                prev_manifest = {}
        except json.JSONDecodeError:
            prev_manifest = {}

        snapshot, media_files = build_album_snapshot(db, config.user_id)
        uploaded_files = 0
        skipped_files = 0
        deleted_files = 0
        new_manifest: dict[str, dict] = dict(prev_manifest)
        local_rel_set = {rel for rel, _ in media_files}

        try:
            async with client_factory(
                config.server_url,
                config.username or "",
                password,
                config.remote_path or "/时光相册",
            ) as client:
                await client.ensure_dir("data")

                if config.sync_media:
                    for remote_rel, local_path in media_files:
                        stat = local_path.stat()
                        prev = prev_manifest.get(remote_rel)
                        if (
                            isinstance(prev, dict)
                            and prev.get("size") == stat.st_size
                            and prev.get("mtime_ns") == stat.st_mtime_ns
                        ):
                            skipped_files += 1
                            continue
                        await client.put_file_stream(remote_rel, local_path)
                        new_manifest[remote_rel] = {
                            "size": stat.st_size,
                            "mtime_ns": stat.st_mtime_ns,
                            "synced_at": _iso_utc(_utc_now()),
                        }
                        uploaded_files += 1

                    if config.sync_delete:
                        for stale_rel in list(new_manifest.keys()):
                            if stale_rel not in local_rel_set:
                                delete_target = (
                                    stale_rel
                                    if stale_rel.startswith(("photos/", "thumbnails/", "media/"))
                                    else f"media/{stale_rel}"
                                )
                                await client.delete_path(delete_target)
                                del new_manifest[stale_rel]
                                deleted_files += 1

                snap_bytes = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
                await client.put_bytes(SNAPSHOT_REL_PATH, snap_bytes, content_type="application/json; charset=utf-8")
                manifest_bytes = json.dumps(new_manifest, ensure_ascii=False, indent=2).encode("utf-8")
                await client.put_bytes(MANIFEST_REL_PATH, manifest_bytes, content_type="application/json; charset=utf-8")

            now = _utc_now()
            msg_parts = [
                f"已同步 {len(snapshot['moments'])} 条时光记录、{len(snapshot['trips'])} 次旅行"
            ]
            if config.sync_media:
                msg_parts.append(f"上传 {uploaded_files} 个新增媒体文件（跳过 {skipped_files} 个未变更）")
            if deleted_files > 0:
                msg_parts.append(f"清理 {deleted_files} 个远端旧文件")
            summary = "；".join(msg_parts)

            config.last_sync_at = now.replace(tzinfo=None)
            config.last_sync_status = "success"
            config.last_sync_message = summary
            config.last_sync_uploaded_files = uploaded_files
            config.last_sync_skipped_files = skipped_files
            config.synced_manifest_json = json.dumps(new_manifest, ensure_ascii=False)
            db.commit()

            return SyncResult(
                status="success",
                message=summary,
                uploaded_files=uploaded_files,
                skipped_files=skipped_files,
                deleted_files=deleted_files,
                synced_moments=len(snapshot["moments"]),
                synced_trips=len(snapshot["trips"]),
                last_sync_at=now,
            )
        except Exception as exc:
            err_msg = str(exc)
            if password:
                err_msg = err_msg.replace(password, "***")
            logger.warning("WebDAV 同步失败 (user_id=%s): %s", config.user_id, err_msg)
            # 保存已成功上传的断点清单，下次点“立即同步”直接跳过已传文件继续续传
            if uploaded_files > 0 or deleted_files > 0:
                config.synced_manifest_json = json.dumps(new_manifest, ensure_ascii=False)
                config.last_sync_uploaded_files = uploaded_files
                config.last_sync_skipped_files = skipped_files
            config.last_sync_status = "error"
            config.last_sync_message = f"同步失败：{err_msg}"
            db.commit()
            return SyncResult(
                status="error",
                message=config.last_sync_message,
                uploaded_files=uploaded_files,
                skipped_files=skipped_files,
            )


async def restore_user_from_webdav(
    db: Session,
    config: WebDavConfig,
    client_factory: ClientFactory = default_client_factory,
) -> RestoreResult:
    """从 WebDAV 远端备份一键恢复时光记录、旅行与缺失的照片/视频文件（幂等不重复导入）。"""
    lock = _get_user_lock(config.user_id)
    async with lock:
        if not config.server_url:
            return RestoreResult(status="error", message="请先配置 WebDAV 服务器地址")

        try:
            password = decrypt_secret(config.password_encrypted) if config.password_encrypted else ""
        except ValueError:
            return RestoreResult(status="error", message="已保存的 WebDAV 密码无法解密，请重新输入并保存")

        restored_moments = 0
        restored_trips = 0
        restored_media_files = 0
        skipped_media_files = 0

        try:
            async with client_factory(
                config.server_url,
                config.username or "",
                password,
                config.remote_path or "/时光相册",
            ) as client:
                raw_snap = await client.get_bytes(SNAPSHOT_REL_PATH)
                if raw_snap is None:
                    return RestoreResult(status="error", message="远端未找到备份文件 data/album_snapshot.json")
                snapshot = json.loads(raw_snap.decode("utf-8"))

                # 先按当前用户已有的记录做幂等索引
                existing_moments = (
                    db.query(Moment)
                    .options(selectinload(Moment.photos))
                    .filter(Moment.user_id == config.user_id)
                    .all()
                )
                moment_by_key = {
                    (_iso_utc(m.happened_at), (m.location_name or "").strip(), m.note or ""): m
                    for m in existing_moments
                }
                existing_trips = (
                    db.query(Trip)
                    .options(selectinload(Trip.locations).selectinload(Location.photos))
                    .filter(Trip.user_id == config.user_id)
                    .all()
                )
                trip_by_key = {
                    (
                        t.title,
                        t.start_date.isoformat() if t.start_date else "",
                        t.end_date.isoformat() if t.end_date else "",
                    ): t
                    for t in existing_trips
                }
                existing_photo_paths: set[str] = set()
                for m in existing_moments:
                    for p in m.photos:
                        existing_photo_paths.add(p.original_path)
                for t in existing_trips:
                    for loc in t.locations:
                        for p in loc.photos:
                            existing_photo_paths.add(p.original_path)

                async def _ensure_local_media(local_rel: str, remote_rel: str | None = None) -> bool:
                    nonlocal restored_media_files, skipped_media_files
                    if not local_rel:
                        return False
                    norm = normalize_rel_path(local_rel)
                    target = _safe_upload_path(norm)
                    if target.is_file():
                        skipped_media_files += 1
                        return True
                    # 优先从新结构 photos/<日期_地点>/ 或 thumbnails/ 拉取，兼容旧版 media/ 备份
                    candidates: list[str] = []
                    if remote_rel:
                        candidates.append(normalize_rel_path(remote_rel))
                    candidates.append(f"media/{norm}")
                    for candidate in candidates:
                        if await client.download_file_stream(candidate, target):
                            restored_media_files += 1
                            return True
                    return False

                # 恢复 Moments 及其媒体
                for m_data in snapshot.get("moments", []):
                    h_dt = _parse_iso_dt_naive_utc(m_data.get("happened_at")) or _utc_now().replace(tzinfo=None)
                    m_key = (_iso_utc(h_dt), (m_data.get("location_name") or "").strip(), m_data.get("note") or "")
                    moment_obj = moment_by_key.get(m_key)
                    if moment_obj is None:
                        moment_obj = Moment(
                            user_id=config.user_id,
                            happened_at=h_dt,
                            location_name=(m_data.get("location_name") or "")[:200],
                            address=(m_data.get("address") or "")[:500],
                            city=(m_data.get("city") or "")[:50],
                            province=(m_data.get("province") or "")[:50],
                            latitude=m_data.get("latitude"),
                            longitude=m_data.get("longitude"),
                            note=m_data.get("note"),
                        )
                        db.add(moment_obj)
                        db.flush()
                        moment_by_key[m_key] = moment_obj
                        restored_moments += 1

                    for p_data in m_data.get("photos", []):
                        orig_rel = normalize_rel_path(p_data.get("original_path") or "")
                        if not orig_rel:
                            continue
                        thumb_rel = normalize_rel_path(p_data.get("thumbnail_path") or "")
                        await _ensure_local_media(orig_rel, p_data.get("remote_path"))
                        if thumb_rel:
                            await _ensure_local_media(thumb_rel, p_data.get("remote_thumbnail_path"))
                        if orig_rel not in existing_photo_paths:
                            db.add(
                                Photo(
                                    location_id=None,
                                    moment_id=moment_obj.id,
                                    original_path=orig_rel,
                                    thumbnail_path=thumb_rel,
                                    file_name=(p_data.get("file_name") or "media.jpg")[:255],
                                    file_size=int(p_data.get("file_size") or 0),
                                    media_type=p_data.get("media_type") or "image",
                                    mime_type=p_data.get("mime_type") or "image/jpeg",
                                    duration=p_data.get("duration"),
                                    taken_at=_parse_iso_dt_naive_utc(p_data.get("taken_at")),
                                    latitude=p_data.get("latitude"),
                                    longitude=p_data.get("longitude"),
                                    sort_order=int(p_data.get("sort_order") or 0),
                                )
                            )
                            existing_photo_paths.add(orig_rel)

                # 恢复 Trips -> Locations -> Photos
                for t_data in snapshot.get("trips", []):
                    s_date = _parse_iso_date(t_data.get("start_date"))
                    e_date = _parse_iso_date(t_data.get("end_date") or t_data.get("start_date"))
                    t_key = (t_data.get("title") or "未命名旅行", s_date.isoformat(), e_date.isoformat())
                    trip_obj = trip_by_key.get(t_key)
                    if trip_obj is None:
                        trip_obj = Trip(
                            user_id=config.user_id,
                            title=(t_data.get("title") or "未命名旅行")[:100],
                            description=t_data.get("description"),
                            start_date=s_date,
                            end_date=e_date,
                        )
                        db.add(trip_obj)
                        db.flush()
                        trip_by_key[t_key] = trip_obj
                        restored_trips += 1

                    existing_locs = {
                        (loc.name, loc.sort_order): loc
                        for loc in db.query(Location).filter(Location.trip_id == trip_obj.id).all()
                    }
                    for loc_data in t_data.get("locations", []):
                        loc_key = (loc_data.get("name") or "地点", int(loc_data.get("sort_order") or 0))
                        loc_obj = existing_locs.get(loc_key)
                        if loc_obj is None:
                            loc_obj = Location(
                                trip_id=trip_obj.id,
                                name=(loc_data.get("name") or "地点")[:200],
                                address=(loc_data.get("address") or "")[:500],
                                longitude=float(loc_data.get("longitude") or 0.0),
                                latitude=float(loc_data.get("latitude") or 0.0),
                                city=(loc_data.get("city") or "")[:50],
                                province=(loc_data.get("province") or "")[:50],
                                note=loc_data.get("note"),
                                sort_order=int(loc_data.get("sort_order") or 0),
                            )
                            db.add(loc_obj)
                            db.flush()
                            existing_locs[loc_key] = loc_obj

                        for p_data in loc_data.get("photos", []):
                            orig_rel = normalize_rel_path(p_data.get("original_path") or "")
                            if not orig_rel:
                                continue
                            thumb_rel = normalize_rel_path(p_data.get("thumbnail_path") or "")
                            await _ensure_local_media(orig_rel, p_data.get("remote_path"))
                            if thumb_rel:
                                await _ensure_local_media(thumb_rel, p_data.get("remote_thumbnail_path"))
                            if orig_rel not in existing_photo_paths:
                                db.add(
                                    Photo(
                                        location_id=loc_obj.id,
                                        moment_id=None,
                                        original_path=orig_rel,
                                        thumbnail_path=thumb_rel,
                                        file_name=(p_data.get("file_name") or "photo.jpg")[:255],
                                        file_size=int(p_data.get("file_size") or 0),
                                        media_type=p_data.get("media_type") or "image",
                                        mime_type=p_data.get("mime_type") or "image/jpeg",
                                        duration=p_data.get("duration"),
                                        taken_at=_parse_iso_dt_naive_utc(p_data.get("taken_at")),
                                        latitude=p_data.get("latitude"),
                                        longitude=p_data.get("longitude"),
                                        sort_order=int(p_data.get("sort_order") or 0),
                                    )
                                )
                                existing_photo_paths.add(orig_rel)

                db.commit()

            msg = (
                f"恢复完成：新增 {restored_moments} 条时光记录、{restored_trips} 次旅行，"
                f"拉取 {restored_media_files} 个媒体文件（本地已有 {skipped_media_files} 个跳过）"
            )
            return RestoreResult(
                status="success",
                message=msg,
                restored_moments=restored_moments,
                restored_trips=restored_trips,
                restored_media_files=restored_media_files,
                skipped_media_files=skipped_media_files,
            )
        except Exception as exc:
            db.rollback()
            err_msg = str(exc)
            if password:
                err_msg = err_msg.replace(password, "***")
            logger.warning("WebDAV 恢复失败 (user_id=%s): %s", config.user_id, err_msg)
            return RestoreResult(status="error", message=f"恢复失败：{err_msg}")


class WebDavAutoSyncManager:
    """后台定时轮询 + 数据变更 10 秒防抖自动同步管理器（TESTING=1 时不启动）。"""

    def __init__(self):
        self._loop: asyncio.AbstractEventLoop | None = None
        self._poll_task: asyncio.Task | None = None
        self._debounce_handles: dict[int, asyncio.TimerHandle] = {}
        self._running_tasks: set[asyncio.Task] = set()

    def start(self) -> None:
        if os.environ.get("TESTING") == "1":
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = self._loop.create_task(self._poll_loop())
            logger.info("WebDAV 自动同步后台调度器已启动")

    async def stop(self) -> None:
        for handle in self._debounce_handles.values():
            handle.cancel()
        self._debounce_handles.clear()
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self._poll_task = None
        for task in list(self._running_tasks):
            task.cancel()
        self._running_tasks.clear()
        self._loop = None

    def schedule_debounced_sync(self, user_id: int, delay_seconds: float = 10.0) -> None:
        if os.environ.get("TESTING") == "1" or self._loop is None or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._arm_timer, user_id, delay_seconds)
        except RuntimeError:
            pass

    def _arm_timer(self, user_id: int, delay_seconds: float) -> None:
        if self._loop is None:
            return
        old = self._debounce_handles.pop(user_id, None)
        if old is not None:
            old.cancel()
        self._debounce_handles[user_id] = self._loop.call_later(
            delay_seconds,
            self._spawn_user_sync,
            user_id,
            True,
        )

    def _spawn_user_sync(self, user_id: int, require_on_change: bool = False) -> None:
        self._debounce_handles.pop(user_id, None)
        if self._loop is None or self._loop.is_closed():
            return
        task = self._loop.create_task(self._run_user_sync(user_id, require_on_change))
        self._running_tasks.add(task)
        task.add_done_callback(self._running_tasks.discard)

    async def _run_user_sync(self, user_id: int, require_on_change: bool) -> None:
        db = db_module.SessionLocal()
        try:
            cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
            if not cfg or not cfg.enabled or not cfg.server_url:
                return
            if require_on_change and not cfg.sync_on_change:
                return
            await sync_user_to_webdav(db, cfg)
        except Exception as exc:
            logger.warning("后台 WebDAV 自动同步异常 (user_id=%s): %s", user_id, exc)
        finally:
            db.close()

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                now_naive = _utc_now().replace(tzinfo=None)
                db = db_module.SessionLocal()
                try:
                    due_user_ids: list[int] = []
                    configs = (
                        db.query(WebDavConfig)
                        .filter(
                            WebDavConfig.enabled.is_(True),
                            WebDavConfig.auto_sync_interval_minutes > 0,
                        )
                        .all()
                    )
                    for cfg in configs:
                        if not cfg.server_url or cfg.last_sync_status == "running":
                            continue
                        if cfg.last_sync_at is None or (
                            now_naive - cfg.last_sync_at
                            >= timedelta(minutes=cfg.auto_sync_interval_minutes)
                        ):
                            due_user_ids.append(cfg.user_id)
                finally:
                    db.close()

                for uid in due_user_ids:
                    self._spawn_user_sync(uid, require_on_change=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("WebDAV 定时检查循环异常: %s", exc)


auto_sync_manager = WebDavAutoSyncManager()


def schedule_debounced_sync(user_id: int) -> None:
    auto_sync_manager.schedule_debounced_sync(user_id)
