from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


MIN_JWT_SECRET_BYTES = 32
INSECURE_JWT_SECRETS = frozenset({"change-me-to-a-random-string"})


def validate_jwt_secret(secret: str) -> None:
    normalized = secret.strip()
    if not normalized or normalized.lower() in INSECURE_JWT_SECRETS:
        raise RuntimeError("JWT_SECRET must not be empty or use a known placeholder")
    # 长度同样按 strip 后的值判断：空白填充的短密钥不再能凑够 32 字节（评审 M-3）
    if len(normalized.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        raise RuntimeError("JWT_SECRET must be at least 32 UTF-8 bytes")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "时光相册"
    DEBUG: bool = False

    # JWT
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_HOURS: int = 24
    STREAM_TOKEN_EXPIRE_SECONDS: int = 6 * 3600

    # Database
    # 本地开发默认值与 Docker 入口的「单一数据根」布局保持一致（评审 M-33）：
    # data/ 下只允许 db/、uploads/、tmp/（fail-closed 校验），扁平布局的旧目录
    # 交给 docker compose 会被入口拒绝启动
    DATABASE_URL: str = "sqlite:///./data/db/footprint.db"

    # Upload
    UPLOAD_DIR: Path = Path("data/uploads")
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB (legacy trip photos)
    MAX_MOMENT_IMAGE_SIZE: int = 20 * 1024 * 1024  # 20MB (moment photos)
    MAX_VIDEO_FILE_SIZE: int = 2 * 1024 * 1024 * 1024  # 2GB (moment videos)
    MAX_IMPORT_SIZE: int = 1 * 1024 * 1024  # 1MB
    THUMBNAIL_WIDTH: int = 300
    THUMBNAIL_QUALITY: int = 85
    MAX_IMAGE_PIXELS: int = 100_000_000
    MAX_ZIP_SIZE: int = 500 * 1024 * 1024  # 500MB
    # 通用端点请求体硬上限（12MB）；媒体上传端点在中间件内放宽到 MAX_VIDEO_FILE_SIZE + 16MB
    MAX_REQUEST_BODY_SIZE: int = 12 * 1024 * 1024
    EXPORT_TMP_DIR: Path = Path("data/tmp")
    EXPORT_TMP_MAX_AGE_SECONDS: int = 24 * 60 * 60
    ALLOWED_EXTENSIONS: set = {"jpg", "jpeg", "png", "gif", "webp"}
    ALLOWED_VIDEO_EXTENSIONS: set = {"mp4", "mov", "webm", "m4v"}

    # Amap & Geocoding
    AMAP_KEY: str = ""
    AMAP_SECURITY_CODE: str = ""
    ENABLE_OSM_GEOCODE: bool = True

    # Registration control (set False on public VPS after creating personal account)
    ALLOW_REGISTRATION: bool = True

    # Rate limiting
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_GLOBAL_MAX_ATTEMPTS: int = 20  # 同一用户名跨全部 IP 的失败上限（防轮换爆破）
    LOGIN_LOCKOUT_MINUTES: int = 15
    REGISTER_MAX_PER_HOUR: int = 3
    PASSWORD_CHANGE_COOLDOWN_HOURS: int = 1

    # Share
    SHARE_EXPIRE_DAYS: int = 30

settings = Settings()
