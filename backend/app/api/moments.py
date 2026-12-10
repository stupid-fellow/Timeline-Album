"""时光主轴（Moments）CRUD、图片 EXIF 预检与 2GB 流式图片/视频上传接口。"""
import asyncio
from datetime import datetime, timezone
import logging
import mimetypes

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.photos import find_user_duplicate_photo, photo_to_response
from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user_id
from app.models.location import Location
from app.models.moment import Moment
from app.models.photo import Photo
from app.models.trip import Trip
from app.models.user import User
from app.schemas.moment import (
    BatchPlanClusterResponse,
    BatchPlanRequest,
    BatchPlanResponse,
    ExifInspectResponse,
    GeocodeInfo,
    MomentCreate,
    MomentListResponse,
    MomentResponse,
    MomentUpdate,
    RecentLocationResponse,
)
from app.schemas.photo import PhotoResponse
from app.utils.clustering import (
    ClusterInputItem,
    cluster_media_items,
    match_existing_moments,
    merge_same_location_clusters,
)
from app.utils.exif import extract_photo_exif
from app.utils import geocoding
from app.utils.image import (
    compute_sha256_bytes,
    delete_image_files,
    save_image,
    schedule_preview_generation,
    validate_image,
)
from app.utils.upload import UploadSizeExceeded, read_upload_limited_sync
from app.utils import video as video_utils
from app.utils.webdav_sync import schedule_debounced_sync

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/moments", tags=["时光主轴"])


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _moment_to_response(moment: Moment, user_id: int, auth_version: int) -> MomentResponse:
    return MomentResponse(
        id=moment.id,
        happened_at=_iso_utc(moment.happened_at),
        location_name=moment.location_name or "",
        address=moment.address or "",
        city=moment.city or "",
        province=moment.province or "",
        latitude=moment.latitude,
        longitude=moment.longitude,
        note=moment.note,
        created_at=_iso_utc(moment.created_at),
        updated_at=_iso_utc(moment.updated_at),
        photos=[
            photo_to_response(p, user_id=user_id, auth_version=auth_version)
            for p in moment.photos
        ],
    )


def _get_user_auth_version(db: Session, user_id: int) -> int:
    user = db.query(User).filter(User.id == user_id).first()
    return user.auth_version if user else 1


def _run_reverse_geocode_sync(lat: float, lng: float):
    try:
        return asyncio.run(geocoding.reverse_geocode(lat, lng))
    except Exception as exc:
        logger.info("同步线程逆地理编码失败（已降级）: %s", exc)
        return None


@router.get("/reverse-geocode", response_model=GeocodeInfo | None)
async def reverse_geocode_point(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lng: float = Query(..., ge=-180.0, le=180.0),
    _user_id: int = Depends(get_current_user_id),
):
    """根据标准 WGS-84 坐标反查中文地点名称与地址（供地图点选自动填充）。"""
    geo = await geocoding.reverse_geocode(lat, lng)
    if geo is None:
        return None
    return GeocodeInfo(
        location_name=geo.location_name,
        address=geo.address,
        city=geo.city,
        province=geo.province,
    )


@router.post("/inspect-exif", response_model=ExifInspectResponse)
async def inspect_exif(
    file: UploadFile = File(...),
    _user_id: int = Depends(get_current_user_id),
):
    """快速预检单张图片 EXIF 时间与 GPS 坐标（不落盘），仅用于图片，防止 2GB 视频重复上传。"""
    try:
        file_bytes = read_upload_limited_sync(file, settings.MAX_MOMENT_IMAGE_SIZE)
    except UploadSizeExceeded:
        max_mb = settings.MAX_MOMENT_IMAGE_SIZE // (1024 * 1024)
        raise HTTPException(status_code=400, detail=f"图片大小超过 {max_mb}MB 限制")

    if not validate_image(file_bytes):
        raise HTTPException(status_code=400, detail="不是合法的图片文件")

    meta = extract_photo_exif(file_bytes)
    geo_info = None
    if meta.latitude is not None and meta.longitude is not None:
        geo = await geocoding.reverse_geocode(meta.latitude, meta.longitude)
        if geo is not None:
            geo_info = GeocodeInfo(
                location_name=geo.location_name,
                address=geo.address,
                city=geo.city,
                province=geo.province,
            )

    return ExifInspectResponse(
        taken_at=meta.taken_at.isoformat() if meta.taken_at else None,
        latitude=meta.latitude,
        longitude=meta.longitude,
        geocode=geo_info,
    )


