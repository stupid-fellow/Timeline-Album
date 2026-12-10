"""WebDAV 客户端、增量数据+媒体同步引擎、远端恢复与后台自动同步调度器。"""
import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import time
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

WEBDAV_STREAM_CHUNK_SIZE = 128 * 1024  # 128KB 非阻塞流式分块，兼顾吞吐与实时进度/取消响应
WEBDAV_INLINE_MAX_BYTES = 8 * 1024 * 1024  # <=8MB 图片与缩略图直接定长 bytes 上传，规避部分 WebDAV 分块流兼容问题
WEBDAV_LARGE_FILE_TIMEOUT = httpx.Timeout(connect=15.0, read=300.0, write=60.0, pool=15.0)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_OVERWRITE_CONFLICT_STATUS_CODES = frozenset({409, 412, 500})
_MAX_CONSECUTIVE_FILE_FAILURES = 5
_CHECKPOINT_SMALL_FILE_INTERVAL = 15
SNAPSHOT_REL_PATH = "data/album_snapshot.json"
MANIFEST_REL_PATH = "data/sync_manifest.json"

ProgressCallback = Callable[[int, int], None]
WaitingRemoteCallback = Callable[[], None]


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


async def _stream_file_chunks(
    path: Path,
    total_size: int | None = None,
    on_progress: ProgressCallback | None = None,
    on_waiting_remote: WaitingRemoteCallback | None = None,
    sent_all_flag: dict[str, bool] | None = None,
    cancel_event: asyncio.Event | None = None,
) -> AsyncIterator[bytes]:
    total = total_size if total_size is not None else path.stat().st_size
    sent = 0
    with path.open("rb") as f:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("用户取消 WebDAV 同步")
            chunk = await asyncio.to_thread(f.read, WEBDAV_STREAM_CHUNK_SIZE)
            if not chunk:
                break
            sent += len(chunk)
            if on_progress is not None:
                on_progress(sent, total)
            yield chunk
    if sent_all_flag is not None:
        sent_all_flag["done"] = True
    if on_waiting_remote is not None:
        on_waiting_remote()


