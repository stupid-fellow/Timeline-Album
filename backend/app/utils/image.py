import asyncio
import hashlib
import os
from pathlib import Path, PurePosixPath
import threading
import uuid
import logging

from PIL import Image, ImageOps
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover
    pillow_heif = None

from app.core.config import settings
from app.utils.storage import StoredFileUnavailable, UnsafeStoredPath, delete_stored_file, validate_stored_path

Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS

logger = logging.getLogger(__name__)

PREVIEW_MAX_EDGE = 1920
PREVIEW_QUALITY = 86
PREVIEW_SKIP_BYTES = 500 * 1024  # <= 500KB 原图本身已经足够轻快，直接返回原图免转码
PREVIEW_CACHE_DIR = ".previews"

_preview_locks: dict[str, threading.Lock] = {}
_preview_locks_guard = threading.Lock()


def _get_preview_lock(key: str) -> threading.Lock:
    with _preview_locks_guard:
        lock = _preview_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _preview_locks[key] = lock
        return lock

# 扩展名 → Pillow 实际格式集合：内容与扩展名不符时拒绝（评审 M-11），
# 现代手机 HDR/人像 .jpg/.jpeg 常带多图容器被 Pillow 识别为 MPO，本质仍是标准 JPEG
_EXPECTED_FORMATS: dict[str, set[str]] = {
    "jpg": {"JPEG", "MPO"},
    "jpeg": {"JPEG", "MPO"},
    "png": {"PNG"},
    "gif": {"GIF"},
    "webp": {"WEBP"},
    "heic": {"HEIF"},
    "heif": {"HEIF"},
}


def validate_image(file_bytes: bytes) -> bool:
    try:
        from io import BytesIO
        img = Image.open(BytesIO(file_bytes))
        img.verify()
        # Re-open after verify (verify invalidates the image)
        img = Image.open(BytesIO(file_bytes))
        if img.width * img.height > settings.MAX_IMAGE_PIXELS:
            return False
        return True
    except Exception:
        return False


def save_image(file_bytes: bytes, original_filename: str, max_size: int | None = None) -> dict:
    limit = settings.MAX_FILE_SIZE if max_size is None else max_size
    if limit > 0 and len(file_bytes) > limit:
        raise ValueError("文件大小超过限制")

    ext = original_filename.rsplit(".", 1)[-1].lower() if "." in original_filename else "jpg"
    # 严格验证扩展名在允许列表中，不再自动推断
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise ValueError(f"不支持的文件格式: {ext}，允许的格式: {', '.join(settings.ALLOWED_EXTENSIONS)}")
    expected_formats = _EXPECTED_FORMATS[ext]

    file_id = uuid.uuid4().hex
    original_name = f"{file_id}.{ext}"
    thumbnail_name = f"{file_id}_thumb.jpg"

    upload_dir = settings.UPLOAD_DIR
    upload_dir.mkdir(parents=True, exist_ok=True)

    original_path = upload_dir / original_name
    thumbnail_path = upload_dir / thumbnail_name

    original_path.write_bytes(file_bytes)

    # Generate thumbnail
    try:
        from io import BytesIO
        img = Image.open(BytesIO(file_bytes))
        if (img.format or "") not in expected_formats:
            expected_label = "/".join(sorted(expected_formats))
            raise ValueError(
                f"文件内容与扩展名不符: 应为 {expected_label}，实际为 {img.format or '未知'}"
            )
        if hasattr(img, "n_frames") and img.n_frames > 1:
            img.seek(0)
        # 按 EXIF 方向标签摆正后再缩放（评审 I-5）：手机竖拍的原图按传感器
        # 方向存储，浏览器显示原图时会摆正，缩略图不摆正就会横置/倒置
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        target_width = settings.THUMBNAIL_WIDTH
        if img.width > target_width:
            ratio = target_width / img.width
            # max(1,...) 兜底极端宽高比（如 600x1）：int 截断取 0 会让 resize 抛 ValueError
            height = max(1, int(img.height * ratio))
            thumb = img.resize((target_width, height), Image.LANCZOS)
        else:
            # 原图本身小于目标缩略图宽度时不强行放大
            thumb = img.copy()
    except ValueError:
        # 输入校验类失败（扩展名不符等）：清理半成品后按 400 透出
        _cleanup_partial_upload(original_path, thumbnail_path)
        raise
    except Exception as exc:
        # Pillow 能识别文件头但解码失败（截断/损坏，OSError）——
        # 属用户输入问题，映射为 400 而不是未捕获的 500（评审 M-9）
        _cleanup_partial_upload(original_path, thumbnail_path)
        raise ValueError("照片文件已损坏，无法解码") from exc

    try:
        thumb.save(
            thumbnail_path,
            "JPEG",
            quality=settings.THUMBNAIL_QUALITY,
            optimize=True,
            progressive=True,
        )
    except Exception:
        # 缩略图写盘失败（磁盘满等基础设施错误）不是用户输入问题，
        # 清理半成品后按原样透出（500），日志里保留真实原因
        logger.exception("缩略图写盘失败")
        _cleanup_partial_upload(original_path, thumbnail_path)
        raise

    return {
        "original_path": original_name,
        "thumbnail_path": thumbnail_name,
    }


