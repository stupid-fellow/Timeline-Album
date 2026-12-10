"""
集成测试 — 照片管理
关联用例: TC-PHOTO-001 ~ TC-PHOTO-007
"""
import pytest
from PIL import Image
from io import BytesIO
from starlette.datastructures import UploadFile


@pytest.mark.integration
class TestUploadPhoto:
    """照片上传。"""

    def test_upload_and_import_endpoints_run_in_threadpool(self):
        """回归（评审 M-7）：上传与导入端点是普通 def，同步 DB/PIL 活不占事件循环。"""
        import inspect

        from app.api.export_import import import_trips
        from app.api.photos import upload_photo

        assert not inspect.iscoroutinefunction(upload_photo)
        assert not inspect.iscoroutinefunction(import_trips)

    def _create_trip_with_location(self, client, auth_headers, sample_trip_data):
        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        return resp.json()["id"], detail["locations"][0]["id"]

    def test_upload_jpg_success(self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir):
        """TC-PHOTO-001: 正常上传 JPG。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("test.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["location_id"] == loc_id
        assert "original_url" in data
        assert "thumbnail_url" in data

    def test_upload_file_too_large(self, client, auth_headers, sample_trip_data, large_image_bytes, upload_dir, monkeypatch):
        """TC-PHOTO-002: 文件过大。"""
        from app.core.config import settings

        # 默认不限制文件大小（MAX_FILE_SIZE=0）；显式配置上限时仍应按上限拦截并返回 400
        monkeypatch.setattr(settings, "MAX_FILE_SIZE", 10 * 1024 * 1024)
        monkeypatch.setattr(settings, "MAX_REQUEST_BODY_SIZE", 64 * 1024 * 1024)
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("big.bmp", large_image_bytes, "image/bmp")},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "10MB" in resp.json()["detail"]

    def test_upload_invalid_file(self, client, auth_headers, sample_trip_data, upload_dir):
        """TC-PHOTO-003: 非法文件格式。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("fake.jpg", b"not an image content", "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "不是合法的图片文件" in resp.json()["detail"]

    def test_upload_gif_thumbnail(self, client, auth_headers, sample_trip_data, test_gif_bytes, upload_dir):
        """TC-PHOTO-004: GIF 生成静态缩略图。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("test.gif", test_gif_bytes, "image/gif")},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        assert resp.json()["thumbnail_url"] is not None

    def test_thumbnail_applies_exif_orientation(self, client, auth_headers, sample_trip_data, upload_dir):
        """回归（评审 I-5）：带 EXIF 方向标签的照片，缩略图按摆正后的方向生成。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        # 1600x800 + 方向标签 6（应顺时针转 90° 显示，即 800x1600）→ 600px 缩略图应为 600x1200
        buf = BytesIO()
        img = Image.new("RGB", (1600, 800), color="red")
        exif = Image.Exif()
        exif[0x0112] = 6
        img.save(buf, format="JPEG", exif=exif)

        upload = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("rotated.jpg", buf.getvalue(), "image/jpeg")},
            headers=auth_headers,
        )
        assert upload.status_code == 201

        thumb = client.get(f"/api/photos/{upload.json()['id']}/thumbnail", headers=auth_headers)
        assert thumb.status_code == 200
        assert Image.open(BytesIO(thumb.content)).size == (600, 1200)

    def test_thumbnail_defaults_to_600px_and_never_upscales_small_images(
        self, client, auth_headers, sample_trip_data, upload_dir
    ):
        """2000x1500 照片缩略图宽度应为 600；200x150 小图不得被放大。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        big_buf = BytesIO()
        Image.new("RGB", (2000, 1500), color="blue").save(big_buf, format="JPEG")
        big_up = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("big.jpg", big_buf.getvalue(), "image/jpeg")},
            headers=auth_headers,
        )
        assert big_up.status_code == 201
        big_thumb = client.get(f"/api/photos/{big_up.json()['id']}/thumbnail", headers=auth_headers)
        assert Image.open(BytesIO(big_thumb.content)).size == (600, 450)

        small_buf = BytesIO()
        Image.new("RGB", (200, 150), color="green").save(small_buf, format="JPEG")
        small_up = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("small.jpg", small_buf.getvalue(), "image/jpeg")},
            headers=auth_headers,
        )
        assert small_up.status_code == 201
        small_thumb = client.get(f"/api/photos/{small_up.json()['id']}/thumbnail", headers=auth_headers)
        assert Image.open(BytesIO(small_thumb.content)).size == (200, 150)

    def test_upload_rejects_content_extension_mismatch(self, client, auth_headers, sample_trip_data, test_webp_bytes, upload_dir):
        """回归（评审 M-11）：文件内容与扩展名不符（WebP 改名 .jpg）应 400。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)
        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("renamed.jpg", test_webp_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "扩展名" in resp.json()["detail"]

    def test_upload_truncated_jpeg_returns_400(self, client, auth_headers, sample_trip_data, upload_dir):
        """回归（评审 M-9）：能通过文件头校验但无法解码的截断图应 400 而非 500。

        90% 截断时 Image.open/verify 仍通过，缩略图解码抛 OSError——
        该路径曾以未捕获异常变成 500。
        """
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)
        buf = BytesIO()
        Image.new("RGB", (400, 400), color="red").save(buf, format="JPEG", quality=92)
        truncated = buf.getvalue()[: int(len(buf.getvalue()) * 0.9)]
        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("truncated.jpg", truncated, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 400, resp.text

    def test_upload_long_filename_truncated(self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir):
        """回归（评审 M-13）：超长文件名入库前截断到 255 字符（PRD 12.4）。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)
        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("长" * 300 + ".jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        photos = client.get(f"/api/photos/location/{loc_id}", headers=auth_headers).json()
        assert len(photos[0]["file_name"]) <= 255

    def test_oversized_upload_reads_only_up_to_limit_plus_one(
        self, client, auth_headers, sample_trip_data, upload_dir, monkeypatch
    ):
        from app.core.config import settings

        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)
        # 端点为同步 def（评审 M-7）后走底层文件对象读取，跟踪 SpooledTemporaryFile.read
        import tempfile

        original_read = tempfile.SpooledTemporaryFile.read
        requested_sizes = []

        def tracking_read(spooled, size=-1):
            requested_sizes.append(size)
            return original_read(spooled, size)

        monkeypatch.setattr(tempfile.SpooledTemporaryFile, "read", tracking_read)
        monkeypatch.setattr(settings, "MAX_FILE_SIZE", 32)
        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("large.jpg", b"x" * 100, "image/jpeg")},
            headers=auth_headers,
        )

        assert resp.status_code == 400
        assert requested_sizes
        assert all(0 < size <= 33 for size in requested_sizes)

    def test_upload_unlimited_default_accepts_large_photo_and_video(
        self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir, monkeypatch
    ):
        """默认取消图片和视频大小限制，且旅行地点也支持上传视频并安全排除无缩略图视频作为封面。"""
        from app.core.config import settings
        from app.utils import video as video_module

        assert settings.MAX_FILE_SIZE == 0
        assert settings.MAX_VIDEO_FILE_SIZE == 0

        trip_id, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        # 1. 上传视频到旅行地点（无 ffmpeg 时不生成缩略图，但应带 stream_url 且不破坏旅行封面）
        monkeypatch.setattr(video_module.shutil, "which", lambda _cmd: None)
        mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"V" * 200
        vid_resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("clip.mp4", mp4_bytes, "video/mp4")},
            headers=auth_headers,
        )
        assert vid_resp.status_code == 201
        vid_data = vid_resp.json()
        assert vid_data["media_type"] == "video"
        assert vid_data["stream_url"]
        assert vid_data["has_thumbnail"] is False

        # 无缩略图视频不应成为旅行封面
        trip_after_vid = client.get(f"/api/trips/{trip_id}", headers=auth_headers).json()
        assert trip_after_vid["cover_photo_id"] is None

        # 2. 上传超过旧 10MB 限制的合法 JPEG（末尾补齐 JPEG 注释块）应直接成功
        padded_jpg = test_image_bytes + b"\x00" * (11 * 1024 * 1024)
        big_resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("big_camera.jpg", padded_jpg, "image/jpeg")},
            headers=auth_headers,
        )
        assert big_resp.status_code == 201
        assert big_resp.json()["file_size"] == len(padded_jpg)

        # 有缩略图的图片会正确成为旅行封面
        trip_after_img = client.get(f"/api/trips/{trip_id}", headers=auth_headers).json()
        assert trip_after_img["cover_photo_id"] == big_resp.json()["id"]


@pytest.mark.integration
class TestListPhotos:
    """照片列表。"""

    def test_list_photos_by_location(self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir):
        """TC-PHOTO-005: 按地点获取照片列表。"""
        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]

        # 上传 3 张照片
        for i in range(3):
            client.post(
                f"/api/photos/upload/{loc_id}",
                files={"file": (f"photo{i}.jpg", test_image_bytes, "image/jpeg")},
                headers=auth_headers,
            )

        resp = client.get(f"/api/photos/location/{loc_id}", headers=auth_headers)
        assert resp.status_code == 200
        assert len(resp.json()) == 3


@pytest.mark.integration
class TestDeletePhoto:
    """照片删除。"""

    def test_delete_photo(self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir):
        """TC-PHOTO-006: 删除照片。"""
        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]

        upload_resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("test.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        photo_id = upload_resp.json()["id"]

        resp = client.delete(f"/api/photos/{photo_id}", headers=auth_headers)
        assert resp.status_code == 200

        # 验证照片列表为空
        resp = client.get(f"/api/photos/location/{loc_id}", headers=auth_headers)
        assert len(resp.json()) == 0


@pytest.mark.integration
class TestPhotoAccessControl:
    """照片访问控制。"""

    def test_cannot_access_other_users_photos(self, client, auth_headers, auth_headers_user_b, sample_trip_data, test_image_bytes, upload_dir):
        """TC-PHOTO-007: 不能访问他人照片。"""
        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]

        resp = client.get(f"/api/photos/location/{loc_id}", headers=auth_headers_user_b)
        assert resp.status_code == 404

    def test_cannot_fetch_other_users_photo_files(self, client, auth_headers, auth_headers_user_b, sample_trip_data, test_image_bytes, upload_dir):
        """用户 B 不能通过原图/缩略图端点读取用户 A 的照片字节流。"""
        create_resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{create_resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]
        upload_resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("secret.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        photo_id = upload_resp.json()["id"]

        for endpoint in (f"/api/photos/{photo_id}/original", f"/api/photos/{photo_id}/thumbnail"):
            resp = client.get(endpoint, headers=auth_headers_user_b)
            assert resp.status_code == 404
            # 不返回任何图片字节
            assert not resp.content or resp.headers.get("content-type", "").startswith("application/json")

        # 属主访问不受影响
        owner_resp = client.get(f"/api/photos/{photo_id}/original", headers=auth_headers)
        assert owner_resp.status_code == 200

    def test_private_photo_rejects_legacy_path_traversal(
        self,
        client,
        auth_headers,
        sample_trip_data,
        test_image_bytes,
        upload_dir,
        db_session,
    ):
        from sqlalchemy import text

        _, loc_id = TestUploadPhoto()._create_trip_with_location(
            client, auth_headers, sample_trip_data
        )
        photo_id = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("photo.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        ).json()["id"]
        outside_file = upload_dir.parent / "private-secret.txt"
        outside_file.write_bytes(b"must-not-be-served")
        db_session.execute(
            text("UPDATE photos SET original_path = :path WHERE id = :id"),
            {"path": "../private-secret.txt", "id": photo_id},
        )
        db_session.commit()
        db_session.expire_all()

        response = client.get(
            f"/api/photos/{photo_id}/original", headers=auth_headers
        )

        assert response.status_code == 404
        assert b"must-not-be-served" not in response.content


@pytest.mark.integration
class TestPhotoNegativeCases:
    """边界与异常情况。"""

    def test_upload_to_nonexistent_location(self, client, auth_headers, test_image_bytes):
        resp = client.post("/api/photos/upload/99999", headers=auth_headers, files={"file": ("test.jpg", test_image_bytes, "image/jpeg")})
        assert resp.status_code == 404

    def test_delete_nonexistent_photo(self, client, auth_headers):
        resp = client.delete("/api/photos/99999", headers=auth_headers)
        assert resp.status_code == 404


@pytest.mark.integration
class TestUploadEdgeCases:
    """上传校验与事件循环回归（评审 I2/I3）。"""

    def _create_trip_with_location(self, client, auth_headers, sample_trip_data):
        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        return resp.json()["id"], detail["locations"][0]["id"]

    def test_valid_magic_bytes_with_disallowed_extension_returns_400(
        self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir
    ):
        """I2 回归: 魔数合法但扩展名不在白名单 → 400（曾穿透 save_image 的 ValueError 变 500）。"""
        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("photo.txt", test_image_bytes, "text/plain")},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "不支持的文件格式" in resp.json()["detail"]

    def test_extreme_aspect_ratio_image_uploads_successfully(
        self, client, auth_headers, sample_trip_data, upload_dir
    ):
        """I2 回归: 600x1 合法 JPEG 曾因缩略图高度取整为 0 抛 ValueError 变 500。"""
        buf = BytesIO()
        Image.new("RGB", (600, 1), color=(10, 200, 10)).save(buf, "JPEG")

        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("thin.jpg", buf.getvalue(), "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 201

    def test_thumbnail_generation_does_not_block_event_loop(
        self, client, auth_headers, sample_trip_data, test_image_bytes, upload_dir, monkeypatch
    ):
        """I3 回归: PIL 重活必须离开事件循环执行（曾在 async 端点内同步运行，
        处理期间阻塞整个服务的全部并发请求）。"""
        import asyncio

        from app.api import photos as photos_mod

        _, loc_id = self._create_trip_with_location(client, auth_headers, sample_trip_data)

        original_save = photos_mod.save_image
        probe = {}

        def probing_save_image(*args, **kwargs):
            # 在端点的调用上下文中探测：事件循环线程上会拿到 running loop，
            # 线程池工作线程上则拿不到
            try:
                asyncio.get_running_loop()
                probe["on_event_loop"] = True
            except RuntimeError:
                probe["on_event_loop"] = False
            return original_save(*args, **kwargs)

        monkeypatch.setattr(photos_mod, "save_image", probing_save_image)

        resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("test.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )

        assert resp.status_code == 201
        assert probe.get("on_event_loop") is False, (
            "save_image（PIL 解码/缩放）运行在事件循环线程上，会阻塞全部并发请求"
        )


@pytest.mark.integration
class TestPhotoPreview:
    """按需 1920px 高清预览图生成、缓存、权限隔离与删除清理。"""

    def test_large_photo_preview_resizes_caches_and_cleans_up_on_delete(
        self, client, auth_headers, auth_headers_user_b, sample_trip_data, upload_dir, monkeypatch
    ):
        from app.utils import image as image_utils

        # 降低测试阈值，便于在毫秒级生成一张 2800x2100 大图并触发按需缩放缓存
        monkeypatch.setattr(image_utils, "PREVIEW_SKIP_BYTES", 1024)

        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]

        buf = BytesIO()
        img = Image.new("RGB", (2800, 2100), color=(45, 90, 61))
        img.save(buf, "JPEG", quality=98)
        big_bytes = buf.getvalue()

        upload_resp = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("highres.jpg", big_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert upload_resp.status_code == 201
        data = upload_resp.json()
        assert data["preview_url"] and "/preview" in data["preview_url"]
        photo_id = data["id"]

        # 属主访问 /preview 返回 <= 1920px 渐进式 JPEG 与私有长效缓存头
        p1 = client.get(data["preview_url"], headers=auth_headers)
        assert p1.status_code == 200
        assert "private" in p1.headers.get("cache-control", "")
        assert "max-age=" in p1.headers.get("cache-control", "")
        preview_img = Image.open(BytesIO(p1.content))
        assert max(preview_img.width, preview_img.height) <= 1920

        # 缓存文件已生成在 .previews/ 下
        preview_files = list((upload_dir / ".previews").glob("*_preview.jpg"))
        assert len(preview_files) == 1

        # 他人不能访问
        forbidden = client.get(data["preview_url"], headers=auth_headers_user_b)
        assert forbidden.status_code == 404

        # 删除照片时同步清理 .previews/ 缓存
        del_resp = client.delete(f"/api/photos/{photo_id}", headers=auth_headers)
        assert del_resp.status_code == 200
        assert list((upload_dir / ".previews").glob("*_preview.jpg")) == []

    def test_upload_pregenerates_preview_in_background_and_concurrent_calls_are_safe(
        self, client, auth_headers, sample_trip_data, upload_dir, monkeypatch
    ):
        """A2: 上传大图后无需访问 /preview，后台任务即自动生成 .previews/ 缓存；并发生成不冲突。"""
        from concurrent.futures import ThreadPoolExecutor
        from app.utils import image as image_utils

        monkeypatch.setattr(image_utils, "PREVIEW_SKIP_BYTES", 1024)

        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        detail = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()
        loc_id = detail["locations"][0]["id"]

        buf = BytesIO()
        Image.new("RGB", (2600, 1950), color=(30, 120, 90)).save(buf, "JPEG", quality=98)
        up = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("pregen.jpg", buf.getvalue(), "image/jpeg")},
            headers=auth_headers,
        )
        assert up.status_code == 201

        # TestClient 会等待 BackgroundTasks 执行完成，此时无需访问 /preview 即应已有缓存
        preview_files = list((upload_dir / ".previews").glob("*_preview.jpg"))
        assert len(preview_files) == 1

        # 同时测试并发调用 ensure_preview_image 对同一文件安全幂等
        orig_files = [p.name for p in upload_dir.iterdir() if p.is_file() and not p.name.endswith("_thumb.jpg")]
        assert len(orig_files) == 1
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: image_utils.ensure_preview_image(orig_files[0]), range(4)))
        assert len(set(results)) == 1


@pytest.mark.integration
class TestPhotoDeduplication:
    """B3: 上传内容 SHA-256 哈希去重。"""

    def test_deduplicate_blocks_same_user_duplicate_and_allows_other_users(
        self, client, auth_headers, auth_headers_user_b, sample_trip_data, test_image_bytes, upload_dir, db_session
    ):
        from app.models.photo import Photo

        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        loc_id = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()["locations"][0]["id"]

        # 1. 用户 A 首次上传（写库 content_hash）
        r1 = client.post(
            f"/api/photos/upload/{loc_id}?deduplicate=true",
            files={"file": ("dup1.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert r1.status_code == 201
        p_row = db_session.query(Photo).filter(Photo.id == r1.json()["id"]).first()
        assert p_row is not None and len(p_row.content_hash or "") == 64

        # 2. 用户 A 再次带 deduplicate=true 上传相同内容（哪怕文件名不同）→ 409 且不产生新文件
        mid = client.post(
            "/api/moments",
            json={"happened_at": "2026-12-10T10:00:00Z", "location_name": "上海"},
            headers=auth_headers,
        ).json()["id"]
        r2 = client.post(
            f"/api/moments/{mid}/photos?deduplicate=true",
            files={"file": ("renamed_dup.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers,
        )
        assert r2.status_code == 409
        assert "重复" in r2.json()["detail"]

        # 3. 用户 B 上传完全相同的图片不受影响
        resp_b = client.post("/api/trips", json=sample_trip_data, headers=auth_headers_user_b)
        loc_b = client.get(f"/api/trips/{resp_b.json()['id']}", headers=auth_headers_user_b).json()["locations"][0]["id"]
        r3 = client.post(
            f"/api/photos/upload/{loc_b}?deduplicate=true",
            files={"file": ("user_b.jpg", test_image_bytes, "image/jpeg")},
            headers=auth_headers_user_b,
        )
        assert r3.status_code == 201


@pytest.mark.integration
class TestHeicSupport:
    """B1: iPhone HEIC / HEIF 无损原图保存、EXIF 解析与 JPEG 缩略图/预览图生成。"""

    def test_upload_heic_extracts_exif_generates_jpeg_thumb_and_preview_keeps_original(
        self, client, auth_headers, sample_trip_data, upload_dir
    ):
        import pillow_heif

        pillow_heif.register_heif_opener()
        buf = BytesIO()
        img = Image.new("RGB", (800, 600), color=(66, 135, 245))
        exif = Image.Exif()
        exif[0x9003] = "2026:10:05 14:22:00"
        img.save(buf, format="HEIF", exif=exif)
        heic_bytes = buf.getvalue()

        resp = client.post("/api/trips", json=sample_trip_data, headers=auth_headers)
        loc_id = client.get(f"/api/trips/{resp.json()['id']}", headers=auth_headers).json()["locations"][0]["id"]

        up = client.post(
            f"/api/photos/upload/{loc_id}",
            files={"file": ("IMG_8888.HEIC", heic_bytes, "image/heic")},
            headers=auth_headers,
        )
        assert up.status_code == 201
        data = up.json()
        assert data["mime_type"] == "image/heic"
        assert data["taken_at"] == "2026-10-05T14:22:00"

        # 缩略图与高清预览均自动转为浏览器兼容的 JPEG
        thumb = client.get(data["thumbnail_url"], headers=auth_headers)
        assert thumb.status_code == 200
        assert Image.open(BytesIO(thumb.content)).format == "JPEG"

        preview = client.get(data["preview_url"], headers=auth_headers)
        assert preview.status_code == 200
        assert Image.open(BytesIO(preview.content)).format == "JPEG"

        # 原图完整保留无损 HEIC 字节流供下载与 WebDAV 备份
        orig = client.get(data["original_url"], headers=auth_headers)
        assert orig.status_code == 200
        assert orig.content == heic_bytes