class WebDavClient:
    """兼容坚果云 / Alist / Nextcloud / 群晖 NAS 的异步 WebDAV 客户端。"""

    RETRY_DELAYS: tuple[float, ...] = (1.0, 2.5)
    POST_TIMEOUT_PROBE_DELAY: float = 3.0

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

    async def _remote_file_matches_size(self, norm: str, expected_size: int) -> bool:
        """大文件上传若在等待远端响应阶段超时，用轻量 HEAD/PROPFIND 检查远端是否已完整落盘，避免重复传几百 MB。"""
        url = self.build_url(norm)
        probe_timeout = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0)
        try:
            head = await self.client.head(url, timeout=probe_timeout)
            if head.status_code == 200:
                cl = head.headers.get("content-length")
                if cl is not None and cl.isdigit() and int(cl) == expected_size:
                    return True
            if head.status_code in (405, 501):
                pf = await self.client.request(
                    "PROPFIND",
                    url,
                    headers={"Depth": "0"},
                    timeout=probe_timeout,
                )
                if pf.status_code == 207:
                    m = re.search(
                        r"<[^:>]*:?getcontentlength>\s*(\d+)\s*</",
                        pf.text or "",
                        flags=re.IGNORECASE,
                    )
                    if m and int(m.group(1)) == expected_size:
                        return True
        except Exception:
            return False
        return False

    async def _put_with_retry(
        self,
        norm: str,
        build_content,
        headers: dict[str, str],
        action_label: str,
        *,
        max_retries: int | None = None,
        timeout: httpx.Timeout | None = None,
        expected_size: int | None = None,
        sent_all_flag: dict[str, bool] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        url = self.build_url(norm)
        retry_delays = self.RETRY_DELAYS if max_retries is None else self.RETRY_DELAYS[:max_retries]
        total_attempts = 1 + len(retry_delays)
        last_err = ""
        for attempt in range(total_attempts):
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("用户取消 WebDAV 同步")
            if sent_all_flag is not None:
                sent_all_flag["done"] = False
            req_headers = dict(headers)
            if attempt >= 1 and req_headers.get("Content-Type", "").startswith("application/json"):
                # 部分网盘 WebDAV 网关对 application/json 响应异常，重试时降级为最通用的 octet-stream
                req_headers["Content-Type"] = "application/octet-stream"
            try:
                put_kwargs: dict = {"content": build_content(), "headers": req_headers}
                if timeout is not None:
                    put_kwargs["timeout"] = timeout
                resp = await self.client.put(url, **put_kwargs)
                if resp.status_code in (200, 201, 204):
                    return
                if resp.status_code in (401, 403):
                    raise PermissionError(f"WebDAV 鉴权失败或无写入权限 (HTTP {resp.status_code})")
                # 若本地已 100% 发完大文件字节，但外层反代（如 Lucky/Nginx）在等 Alist 转存期间返回 502/504 网关超时，
                # 稍等片刻后用 HEAD/PROPFIND 核验远端是否已完整落盘，确认落盘则直接判成功不再重复上传
                if (
                    resp.status_code in (502, 504)
                    and expected_size is not None
                    and sent_all_flag is not None
                    and sent_all_flag.get("done")
                ):
                    if self.POST_TIMEOUT_PROBE_DELAY > 0:
                        await asyncio.sleep(self.POST_TIMEOUT_PROBE_DELAY)
                    if await self._remote_file_matches_size(norm, expected_size):
                        logger.info(
                            "WebDAV 文件 %s 收到网关 HTTP %s，但远端 HEAD 确认已完整落盘，跳过重传",
                            norm,
                            resp.status_code,
                        )
                        return
                snippet = _extract_error_snippet(resp)
                detail = f" — {snippet}" if snippet else ""
                last_err = f"{action_label} {norm} 失败 (HTTP {resp.status_code}{detail})"
                retryable = resp.status_code in (_RETRYABLE_STATUS_CODES | _OVERWRITE_CONFLICT_STATUS_CODES)
                if not retryable or attempt >= len(retry_delays):
                    raise RuntimeError(last_err)
                # Alist / OpenList 挂载网盘（夸克/115/阿里云盘等）直接覆写已存在文件常返回 HTTP 500/409/412，
                # 重试前先 DELETE 清理旧文件或半截残留文件，再以全新文件重新上传
                if resp.status_code in _OVERWRITE_CONFLICT_STATUS_CODES:
                    try:
                        await self.delete_path(norm)
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except PermissionError:
                raise
            except httpx.ReadTimeout as exc:
                # 若本地已把全部字节发完，在等待 Alist/网盘转存确认阶段超时，先用 HEAD 查一次是否其实已经落盘成功
                if (
                    expected_size is not None
                    and sent_all_flag is not None
                    and sent_all_flag.get("done")
                    and await self._remote_file_matches_size(norm, expected_size)
                ):
                    logger.info("WebDAV 文件 %s 响应超时但远端 HEAD 确认已完整落盘，跳过重传", norm)
                    return
                last_err = f"{action_label} {norm} 等待远端服务端响应超时（服务端可能正在转存大文件）"
                if attempt >= len(retry_delays):
                    raise RuntimeError(last_err) from exc
            except httpx.WriteTimeout as exc:
                last_err = f"{action_label} {norm} 写入数据超时（上传链路可能已中断）"
                if attempt >= len(retry_delays):
                    raise RuntimeError(last_err) from exc
            except httpx.TransportError as exc:
                err_text = str(exc) or type(exc).__name__
                last_err = f"{action_label} {norm} 网络错误：{err_text}"
                if attempt >= len(retry_delays):
                    raise RuntimeError(last_err) from exc
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("用户取消 WebDAV 同步")
            delay = retry_delays[attempt]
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

    async def put_file_stream(
        self,
        rel_path: str,
        local_path: Path,
        content_type: str | None = None,
        *,
        on_progress: ProgressCallback | None = None,
        on_waiting_remote: WaitingRemoteCallback | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        norm = normalize_rel_path(rel_path)
        parent = norm.rsplit("/", 1)[0] if "/" in norm else ""
        await self.ensure_dir(parent)
        size = local_path.stat().st_size
        ct = content_type or mimetypes.guess_type(local_path.name)[0] or "application/octet-stream"
        headers = {"Content-Type": ct, "Content-Length": str(size)}
        if size <= WEBDAV_INLINE_MAX_BYTES:
            # 小文件（缩略图与常规照片）非阻塞读盘后以定长 bytes 上传，复用长连接极速同步
            file_bytes = await asyncio.to_thread(local_path.read_bytes)
            await self._put_with_retry(
                norm,
                lambda: file_bytes,
                headers,
                "上传",
                cancel_event=cancel_event,
            )
            if on_progress is not None:
                on_progress(size, size)
        else:
            # 上传大视频前先做一次轻量 HEAD/PROPFIND 核验：如果上轮网关 504 后 Alist 后台其实已经落盘成功，直接跳过免重复传
            if await self._remote_file_matches_size(norm, size):
                logger.info("WebDAV 大文件 %s 远端已存在且大小一致，跳过重复上传", norm)
                if on_progress is not None:
                    on_progress(size, size)
                return
            # 大文件（视频）：使用独立短连接避免复用陈旧 keep-alive 套接字卡死，
            # 写超时 60s 快速感知断链、读超时 300s 兼容 Alist 转存网盘，且最多重试 1 次
            large_headers = {**headers, "Connection": "close"}
            sent_all_flag: dict[str, bool] = {"done": False}
            await self._put_with_retry(
                norm,
                lambda: _stream_file_chunks(
                    local_path,
                    total_size=size,
                    on_progress=on_progress,
                    on_waiting_remote=on_waiting_remote,
                    sent_all_flag=sent_all_flag,
                    cancel_event=cancel_event,
                ),
                large_headers,
                "流式上传",
                max_retries=1,
                timeout=WEBDAV_LARGE_FILE_TIMEOUT,
                expected_size=size,
                sent_all_flag=sent_all_flag,
                cancel_event=cancel_event,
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
                    remote_thumb = f"data/thumbnails/{thumb_name}"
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
class SyncProgress:
    running: bool = False
    phase: str = "idle"  # idle | scanning | uploading | waiting_remote | finalizing | done | error | cancelled
    total_files: int = 0
    completed_files: int = 0
    uploaded_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    current_file: str = ""
    current_file_sent: int = 0
    current_file_size: int = 0
    speed_bps: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "running": self.running,
            "phase": self.phase,
            "total_files": self.total_files,
            "completed_files": self.completed_files,
            "uploaded_files": self.uploaded_files,
            "skipped_files": self.skipped_files,
            "failed_files": self.failed_files,
            "current_file": self.current_file,
            "current_file_sent": self.current_file_sent,
            "current_file_size": self.current_file_size,
            "speed_bps": self.speed_bps,
            "errors": list(self.errors),
        }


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
    failed_files: int = 0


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
_user_sync_progress: dict[int, SyncProgress] = {}
_user_cancel_events: dict[int, asyncio.Event] = {}


def _get_user_lock(user_id: int) -> asyncio.Lock:
    lock = _user_sync_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_sync_locks[user_id] = lock
    return lock


def get_user_sync_progress(user_id: int) -> dict:
    prog = _user_sync_progress.get(user_id)
    if prog is None:
        return SyncProgress().to_dict()
    return prog.to_dict()


def is_user_sync_running(user_id: int) -> bool:
    prog = _user_sync_progress.get(user_id)
    return bool(prog and prog.running)


def _order_media_for_upload(media_files: list[tuple[str, Path]]) -> list[tuple[str, Path, int]]:
    """上传优先级：
    0 - photos/<日期_地点>/ 下的常规照片（<=8MB），按子文件夹与文件名顺序上传，第一时间在网盘建出整齐目录；
    1 - data/thumbnails/ 缩略图缓存；
    2 - 大文件/视频（>8MB），按体积由小到大流式上传，绝不阻断照片备份。
    """
    sized: list[tuple[str, Path, int]] = []
    for remote_rel, local_path in media_files:
        try:
            size = local_path.stat().st_size
        except OSError:
            continue
        sized.append((remote_rel, local_path, size))

    def _sort_key(item: tuple[str, Path, int]):
        remote_rel, _path, size = item
        is_thumb = remote_rel.startswith(("data/thumbnails/", "thumbnails/"))
        if is_thumb:
            return (1, 0, remote_rel)
        if size <= WEBDAV_INLINE_MAX_BYTES:
            return (0, 0, remote_rel)
        return (2, size, remote_rel)

    sized.sort(key=_sort_key)
    return sized


async def sync_user_to_webdav(
    db: Session,
    config: WebDavConfig,
    client_factory: ClientFactory = default_client_factory,
    cancel_event: asyncio.Event | None = None,
) -> SyncResult:
    """将指定用户的时光相册数据快照与照片/视频增量同步到 WebDAV（支持实时进度、断点落盘、照片优先与单文件容错）。"""
    lock = _get_user_lock(config.user_id)
    async with lock:
        if not config.server_url:
            return SyncResult(status="error", message="请先配置 WebDAV 服务器地址")

        try:
            password = decrypt_secret(config.password_encrypted) if config.password_encrypted else ""
        except ValueError:
            return SyncResult(status="error", message="已保存的 WebDAV 密码无法解密（请重新输入并保存密码）")

        active_cancel = cancel_event or asyncio.Event()
        _user_cancel_events[config.user_id] = active_cancel

        progress = SyncProgress(running=True, phase="scanning")
        _user_sync_progress[config.user_id] = progress

        config.last_sync_status = "running"
        config.last_sync_message = "正在扫描待同步文件..."
        db.commit()

        try:
            prev_manifest: dict[str, dict] = json.loads(config.synced_manifest_json or "{}")
            if not isinstance(prev_manifest, dict):
                prev_manifest = {}
        except json.JSONDecodeError:
            prev_manifest = {}

        snapshot, raw_media_files = build_album_snapshot(db, config.user_id)
        ordered_media = _order_media_for_upload(raw_media_files) if config.sync_media else []
        progress.total_files = len(ordered_media)

        uploaded_files = 0
        skipped_files = 0
        deleted_files = 0
        failed_items: list[tuple[str, str]] = []
        consecutive_failures = 0
        unsaved_checkpoint_count = 0
        new_manifest: dict[str, dict] = dict(prev_manifest)
        local_rel_set = {rel for rel, _ in raw_media_files}

        def _persist_checkpoint() -> None:
            nonlocal unsaved_checkpoint_count
            config.synced_manifest_json = json.dumps(new_manifest, ensure_ascii=False)
            config.last_sync_uploaded_files = uploaded_files
            config.last_sync_skipped_files = skipped_files
            db.commit()
            unsaved_checkpoint_count = 0

        try:
            async with client_factory(
                config.server_url,
                config.username or "",
                password,
                config.remote_path or "/时光相册",
            ) as client:
                await client.ensure_dir("data")

                # 切换公网/内网地址、重装容器等场景会导致本地清单重置或不全；
                # 同步前先拉取远端已有 data/sync_manifest.json 合并到待跳过清单，避免重复上传几百张已同步照片
                if config.sync_media:
                    try:
                        raw_remote_manifest = await client.get_bytes(MANIFEST_REL_PATH)
                        if raw_remote_manifest:
                            remote_manifest = json.loads(raw_remote_manifest.decode("utf-8"))
                            if isinstance(remote_manifest, dict):
                                for rel, meta in remote_manifest.items():
                                    if (
                                        rel in local_rel_set
                                        and rel not in prev_manifest
                                        and isinstance(meta, dict)
                                    ):
                                        prev_manifest[rel] = meta
                                        new_manifest[rel] = meta
                    except Exception:
                        pass

                if config.sync_media:
                    for remote_rel, local_path, size in ordered_media:
                        if active_cancel.is_set():
                            raise asyncio.CancelledError("用户取消 WebDAV 同步")

                        try:
                            stat = local_path.stat()
                        except OSError:
                            progress.completed_files += 1
                            continue

                        prev = prev_manifest.get(remote_rel)
                        if (
                            isinstance(prev, dict)
                            and prev.get("size") == stat.st_size
                            and prev.get("mtime_ns") == stat.st_mtime_ns
                        ):
                            skipped_files += 1
                            progress.skipped_files = skipped_files
                            progress.completed_files += 1
                            continue

                        progress.phase = "uploading"
                        progress.current_file = remote_rel
                        progress.current_file_sent = 0
                        progress.current_file_size = stat.st_size
                        progress.speed_bps = 0
                        file_started = time.monotonic()

                        def _on_progress(sent: int, total: int) -> None:
                            progress.current_file_sent = sent
                            progress.current_file_size = total
                            elapsed = max(0.05, time.monotonic() - file_started)
                            progress.speed_bps = int(sent / elapsed)

                        def _on_waiting_remote() -> None:
                            progress.phase = "waiting_remote"
                            progress.current_file_sent = stat.st_size
                            progress.speed_bps = 0

                        try:
                            await client.put_file_stream(
                                remote_rel,
                                local_path,
                                on_progress=_on_progress,
                                on_waiting_remote=_on_waiting_remote,
                                cancel_event=active_cancel,
                            )
                            new_manifest[remote_rel] = {
                                "size": stat.st_size,
                                "mtime_ns": stat.st_mtime_ns,
                                "synced_at": _iso_utc(_utc_now()),
                            }
                            uploaded_files += 1
                            consecutive_failures = 0
                            unsaved_checkpoint_count += 1
                            progress.uploaded_files = uploaded_files
                            progress.completed_files += 1

                            if (
                                stat.st_size > WEBDAV_INLINE_MAX_BYTES
                                or unsaved_checkpoint_count >= _CHECKPOINT_SMALL_FILE_INTERVAL
                            ):
                                _persist_checkpoint()
                        except asyncio.CancelledError:
                            raise
                        except PermissionError:
                            raise
                        except Exception as file_exc:
                            err_text = str(file_exc)
                            if password:
                                err_text = err_text.replace(password, "***")
                            logger.warning(
                                "WebDAV 单文件上传失败 (user_id=%s, file=%s): %s",
                                config.user_id,
                                remote_rel,
                                err_text,
                            )
                            failed_items.append((remote_rel, err_text))
                            consecutive_failures += 1
                            progress.failed_files = len(failed_items)
                            progress.completed_files += 1
                            if len(progress.errors) < 20:
                                progress.errors.append(f"{remote_rel}：{err_text}")
                            if unsaved_checkpoint_count > 0:
                                _persist_checkpoint()
                            if consecutive_failures >= _MAX_CONSECUTIVE_FILE_FAILURES:
                                break

                    if config.sync_delete and not failed_items and not active_cancel.is_set():
                        for stale_rel in list(new_manifest.keys()):
                            if active_cancel.is_set():
                                raise asyncio.CancelledError("用户取消 WebDAV 同步")
                            if stale_rel not in local_rel_set:
                                delete_target = (
                                    stale_rel
                                    if stale_rel.startswith(("photos/", "data/thumbnails/", "thumbnails/", "media/"))
                                    else f"media/{stale_rel}"
                                )
                                await client.delete_path(delete_target)
                                del new_manifest[stale_rel]
                                deleted_files += 1

                if active_cancel.is_set():
                    raise asyncio.CancelledError("用户取消 WebDAV 同步")

                progress.phase = "finalizing"
                progress.current_file = SNAPSHOT_REL_PATH
                progress.current_file_sent = 0
                progress.current_file_size = 0
                progress.speed_bps = 0

                snap_bytes = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
                await client.put_bytes(SNAPSHOT_REL_PATH, snap_bytes, content_type="application/json")
                manifest_bytes = json.dumps(new_manifest, ensure_ascii=False, indent=2).encode("utf-8")
                await client.put_bytes(MANIFEST_REL_PATH, manifest_bytes, content_type="application/json")

            now = _utc_now()
            if failed_items:
                first_err = failed_items[0][1]
                more = f" 等 {len(failed_items)} 项" if len(failed_items) > 1 else ""
                summary = (
                    f"部分文件同步失败：已上传 {uploaded_files} 项、跳过 {skipped_files} 项，"
                    f"失败 {len(failed_items)} 项（{first_err}{more}）；其余照片与数据快照已保存"
                )
                config.last_sync_at = now.replace(tzinfo=None)
                config.last_sync_status = "error"
                config.last_sync_message = summary
                config.last_sync_uploaded_files = uploaded_files
                config.last_sync_skipped_files = skipped_files
                config.synced_manifest_json = json.dumps(new_manifest, ensure_ascii=False)
                db.commit()
                progress.phase = "error"
                return SyncResult(
                    status="error",
                    message=summary,
                    uploaded_files=uploaded_files,
                    skipped_files=skipped_files,
                    deleted_files=deleted_files,
                    synced_moments=len(snapshot["moments"]),
                    synced_trips=len(snapshot["trips"]),
                    last_sync_at=now,
                    failed_files=len(failed_items),
                )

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

            progress.phase = "done"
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
        except asyncio.CancelledError:
            logger.info("WebDAV 同步已手动取消 (user_id=%s, uploaded=%s)", config.user_id, uploaded_files)
            if uploaded_files > 0 or deleted_files > 0:
                config.synced_manifest_json = json.dumps(new_manifest, ensure_ascii=False)
                config.last_sync_uploaded_files = uploaded_files
                config.last_sync_skipped_files = skipped_files
            config.last_sync_status = "cancelled"
            config.last_sync_message = (
                f"已手动停止同步（已保留本次成功上传的 {uploaded_files} 个文件进度，下次将自动续传）"
            )
            db.commit()
            progress.phase = "cancelled"
            return SyncResult(
                status="cancelled",
                message=config.last_sync_message,
                uploaded_files=uploaded_files,
                skipped_files=skipped_files,
                deleted_files=deleted_files,
                synced_moments=len(snapshot["moments"]),
                synced_trips=len(snapshot["trips"]),
                failed_files=len(failed_items),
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
            progress.phase = "error"
            return SyncResult(
                status="error",
                message=config.last_sync_message,
                uploaded_files=uploaded_files,
                skipped_files=skipped_files,
                failed_files=len(failed_items),
            )
        finally:
            progress.running = False
            progress.current_file = ""
            progress.speed_bps = 0
            if _user_cancel_events.get(config.user_id) is active_cancel:
                _user_cancel_events.pop(config.user_id, None)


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
                    # 优先从新结构 photos/<日期_地点>/ 或 data/thumbnails/ 拉取，兼容旧版 thumbnails/ 与 media/ 备份
                    candidates: list[str] = []
                    if remote_rel:
                        candidates.append(normalize_rel_path(remote_rel))
                    thumb_base = Path(norm).name
                    if thumb_base.endswith(("_thumb.jpg", "_thumb.jpeg", "_thumb.webp", "_thumb.png")):
                        for legacy_thumb in (f"data/thumbnails/{thumb_base}", f"thumbnails/{thumb_base}"):
                            if legacy_thumb not in candidates:
                                candidates.append(legacy_thumb)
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
    """后台定时轮询、数据变更 10 秒防抖自动同步、手动后台触发与取消管理器。"""

    def __init__(self):
        self._loop: asyncio.AbstractEventLoop | None = None
        self._poll_task: asyncio.Task | None = None
        self._debounce_handles: dict[int, asyncio.TimerHandle] = {}
        self._running_tasks: set[asyncio.Task] = set()
        self._user_tasks: dict[int, asyncio.Task] = {}

    def start(self) -> None:
        if os.environ.get("TESTING") == "1":
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._recover_stale_running_states()
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = self._loop.create_task(self._poll_loop())
            logger.info("WebDAV 自动同步后台调度器已启动")

    def _recover_stale_running_states(self) -> None:
        """容器重启后清理残留的 running 状态，避免前端长期卡在“同步中”或定时任务跳过。"""
        db = db_module.SessionLocal()
        try:
            stale = db.query(WebDavConfig).filter(WebDavConfig.last_sync_status == "running").all()
            if stale:
                for cfg in stale:
                    cfg.last_sync_status = "error"
                    cfg.last_sync_message = "上次同步因服务重启中断，已保留断点，下次同步将自动续传"
                db.commit()
        except Exception as exc:
            logger.warning("清理 WebDAV 残留同步状态失败: %s", exc)
        finally:
            db.close()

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
        for ev in _user_cancel_events.values():
            ev.set()
        for task in list(self._running_tasks):
            task.cancel()
        self._running_tasks.clear()
        self._user_tasks.clear()
        self._loop = None

    def start_background_sync(
        self,
        user_id: int,
        client_factory: ClientFactory = default_client_factory,
    ) -> tuple[bool, str]:
        """立即在后台启动一次手动同步（不阻塞 HTTP 请求，防止 Nginx/网关超时）。"""
        existing = self._user_tasks.get(user_id)
        if (existing is not None and not existing.done()) or is_user_sync_running(user_id):
            return False, "同步任务已在后台进行中，请查看实时进度"

        loop = asyncio.get_running_loop()
        old_debounce = self._debounce_handles.pop(user_id, None)
        if old_debounce is not None:
            old_debounce.cancel()

        cancel_ev = asyncio.Event()
        _user_cancel_events[user_id] = cancel_ev
        _user_sync_progress[user_id] = SyncProgress(running=True, phase="scanning")

        async def _runner() -> None:
            db = db_module.SessionLocal()
            try:
                cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
                if not cfg or not cfg.server_url:
                    return
                await sync_user_to_webdav(
                    db,
                    cfg,
                    client_factory=client_factory,
                    cancel_event=cancel_ev,
                )
            except Exception as exc:
                logger.warning("后台手动 WebDAV 同步异常 (user_id=%s): %s", user_id, exc)
            finally:
                db.close()
                if self._user_tasks.get(user_id) is task:
                    self._user_tasks.pop(user_id, None)

        task = loop.create_task(_runner())
        self._user_tasks[user_id] = task
        self._running_tasks.add(task)
        task.add_done_callback(self._running_tasks.discard)
        return True, "已在后台开始同步，请查看下方实时进度"

    def cancel_sync(self, user_id: int) -> bool:
        """请求取消当前用户的正在运行同步任务（会保留已上传文件的断点进度）。"""
        triggered = False
        ev = _user_cancel_events.get(user_id)
        if ev is not None:
            ev.set()
            triggered = True
        task = self._user_tasks.get(user_id)
        if task is not None and not task.done():
            task.cancel()
            triggered = True
        return triggered or is_user_sync_running(user_id)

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
        existing = self._user_tasks.get(user_id)
        if (existing is not None and not existing.done()) or is_user_sync_running(user_id):
            return
        task = self._loop.create_task(self._run_user_sync(user_id, require_on_change))
        self._user_tasks[user_id] = task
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
            cur = self._user_tasks.get(user_id)
            if cur is not None and cur.done():
                self._user_tasks.pop(user_id, None)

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
                        if not cfg.server_url or is_user_sync_running(cfg.user_id):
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
