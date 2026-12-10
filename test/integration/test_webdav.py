"""集成测试 — WebDAV 配置、连通测试、数据+媒体增量同步与远端恢复。"""
import base64
import json
from urllib.parse import unquote

import httpx
import pytest


class FakeWebDavServer:
    """基于 httpx.MockTransport 的内存 WebDAV 服务端，验证 BasicAuth、MKCOL、PROPFIND、流式 PUT、GET 与 DELETE。"""

    def __init__(self, username: str = "davuser", password: str = "davpass"):
        self.username = username
        self.password = password
        self.dirs: set[str] = {"/dav"}
        self.files: dict[str, bytes] = {}
        self.put_counts: dict[str, int] = {}

    def _check_auth(self, request: httpx.Request) -> bool:
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Basic "):
            return False
        decoded = base64.b64decode(auth[6:]).decode("utf-8")
        return decoded == f"{self.username}:{self.password}"

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if not self._check_auth(request):
            return httpx.Response(401, text="Unauthorized")

        path = unquote(request.url.path).rstrip("/") or "/"
        method = request.method.upper()

        if method == "PROPFIND":
            if path in self.dirs or path in self.files:
                return httpx.Response(207, text="<multistatus/>")
            return httpx.Response(404, text="Not Found")

        if method == "OPTIONS":
            return httpx.Response(200, headers={"DAV": "1, 2"})

        if method == "MKCOL":
            if path in self.dirs:
                return httpx.Response(405, text="Already exists")
            parent = path.rsplit("/", 1)[0] or "/"
            if parent not in self.dirs:
                return httpx.Response(409, text="Missing parent")
            self.dirs.add(path)
            return httpx.Response(201, text="Created")

        if method == "PUT":
            parent = path.rsplit("/", 1)[0] or "/"
            if parent not in self.dirs:
                return httpx.Response(409, text="Missing parent dir")
            body = await request.aread()
            self.files[path] = body
            self.put_counts[path] = self.put_counts.get(path, 0) + 1
            return httpx.Response(201, text="Created")

        if method == "HEAD":
            if path not in self.files:
                return httpx.Response(404, text="Not Found")
            return httpx.Response(200, headers={"Content-Length": str(len(self.files[path]))})

        if method == "GET":
            if path not in self.files:
                return httpx.Response(404, text="Not Found")
            return httpx.Response(200, content=self.files[path])

        if method == "DELETE":
            if path in self.files:
                del self.files[path]
                return httpx.Response(204)
            return httpx.Response(404)

        return httpx.Response(405)

    def make_client_factory(self):
        transport = httpx.MockTransport(self.handler)

        def factory(server_url: str, username: str, password: str, remote_path: str):
            from app.utils.webdav_sync import WebDavClient

            return WebDavClient(
                server_url=server_url,
                username=username,
                password=password,
                remote_path=remote_path,
                transport=transport,
            )

        return factory


