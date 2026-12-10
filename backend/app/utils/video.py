"""流式保存视频（支持最高 2GB、1MB 分块写盘防爆内存）+ 可选 ffprobe/ffmpeg 元数据与抽帧。"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import shutil
import subprocess
from typing import BinaryIO
import uuid

from app.core.config import settings
from app.utils.upload import UploadSizeExceeded

logger = logging.getLogger(__name__)

VIDEO_CHUNK_SIZE = 1024 * 1024  # 1MB streaming chunk

_VIDEO_MIME_BY_EXT = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
}

_ISO6709_RE = re.compile(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class SavedVideo:
    original_path: str
    thumbnail_path: str
    file_size: int
    mime_type: str
    duration: float | None = None
    taken_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    content_hash: str | None = None


def parse_iso6709(raw: str | None) -> tuple[float, float] | None:
    if not raw or not isinstance(raw, str):
        return None
    match = _ISO6709_RE.match(raw.strip())
    if not match:
        return None
    try:
        lat = float(match.group(1))
        lng = float(match.group(2))
    except ValueError:
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        return None
    return round(lat, 6), round(lng, 6)


def _validate_video_magic(ext: str, header: bytes) -> bool:
    if len(header) < 12:
        return False
    if ext in ("mp4", "mov", "m4v"):
        # ISO Base Media File Format: box size (4 bytes) + "ftyp" / "moov" / "wide" / "free" / "mdat"
        return header[4:8] in (b"ftyp", b"moov", b"wide", b"free", b"mdat")
    if ext == "webm":
        # EBML header
        return header[:4] == b"\x1a\x45\xdf\xa3"
    return False


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _probe_video_metadata(video_path: Path) -> tuple[float | None, datetime | None, float | None, float | None]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None, None, None, None
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None, None, None, None
        info = json.loads(proc.stdout)
        fmt = info.get("format") or {}
        duration = None
        if fmt.get("duration") is not None:
            try:
                val = float(fmt["duration"])
                if math.isfinite(val) and val >= 0:
                    duration = round(val, 2)
            except (TypeError, ValueError):
                pass

        tags = {}
        for k, v in (fmt.get("tags") or {}).items():
            tags[str(k).lower()] = v
        for stream in info.get("streams") or []:
            for k, v in (stream.get("tags") or {}).items():
                tags.setdefault(str(k).lower(), v)

        taken_at = (
            _parse_iso_datetime(tags.get("com.apple.quicktime.creationdate"))
            or _parse_iso_datetime(tags.get("creation_time"))
        )
        coords = (
            parse_iso6709(tags.get("com.apple.quicktime.location.iso6709"))
            or parse_iso6709(tags.get("location"))
            or parse_iso6709(tags.get("location-eng"))
        )
        lat, lng = coords if coords else (None, None)
        return duration, taken_at, lat, lng
    except Exception as exc:
        logger.info("ffprobe 提取视频元数据失败（已降级）: %s", exc)
        return None, None, None, None


def _extract_video_thumbnail(video_path: Path, thumb_path: Path, duration: float | None) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    seek = "1" if (duration is None or duration >= 1.5) else "0"
    for ss in (seek, "0"):
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-ss",
                    ss,
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={max(settings.THUMBNAIL_WIDTH, 480)}:-2",
                    "-q:v",
                    "3",
                    str(thumb_path),
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and thumb_path.exists() and thumb_path.stat().st_size > 0:
                return True
        except Exception as exc:
            logger.info("ffmpeg 抽取视频封面失败（已降级）: %s", exc)
            break
    if thumb_path.exists():
        try:
            thumb_path.unlink()
        except OSError:
            pass
    return False


def save_video_stream(
    file_obj: BinaryIO,
    original_filename: str,
    max_bytes: int | None = None,
) -> SavedVideo:
    limit = settings.MAX_VIDEO_FILE_SIZE if max_bytes is None else max_bytes
    ext = original_filename.rsplit(".", 1)[-1].lower() if "." in original_filename else ""
    if ext not in settings.ALLOWED_VIDEO_EXTENSIONS:
        raise ValueError(
            f"不支持的视频格式: {ext or '未知'}，允许的格式: {', '.join(sorted(settings.ALLOWED_VIDEO_EXTENSIONS))}"
        )

    file_id = uuid.uuid4().hex
    rel_video = f"videos/{file_id}.{ext}"
    rel_thumb = f"thumbnails/{file_id}_thumb.jpg"

    upload_dir = settings.UPLOAD_DIR
    video_path = upload_dir / "videos" / f"{file_id}.{ext}"
    thumb_path = upload_dir / "thumbnails" / f"{file_id}_thumb.jpg"
    video_path.parent.mkdir(parents=True, exist_ok=True)

    total = 0
    first_chunk_checked = False
    hasher = hashlib.sha256()
    try:
        with video_path.open("wb") as out:
            while True:
                if limit > 0:
                    remaining = limit - total
                    read_size = min(VIDEO_CHUNK_SIZE, remaining + 1)
                else:
                    read_size = VIDEO_CHUNK_SIZE
                chunk = file_obj.read(read_size)
                if not chunk:
                    break
                if not first_chunk_checked:
                    first_chunk_checked = True
                    if not _validate_video_magic(ext, chunk[:32]):
                        raise ValueError("不是合法的视频文件")
                total += len(chunk)
                if limit > 0 and total > limit:
                    raise UploadSizeExceeded(f"视频文件超过大小限制 ({limit} bytes)")
                hasher.update(chunk)
                out.write(chunk)
        if total == 0:
            raise ValueError("不是合法的视频文件")
    except Exception:
        if video_path.exists():
            try:
                video_path.unlink()
            except OSError:
                pass
        raise

    duration, taken_at, lat, lng = _probe_video_metadata(video_path)
    has_thumb = _extract_video_thumbnail(video_path, thumb_path, duration)
    return SavedVideo(
        original_path=rel_video,
        thumbnail_path=rel_thumb if has_thumb else "",
        file_size=total,
        mime_type=_VIDEO_MIME_BY_EXT.get(ext, "video/mp4"),
        duration=duration,
        taken_at=taken_at,
        latitude=lat,
        longitude=lng,
        content_hash=hasher.hexdigest(),
    )
