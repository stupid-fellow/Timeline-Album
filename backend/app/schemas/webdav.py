from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


def _validate_server_url(raw: str) -> str:
    url = raw.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("WebDAV 地址必须以 http:// 或 https:// 开头且包含有效主机名")
    return url.rstrip("/") + "/"


def _validate_remote_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return "/时光相册"
    segments = [seg for seg in cleaned.split("/") if seg]
    if any(seg in (".", "..") for seg in segments):
        raise ValueError("远端目录不能包含 .. 或 . 路径段")
    return "/" + "/".join(segments) if segments else "/"


class WebDavConfigResponse(BaseModel):
    enabled: bool = False
    server_url: str = ""
    username: str = ""
    has_password: bool = False
    remote_path: str = "/时光相册"
    auto_sync_interval_minutes: int = 60
    sync_on_change: bool = True
    sync_media: bool = True
    sync_delete: bool = False
    last_sync_at: str | None = None
    last_sync_status: str = "idle"
    last_sync_message: str = ""
    last_sync_uploaded_files: int = 0
    last_sync_skipped_files: int = 0


class WebDavConfigUpdate(BaseModel):
    enabled: bool = False
    server_url: str = Field(default="", max_length=500)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)
    remote_path: str = Field(default="/时光相册", max_length=500)
    auto_sync_interval_minutes: int = Field(default=60, ge=0, le=10080)
    sync_on_change: bool = True
    sync_media: bool = True
    sync_delete: bool = False

    @field_validator("server_url")
    @classmethod
    def check_server_url(cls, v: str) -> str:
        return _validate_server_url(v)

    @field_validator("remote_path")
    @classmethod
    def check_remote_path(cls, v: str) -> str:
        return _validate_remote_path(v)


class WebDavTestRequest(BaseModel):
    server_url: str = Field(..., min_length=1, max_length=500)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)
    remote_path: str = Field(default="/时光相册", max_length=500)

    @field_validator("server_url")
    @classmethod
    def check_server_url(cls, v: str) -> str:
        val = _validate_server_url(v)
        if not val:
            raise ValueError("请输入 WebDAV 服务器地址")
        return val

    @field_validator("remote_path")
    @classmethod
    def check_remote_path(cls, v: str) -> str:
        return _validate_remote_path(v)


class WebDavTestResponse(BaseModel):
    ok: bool
    message: str


class WebDavSyncResponse(BaseModel):
    status: str
    message: str
    uploaded_files: int = 0
    skipped_files: int = 0
    deleted_files: int = 0
    failed_files: int = 0
    synced_moments: int = 0
    synced_trips: int = 0
    last_sync_at: str | None = None


class WebDavProgressResponse(BaseModel):
    running: bool = False
    phase: str = "idle"
    total_files: int = 0
    completed_files: int = 0
    uploaded_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    current_file: str = ""
    current_file_sent: int = 0
    current_file_size: int = 0
    speed_bps: int = 0
    errors: list[str] = Field(default_factory=list)
    last_sync_status: str = "idle"
    last_sync_message: str = ""
    last_sync_at: str | None = None
    last_sync_uploaded_files: int = 0
    last_sync_skipped_files: int = 0


class WebDavCancelResponse(BaseModel):
    cancelled: bool
    message: str


class WebDavRestoreResponse(BaseModel):
    status: str
    message: str
    restored_moments: int = 0
    restored_trips: int = 0
    restored_media_files: int = 0
    skipped_media_files: int = 0