def _cleanup_partial_upload(original_path, thumbnail_path) -> None:
    """清理已落盘的原图与半成品缩略图，避免产生无法通过 API 清除的孤儿文件。"""
    for stale_path in (original_path, thumbnail_path):
        try:
            if stale_path.exists():
                stale_path.unlink()
        except OSError as cleanup_error:
            logger.warning(f"清理上传失败文件出错: {stale_path}, 错误: {cleanup_error}")


def get_preview_rel_path(original_path: str) -> str:
    safe_orig = validate_stored_path(original_path)
    stem = PurePosixPath(safe_orig).stem
    return f"{PREVIEW_CACHE_DIR}/{stem}_preview.jpg"


def ensure_preview_image(original_path: str) -> str:
    """按需生成并磁盘缓存适合屏幕查看的 1920px 渐进式高清预览图，避免浏览器直拉 10~25MB 手机原图卡顿。
    若原图本身体积较小、为动图 GIF 或解码异常，则直接回退原图路径。"""
    safe_orig = validate_stored_path(original_path)
    upload_root = settings.UPLOAD_DIR.resolve()
    orig_file = (upload_root / safe_orig).resolve()
    if not orig_file.is_relative_to(upload_root) or not orig_file.is_file():
        raise StoredFileUnavailable("原图文件不存在")

    ext = orig_file.suffix.lower().lstrip(".")
    orig_size = orig_file.stat().st_size
    is_heif = ext in ("heic", "heif")
    # 浏览器原生普遍不支持直接渲染 HEIC/HEIF，必须始终转为 JPEG 预览图
    if not is_heif and (ext == "gif" or orig_size <= PREVIEW_SKIP_BYTES):
        return safe_orig

    preview_rel = get_preview_rel_path(safe_orig)
    preview_file = (upload_root / preview_rel).resolve()
    if not preview_file.is_relative_to(upload_root):
        return safe_orig
    if preview_file.is_file():
        return preview_rel

    lock = _get_preview_lock(safe_orig)
    with lock:
        if preview_file.is_file():
            return preview_rel
        preview_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = preview_file.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        try:
            with Image.open(orig_file) as img:
                if hasattr(img, "n_frames") and img.n_frames > 1:
                    img.seek(0)
                img = ImageOps.exif_transpose(img)
                # 尺寸已经 <= 1920 且体积不大时直接用原图（HEIC/HEIF 仍需转为 JPEG）
                if not is_heif and max(img.width, img.height) <= PREVIEW_MAX_EDGE and orig_size <= 1200 * 1024:
                    return safe_orig
                img = img.convert("RGB")
                img.thumbnail((PREVIEW_MAX_EDGE, PREVIEW_MAX_EDGE), Image.LANCZOS)
                img.save(
                    tmp_file,
                    "JPEG",
                    quality=PREVIEW_QUALITY,
                    optimize=True,
                    progressive=True,
                )
            os.replace(tmp_file, preview_file)
            return preview_rel
        except Exception as exc:
            logger.warning("生成高清预览图失败，回退原图 (%s): %s", safe_orig, exc)
            if tmp_file.exists():
                try:
                    tmp_file.unlink()
                except OSError:
                    pass
            return safe_orig


