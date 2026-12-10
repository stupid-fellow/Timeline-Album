"""集成测试 — 时光主轴节点（Moments）、EXIF 预检、2GB 流式视频签名播放与注册开关。"""
from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import ExifTags, Image

from app.core.config import settings
from ..password_fixtures import PW_A, PW_B


def _make_exif_jpeg(dt_str: str = "2026:06:15 18:30:00", lat: float = 30.259, lng: float = 120.148) -> bytes:
    img = Image.new("RGB", (120, 90), color=(30, 90, 70))
    exif = Image.Exif()
    exif[ExifTags.Base.DateTimeOriginal] = dt_str
    exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = dt_str

    def _to_dms(val: float):
        v = abs(val)
        d = int(v)
        m_f = (v - d) * 60
        m = int(m_f)
        s = round((m_f - m) * 60, 4)
        return (float(d), float(m), s)

    gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps_ifd[1] = "N" if lat >= 0 else "S"
    gps_ifd[2] = _to_dms(lat)
    gps_ifd[3] = "E" if lng >= 0 else "W"
    gps_ifd[4] = _to_dms(lng)
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def _make_fake_mp4(size: int = 256) -> bytes:
    head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    return head + b"A" * max(0, size - len(head))


@pytest.mark.integration
class TestMomentsApi:
    def test_moment_crud_and_chronological_ordering(self, client, auth_headers):
        m1 = client.post(
            "/api/moments",
            json={
                "happened_at": "2025-11-01T10:00:00Z",
                "location_name": "成都 · 宽窄巷子",
                "address": "四川省成都市青羊区宽窄巷子",
                "city": "成都市",
                "province": "四川省",
                "latitude": 30.663,
                "longitude": 104.053,
                "note": "喝茶",
            },
            headers=auth_headers,
        )
        assert m1.status_code == 201, m1.text

        m2 = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-08-20T18:30:00Z",
                "location_name": "杭州 · 西湖断桥",
                "city": "杭州市",
                "latitude": 30.259,
                "longitude": 120.148,
                "note": "傍晚散步",
            },
            headers=auth_headers,
        )
        assert m2.status_code == 201

        # 无坐标纯文字地点节点
        m3 = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-05-01T08:00:00Z",
                "location_name": "家里阳台",
                "note": "早安咖啡",
            },
            headers=auth_headers,
        )
        assert m3.status_code == 201
        assert m3.json()["latitude"] is None

        lst = client.get("/api/moments", headers=auth_headers)
        assert lst.status_code == 200
        data = lst.json()
        assert data["total"] == 3
        assert [item["location_name"] for item in data["items"]] == [
            "杭州 · 西湖断桥",
            "家里阳台",
            "成都 · 宽窄巷子",
        ]
        assert data["years"] == [2026, 2025]
        assert len(data["recent_locations"]) >= 2

        # 筛选 year + q + has_location
        by_year = client.get("/api/moments?year=2026&has_location=true", headers=auth_headers).json()
        assert [i["location_name"] for i in by_year["items"]] == ["杭州 · 西湖断桥"]
        by_q = client.get("/api/moments?q=咖啡", headers=auth_headers).json()
        assert [i["location_name"] for i in by_q["items"]] == ["家里阳台"]

        # 编辑与删除
        mid = m3.json()["id"]
        patched = client.patch(
            f"/api/moments/{mid}",
            json={"location_name": "书房窗边", "note": "已修改"},
            headers=auth_headers,
        )
        assert patched.status_code == 200
        assert patched.json()["location_name"] == "书房窗边"

        deleted = client.delete(f"/api/moments/{mid}", headers=auth_headers)
        assert deleted.status_code == 200
        assert client.get("/api/moments", headers=auth_headers).json()["total"] == 2

    def test_inspect_exif_returns_datetime_and_geocode_without_saving_file(
        self, client, auth_headers, upload_dir, monkeypatch
    ):
        from app.utils import geocoding

        monkeypatch.setattr(
            geocoding,
            "reverse_geocode",
            AsyncMock(
                return_value=geocoding.GeocodeResult(
                    location_name="西湖断桥",
                    address="浙江省杭州市西湖区断桥残雪",
                    city="杭州市",
                    province="浙江省",
                )
            ),
        )
        raw = _make_exif_jpeg()
        resp = client.post(
            "/api/moments/inspect-exif",
            files={"file": ("westlake.jpg", raw, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["taken_at"].startswith("2026-06-15T18:30:00")
        assert abs(body["latitude"] - 30.259) < 1e-3
        assert body["geocode"]["location_name"] == "西湖断桥"
        assert list(upload_dir.iterdir()) == []

    def test_upload_image_and_video_and_delete_cleans_disk(
        self, client, auth_headers, test_image_bytes, upload_dir, monkeypatch
    ):
        from app.utils import video as video_module

        monkeypatch.setattr(video_module.shutil, "which", lambda _cmd: None)

        m = client.post(
            "/api/moments",
            json={"happened_at": "2026-09-01T12:00:00Z", "location_name": "测试点"},
            headers=auth_headers,
        ).json()
        mid = m["id"]

        img_resp = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("shot.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert img_resp.status_code == 201, img_resp.text
        img_data = img_resp.json()
        assert img_data["media_type"] == "image"
        assert img_data["has_thumbnail"] is True

        vid_bytes = _make_fake_mp4(512)
        vid_resp = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("clip.mp4", vid_bytes, "video/mp4")},
            headers=auth_headers,
        )
        assert vid_resp.status_code == 201, vid_resp.text
        vid_data = vid_resp.json()
        assert vid_data["media_type"] == "video"
        assert vid_data["has_thumbnail"] is False
        assert vid_data["stream_url"] and "/stream?token=" in vid_data["stream_url"]

        # 原图/缩略图读取
        assert client.get(img_data["original_url"], headers=auth_headers).status_code == 200
        assert client.get(img_data["thumbnail_url"], headers=auth_headers).status_code == 200
        # 无缩略图视频返回 404 而非 500
        assert client.get(vid_data["thumbnail_url"], headers=auth_headers).status_code == 404

        # 媒体筛选
        only_vid = client.get("/api/moments?media_type=video", headers=auth_headers).json()
        assert only_vid["total"] == 1

        # 删除整个节点：磁盘所有文件一并清除
        del_resp = client.delete(f"/api/moments/{mid}", headers=auth_headers)
        assert del_resp.status_code == 200
        remaining_files = [p for p in upload_dir.rglob("*") if p.is_file()]
        assert remaining_files == []

    def test_video_stream_token_range_206_and_revocation_on_password_change(
        self, client, auth_headers, upload_dir, monkeypatch
    ):
        from app.utils import video as video_module

        monkeypatch.setattr(video_module.shutil, "which", lambda _cmd: None)
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-09-02T12:00:00Z", "location_name": "海边"},
            headers=auth_headers,
        ).json()["id"]

        vid_bytes = _make_fake_mp4(200)
        vid = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("sea.mp4", vid_bytes, "video/mp4")},
            headers=auth_headers,
        ).json()

        stream_url = vid["stream_url"]
        # 无需 Authorization 头即可带签名 token 走 206 流式播放
        r206 = client.get(stream_url, headers={"Range": "bytes=0-15"})
        assert r206.status_code == 206
        assert r206.headers["content-range"] == f"bytes 0-15/{len(vid_bytes)}"
        assert r206.content == vid_bytes[:16]
        assert r206.headers.get("referrer-policy") == "no-referrer"

        # 篡改 token 必须 401
        assert client.get(stream_url + "tampered").status_code == 401

        # 修改密码后旧 stream_url 立即失效（auth_version 递增）
        chg = client.post(
            "/api/auth/change-password",
            json={"current_password": PW_A, "new_password": PW_B, "confirm_password": PW_B},
            headers=auth_headers,
        )
        assert chg.status_code == 200
        assert client.get(stream_url).status_code == 401

    def test_moment_cross_user_isolation(self, client, auth_headers, auth_headers_user_b, test_image_bytes, upload_dir):
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-09-03T10:00:00Z", "location_name": "私密地点"},
            headers=auth_headers,
        ).json()["id"]
        pid = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("secret.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()["id"]

        assert client.get("/api/moments", headers=auth_headers_user_b).json()["total"] == 0
        assert client.patch(f"/api/moments/{mid}", json={"note": "hack"}, headers=auth_headers_user_b).status_code == 404
        assert client.delete(f"/api/moments/{mid}", headers=auth_headers_user_b).status_code == 404
        assert client.delete(f"/api/moments/{mid}/photos/{pid}", headers=auth_headers_user_b).status_code == 404
        assert client.get(f"/api/photos/{pid}/original", headers=auth_headers_user_b).status_code == 404

    def test_upload_video_auto_fill_moment(self, client, auth_headers, upload_dir, monkeypatch):
        from app.utils import geocoding, video as video_module

        monkeypatch.setattr(
            video_module,
            "_probe_video_metadata",
            lambda _p: (15.5, datetime(2026, 7, 4, 9, 15, 0), 31.2304, 121.4737),
        )
        monkeypatch.setattr(video_module, "_extract_video_thumbnail", lambda *_a: False)
        monkeypatch.setattr(
            geocoding,
            "reverse_geocode",
            AsyncMock(
                return_value=geocoding.GeocodeResult(
                    location_name="人民广场",
                    address="上海市黄浦区人民广场",
                    city="上海市",
                    province="上海市",
                )
            ),
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-10T00:00:00Z", "location_name": ""},
            headers=auth_headers,
        ).json()["id"]

        resp = client.post(
            f"/api/moments/{mid}/photos?auto_fill_moment=true",
            files={"file": ("shanghai.mp4", _make_fake_mp4(128), "video/mp4")},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        assert resp.json()["duration"] == 15.5

        items = client.get("/api/moments", headers=auth_headers).json()["items"]
        assert items[0]["location_name"] == "人民广场"
        assert items[0]["city"] == "上海市"
        assert abs(items[0]["latitude"] - 31.2304) < 1e-4

    def test_registration_disabled_returns_403(self, client, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_REGISTRATION", False)

        status_resp = client.get("/api/auth/registration-status")
        assert status_resp.status_code == 200
        assert status_resp.json()["allow_registration"] is False
        assert status_resp.json()["needs_setup"] is True

        cfg_resp = client.get("/api/config")
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["allow_registration"] is False

        reg_resp = client.post(
            "/api/auth/register",
            json={"username": "blocked_user", "password": PW_A},
        )
        assert reg_resp.status_code == 403


    def test_reverse_geocode_endpoint_returns_place_info(self, client, auth_headers, monkeypatch):
        from app.utils import geocoding

        monkeypatch.setattr(
            geocoding,
            "reverse_geocode",
            AsyncMock(
                return_value=geocoding.GeocodeResult(
                    location_name="白堤",
                    address="白堤, 北山街道, 杭州市, 浙江省",
                    city="杭州市",
                    province="浙江省",
                )
            ),
        )
        resp = client.get(
            "/api/moments/reverse-geocode",
            params={"lat": 30.259, "lng": 120.148},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["location_name"] == "白堤"
        assert body["city"] == "杭州市"


    def test_photo_urls_include_unique_version_tag_and_no_store_cache(
        self, client, auth_headers, test_image_bytes, upload_dir
    ):
        """回归：删除所有照片后即便 SQLite 复用相同 photo.id，新旧照片 URL 必须不同且不走长缓存，防止点开大图串图。"""
        m1 = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-09T09:00:00Z", "location_name": "旧节点"},
            headers=auth_headers,
        ).json()["id"]
        p1 = client.post(
            f"/api/moments/{m1}/photos",
            files={"file": ("old.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()
        assert "?v=" in p1["original_url"]
        assert "?v=" in p1["thumbnail_url"]

        orig_resp = client.get(p1["original_url"], headers=auth_headers)
        assert orig_resp.status_code == 200
        assert "no-store" in orig_resp.headers.get("cache-control", "")

        # 删除后重新上传，即使 ID 相同，URL 版本戳也必须不同
        assert client.delete(f"/api/moments/{m1}", headers=auth_headers).status_code == 200
        m2 = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-10T09:00:00Z", "location_name": "新节点"},
            headers=auth_headers,
        ).json()["id"]
        p2 = client.post(
            f"/api/moments/{m2}/photos",
            files={"file": ("new.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()
        assert p2["original_url"] != p1["original_url"]
        assert p2["thumbnail_url"] != p1["thumbnail_url"]


    def test_moments_timeline_includes_trip_location_photos(
        self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir
    ):
        """在「旅行」板块创建的地点与上传的照片应自动汇总进统一时光主轴，并按时间与普通节点串联。"""
        # 1. 创建普通时光节点（2026-12-09）
        m = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-12-09T09:00:00Z",
                "location_name": "林芝 · 迎宾大道",
                "latitude": 29.6321,
                "longitude": 94.3717,
            },
            headers=auth_headers,
        )
        assert m.status_code == 201

        # 2. 在「旅行」板块创建行程（2025-10-01）并给第一个地点上传照片
        trip_resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        assert trip_resp.status_code == 201
        trip_id = trip_resp.json()["id"]
        trip_detail = client.get(f"/api/trips/{trip_id}", headers=auth_headers).json()
        loc_id = trip_detail["locations"][0]["id"]
        up = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("trip_shot.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert up.status_code == 201

        # 3. 查询统一时光主轴：应同时包含普通节点与旅行地点（含照片）且按时间倒序排列
        lst = client.get("/api/moments", headers=auth_headers)
        assert lst.status_code == 200
        data = lst.json()
        assert data["total"] == 3  # 1 moment + 2 trip locations
        assert data["years"] == [2026, 2025]
        assert data["items"][0]["source"] == "moment"
        assert data["items"][0]["location_name"] == "林芝 · 迎宾大道"

        trip_items = [i for i in data["items"] if i["source"] == "trip_location"]
        assert len(trip_items) == 2
        assert all(i["trip_id"] == trip_id and i["trip_title"] == "北京三日游" for i in trip_items)
        with_photo = [i for i in trip_items if len(i["photos"]) == 1]
        assert len(with_photo) == 1
        assert with_photo[0]["location_name"] == "故宫博物院"
        assert with_photo[0]["id"] < 0  # 负 ID 避免与 moment.id 冲突

        # 按旅行标题关键字也能搜到
        by_trip = client.get("/api/moments?q=北京三日游", headers=auth_headers).json()
        assert by_trip["total"] == 2

    def test_unlimited_media_upload_defaults(
        self, client, auth_headers, test_image_bytes, upload_dir, monkeypatch
    ):
        """默认取消图片与视频大小限制：/api/config 返回 0，且媒体上传不拦截超大尺寸。"""
        from app.utils import video as video_module

        cfg = client.get("/api/config").json()
        assert cfg["max_image_size"] == 0
        assert cfg["max_video_size"] == 0

        monkeypatch.setattr(video_module.shutil, "which", lambda _cmd: None)
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-10-01T10:00:00Z", "location_name": "托斯卡纳"},
            headers=auth_headers,
        ).json()["id"]

        # 流式视频保存函数在 max_bytes=0 时不设上限
        vid_resp = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("travel_4k.mp4", _make_fake_mp4(512), "video/mp4")},
            headers=auth_headers,
        )
        assert vid_resp.status_code == 201
        assert vid_resp.json()["media_type"] == "video"

        # 超过旧 20MB 上限的图片也可直接上传成功
        padded_jpg = test_image_bytes + b"\x00" * (21 * 1024 * 1024)
        img_resp = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("panorama.jpg", padded_jpg, "image/jpeg")},
            headers=auth_headers,
        )
        assert img_resp.status_code == 201
        assert img_resp.json()["file_size"] == len(padded_jpg)

    def test_batch_plan_clusters_by_day_location_and_matches_existing(
        self, client, auth_headers, monkeypatch
    ):
        """POST /api/moments/batch-plan 按同日邻近位置自动聚类、按簇去重逆地理编码并匹配已有节点。"""
        from app.utils import geocoding

        geo_calls: list[tuple[float, float]] = []

        async def fake_reverse(lat: float, lng: float):
            geo_calls.append((lat, lng))
            if lat > 40:
                return geocoding.GeocodeResult(
                    location_name="托斯卡纳",
                    address="Toscana, Italia",
                    city="Firenze",
                    province="Toscana",
                )
            return geocoding.GeocodeResult(
                location_name="迎宾大道",
                address="西藏自治区林芝市迎宾大道",
                city="林芝市",
                province="西藏自治区",
            )

        monkeypatch.setattr(geocoding, "reverse_geocode", fake_reverse)

        # 先建一个 2026-12-09 林芝已有节点，验证自动匹配建议
        existing_id = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-12-09T09:00:00Z",
                "location_name": "迎宾大道",
                "latitude": 29.6321,
                "longitude": 94.3717,
            },
            headers=auth_headers,
        ).json()["id"]

        resp = client.post(
            "/api/moments/batch-plan",
            json={
                "distance_threshold_km": 3.0,
                "tz_offset_minutes": -480,
                "match_existing": True,
                "items": [
                    {
                        "client_id": "lz-1",
                        "file_name": "img_1.jpg",
                        "taken_at": "2026-12-09T09:02:00Z",
                        "local_day": "2026-12-09",
                        "latitude": 29.6321,
                        "longitude": 94.3717,
                    },
                    {
                        "client_id": "lz-2",
                        "file_name": "img_2.jpg",
                        "taken_at": "2026-12-09T09:15:00Z",
                        "local_day": "2026-12-09",
                        "latitude": 29.6330,
                        "longitude": 94.3722,
                    },
                    {
                        "client_id": "it-1",
                        "file_name": "tuscany_1.jpg",
                        "taken_at": "2026-11-28T10:00:00Z",
                        "local_day": "2026-11-28",
                        "latitude": 43.7711,
                        "longitude": 11.2486,
                    },
                    {
                        "client_id": "it-2",
                        "file_name": "tuscany_2.jpg",
                        "taken_at": "2026-11-28T10:25:00Z",
                        "local_day": "2026-11-28",
                        "latitude": 43.7720,
                        "longitude": 11.2495,
                    },
                ],
            },
            headers=auth_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_items"] == 4
        assert body["total_clusters"] == 2
        # 4 张照片聚类为 2 组后，只调用了 2 次逆地理编码而非 4 次
        assert len(geo_calls) == 2

        first, second = body["clusters"]
        assert first["day_key"] == "2026-12-09"
        assert first["client_ids"] == ["lz-1", "lz-2"]
        assert first["location_name"] == "迎宾大道"
        assert first["matched_moment_id"] == existing_id

        assert second["day_key"] == "2026-11-28"
        assert second["client_ids"] == ["it-1", "it-2"]
        assert second["location_name"] == "托斯卡纳"
        assert second["matched_moment_id"] is None
