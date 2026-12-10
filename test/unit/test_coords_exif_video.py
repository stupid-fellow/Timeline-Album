import asyncio
from datetime import datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image, ExifTags

from app.core.config import settings
from app.utils.upload import UploadSizeExceeded


def _build_jpeg_with_exif(
    dt_str: str | None = None,
    gps: tuple[float, float] | None = None,
) -> bytes:
    """用 Pillow 构造带 Exif DateTimeOriginal 与 GPSInfo 的测试 JPEG。"""
    img = Image.new("RGB", (64, 48), color=(40, 120, 90))
    exif = Image.Exif()
    if dt_str is not None:
        exif[ExifTags.Base.DateTimeOriginal] = dt_str
        # 同时写入 Exif SubIFD
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = dt_str
    if gps is not None:
        lat, lng = gps
        lat_ref = "N" if lat >= 0 else "S"
        lng_ref = "E" if lng >= 0 else "W"

        def _to_dms(val: float):
            v = abs(val)
            d = int(v)
            m_float = (v - d) * 60
            m = int(m_float)
            s = round((m_float - m) * 60, 4)
            return (float(d), float(m), s)

        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps_ifd[1] = lat_ref
        gps_ifd[2] = _to_dms(lat)
        gps_ifd[3] = lng_ref
        gps_ifd[4] = _to_dms(lng)

    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


@pytest.mark.unit
def test_wgs84_gcj02_roundtrip_china_and_outside():
    from app.utils.coords import gcj02_to_wgs84, wgs84_to_gcj02

    # 北京：在偏移范围内，转换前后有明显偏移且反算可还原
    lat_g, lng_g = wgs84_to_gcj02(39.9042, 116.4074)
    assert abs(lat_g - 39.9042) > 0.0005 or abs(lng_g - 116.4074) > 0.0005
    lat_w, lng_w = gcj02_to_wgs84(lat_g, lng_g)
    assert abs(lat_w - 39.9042) < 1e-4
    assert abs(lng_w - 116.4074) < 1e-4

    # 伦敦：境外坐标不做偏移
    assert wgs84_to_gcj02(51.5074, -0.1278) == (51.5074, -0.1278)
    assert gcj02_to_wgs84(51.5074, -0.1278) == (51.5074, -0.1278)


@pytest.mark.unit
def test_extract_photo_exif_with_gps_and_datetime():
    from app.utils.exif import extract_photo_exif

    raw = _build_jpeg_with_exif("2026:05:01 14:20:30", (30.259, 120.148))
    meta = extract_photo_exif(raw)

    assert meta.taken_at == datetime(2026, 5, 1, 14, 20, 30)
    assert meta.latitude is not None and abs(meta.latitude - 30.259) < 1e-3
    assert meta.longitude is not None and abs(meta.longitude - 120.148) < 1e-3


@pytest.mark.unit
def test_extract_photo_exif_filters_zero_zero_and_no_exif():
    from app.utils.exif import extract_photo_exif

    no_exif = _build_jpeg_with_exif(None, None)
    meta_none = extract_photo_exif(no_exif)
    assert meta_none.taken_at is None
    assert meta_none.latitude is None
    assert meta_none.longitude is None

    zero_gps = _build_jpeg_with_exif("2026:01:02 03:04:05", (0.0, 0.0))
    meta_zero = extract_photo_exif(zero_gps)
    assert meta_zero.taken_at == datetime(2026, 1, 2, 3, 4, 5)
    assert meta_zero.latitude is None
    assert meta_zero.longitude is None


@pytest.mark.unit
def test_parse_iso6709_coordinates():
    from app.utils.video import parse_iso6709

    coords = parse_iso6709("+30.2590+120.2150+012.3/")
    assert coords is not None
    assert abs(coords[0] - 30.259) < 1e-4
    assert abs(coords[1] - 120.215) < 1e-4

    south = parse_iso6709("-33.8688+151.2093/")
    assert south is not None
    assert abs(south[0] + 33.8688) < 1e-4
    assert abs(south[1] - 151.2093) < 1e-4

    assert parse_iso6709("+0.0000+0.0000/") is None
    assert parse_iso6709("not-a-coord") is None


