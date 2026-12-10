from pydantic import BaseModel, ConfigDict


class PhotoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    location_id: int | None = None
    moment_id: int | None = None
    original_url: str
    preview_url: str | None = None
    thumbnail_url: str
    file_name: str
    file_size: int
    media_type: str = "image"
    mime_type: str = "image/jpeg"
    duration: float | None = None
    taken_at: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    has_thumbnail: bool = True
    stream_url: str | None = None
    created_at: str
