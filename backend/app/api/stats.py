from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func, or_

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user_id
from app.models.location import Location
from app.models.moment import Moment
from app.models.photo import Photo
from app.models.trip import Trip
from app.schemas.stats import (
    CityMarker,
    CityRank,
    ClearPreviewCacheResponse,
    MapStats,
    MonthlyStats,
    OverviewStats,
    PhotoMapMarker,
    StorageStatsResponse,
    TripRoute,
    YearlyStats,
)
from app.utils.image import get_preview_rel_path
from app.utils.storage import UnsafeStoredPath, validate_stored_path

router = APIRouter(prefix="/api/stats", tags=["统计分析"])

ROUTE_COLORS = [
    "#1F5C46", "#C64B36", "#2F5F8F", "#704A82", "#7A531E",
    "#276966", "#743D53", "#526A32", "#3F5F6B", "#8C3F2C",
]


@router.get("/overview", response_model=OverviewStats)
def get_overview(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    # 使用 joinedload 一次查询 trips 和 locations，避免 N+1 问题
    trips = (
        db.query(Trip)
        .options(joinedload(Trip.locations))
        .filter(Trip.user_id == user_id)
        .all()
    )
    trip_count = len(trips)

    if trip_count == 0:
        return OverviewStats(trip_count=0, city_count=0, province_count=0, total_days=0)

    # 从已加载的 trips 中提取 locations，无需额外查询
    cities = set()
    provinces = set()
    for trip in trips:
        for loc in trip.locations:
            if loc.city:
                cities.add(loc.city)
            if loc.province:
                provinces.add(loc.province)

    total_days = sum((t.end_date - t.start_date).days + 1 for t in trips)

    return OverviewStats(
        trip_count=trip_count,
        city_count=len(cities),
        province_count=len(provinces),
        total_days=total_days,
    )


@router.get("/yearly", response_model=list[YearlyStats])
def get_yearly(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    year_expr = func.strftime("%Y", Trip.start_date).label("year")
    results = (
        db.query(year_expr, func.count())
        .filter(Trip.user_id == user_id)
        .group_by(year_expr)
        .order_by(year_expr.desc())
        .all()
    )
    return [YearlyStats(year=int(r[0]), count=r[1]) for r in results]


@router.get("/monthly", response_model=list[MonthlyStats])
def get_monthly(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    month_expr = func.strftime("%m", Trip.start_date).label("month")
    results = (
        db.query(month_expr, func.count())
        .filter(Trip.user_id == user_id)
        .group_by(month_expr)
        .order_by(month_expr)
        .all()
    )
    return [MonthlyStats(month=int(r[0]), count=r[1]) for r in results]


@router.get("/city-rank", response_model=list[CityRank])
def get_city_rank(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    results = (
        db.query(Location.city, func.count(func.distinct(Trip.id)))
        .join(Trip)
        .filter(Trip.user_id == user_id, Location.city != "", Location.city.isnot(None))
        .group_by(Location.city)
        .order_by(func.count(func.distinct(Trip.id)).desc())
        .limit(10)
        .all()
    )
    return [CityRank(city=r[0], count=r[1]) for r in results]


@router.get("/map/stats", response_model=MapStats)
def get_map_stats(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    # 使用 joinedload 一次查询，避免两次查询
    trips = (
        db.query(Trip)
        .options(joinedload(Trip.locations))
        .filter(Trip.user_id == user_id)
        .all()
    )
    if not trips:
        return MapStats(trip_count=0, location_count=0, city_count=0, province_count=0)

    unique_places = set()
    cities = set()
    provinces = set()
    for trip in trips:
        for loc in trip.locations:
            if loc.name:
                unique_places.add((loc.name, loc.city))
            if loc.city:
                cities.add(loc.city)
            if loc.province:
                provinces.add(loc.province)

    return MapStats(
        trip_count=len(trips),
        location_count=len(unique_places),
        city_count=len(cities),
        province_count=len(provinces),
    )


@router.get("/map/cities", response_model=list[CityMarker])
def get_city_markers(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    # 使用 joinedload 一次查询，避免两次查询
    trips = (
        db.query(Trip)
        .options(joinedload(Trip.locations))
        .filter(Trip.user_id == user_id)
        .all()
    )
    if not trips:
        return []

    city_data: dict[str, dict] = {}
    for trip in trips:
        for loc in trip.locations:
            if loc.city and loc.city not in city_data:
                city_data[loc.city] = {
                    "city": loc.city,
                    "province": loc.province,
                    "longitude": loc.longitude,
                    "latitude": loc.latitude,
                    "trip_ids": set(),
                }
            if loc.city:
                city_data[loc.city]["trip_ids"].add(loc.trip_id)

    return [
        CityMarker(
            city=d["city"],
            province=d["province"],
            longitude=d["longitude"],
            latitude=d["latitude"],
            count=len(d["trip_ids"]),
        )
        for d in city_data.values()
    ]


@router.get("/map/route/{trip_id}", response_model=TripRoute)
def get_trip_route(
    trip_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    trip = db.query(Trip).filter(Trip.id == trip_id, Trip.user_id == user_id).first()
    if not trip:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="旅行不存在")

    locations = sorted(trip.locations, key=lambda l: l.sort_order)

    # Generate a color based on trip_id
    color = ROUTE_COLORS[trip_id % len(ROUTE_COLORS)]

    return TripRoute(
        trip_id=trip.id,
        title=trip.title,
        color=color,
        locations=[
            {"name": l.name, "longitude": l.longitude, "latitude": l.latitude}
            for l in locations
        ],
    )


@router.get("/map/routes", response_model=list[TripRoute])
def get_all_routes(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    trips = db.query(Trip).filter(Trip.user_id == user_id).all()

    routes = []
    for trip in trips:
        locations = sorted(trip.locations, key=lambda l: l.sort_order)
        if len(locations) < 2:
            continue
        color = ROUTE_COLORS[trip.id % len(ROUTE_COLORS)]
        routes.append(
            TripRoute(
                trip_id=trip.id,
                title=trip.title,
                color=color,
                locations=[
                    {"name": l.name, "longitude": l.longitude, "latitude": l.latitude}
                    for l in locations
                ],
            )
        )
    return routes


@router.get("/map/photos", response_model=list[PhotoMapMarker])
def get_photo_markers(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """获取所有照片的位置标记，用于照片地图模式。"""
    from app.models.photo import Photo
    photos = (
        db.query(Photo)
        .options(joinedload(Photo.location).joinedload(Location.trip))
        .join(Location)
        .join(Trip)
        .filter(Trip.user_id == user_id)
        .all()
    )
    return [
        PhotoMapMarker(
            photo_id=p.id,
            thumbnail_url=f"/api/photos/{p.id}/thumbnail",
            preview_url=f"/api/photos/{p.id}/preview",
            original_url=f"/api/photos/{p.id}/original",
            location_name=p.location.name,
            longitude=p.location.longitude,
            latitude=p.location.latitude,
            city=p.location.city,
            trip_id=p.location.trip_id,
            trip_title=p.location.trip.title,
        )
        for p in photos
    ]


def _query_user_photos(db: Session, user_id: int) -> list[Photo]:
    return (
        db.query(Photo)
        .outerjoin(Location, Photo.location_id == Location.id)
        .outerjoin(Trip, Location.trip_id == Trip.id)
        .outerjoin(Moment, Photo.moment_id == Moment.id)
        .filter(or_(Trip.user_id == user_id, Moment.user_id == user_id))
        .all()
    )


def _safe_file_size(upload_root, rel_path: str) -> int:
    if not rel_path:
        return 0
    try:
        safe_rel = validate_stored_path(rel_path)
        p = (upload_root / safe_rel).resolve()
        if p.is_relative_to(upload_root) and p.is_file():
            return p.stat().st_size
    except (UnsafeStoredPath, OSError, ValueError):
        pass
    return 0


@router.get("/storage", response_model=StorageStatsResponse)
def get_storage_stats(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """统计当前用户的照片、视频、缩略图与高清预览缓存磁盘占用。"""
    photos = _query_user_photos(db, user_id)
    upload_root = settings.UPLOAD_DIR.resolve()

    photo_count = 0
    photo_bytes = 0
    video_count = 0
    video_bytes = 0
    thumbnail_bytes = 0
    preview_cache_count = 0
    preview_cache_bytes = 0

    for p in photos:
        orig_sz = _safe_file_size(upload_root, p.original_path) or int(p.file_size or 0)
        if (p.media_type or "image") == "video":
            video_count += 1
            video_bytes += orig_sz
        else:
            photo_count += 1
            photo_bytes += orig_sz
            try:
                if p.original_path:
                    preview_rel = get_preview_rel_path(p.original_path)
                    pv_sz = _safe_file_size(upload_root, preview_rel)
                    if pv_sz > 0:
                        preview_cache_count += 1
                        preview_cache_bytes += pv_sz
            except (UnsafeStoredPath, ValueError):
                pass
        if p.thumbnail_path:
            thumbnail_bytes += _safe_file_size(upload_root, p.thumbnail_path)

    total_bytes = photo_bytes + video_bytes + thumbnail_bytes + preview_cache_bytes
    return StorageStatsResponse(
        photo_count=photo_count,
        photo_bytes=photo_bytes,
        video_count=video_count,
        video_bytes=video_bytes,
        thumbnail_bytes=thumbnail_bytes,
        preview_cache_count=preview_cache_count,
        preview_cache_bytes=preview_cache_bytes,
        total_bytes=total_bytes,
    )


@router.post("/storage/clear-preview-cache", response_model=ClearPreviewCacheResponse)
def clear_preview_cache(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """安全清理当前用户的可再生 1920px 高清预览缓存（绝不触碰原图、视频和缩略图）。"""
    photos = _query_user_photos(db, user_id)
    upload_root = settings.UPLOAD_DIR.resolve()

    deleted_files = 0
    freed_bytes = 0
    for p in photos:
        if (p.media_type or "image") != "image" or not p.original_path:
            continue
        try:
            preview_rel = get_preview_rel_path(p.original_path)
            target = (upload_root / preview_rel).resolve()
            if target.is_relative_to(upload_root) and target.is_file():
                sz = target.stat().st_size
                target.unlink()
                deleted_files += 1
                freed_bytes += sz
        except (UnsafeStoredPath, OSError, ValueError):
            continue

    return ClearPreviewCacheResponse(
        deleted_files=deleted_files,
        freed_bytes=freed_bytes,
    )
