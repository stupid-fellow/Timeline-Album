from pydantic import BaseModel


class RouteLocation(BaseModel):
    name: str
    longitude: float
    latitude: float


class OverviewStats(BaseModel):
    trip_count: int
    city_count: int
    province_count: int
    total_days: int


class YearlyStats(BaseModel):
    year: int
    count: int


class MonthlyStats(BaseModel):
    month: int
    count: int


class CityRank(BaseModel):
    city: str
    count: int


class MapStats(BaseModel):
    trip_count: int
    location_count: int
    city_count: int
    province_count: int


class CityMarker(BaseModel):
    city: str
    province: str
    longitude: float
    latitude: float
    count: int


class TripRoute(BaseModel):
    trip_id: int
    title: str
    color: str
    locations: list[RouteLocation]


class PhotoMapMarker(BaseModel):
    photo_id: int
    thumbnail_url: str
    preview_url: str | None = None
    original_url: str
    location_name: str
    longitude: float
    latitude: float
    city: str
    trip_id: int
    trip_title: str


class StorageStatsResponse(BaseModel):
    photo_count: int
    photo_bytes: int
    video_count: int
    video_bytes: int
    thumbnail_bytes: int
    preview_cache_count: int
    preview_cache_bytes: int
    total_bytes: int


class ClearPreviewCacheResponse(BaseModel):
    deleted_files: int
    freed_bytes: int
