"""从照片字节流中安全提取 EXIF 拍摄时间与标准 WGS-84 GPS 坐标。"""
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
import math

from PIL import ExifTags, Image
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover
    pillow_heif = None


@dataclass(frozen=True)
class ExifMetadata:
    taken_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None


def _to_float(val) -> float | None:
    try:
        if isinstance(val, tuple) and len(val) == 2:
            num, den = val
            if not den:
                return None
            out = float(num) / float(den)
        else:
            out = float(val)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms, ref: str | None) -> float | None:
    if not isinstance(dms, (tuple, list)) or len(dms) < 3:
        return None
    d = _to_float(dms[0])
    m = _to_float(dms[1])
    s = _to_float(dms[2])
    if d is None or m is None or s is None:
        return None
    dec = d + m / 60.0 + s / 3600.0
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", errors="ignore")
    if isinstance(ref, str) and ref.strip().upper() in ("S", "W"):
        dec = -abs(dec)
    return dec


def _parse_exif_datetime(raw) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="ignore")
    text = str(raw).strip().rstrip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _valid_coords(lat: float | None, lng: float | None) -> tuple[float | None, float | None]:
    if lat is None or lng is None:
        return None, None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None, None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None, None
    # 过滤常见的 (0, 0) 空定位默认值
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        return None, None
    return round(lat, 6), round(lng, 6)


def extract_photo_exif(file_bytes: bytes) -> ExifMetadata:
    try:
        with Image.open(BytesIO(file_bytes)) as img:
            exif = img.getexif()
            if not exif:
                return ExifMetadata()

            exif_ifd = {}
            try:
                exif_ifd = exif.get_ifd(ExifTags.IFD.Exif) or {}
            except Exception:
                exif_ifd = {}

            gps_ifd = {}
            try:
                gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo) or {}
            except Exception:
                gps_ifd = {}

            taken_at = None
            for tag_id in (
                ExifTags.Base.DateTimeOriginal,
                ExifTags.Base.DateTimeDigitized,
                ExifTags.Base.DateTime,
            ):
                raw_dt = exif_ifd.get(tag_id) or exif.get(tag_id)
                taken_at = _parse_exif_datetime(raw_dt)
                if taken_at is not None:
                    break

            lat = _dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
            lng = _dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
            lat, lng = _valid_coords(lat, lng)
            return ExifMetadata(taken_at=taken_at, latitude=lat, longitude=lng)
    except Exception:
        return ExifMetadata()