def schedule_preview_generation(original_path: str) -> None:
    """后台任务入口：安全预生成 1920px 高清预览图，异常只记日志不向上冒泡。"""
    try:
        ensure_preview_image(original_path)
    except Exception as exc:
        logger.debug("后台预生成预览图跳过 (%s): %s", original_path, exc)


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


async def backfill_missing_content_hashes(
    initial_delay_seconds: float = 25.0,
    interval_seconds: float = 0.15,
) -> None:
    """低优先级后台补齐存量照片/视频的 SHA-256 内容哈希，供后续去重使用。"""
    if os.environ.get("TESTING") == "1":
        return
    try:
        if initial_delay_seconds > 0:
            await asyncio.sleep(initial_delay_seconds)

        from app.core import database as db_module
        from app.models.photo import Photo

        db = db_module.SessionLocal()
        try:
            rows = (
                db.query(Photo.id, Photo.original_path)
                .filter(Photo.content_hash.is_(None))
                .order_by(Photo.id.desc())
                .all()
            )
            items = [(r[0], r[1]) for r in rows if r and r[1]]
        finally:
            db.close()

        upload_root = settings.UPLOAD_DIR.resolve()
        updated = 0
        for photo_id, orig_rel in items:
            try:
                safe_rel = validate_stored_path(orig_rel)
                target = (upload_root / safe_rel).resolve()
                if not target.is_relative_to(upload_root) or not target.is_file():
                    continue
                digest = await asyncio.to_thread(compute_sha256_file, target)
                db2 = db_module.SessionLocal()
                try:
                    p = db2.query(Photo).filter(Photo.id == photo_id).first()
                    if p and not p.content_hash:
                        p.content_hash = digest
                        db2.commit()
                        updated += 1
                finally:
                    db2.close()
                if interval_seconds > 0:
                    await asyncio.sleep(interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                continue
        if updated > 0:
            logger.info("后台内容哈希回填完成，共更新 %s 条存量记录", updated)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("后台内容哈希回填异常: %s", exc)


async def backfill_missing_previews(
    initial_delay_seconds: float = 20.0,
    interval_seconds: float = 0.25,
) -> None:
    """服务启动后低优先级后台回填存量老照片的 1920px 预览图，避免打满小 VPS CPU。"""
    if os.environ.get("TESTING") == "1":
        return
    try:
        if initial_delay_seconds > 0:
            await asyncio.sleep(initial_delay_seconds)

        from app.core import database as db_module
        from app.models.photo import Photo

        db = db_module.SessionLocal()
        try:
            rows = (
                db.query(Photo.original_path)
                .filter(Photo.media_type == "image")
                .order_by(Photo.id.desc())
                .all()
            )
            paths = [r[0] for r in rows if r and r[0]]
        finally:
            db.close()

        upload_root = settings.UPLOAD_DIR.resolve()
        generated = 0
        for orig_rel in paths:
            try:
                preview_rel = get_preview_rel_path(orig_rel)
                if (upload_root / preview_rel).is_file():
                    continue
                await asyncio.to_thread(ensure_preview_image, orig_rel)
                generated += 1
                if interval_seconds > 0:
                    await asyncio.sleep(interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                continue
        if generated > 0:
            logger.info("后台预览图回填完成，共生成 %s 张存量高清预览", generated)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("后台预览图回填任务异常: %s", exc)


def delete_image_files(original_path: str, thumbnail_path: str):
    upload_dir = settings.UPLOAD_DIR
    paths_to_delete = [original_path, thumbnail_path]
    if original_path:
        try:
            preview_rel = get_preview_rel_path(original_path)
            if (upload_dir / preview_rel).exists():
                paths_to_delete.append(preview_rel)
        except Exception:
            pass
    for stored_path in paths_to_delete:
        if not stored_path:
            continue
        try:
            delete_stored_file(upload_dir, stored_path)
        except (StoredFileUnavailable, UnsafeStoredPath) as e:
            logger.warning(f"拒绝删除不安全或不存在的照片文件 {stored_path}: {e}")