@router.post("/batch-plan", response_model=BatchPlanResponse)
async def plan_batch_upload(
    payload: BatchPlanRequest,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """按拍摄日期与邻近坐标把批量文件自动归类为时光节点，并按簇去重解析地址与匹配已有节点。"""
    cluster_inputs = [
        ClusterInputItem(
            client_id=item.client_id,
            file_name=item.file_name,
            taken_at=item.taken_at,
            local_day=item.local_day,
            latitude=item.latitude,
            longitude=item.longitude,
        )
        for item in payload.items
    ]
    clusters = cluster_media_items(
        cluster_inputs,
        distance_threshold_km=payload.distance_threshold_km,
        tz_offset_minutes=payload.tz_offset_minutes,
    )

    # 每个坐标簇中心仅逆地理编码一次（3 位小数 ~110m 缓存去重），避免触发 Nominatim 限频
    geo_cache: dict[tuple[float, float], geocoding.GeocodeResult | None] = {}
    for c in clusters:
        if not c.has_gps or c.latitude is None or c.longitude is None:
            continue
        cache_key = (round(c.latitude, 3), round(c.longitude, 3))
        if cache_key not in geo_cache:
            try:
                geo_cache[cache_key] = await geocoding.reverse_geocode(c.latitude, c.longitude)
            except Exception as exc:
                logger.warning("批量规划逆地理编码失败 (%s, %s): %s", c.latitude, c.longitude, exc)
                geo_cache[cache_key] = None
        geo = geo_cache[cache_key]
        if geo is not None:
            c.location_name = geo.location_name
            c.address = geo.address
            c.city = geo.city
            c.province = geo.province

    clusters = merge_same_location_clusters(
        clusters,
        distance_threshold_km=payload.distance_threshold_km,
    )

    if payload.match_existing:
        existing_moments = (
            db.query(Moment)
            .filter(Moment.user_id == user_id)
            .all()
        )
        match_existing_moments(
            clusters,
            existing_moments,
            distance_threshold_km=payload.distance_threshold_km,
            tz_offset_minutes=payload.tz_offset_minutes,
        )

    return BatchPlanResponse(
        clusters=[
            BatchPlanClusterResponse(
                cluster_id=c.cluster_id,
                day_key=c.day_key,
                happened_at=_iso_utc(c.happened_at),
                location_name=c.location_name,
                address=c.address,
                city=c.city,
                province=c.province,
                latitude=c.latitude,
                longitude=c.longitude,
                matched_moment_id=c.matched_moment_id,
                matched_moment_label=c.matched_moment_label,
                missing_time=(c.day_key == "unknown"),
                missing_location=(not c.has_gps),
                client_ids=c.client_ids,
            )
            for c in clusters
        ],
        total_items=len(payload.items),
        total_clusters=len(clusters),
    )


def _trip_location_happened_at(loc: Location, trip: Trip) -> datetime:
    taken_times = [p.taken_at for p in loc.photos if p.taken_at is not None]
    if taken_times:
        dt = min(taken_times)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    # 使用 UTC 12:00 保证在东八区等全球主流时区里日期不会跨天偏移
    return datetime(trip.start_date.year, trip.start_date.month, trip.start_date.day, 12, 0, tzinfo=timezone.utc)


def _trip_location_to_response(loc: Location, trip: Trip, user_id: int, auth_version: int) -> MomentResponse:
    happened = _trip_location_happened_at(loc, trip)
    has_valid_coords = (
        loc.latitude is not None
        and loc.longitude is not None
        and (abs(loc.latitude) > 1e-6 or abs(loc.longitude) > 1e-6)
    )
    created = loc.created_at or trip.created_at or happened
    updated = trip.updated_at or created
    return MomentResponse(
        id=-loc.id,
        source="trip_location",
        trip_id=trip.id,
        trip_title=trip.title,
        location_id=loc.id,
        happened_at=_iso_utc(happened),
        location_name=loc.name or "",
        address=loc.address or "",
        city=loc.city or "",
        province=loc.province or "",
        latitude=loc.latitude if has_valid_coords else None,
        longitude=loc.longitude if has_valid_coords else None,
        note=loc.note,
        created_at=_iso_utc(created),
        updated_at=_iso_utc(updated),
        photos=[
            photo_to_response(p, user_id=user_id, auth_version=auth_version)
            for p in loc.photos
        ],
    )


@router.get("", response_model=MomentListResponse)
def list_moments(
    q: str = Query(default="", max_length=100),
    year: int | None = Query(default=None, ge=1900, le=2200),
    month: int | None = Query(default=None, ge=1, le=12),
    media_type: str = Query(default="all", pattern="^(all|image|video)$"),
    has_location: bool | None = Query(default=None),
    include_trips: bool = Query(default=True),
    limit: int | None = Query(default=None, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    auth_ver = _get_user_auth_version(db, user_id)

    db_moments = (
        db.query(Moment)
        .options(selectinload(Moment.photos))
        .filter(Moment.user_id == user_id)
        .order_by(Moment.happened_at.desc(), Moment.id.desc())
        .all()
    )
    entries: list[tuple[datetime, MomentResponse]] = []
    for m in db_moments:
        dt = m.happened_at.replace(tzinfo=timezone.utc) if m.happened_at.tzinfo is None else m.happened_at.astimezone(timezone.utc)
        entries.append((dt, _moment_to_response(m, user_id=user_id, auth_version=auth_ver)))

    if include_trips:
        trip_locations = (
            db.query(Location)
            .join(Trip, Location.trip_id == Trip.id)
            .options(joinedload(Location.trip), selectinload(Location.photos))
            .filter(Trip.user_id == user_id)
            .all()
        )
        for loc in trip_locations:
            trip = loc.trip
            dt = _trip_location_happened_at(loc, trip)
            entries.append((dt, _trip_location_to_response(loc, trip, user_id=user_id, auth_version=auth_ver)))

    entries.sort(key=lambda item: (item[0], item[1].id), reverse=True)

    years = sorted({dt.year for dt, _ in entries}, reverse=True)

    recent_locations: list[RecentLocationResponse] = []
    seen_loc: set[tuple[str, str]] = set()
    for _, item in entries:
        loc_name = (item.location_name or "").strip()
        if not loc_name:
            continue
        key = (loc_name, (item.address or "").strip())
        if key in seen_loc:
            continue
        seen_loc.add(key)
        recent_locations.append(
            RecentLocationResponse(
                location_name=loc_name,
                address=item.address or "",
                city=item.city or "",
                province=item.province or "",
                latitude=item.latitude,
                longitude=item.longitude,
            )
        )
        if len(recent_locations) >= 12:
            break

    keyword = q.strip().lower()
    filtered: list[MomentResponse] = []
    for dt, item in entries:
        if keyword:
            haystack = " ".join(
                filter(
                    None,
                    [
                        item.location_name,
                        item.address,
                        item.city,
                        item.province,
                        item.note,
                        item.trip_title,
                    ],
                )
            ).lower()
            if keyword not in haystack:
                continue
        if year is not None and dt.year != year:
            continue
        if month is not None and dt.month != month:
            continue
        item_has_loc = item.latitude is not None and item.longitude is not None
        if has_location is True and not item_has_loc:
            continue
        if has_location is False and item_has_loc:
            continue
        if media_type in ("image", "video"):
            if not any(p.media_type == media_type for p in item.photos):
                continue
        filtered.append(item)

    total = len(filtered)
    sliced = filtered[offset : (offset + limit if limit is not None else None)]
    return MomentListResponse(
        items=sliced,
        total=total,
        years=years,
        recent_locations=recent_locations,
    )


@router.post("", response_model=MomentResponse, status_code=201)
def create_moment(
    payload: MomentCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    moment = Moment(
        user_id=user_id,
        happened_at=payload.happened_at,
        location_name=payload.location_name.strip(),
        address=payload.address.strip(),
        city=payload.city.strip(),
        province=payload.province.strip(),
        latitude=payload.latitude,
        longitude=payload.longitude,
        note=payload.note.strip() if payload.note else None,
    )
    db.add(moment)
    db.commit()
    db.refresh(moment)
    schedule_debounced_sync(user_id)
    auth_ver = _get_user_auth_version(db, user_id)
    return _moment_to_response(moment, user_id=user_id, auth_version=auth_ver)


@router.patch("/{moment_id}", response_model=MomentResponse)
def update_moment(
    moment_id: int,
    payload: MomentUpdate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    moment = (
        db.query(Moment)
        .options(selectinload(Moment.photos))
        .filter(Moment.id == moment_id, Moment.user_id == user_id)
        .first()
    )
    if not moment:
        raise HTTPException(status_code=404, detail="时光节点不存在")

    if payload.happened_at is not None:
        moment.happened_at = payload.happened_at
    if payload.location_name is not None:
        moment.location_name = payload.location_name.strip()
    if payload.address is not None:
        moment.address = payload.address.strip()
    if payload.city is not None:
        moment.city = payload.city.strip()
    if payload.province is not None:
        moment.province = payload.province.strip()
    if payload.note is not None:
        moment.note = payload.note.strip() or None

    if payload.clear_coordinates:
        moment.latitude = None
        moment.longitude = None
    elif payload.latitude is not None or payload.longitude is not None:
        if payload.latitude is None or payload.longitude is None:
            raise HTTPException(status_code=422, detail="经纬度必须成对提供")
        if abs(payload.latitude) < 1e-6 and abs(payload.longitude) < 1e-6:
            moment.latitude = None
            moment.longitude = None
        else:
            moment.latitude = payload.latitude
            moment.longitude = payload.longitude

    db.commit()
    db.refresh(moment)
    schedule_debounced_sync(user_id)
    auth_ver = _get_user_auth_version(db, user_id)
    return _moment_to_response(moment, user_id=user_id, auth_version=auth_ver)


@router.delete("/{moment_id}")
def delete_moment(
    moment_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    moment = (
        db.query(Moment)
        .options(selectinload(Moment.photos))
        .filter(Moment.id == moment_id, Moment.user_id == user_id)
        .first()
    )
    if not moment:
        raise HTTPException(status_code=404, detail="时光节点不存在")

    file_pairs = [(p.original_path, p.thumbnail_path) for p in moment.photos]
    db.delete(moment)
    db.commit()
    schedule_debounced_sync(user_id)

    for orig, thumb in file_pairs:
        try:
            delete_image_files(orig, thumb)
        except Exception as exc:
            logger.warning("删除节点媒体文件失败: %s, %s, 错误: %s", orig, thumb, exc)
    return {"message": "删除成功"}


@router.post("/{moment_id}/photos", response_model=PhotoResponse, status_code=201)
def upload_moment_media(
    moment_id: int,
    background_tasks: BackgroundTasks,
    auto_fill_moment: bool = Query(default=False),
    deduplicate: bool = Query(default=False),
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """单文件上传图片（≤20MB）或视频（≤2GB，流式落盘）到指定时光节点。"""
    moment = (
        db.query(Moment)
        .filter(Moment.id == moment_id, Moment.user_id == user_id)
        .first()
    )
    if not moment:
        raise HTTPException(status_code=404, detail="时光节点不存在")

    filename = (file.filename or "media.jpg")[:255]
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    is_video = ext in settings.ALLOWED_VIDEO_EXTENSIONS
    is_image = ext in settings.ALLOWED_EXTENSIONS
    if not is_video and not is_image:
        allowed = ", ".join(sorted(settings.ALLOWED_EXTENSIONS | settings.ALLOWED_VIDEO_EXTENSIONS))
        raise HTTPException(status_code=400, detail=f"不支持的文件格式: {ext or '未知'}，支持: {allowed}")

    current_count = db.query(Photo).filter(Photo.moment_id == moment_id).count()

    if is_video:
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
            raise HTTPException(status_code=400, detail=str(exc))

        if deduplicate and saved.content_hash and find_user_duplicate_photo(db, user_id, saved.content_hash):
            delete_image_files(saved.original_path, saved.thumbnail_path)
            raise HTTPException(status_code=409, detail="该视频已存在于相册中（已自动跳过重复文件）")

        photo = Photo(
            location_id=None,
            moment_id=moment_id,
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
            sort_order=current_count,
        )
        orig_path, thumb_path = saved.original_path, saved.thumbnail_path
        detected_dt, detected_lat, detected_lng = saved.taken_at, saved.latitude, saved.longitude
    else:
        try:
            file_bytes = read_upload_limited_sync(file, settings.MAX_MOMENT_IMAGE_SIZE)
        except UploadSizeExceeded:
            max_mb = settings.MAX_MOMENT_IMAGE_SIZE // (1024 * 1024)
            raise HTTPException(status_code=400, detail=f"图片大小超过 {max_mb}MB 限制")

        if not validate_image(file_bytes):
            raise HTTPException(status_code=400, detail="不是合法的图片文件")

        content_hash = compute_sha256_bytes(file_bytes)
        if deduplicate and find_user_duplicate_photo(db, user_id, content_hash):
            raise HTTPException(status_code=409, detail="该照片已存在于相册中（已自动跳过重复文件）")

        exif_meta = extract_photo_exif(file_bytes)
        try:
            paths = save_image(file_bytes, filename, max_size=settings.MAX_MOMENT_IMAGE_SIZE)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        ext_lower = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext_lower in ("heic", "heif"):
            mime_type = f"image/{ext_lower}"
        else:
            mime_type = mimetypes.guess_type(filename)[0] or "image/jpeg"
        photo = Photo(
            location_id=None,
            moment_id=moment_id,
            original_path=paths["original_path"],
            thumbnail_path=paths["thumbnail_path"],
            file_name=filename,
            file_size=len(file_bytes),
            content_hash=content_hash,
            media_type="image",
            mime_type=mime_type,
            taken_at=exif_meta.taken_at,
            latitude=exif_meta.latitude,
            longitude=exif_meta.longitude,
            sort_order=current_count,
        )
        orig_path, thumb_path = paths["original_path"], paths["thumbnail_path"]
        detected_dt, detected_lat, detected_lng = exif_meta.taken_at, exif_meta.latitude, exif_meta.longitude

    # 当用户仅上传视频（跳过前端预检避免 2GB 传两遍）且节点未手填地点/坐标时，自动补全时空信息
    if auto_fill_moment:
        if detected_dt is not None and not moment.location_name and moment.latitude is None:
            moment.happened_at = detected_dt
        if detected_lat is not None and detected_lng is not None and moment.latitude is None:
            moment.latitude = detected_lat
            moment.longitude = detected_lng
            if not moment.location_name:
                geo = _run_reverse_geocode_sync(detected_lat, detected_lng)
                if geo is not None:
                    moment.location_name = geo.location_name
                    moment.address = geo.address
                    moment.city = geo.city
                    moment.province = geo.province

    db.add(photo)
    try:
        db.flush()
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        try:
            delete_image_files(orig_path, thumb_path)
        except Exception as cleanup_error:
            logger.warning("回滚后清理媒体文件失败: %s, %s, 错误: %s", orig_path, thumb_path, cleanup_error)
        logger.exception("节点媒体入库失败")
        raise HTTPException(status_code=500, detail="媒体保存失败，请稍后重试")

    db.refresh(photo)
    schedule_debounced_sync(user_id)
    if not is_video and photo.original_path:
        background_tasks.add_task(schedule_preview_generation, photo.original_path)
    auth_ver = _get_user_auth_version(db, user_id)
    return photo_to_response(photo, user_id=user_id, auth_version=auth_ver)


@router.delete("/{moment_id}/photos/{photo_id}")
def delete_moment_media(
    moment_id: int,
    photo_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    photo = (
        db.query(Photo)
        .join(Moment, Photo.moment_id == Moment.id)
        .filter(
            Photo.id == photo_id,
            Photo.moment_id == moment_id,
            Moment.user_id == user_id,
        )
        .first()
    )
    if not photo:
        raise HTTPException(status_code=404, detail="媒体不存在")

    orig_path, thumb_path = photo.original_path, photo.thumbnail_path
    db.delete(photo)
    db.commit()
    schedule_debounced_sync(user_id)
    try:
        delete_image_files(orig_path, thumb_path)
    except Exception as exc:
        logger.warning("删除节点媒体文件失败: %s, %s, 错误: %s", orig_path, thumb_path, exc)
    return {"message": "删除成功"}