@pytest.mark.unit
def test_save_video_stream_magic_size_and_no_ffmpeg_fallback(tmp_path, monkeypatch):
    from app.utils import video as video_module

    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(video_module.shutil, "which", lambda _cmd: None)

    valid_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"\x00" * 64)
    saved = video_module.save_video_stream(BytesIO(valid_mp4), "trip_clip.mp4", max_bytes=1024)
    assert saved.original_path.startswith("videos/")
    assert (tmp_path / saved.original_path).exists()
    assert saved.thumbnail_path == ""
    assert saved.file_size == len(valid_mp4)
    assert saved.mime_type == "video/mp4"

    # 超过 max_bytes：抛 UploadSizeExceeded 并清理临时文件
    before_files = set((tmp_path / "videos").iterdir())
    with pytest.raises(UploadSizeExceeded):
        video_module.save_video_stream(BytesIO(valid_mp4), "too_big.mp4", max_bytes=32)
    assert set((tmp_path / "videos").iterdir()) == before_files

    # 非法魔数（伪造 .mp4 实为纯文本）：抛 ValueError 并清理文件
    with pytest.raises(ValueError, match="不是合法的视频文件"):
        video_module.save_video_stream(BytesIO(b"hello plain text video"), "fake.mp4", max_bytes=1024)
    assert set((tmp_path / "videos").iterdir()) == before_files


@pytest.mark.unit
def test_stored_file_range_response_200_206_416(tmp_path):
    from app.utils.storage import stored_file_range_response

    (tmp_path / "videos").mkdir()
    target = tmp_path / "videos" / "sample.mp4"
    target.write_bytes(b"0123456789")

    async def _collect(resp):
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    # 200 完整内容
    r200 = stored_file_range_response(tmp_path, "videos/sample.mp4", None, media_type_override="video/mp4")
    assert r200.status_code == 200
    assert r200.headers["accept-ranges"] == "bytes"
    assert r200.headers["content-length"] == "10"
    assert asyncio.run(_collect(r200)) == b"0123456789"

    # 206 部分切片
    r206 = stored_file_range_response(tmp_path, "videos/sample.mp4", "bytes=2-5", media_type_override="video/mp4")
    assert r206.status_code == 206
    assert r206.headers["content-range"] == "bytes 2-5/10"
    assert r206.headers["content-length"] == "4"
    assert asyncio.run(_collect(r206)) == b"2345"

    # 416 越界 Range
    r416 = stored_file_range_response(tmp_path, "videos/sample.mp4", "bytes=999-", media_type_override="video/mp4")
    assert r416.status_code == 416
    assert r416.headers["content-range"] == "bytes */10"


@pytest.mark.unit
def test_reverse_geocode_amap_and_osm_fallback(monkeypatch):
    from app.utils import geocoding

    geocoding.clear_geocode_cache()

    # 1. 有 AMAP_KEY 时走高德
    monkeypatch.setattr(settings, "AMAP_KEY", "test-key")
    amap_resp = MagicMock(status_code=200)
    amap_resp.json.return_value = {
        "status": "1",
        "regeocode": {
            "formatted_address": "浙江省杭州市西湖区断桥残雪",
            "addressComponent": {
                "province": "浙江省",
                "city": "杭州市",
                "district": "西湖区",
                "township": "西湖街道",
            },
            "pois": [{"name": "西湖断桥"}],
        },
    }
    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=amap_resp)
    monkeypatch.setattr(geocoding, "_get_geocode_client", AsyncMock(return_value=mock_client))

    res = asyncio.run(geocoding.reverse_geocode(30.259, 120.148))
    assert res is not None
    assert res.location_name == "西湖断桥"
    assert res.city == "杭州市"
    assert res.province == "浙江省"
    # 确认调用高德时传入了 GCJ-02 转换后的坐标（与原始 WGS-84 不同）
    called_params = mock_client.get.call_args.kwargs["params"]
    assert called_params["location"] != "120.148000,30.259000"

    # 2. 无 AMAP_KEY 时降级 OSM Nominatim
    geocoding.clear_geocode_cache()
    monkeypatch.setattr(settings, "AMAP_KEY", "")
    monkeypatch.setattr(settings, "ENABLE_OSM_GEOCODE", True)
    osm_resp = MagicMock(status_code=200)
    osm_resp.json.return_value = {
        "display_name": "西湖, 西湖区, 杭州市, 浙江省, 中国",
        "name": "西湖",
        "address": {"city": "杭州市", "state": "浙江省", "suburb": "西湖区"},
    }
    mock_client.get = AsyncMock(return_value=osm_resp)
    res_osm = asyncio.run(geocoding.reverse_geocode(30.259, 120.148))
    assert res_osm is not None
    assert res_osm.location_name == "西湖"
    assert res_osm.city == "杭州市"

    # 3. 网络异常时静默降级返回 None
    geocoding.clear_geocode_cache()
    mock_client.get = AsyncMock(side_effect=RuntimeError("network down"))
    assert asyncio.run(geocoding.reverse_geocode(30.259, 120.148)) is None
