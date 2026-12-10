from datetime import datetime, timezone
import math
from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.photo import PhotoResponse


def _normalize_utc_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class MomentCreate(BaseModel):
    happened_at: datetime
    location_name: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=500)
    city: str = Field(default="", max_length=50)
    province: str = Field(default="", max_length=50)
    latitude: float | None = None
    longitude: float | None = None
    note: str | None = Field(default=None, max_length=10000)

    @field_validator("happened_at")
    @classmethod
    def validate_happened_at(cls, v: datetime) -> datetime:
        return _normalize_utc_naive(v)

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not math.isfinite(v) or not (-90.0 <= v <= 90.0):
            raise ValueError("纬度必须在 -90 到 90 之间")
        return v

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not math.isfinite(v) or not (-180.0 <= v <= 180.0):
            raise ValueError("经度必须在 -180 到 180 之间")
        return v

    @model_validator(mode="after")
    def validate_coord_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("经纬度必须成对提供或同时为空")
        if self.latitude is not None and self.longitude is not None:
            if abs(self.latitude) < 1e-6 and abs(self.longitude) < 1e-6:
                self.latitude = None
                self.longitude = None
        return self


class MomentUpdate(BaseModel):
    happened_at: datetime | None = None
    location_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=50)
    province: str | None = Field(default=None, max_length=50)
    latitude: float | None = None
    longitude: float | None = None
    clear_coordinates: bool = False
    note: str | None = Field(default=None, max_length=10000)

    @field_validator("happened_at")
    @classmethod
    def validate_happened_at(cls, v: datetime | None) -> datetime | None:
        return _normalize_utc_naive(v) if v is not None else None

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not math.isfinite(v) or not (-90.0 <= v <= 90.0):
            raise ValueError("纬度必须在 -90 到 90 之间")
        return v

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not math.isfinite(v) or not (-180.0 <= v <= 180.0):
            raise ValueError("经度必须在 -180 到 180 之间")
        return v


class GeocodeInfo(BaseModel):
    location_name: str
    address: str
    city: str
    province: str


class ExifInspectResponse(BaseModel):
    taken_at: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    geocode: GeocodeInfo | None = None


class RecentLocationResponse(BaseModel):
    location_name: str
    address: str
    city: str
    province: str
    latitude: float | None = None
    longitude: float | None = None


class MomentResponse(BaseModel):
    id: int
    source: str = "moment"
    trip_id: int | None = None
    trip_title: str | None = None
    location_id: int | None = None
    happened_at: str
    location_name: str
    address: str
    city: str
    province: str
    latitude: float | None = None
    longitude: float | None = None
    note: str | None = None
    created_at: str
    updated_at: str
    photos: list[PhotoResponse] = []


class MomentListResponse(BaseModel):
    items: list[MomentResponse]
    total: int
    years: list[int]
    recent_locations: list[RecentLocationResponse]
