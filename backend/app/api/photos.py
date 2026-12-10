import logging
import mimetypes
from pathlib import PurePosixPath
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, UploadFile, File
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    create_media_stream_token,
    get_current_user_id,
    verify_media_stream_token,
)
from app.core.config import settings
from app.models.location import Location
from app.models.moment import Moment
from app.models.trip import Trip
from app.models.photo import Photo
from app.models.user import User
from app.schemas.photo import PhotoResponse
from app.utils.exif import extract_photo_exif
from app.utils.image import (
    compute_sha256_bytes,
    delete_image_files,
    ensure_preview_image,
    save_image,
    schedule_preview_generation,
    validate_image,
)
from app.utils import video as video_utils
from app.utils.upload import UploadSizeExceeded, read_upload_limited_sync
from app.utils.webdav_sync import schedule_debounced_sync
from app.utils.storage import (
    StoredFileUnavailable,
    UnsafeStoredPath,
    stored_file_range_response,
    stored_file_response,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/photos", tags=["照片管理"])


def photo_to_response(
    photo: Photo,
    user_id: int | None = None,
    auth_version: int | None = None,
) -> PhotoResponse:
    media_type = getattr(photo, "media_type", "image") or "image"
    mime_type = getattr(photo, "mime_type", "image/jpeg") or "image/jpeg"
    has_thumb = bool(photo.thumbnail_path)
    stream_url = None
    if media_type == "video" and user_id is not None and auth_version is not None:
        token = create_media_stream_token(photo.id, user_id, auth_version)
        stream_url = f"/api/photos/{photo.id}/stream?token={token}"

    version_tag = PurePosixPath(photo.original_path).stem[:12] if photo.original_path else str(photo.id)
    version_qs = f"?v={version_tag}" if version_tag else ""

    return PhotoResponse(
        id=photo.id,
        location_id=photo.location_id,
        moment_id=photo.moment_id,
        original_url=f"/api/photos/{photo.id}/original{version_qs}",
        preview_url=f"/api/photos/{photo.id}/preview{version_qs}" if media_type == "image" else None,
        thumbnail_url=f"/api/photos/{photo.id}/thumbnail{version_qs}" if has_thumb else "",
        file_name=photo.file_name,
        file_size=photo.file_size,
        media_type=media_type,
        mime_type=mime_type,
        duration=photo.duration,
        taken_at=photo.taken_at.isoformat() if photo.taken_at else None,
        latitude=photo.latitude,
        longitude=photo.longitude,
        has_thumbnail=has_thumb,
        stream_url=stream_url,
        created_at=photo.created_at.isoformat(),
    )


def _photo_response(photo: Photo) -> PhotoResponse:
    return photo_to_response(photo)


def get_owned_photo(db: Session, photo_id: int, user_id: int) -> Photo | None:
    """校验照片归属（同时兼容旅行地点照片与时光主轴节点媒体）。"""
    return (
        db.query(Photo)
        .outerjoin(Location, Photo.location_id == Location.id)
        .outerjoin(Trip, Location.trip_id == Trip.id)
        .outerjoin(Moment, Photo.moment_id == Moment.id)
        .filter(
            Photo.id == photo_id,
            or_(Trip.user_id == user_id, Moment.user_id == user_id),
        )
        .first()
    )


def find_user_duplicate_photo(db: Session, user_id: int, content_hash: str) -> Photo | None:
    """按用户维度查找是否已上传过相同 SHA-256 内容的媒体文件。"""
    if not content_hash:
        return None
    return (
        db.query(Photo)
        .outerjoin(Location, Photo.location_id == Location.id)
        .outerjoin(Trip, Location.trip_id == Trip.id)
        .outerjoin(Moment, Photo.moment_id == Moment.id)
        .filter(
            Photo.content_hash == content_hash,
            or_(Trip.user_id == user_id, Moment.user_id == user_id),
        )
        .first()
    )


@router.post("/upload/{location_id}", status_code=201)
def upload_photo(
    location_id: int,
    background_tasks: BackgroundTasks,
    deduplicate: bool = Query(default=False, description="为 true 时按 SHA-256 自动拦截同一用户的重复文件"),
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    # Verify location belongs to user
    location = db.query(Location).join(Trip).filter(
        Location.id == location_id,
        Trip.user_id == user_id,
    ).first()
    if not location:
        logger.warning(f"照片上传失败: 地点不存在 (location_id: {location_id}, user_id: {user_id})")
        raise HTTPException(status_code=404, detail="地点不存在")

    filename = (file.filename or "photo.jpg")[:255]
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if ext in settings.ALLOWED_VIDEO_EXTENSIONS:
        try:
            saved = video_utils.save_video_stream(
                file.file,
                filename,
                max_bytes=settings.MAX_VIDEO_FILE_SIZE,
            )
        except UploadSizeExceeded:
            max_gb = round(settings.MAX_VIDEO_FILE_SIZE / (1024 * 1024 * 1024), 2)
            raise HTTPException(status_code=400, detail=f"视频文件大小超过 {max_gb}GB 限制")
        except ValueError as exc:
            logger.warning(f"旅行视频上传失败: {exc} (filename: {file.filename})")
            raise HTTPException(status_code=400, detail=str(exc))

        if deduplicate and saved.content_hash and find_user_duplicate_photo(db, user_id, saved.content_hash):
            delete_image_files(saved.original_path, saved.thumbnail_path)
            raise HTTPException(status_code=409, detail="该视频已存在于相册中（已自动跳过重复文件）")

        photo = Photo(
            location_id=location_id,
            original_path=saved.original_path,
            thumbnail_path=saved.thumbnail_path,
            file_name=filename,
            file_size=saved.file_size,
            content_hash=saved.content_hash,
            media_type="video",
            mime_type=saved.mime_type,
            duration=saved.duration,
            taken_at=saved.taken_at,
            latitude=saved.latitude,
            longitude=saved.longitude,
        )
        orig_path, thumb_path = saved.original_path, saved.thumbnail_path
    else:
        # Validate file size (when MAX_FILE_SIZE > 0)
        try:
            file_bytes = read_upload_limited_sync(file, settings.MAX_FILE_SIZE)
        except UploadSizeExceeded:
            max_mb = max(1, settings.MAX_FILE_SIZE // (1024 * 1024))
            logger.warning(f"照片上传失败: 文件超过限制 ({settings.MAX_FILE_SIZE} bytes)")
            raise HTTPException(status_code=400, detail=f"文件大小超过 {max_mb}MB 限制")

        # Validate file type
        if not validate_image(file_bytes):
            logger.warning(f"照片上传失败: 非法图片格式 (filename: {file.filename})")
            raise HTTPException(status_code=400, detail="不是合法的图片文件")

        content_hash = compute_sha256_bytes(file_bytes)
        if deduplicate and find_user_duplicate_photo(db, user_id, content_hash):
            raise HTTPException(status_code=409, detail="该照片已存在于相册中（已自动跳过重复文件）")

        # 端点是普通 def（自动进线程池，评审 M-7）：PIL 重活与同步 DB 都不占事件循环；
        # save_image 会做扩展名/格式一致性校验（ValueError → 400）
        try:
            paths = save_image(file_bytes, filename)
        except ValueError as exc:
            logger.warning(f"照片上传失败: {exc} (filename: {file.filename})")
            raise HTTPException(status_code=400, detail=str(exc))

        exif_meta = extract_photo_exif(file_bytes)
        ext_lower = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext_lower in ("heic", "heif"):
            mime_type = f"image/{ext_lower}"
        else:
            mime_type = mimetypes.guess_type(filename)[0] or "image/jpeg"
        photo = Photo(
            location_id=location_id,
            original_path=paths["original_path"],
            thumbnail_path=paths["thumbnail_path"],
            # PRD 12.4 的 VARCHAR(255)：入库前截断，SQLite 不强制 VARCHAR 长度（评审 M-13）
            file_name=filename,
            file_size=len(file_bytes),
            content_hash=content_hash,
            media_type="image",
            mime_type=mime_type,
            taken_at=exif_meta.taken_at,
            latitude=exif_meta.latitude,
            longitude=exif_meta.longitude,
        )
        orig_path, thumb_path = paths["original_path"], paths["thumbnail_path"]

    db.add(photo)
    try:
        db.flush()
        db.commit()
    except SQLAlchemyError:
        # 数据库写入失败时清理已落盘的文件，避免孤儿文件
        db.rollback()
        try:
            delete_image_files(orig_path, thumb_path)
        except Exception as cleanup_error:
            logger.warning(
                f"回滚后清理照片文件失败: {orig_path}, {thumb_path}, 错误: {cleanup_error}"
            )
        logger.exception("照片数据库记录写入失败")
        raise HTTPException(status_code=500, detail="照片保存失败，请稍后重试")
    db.refresh(photo)
    schedule_debounced_sync(user_id)
    if (photo.media_type or "image") == "image" and photo.original_path:
        background_tasks.add_task(schedule_preview_generation, photo.original_path)

    user = db.query(User).filter(User.id == user_id).first()
    auth_ver = user.auth_version if user else 1
    return photo_to_response(photo, user_id=user_id, auth_version=auth_ver)


@router.get("/{photo_id}/original")
def get_original(
    photo_id: int,
    request: Request,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    photo = get_owned_photo(db, photo_id, user_id)
    if not photo:
        raise HTTPException(status_code=404, detail="照片不存在")
    try:
        return stored_file_range_response(
            settings.UPLOAD_DIR,
            photo.original_path,
            request.headers.get("range"),
            media_type_override=photo.mime_type or None,
        )
    except (StoredFileUnavailable, UnsafeStoredPath):
        raise HTTPException(status_code=404, detail="文件不存在")


@router.get("/{photo_id}/stream")
def stream_media(
    photo_id: int,
    request: Request,
    token: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
):
    """通过短时效 HMAC 签名流令牌提供 HTTP 206 Range 流式视频播放，避免浏览器整包拉进内存。"""
    user_id = verify_media_stream_token(token, photo_id, db)
    if user_id is None:
        raise HTTPException(status_code=401, detail="流播放令牌无效或已过期")
    photo = get_owned_photo(db, photo_id, user_id)
    if not photo:
        raise HTTPException(status_code=404, detail="媒体不存在")
    try:
        resp = stored_file_range_response(
            settings.UPLOAD_DIR,
            photo.original_path,
            request.headers.get("range"),
            media_type_override=photo.mime_type or None,
        )
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp
    except (StoredFileUnavailable, UnsafeStoredPath):
        raise HTTPException(status_code=404, detail="文件不存在")


@router.get("/{photo_id}/preview")
def get_preview(
    photo_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """返回适合屏幕快速预览的 1920px 渐进式高清图（按需生成并磁盘缓存），不改动原始文件。"""
    photo = get_owned_photo(db, photo_id, user_id)
    if not photo:
        raise HTTPException(status_code=404, detail="照片不存在")
    media_type = getattr(photo, "media_type", "image") or "image"
    try:
        if media_type != "image":
            target_path = photo.thumbnail_path or photo.original_path
        else:
            target_path = ensure_preview_image(photo.original_path)
        return stored_file_response(
            settings.UPLOAD_DIR,
            target_path,
            cache_control="private, max-age=604800, immutable",
        )
    except (StoredFileUnavailable, UnsafeStoredPath):
        raise HTTPException(status_code=404, detail="文件不存在")


@router.get("/{photo_id}/thumbnail")
def get_thumbnail(
    photo_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    photo = get_owned_photo(db, photo_id, user_id)
    if not photo or not photo.thumbnail_path:
        raise HTTPException(status_code=404, detail="照片不存在")
    try:
        return stored_file_response(
            settings.UPLOAD_DIR,
            photo.thumbnail_path,
            cache_control="private, max-age=604800, immutable",
        )
    except (StoredFileUnavailable, UnsafeStoredPath):
        raise HTTPException(status_code=404, detail="文件不存在")


@router.delete("/{photo_id}")
def delete_photo(
    photo_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    photo = get_owned_photo(db, photo_id, user_id)
    if not photo:
        raise HTTPException(status_code=404, detail="照片不存在")

    # 先提交数据库删除，成功后再删物理文件：即使后续删文件失败，
    # 也只是留下无记录的孤儿文件（可清扫），不会出现指向缺失文件的活记录
    original_path = photo.original_path
    thumbnail_path = photo.thumbnail_path

    db.delete(photo)
    db.commit()
    schedule_debounced_sync(user_id)

    try:
        delete_image_files(original_path, thumbnail_path)
    except Exception as e:
        logger.warning(f"删除照片文件失败: {original_path}, {thumbnail_path}, 错误: {e}")
    return {"message": "删除成功"}


@router.get("/location/{location_id}")
def list_photos(
    location_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    location = db.query(Location).join(Trip).filter(
        Location.id == location_id,
        Trip.user_id == user_id,
    ).first()
    if not location:
        raise HTTPException(status_code=404, detail="地点不存在")

    user = db.query(User).filter(User.id == user_id).first()
    auth_ver = user.auth_version if user else 1
    return [photo_to_response(p, user_id=user_id, auth_version=auth_ver) for p in location.photos]