@pytest.mark.integration
class TestWebDavSyncApi:
    def test_config_crud_encrypts_password_and_preserves_on_blank_update(self, client, auth_headers, db_session):
        from app.models.webdav import WebDavConfig

        # 初始未配置
        r0 = client.get("/api/webdav/config", headers=auth_headers)
        assert r0.status_code == 200
        assert r0.json()["enabled"] is False
        assert r0.json()["has_password"] is False

        # 保存配置
        r1 = client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "super-secret-dav-password",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 30,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )
        assert r1.status_code == 200
        body = r1.json()
        assert body["enabled"] is True
        assert body["has_password"] is True
        assert "password" not in body
        assert "super-secret-dav-password" not in json.dumps(body)

        # 数据库里不是明文存储
        row = db_session.query(WebDavConfig).first()
        assert row is not None
        assert row.password_encrypted != "super-secret-dav-password"
        assert row.password_encrypted.startswith("v1:")

        # 更新其他字段时 password 留空应保留原密码
        r2 = client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": False,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )
        assert r2.status_code == 200
        assert r2.json()["has_password"] is True
        assert r2.json()["auto_sync_interval_minutes"] == 60

    def test_connection_test_and_incremental_sync_and_restore(
        self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir, monkeypatch
    ):
        from app.api import webdav as webdav_api

        fake = FakeWebDavServer(username="davuser", password="davpass")
        monkeypatch.setattr(webdav_api, "_client_factory", fake.make_client_factory())

        # 1. 错误密码测试连接失败
        bad = client.post(
            "/api/webdav/test",
            json={
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "wrong",
                "remote_path": "/时光相册",
            },
            headers=auth_headers,
        )
        assert bad.status_code == 200
        assert bad.json()["ok"] is False

        # 2. 正确密码测试连接成功并自动创建远端目录
        ok = client.post(
            "/api/webdav/test",
            json={
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
            },
            headers=auth_headers,
        )
        assert ok.status_code == 200
        assert ok.json()["ok"] is True
        assert "/dav/时光相册" in fake.dirs

        # 3. 保存配置并准备真实数据（1 条 Moment + 1 张图，1 条 Trip + 1 张图）
        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-12-09T09:00:00Z",
                "location_name": "林芝 · 迎宾大道",
                "latitude": 29.6321,
                "longitude": 94.3717,
                "note": "雪山日落",
            },
            headers=auth_headers,
        ).json()["id"]
        m_photo = client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("linzhi.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()

        trip_id = client.post("/api/trips", json=sample_trip_data, headers=auth_headers).json()["id"]
        loc_id = client.get(f"/api/trips/{trip_id}", headers=auth_headers).json()["locations"][0]["id"]
        t_photo = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("palace.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()

        # 4. 首次同步：上传数据快照 + 按「日期_地点」子目录存放原图 + 单独 thumbnails 目录存放缩略图
        s1 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s1.status_code == 200
        s1_data = s1.json()
        assert s1_data["status"] == "success"
        assert s1_data["uploaded_files"] == 4
        assert s1_data["skipped_files"] == 0

        snapshot_key = "/dav/时光相册/data/album_snapshot.json"
        assert snapshot_key in fake.files
        snap = json.loads(fake.files[snapshot_key].decode("utf-8"))
        assert len(snap["moments"]) == 1
        assert snap["moments"][0]["location_name"] == "林芝 · 迎宾大道"
        assert len(snap["trips"]) == 1
        assert snap["trips"][0]["title"] == "北京三日游"

        # 验证原图落在「日期_地点」子文件夹下且保留原始文件名，缩略图收纳在 data/thumbnails/ 下不污染根目录
        assert "/dav/时光相册/photos/2026-12-09_林芝 · 迎宾大道/linzhi.jpg" in fake.files
        assert "/dav/时光相册/photos/2025-10-01_北京三日游-故宫博物院/palace.jpg" in fake.files
        assert any(k.startswith("/dav/时光相册/data/thumbnails/") and k.endswith("_thumb.jpg") for k in fake.files)
        assert not any(k.startswith("/dav/时光相册/thumbnails/") for k in fake.files)
        assert not any(k.startswith("/dav/时光相册/media/") for k in fake.files)
        assert snap["moments"][0]["photos"][0]["remote_path"] == "photos/2026-12-09_林芝 · 迎宾大道/linzhi.jpg"
        assert snap["trips"][0]["locations"][0]["photos"][0]["remote_path"] == "photos/2025-10-01_北京三日游-故宫博物院/palace.jpg"

        # 5. 二次增量同步：无新增媒体时应跳过全部 4 个文件，绝不重复上传
        s2 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s2.status_code == 200
        assert s2.json()["uploaded_files"] == 0
        assert s2.json()["skipped_files"] == 4

        # 6. 删除本地 Moment 与 Trip（模拟新 VPS 空白状态），一键从 WebDAV 恢复数据与媒体文件
        assert client.delete(f"/api/moments/{mid}", headers=auth_headers).status_code == 200
        assert client.delete(f"/api/trips/{trip_id}", headers=auth_headers).status_code == 200
        assert client.get("/api/moments", headers=auth_headers).json()["total"] == 0

        restored = client.post("/api/webdav/restore", headers=auth_headers)
        assert restored.status_code == 200
        rd = restored.json()
        assert rd["restored_moments"] == 1
        assert rd["restored_trips"] == 1
        assert rd["restored_media_files"] == 4

        # 恢复后时光轴与原图均可正常访问
        after = client.get("/api/moments", headers=auth_headers).json()
        assert after["total"] == 3  # 1 moment + 2 trip locations
        moment_item = [i for i in after["items"] if i["source"] == "moment"][0]
        assert moment_item["location_name"] == "林芝 · 迎宾大道"
        assert len(moment_item["photos"]) == 1
        orig_resp = client.get(moment_item["photos"][0]["original_url"], headers=auth_headers)
        assert orig_resp.status_code == 200
        assert orig_resp.content == test_image_bytes

        # 再次恢复幂等（不产生重复记录）
        restored2 = client.post("/api/webdav/restore", headers=auth_headers)
        assert restored2.status_code == 200
        assert restored2.json()["restored_moments"] == 0
        assert restored2.json()["restored_trips"] == 0

    def test_alist_virtual_root_405_without_existing_dir_fails_test_connection_with_hint(
        self, client, auth_headers, monkeypatch
    ):
        """Alist /dav/ 虚拟根目录 MKCOL 返回 405 但目录实际不存在（PROPFIND 404），测试连接必须报错提示。"""
        from app.api import webdav as webdav_api
        from app.utils.webdav_sync import WebDavClient

        async def alist_root_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path).rstrip("/") or "/"
            method = request.method.upper()
            if method == "PROPFIND" and path == "/dav":
                return httpx.Response(207, text="<multistatus/>")
            if method == "MKCOL":
                return httpx.Response(405, text="Method Not Allowed")
            if method == "PROPFIND":
                return httpx.Response(404, text="object not found")
            return httpx.Response(500, text="storage not found")

        transport = httpx.MockTransport(alist_root_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: WebDavClient(u, user, pw, rp, transport=transport),
        )

        resp = client.post(
            "/api/webdav/test",
            json={
                "server_url": "https://alist.example.com/dav/",
                "username": "admin",
                "password": "secret",
                "remote_path": "/时光相册",
            },
            headers=auth_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert "Alist" in body["message"]

    def test_put_retries_transient_500_and_surfaces_upstream_error_with_checkpoint(
        self, client, auth_headers, test_image_bytes, upload_dir, monkeypatch
    ):
        """瞬时 HTTP 500 自动重试恢复；持续 500 时透出服务端响应体并保留已成功文件的断点清单。"""
        from app.api import webdav as webdav_api
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync.WebDavClient, "RETRY_DELAYS", (0.0, 0.0))

        fake = FakeWebDavServer(username="davuser", password="davpass")
        transient_fired = {"done": False}
        fail_always_suffix = {"suffix": None}

        base_handler = fake.handler

        async def flaky_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path)
            if request.method.upper() == "PUT" and ("/photos/" in path or "/thumbnails/" in path):
                if fail_always_suffix["suffix"] and path.endswith(fail_always_suffix["suffix"]):
                    return httpx.Response(500, text='{"error":"upstream disk quota exceeded"}')
                if not transient_fired["done"]:
                    transient_fired["done"] = True
                    return httpx.Response(500, text="temporary upstream glitch")
            return await base_handler(request)

        transport = httpx.MockTransport(flaky_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport),
        )

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-09T09:00:00Z", "location_name": "测试"},
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("a.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )

        # 1. 瞬时 500 自动重试后成功
        s1 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s1.status_code == 200
        assert s1.json()["status"] == "success"
        assert transient_fired["done"] is True
        assert s1.json()["uploaded_files"] == 2

        # 2. 再传一张图，让 _thumb.jpg 持续 500，验证原图进度已保存且错误信息透出上游原因
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("b.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        fail_always_suffix["suffix"] = "_thumb.jpg"
        s2 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s2.status_code == 200
        assert s2.json()["status"] == "error"
        assert "upstream disk quota exceeded" in s2.json()["message"]

        # 恢复正常后再次同步，之前已经成功的原图会被增量跳过，只补传失败的缩略图（1 个文件）
        fail_always_suffix["suffix"] = None
        s3 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s3.status_code == 200
        assert s3.json()["status"] == "success"
        assert s3.json()["uploaded_files"] == 1
        assert s3.json()["skipped_files"] == 3

    def test_duplicate_filenames_in_same_time_location_folder_are_deduplicated(
        self, client, auth_headers, test_image_bytes, upload_dir, monkeypatch
    ):
        """同一时间+地址子文件夹下若存在两张同名文件，自动追加 _2 避免互相覆盖。"""
        from app.api import webdav as webdav_api

        fake = FakeWebDavServer(username="davuser", password="davpass")
        monkeypatch.setattr(webdav_api, "_client_factory", fake.make_client_factory())

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={
                "happened_at": "2026-08-20T08:00:00Z",
                "location_name": "西湖/苏堤:日落",
                "city": "杭州市",
            },
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("IMG_001.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("IMG_001.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )

        res = client.post("/api/webdav/sync", headers=auth_headers)
        assert res.status_code == 200
        assert res.json()["status"] == "success"
        # 非法路径字符 / : 被安全替换为 -，同名文件自动去重为 IMG_001.jpg 与 IMG_001_2.jpg
        folder = "/dav/时光相册/photos/2026-08-20_杭州市-西湖-苏堤-日落"
        assert f"{folder}/IMG_001.jpg" in fake.files
        assert f"{folder}/IMG_001_2.jpg" in fake.files

    def test_large_video_streams_after_photos_and_read_timeout_recovers_via_head(
        self, client, auth_headers, test_image_bytes, db_session, upload_dir, monkeypatch
    ):
        """大文件（视频）必须排在常规图片之后上传、采用短连接流式发送，且 ReadTimeout 后若 HEAD 确认已落盘则直接判定成功不重复上传。"""
        from app.api import webdav as webdav_api
        from app.models.moment import Moment
        from app.models.photo import Photo
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync, "WEBDAV_INLINE_MAX_BYTES", 2048)
        monkeypatch.setattr(webdav_sync, "WEBDAV_STREAM_CHUNK_SIZE", 512)
        monkeypatch.setattr(webdav_sync.WebDavClient, "RETRY_DELAYS", (0.0, 0.0))

        fake = FakeWebDavServer(username="davuser", password="davpass")
        base_handler = fake.handler
        upload_order: list[str] = []
        video_headers: dict[str, str] = {}
        video_timeout_fired = {"done": False}

        async def custom_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path)
            if request.method.upper() == "PUT" and ("/photos/" in path or "/thumbnails/" in path):
                upload_order.append(path)
                if path.endswith(".mp4"):
                    video_headers.update({k.lower(): v for k, v in request.headers.items()})
                    # 模拟 Alist 收完视频后转存网盘耗时过长触发 ReadTimeout，但文件其实已经落盘
                    body = await request.aread()
                    fake.files[path] = body
                    fake.put_counts[path] = fake.put_counts.get(path, 0) + 1
                    if not video_timeout_fired["done"]:
                        video_timeout_fired["done"] = True
                        raise httpx.ReadTimeout("simulated slow cloud finalize", request=request)
                    return httpx.Response(201, text="Created")
            return await base_handler(request)

        transport = httpx.MockTransport(custom_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport),
        )

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-11-28T10:00:00Z", "location_name": "林芝"},
            headers=auth_headers,
        ).json()["id"]
        # 故意放一个文件名排在前面的大视频 + 排在后面的小照片，验证同步时仍优先上传小图片
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("z_small.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        video_rel = "a_big_video.mp4"
        video_bytes = b"0" * 5000  # > 2048 阈值，走大文件流式通道
        (upload_dir / video_rel).write_bytes(video_bytes)
        db_session.add(
            Photo(
                moment_id=mid,
                original_path=video_rel,
                thumbnail_path="",
                file_name="001_clip.mp4",
                file_size=len(video_bytes),
                media_type="video",
                mime_type="video/mp4",
                duration=8.0,
            )
        )
        db_session.commit()

        res = client.post("/api/webdav/sync", headers=auth_headers)
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "success"
        assert body["uploaded_files"] == 3  # 1 jpg + 1 thumb + 1 mp4
        # 必须先传 photos/ 下的原图，再传 data/thumbnails/ 缩略图，最后传大视频
        assert upload_order[0].endswith("/z_small.jpg")
        assert "/data/thumbnails/" in upload_order[1]
        assert upload_order[-1].endswith("/001_clip.mp4")
        assert video_headers.get("connection") == "close"
        assert video_headers.get("content-length") == str(len(video_bytes))
        assert "transfer-encoding" not in video_headers
        # ReadTimeout 后通过 HEAD 确认已落盘，不会重复上传第二次
        video_remote = "/dav/时光相册/photos/2026-11-28_林芝/001_clip.mp4"
        assert fake.put_counts[video_remote] == 1
        assert fake.files[video_remote] == video_bytes

    def test_failed_video_does_not_block_photos_or_snapshot(
        self, client, auth_headers, test_image_bytes, db_session, upload_dir, monkeypatch
    ):
        """单个视频上传持续失败时，不应阻塞其余照片与 album_snapshot.json 的同步，且进度落盘下次仅补传失败视频。"""
        from app.api import webdav as webdav_api
        from app.models.photo import Photo
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync, "WEBDAV_INLINE_MAX_BYTES", 2048)
        monkeypatch.setattr(webdav_sync.WebDavClient, "RETRY_DELAYS", (0.0, 0.0))

        fake = FakeWebDavServer(username="davuser", password="davpass")
        base_handler = fake.handler
        fail_video = {"enabled": True}

        async def video_fail_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path)
            if request.method.upper() == "PUT" and path.endswith(".mp4") and fail_video["enabled"]:
                return httpx.Response(500, text="alist video driver timeout")
            return await base_handler(request)

        transport = httpx.MockTransport(video_fail_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport),
        )

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-11-28T10:00:00Z", "location_name": "拉萨"},
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("p1.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        video_rel = "broken_clip.mp4"
        (upload_dir / video_rel).write_bytes(b"v" * 4096)
        db_session.add(
            Photo(
                moment_id=mid,
                original_path=video_rel,
                thumbnail_path="",
                file_name="broken_clip.mp4",
                file_size=4096,
                media_type="video",
                mime_type="video/mp4",
            )
        )
        db_session.commit()

        s1 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s1.status_code == 200
        d1 = s1.json()
        assert d1["status"] == "error"
        assert d1["uploaded_files"] == 2  # 照片和缩略图均成功
        assert "alist video driver timeout" in d1["message"]
        # album_snapshot.json 与照片均已安全落盘
        assert "/dav/时光相册/data/album_snapshot.json" in fake.files
        assert "/dav/时光相册/photos/2026-11-28_拉萨/p1.jpg" in fake.files

        # 视频远端恢复后再次同步，只补传这 1 个视频，其余 2 个跳过
        fail_video["enabled"] = False
        s2 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s2.status_code == 200
        d2 = s2.json()
        assert d2["status"] == "success"
        assert d2["uploaded_files"] == 1
        assert d2["skipped_files"] == 2

    def test_progress_and_cancel_endpoints(self, client, auth_headers, test_image_bytes, monkeypatch):
        """GET /api/webdav/progress 返回结构化实时进度；POST /api/webdav/cancel 可安全响应。"""
        from app.api import webdav as webdav_api

        fake = FakeWebDavServer(username="davuser", password="davpass")
        monkeypatch.setattr(webdav_api, "_client_factory", fake.make_client_factory())

        p0 = client.get("/api/webdav/progress", headers=auth_headers)
        assert p0.status_code == 200
        d0 = p0.json()
        assert d0["running"] is False
        assert "total_files" in d0
        assert "current_file" in d0
        assert "speed_bps" in d0

        # 空闲时取消返回 cancelled=False（幂等不报错）
        c0 = client.post("/api/webdav/cancel", headers=auth_headers)
        assert c0.status_code == 200
        assert c0.json()["cancelled"] is False

    def test_mid_stream_video_cancellation_saves_photo_checkpoint_and_exits_cleanly(
        self, client, auth_headers, test_image_bytes, db_session, upload_dir, monkeypatch
    ):
        """上传大视频中途取消时，立即中断流式传输、保留已上传照片的断点进度且状态变为 cancelled。"""
        import asyncio
        from app.models.photo import Photo
        from app.models.webdav import WebDavConfig
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync, "WEBDAV_INLINE_MAX_BYTES", 2048)
        monkeypatch.setattr(webdav_sync, "WEBDAV_STREAM_CHUNK_SIZE", 512)

        fake = FakeWebDavServer(username="davuser", password="davpass")
        base_handler = fake.handler
        cancel_ev = asyncio.Event()

        class StreamingCancelTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                path = unquote(request.url.path)
                if request.method.upper() == "PUT" and path.endswith(".mp4"):
                    # 真实逐块读取视频流：读到第 1 块后触发取消信号，验证第 2 块立即中断且不计入已上传
                    it = request.stream.__aiter__()
                    await it.__anext__()
                    cancel_ev.set()
                    async for _ in it:
                        pass
                    return httpx.Response(201)
                await request.aread()
                return await base_handler(request)

        transport = StreamingCancelTransport()
        factory = lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport)

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-11-28T10:00:00Z", "location_name": "纳木错"},
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("ok.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        video_rel = "cancel_me.mp4"
        (upload_dir / video_rel).write_bytes(b"z" * 4096)
        db_session.add(
            Photo(
                moment_id=mid,
                original_path=video_rel,
                thumbnail_path="",
                file_name="cancel_me.mp4",
                file_size=4096,
                media_type="video",
                mime_type="video/mp4",
            )
        )
        db_session.commit()

        cfg = db_session.query(WebDavConfig).first()
        res = asyncio.run(
            webdav_sync.sync_user_to_webdav(
                db_session,
                cfg,
                client_factory=factory,
                cancel_event=cancel_ev,
            )
        )
        assert res.status == "cancelled"
        assert res.uploaded_files == 2  # 照片 + 缩略图已在视频之前上传并保住断点
        assert webdav_sync.is_user_sync_running(cfg.user_id) is False

    def test_overwrite_500_on_snapshot_auto_deletes_and_retries_cleanly(
        self, client, auth_headers, test_image_bytes, monkeypatch
    ):
        """模拟 Alist / 网盘挂载不支持直接覆写已有文件（二次 PUT 返回 HTTP 500），客户端应自动先 DELETE 再重试成功。"""
        from app.api import webdav as webdav_api
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync.WebDavClient, "RETRY_DELAYS", (0.0, 0.0))

        fake = FakeWebDavServer(username="davuser", password="davpass")
        base_handler = fake.handler
        deleted_paths: list[str] = []

        async def no_overwrite_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path).rstrip("/") or "/"
            method = request.method.upper()
            if method == "PUT" and path in fake.files:
                return httpx.Response(500, text="Internal Server Error")
            if method == "DELETE":
                deleted_paths.append(path)
            return await base_handler(request)

        transport = httpx.MockTransport(no_overwrite_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport),
        )

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-10T08:00:00Z", "location_name": "成都"},
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("c1.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )

        # 首次同步：所有文件都是新建，直接成功
        s1 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s1.status_code == 200
        assert s1.json()["status"] == "success"

        # 再传一张图，触发二次同步：data/album_snapshot.json 与 sync_manifest.json 已存在，直接 PUT 会 500，
        # 客户端应自动 DELETE 旧文件后再 PUT 成功
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("c2.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        s2 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s2.status_code == 200
        assert s2.json()["status"] == "success"
        assert "/dav/时光相册/data/album_snapshot.json" in deleted_paths
        assert "/dav/时光相册/data/sync_manifest.json" in deleted_paths
        snap = json.loads(fake.files["/dav/时光相册/data/album_snapshot.json"].decode("utf-8"))
        assert len(snap["moments"][0]["photos"]) == 2

    def test_large_video_504_gateway_timeout_recovers_via_head_and_precheck(
        self, client, auth_headers, db_session, upload_dir, monkeypatch
    ):
        """大视频传完字节后被 Lucky/反代返回 HTTP 504，若 HEAD 确认 Alist 已落盘则直接判定成功且不重复上传。"""
        from app.api import webdav as webdav_api
        from app.models.photo import Photo
        from app.utils import webdav_sync

        monkeypatch.setattr(webdav_sync, "WEBDAV_INLINE_MAX_BYTES", 2048)
        monkeypatch.setattr(webdav_sync, "WEBDAV_STREAM_CHUNK_SIZE", 512)
        monkeypatch.setattr(webdav_sync.WebDavClient, "RETRY_DELAYS", (0.0, 0.0))
        monkeypatch.setattr(webdav_sync.WebDavClient, "POST_TIMEOUT_PROBE_DELAY", 0.0)

        fake = FakeWebDavServer(username="davuser", password="davpass")
        base_handler = fake.handler

        async def lucky_504_handler(request: httpx.Request) -> httpx.Response:
            path = unquote(request.url.path).rstrip("/") or "/"
            if request.method.upper() == "PUT" and path.endswith(".mp4"):
                body = await request.aread()
                # Alist 实际收完并保存了视频，但外层 Lucky 反代返回了 504 Gateway Timeout
                fake.files[path] = body
                fake.put_counts[path] = fake.put_counts.get(path, 0) + 1
                return httpx.Response(504, text="Lucky Warning 504 Gateway Timeout Lucky /web")
            return await base_handler(request)

        transport = httpx.MockTransport(lucky_504_handler)
        monkeypatch.setattr(
            webdav_api,
            "_client_factory",
            lambda u, user, pw, rp: webdav_sync.WebDavClient(u, user, pw, rp, transport=transport),
        )

        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://dav.example.com/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )

        mid = client.post(
            "/api/moments",
            json={"happened_at": "2025-06-02T15:00:00Z", "location_name": "南充", "city": "四川"},
            headers=auth_headers,
        ).json()["id"]
        video_rel = "20250602_230223_380.mp4"
        video_bytes = b"m" * 5000
        (upload_dir / video_rel).write_bytes(video_bytes)
        db_session.add(
            Photo(
                moment_id=mid,
                original_path=video_rel,
                thumbnail_path="",
                file_name="20250602_230223_380.mp4",
                file_size=len(video_bytes),
                media_type="video",
                mime_type="video/mp4",
            )
        )
        db_session.commit()

        res = client.post("/api/webdav/sync", headers=auth_headers)
        assert res.status_code == 200
        assert res.json()["status"] == "success"
        assert res.json()["uploaded_files"] == 1
        video_remote = "/dav/时光相册/photos/2025-06-02_四川-南充/20250602_230223_380.mp4"
        assert fake.put_counts[video_remote] == 1

    def test_changing_server_url_to_same_remote_reuses_remote_manifest_and_skips_uploaded(
        self, client, auth_headers, test_image_bytes, monkeypatch
    ):
        """公网地址切到同一台 Alist 的内网地址时，虽然本地清单重置，但应自动读取远端 data/sync_manifest.json 跳过已传文件。"""
        from app.api import webdav as webdav_api

        fake = FakeWebDavServer(username="davuser", password="davpass")
        monkeypatch.setattr(webdav_api, "_client_factory", fake.make_client_factory())

        # 1. 先用公网地址完成一次同步
        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "https://public.example.com:16666/dav/",
                "username": "davuser",
                "password": "davpass",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-10T09:00:00Z", "location_name": "重庆"},
            headers=auth_headers,
        ).json()["id"]
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("cq1.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        s1 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s1.status_code == 200
        assert s1.json()["uploaded_files"] == 2

        # 2. 把服务器地址改成同一台 Alist 的内网地址（触发本地 manifest 重置），再新增 1 张照片
        client.put(
            "/api/webdav/config",
            json={
                "enabled": True,
                "server_url": "http://192.168.1.10:5244/dav/",
                "username": "davuser",
                "password": "",
                "remote_path": "/时光相册",
                "auto_sync_interval_minutes": 60,
                "sync_on_change": True,
                "sync_media": True,
                "sync_delete": False,
            },
            headers=auth_headers,
        )
        client.post(
            f"/api/moments/{mid}/photos",
            files={"file": ("cq2.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )

        # 3. 再次同步：应复用远端 sync_manifest.json 跳过前 2 个文件，只传新增的 2 个文件
        s2 = client.post("/api/webdav/sync", headers=auth_headers)
        assert s2.status_code == 200
        d2 = s2.json()
        assert d2["status"] == "success"
        assert d2["skipped_files"] == 2
        assert d2["uploaded_files"] == 2
