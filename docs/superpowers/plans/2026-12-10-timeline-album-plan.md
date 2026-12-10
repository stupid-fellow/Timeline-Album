# 私人时光主轴相册（基于 `baoxinwen/footprint` 二次定制）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 基于 `baoxinwen/footprint` 二次定制出一套支持图片与 2GB 轻量视频上传、以「时间主轴串联时间 · 地点 · 照片/视频」为首页并内置轨迹地图联动的私人自托管相册，同时支持低配 VPS Docker 一键构建与无 Docker 本地直接运行。

**Architecture:** 保留原仓库的 FastAPI + SQLAlchemy + Alembic + SQLite + Vue 3 + Vite + Pinia + Docker 容器加固体系，通过增量迁移引入一等公民 `moments`（时光节点）表并向后兼容扩展 `photos` 表以承载图片/视频与 EXIF 时空字段；后端新增流式 2GB 视频落盘、`ffmpeg/ffprobe` 降级抽帧与元数据提取、双模式逆地理编码（高德优先 + OSM 降级）及签名流令牌的 `206` Range 播放；前端将 `/` 改为竖向时光主轴 + 可折叠 Leaflet 时空轨迹连线地图分屏，并提供一步式拖拽上传/编辑弹窗。

**Tech Stack:** Python 3.12+/3.14, FastAPI, SQLAlchemy 2, Alembic, Pillow, httpx, optional ffmpeg/ffprobe; Vue 3, TypeScript, Vite, Element Plus, Pinia, Leaflet; pytest, Vitest; Docker Compose, Nginx.

**Spec:** `docs/superpowers/specs/2026-12-10-timeline-album-design.md`

## Global Constraints

- 单文件上限：图片默认 `20MB`（`MAX_FILE_SIZE = 20 * 1024 * 1024`），视频默认 `2GB`（`MAX_VIDEO_FILE_SIZE = 2 * 1024 * 1024 * 1024`），总请求体硬上限 `MAX_REQUEST_BODY_SIZE = MAX_VIDEO_FILE_SIZE + 16 * 1024 * 1024`。
- 视频上传必须 1MB 分块流式落盘到 `UPLOAD_DIR`，严禁整包读入 Python RAM 或溢写到容器 64MB `/tmp` tmpfs；Docker 中必须设置 `TMPDIR=/app/footprint-data/tmp` 且 nginx 开启 `proxy_request_buffering off;` 与 `client_max_body_size 2100m;`。
- 2GB 视频绝不能被前端重复上传（`inspect-exif` 仅用于图片，视频在单次上传落盘后由后端提取元数据并可自动回填节点）。
- 数据库统一存储标准 **WGS-84** `(latitude, longitude)`；Leaflet 直接使用 WGS-84；仅在高德 API 与高德地图边界做纯代码 **WGS-84 ↔ GCJ-02** 双向转换。
- 维持原仓库单一数据目录根（`data/db`、`data/uploads`、`data/tmp`）与全部用户隔离鉴权校验；所有 `Photo` 既有 `location_id` 能力与原有测试保持兼容。
- `AMAP_KEY` 保持可选；`ALLOW_REGISTRATION` 默认 `True` 并在配置为 `False` 时拒绝注册（`403`）。

## Review Focus

- **图片无 GPS 或含无效 `(0, 0)` 坐标**：上传和编辑时不得报错或把节点画到几内亚湾，节点坐标必须存为 `NULL` 并正常出现在纯时间主轴上（覆盖于 Task 3 & Task 4）。
- **本机/容器未安装 `ffmpeg`/`ffprobe` 时上传视频**：不得抛 `FileNotFoundError` 导致 500，视频须正常落盘、以空 `thumbnail_path=""` 入库、并可通过 `206` 流式端点播放（覆盖于 Task 3 & Task 4）。
- **跨用户访问或改密后重放视频流令牌**：用户 B 用用户 A 的 `moment_id`/`photo_id` 或用户 A 改密前的旧 `stream_token` 请求 `/api/photos/{id}/stream` 必须返回 `401`/`403`/`404`（覆盖于 Task 4）。
- **多图/大视频中途单张上传失败重试**：第 2 张上传失败时不能重复创建新的 `Moment` 节点，重试仅补传失败文件（覆盖于 Task 6）。
- **超长 Range 请求或非法 Range 头（如 `bytes=9999999-`）与路径穿越 `thumbnail_path`**：必须分别返回 `416 Range Not Satisfiable` 与 `UnsafeStoredPath`，绝不泄露文件或崩溃（覆盖于 Task 2 & Task 3）。

---

## File Structure

- **Backend Create:**
  - `backend/app/models/moment.py` — `Moment` ORM 模型
  - `backend/alembic/versions/0002_add_moments_and_video.py` — 增量迁移（建 `moments` 表 + `batch_alter_table` 扩展 `photos` 表）
  - `backend/app/utils/coords.py` — 纯 Python WGS-84 ↔ GCJ-02 坐标纠偏
  - `backend/app/utils/exif.py` — Pillow EXIF 时间与 GPS 解析
  - `backend/app/utils/geocoding.py` — 高德优先 + OSM Nominatim 降级逆地理编码与内存缓存
  - `backend/app/utils/video.py` — 2GB 流式视频校验落盘 + 可选 `ffprobe`/`ffmpeg` 元数据与封面抽取
  - `backend/app/schemas/moment.py` — Moment 请求/响应与 EXIF 预检 Schema
  - `backend/app/api/moments.py` — `/api/moments` CRUD、EXIF 预检与节点媒体上传/删除端点
  - `test/unit/test_coords_exif_video.py` — 坐标纠偏、EXIF、视频流式写入、无 ffmpeg 降级与 Range 单测
  - `test/integration/test_moments.py` — Moments API、视频 `206` 签名流播放、跨用户/改密失效、注册开关集成测试
- **Backend Modify:**
  - `backend/app/core/config.py` — 新增视频上限、注册开关、OSM 逆地理开关与请求体上限配置
  - `backend/app/core/migrations.py` — 修正无 `alembic_version` 老库先 `stamp 0001` 再 `upgrade head`
  - `backend/app/core/security.py` — 新增 `create_media_stream_token` / `verify_media_stream_token`
  - `backend/app/models/__init__.py`, `backend/app/models/photo.py`, `backend/app/models/user.py` — 挂接 `Moment` 关系与扩展 `Photo` 字段/校验
  - `backend/app/schemas/photo.py` — 扩展 `media_type`, `mime_type`, `duration`, `taken_at`, `latitude`, `longitude`, `has_thumbnail`, `stream_url`
  - `backend/app/utils/storage.py` — 新增 `stored_file_range_response`（基于安全 `open_stored_file` 支持 `206`/`416`）
  - `backend/app/api/photos.py` — 双归属鉴权（`location_id` / `moment_id`）+ `GET /api/photos/{id}/stream`
  - `backend/app/api/auth.py` — `ALLOW_REGISTRATION` 门禁
  - `backend/app/main.py` — 挂载 `moments.router`、扩展 `/api/config`
  - `backend/Dockerfile` — 安装 `ffmpeg`
- **Frontend Create:**
  - `frontend/src/api/moments.ts` — Moments 与媒体上传进度 API 封装
  - `frontend/src/utils/coords.ts` — 纯 TS WGS-84 ↔ GCJ-02 转换（供高德 POI 结果转标准 WGS-84）
  - `frontend/src/components/MomentRouteMap.vue` — Leaflet 时空轨迹连线地图、双向定位高亮、沿线回放与选点模式
  - `frontend/src/components/MomentUploadModal.vue` — 一步式图/视频拖拽上传、EXIF 自动回填、地点选择与断点重试弹窗
  - `frontend/src/views/MomentsTimelineView.vue` — 首页「时光主轴」+ 可折叠轨迹地图分屏/抽屉
  - `frontend/src/__tests__/components/MomentRouteMap.test.ts` — 轨迹连线与回放逻辑单测
  - `frontend/src/__tests__/views/MomentsTimelineView.test.ts` — 时光主轴与上传弹窗单测
- **Frontend Modify:**
  - `frontend/package.json` — 新增 `leaflet`, `@types/leaflet`
  - `frontend/src/types/index.ts`, `frontend/src/api/config.ts` — 扩展配置与 Moment/Media 类型
  - `frontend/src/components/PhotoViewer.vue` — 混合支持图片与 `<video>` 流式播放、切换自动暂停、时间展示
  - `frontend/src/router/index.ts`, `frontend/src/App.vue` — `/` 设为时光主轴，原地图挪至 `/map`
  - `frontend/src/views/MapView.vue` — 无 `AMAP_KEY` 时平滑降级展示 `MomentRouteMap`
  - `frontend/src/views/LoginView.vue` — 根据 `allow_registration` 控制注册切换入口
  - `frontend/nginx.conf` — 2GB 流式上传、600s 超时、stream 日志脱敏与 Leaflet/media CSP
- **Deployment Create/Modify:**
  - `docker-compose.yml`, `.env.example`, `README.md`
  - `scripts/dev-local.ps1`, `scripts/run-local.sh`

---

### Task 1: 拉取 `baoxinwen/footprint` 底座并验证基线测试

**Files:**
- Workspace root: `e:\AI\相册`（保留已有的 `docs/superpowers/`）

**Interfaces:**
- Produces: 可在本地通过 `pytest` 与 `npm run test` 验证的干净基线仓库及独立开发分支。

- [ ] **Step 1: 在工作区拉取 `baoxinwen/footprint` 主分支并保留现有 `docs/`**

  使用 `git init`、`git remote add upstream https://github.com/baoxinwen/footprint.git`、`git fetch upstream main` 并 `git checkout -b main upstream/main`（确保不覆盖 `docs/superpowers/`），随后创建工作分支 `feat/timeline-album`。

- [ ] **Step 2: 准备本地 Python 虚拟环境与前端依赖**

  在仓库根目录执行 `python -m venv .venv`，安装 `backend/requirements.txt` 与 `test/requirements-test.txt`；在 `frontend/` 执行 `npm install`。

- [ ] **Step 3: 运行原仓库全量单测确认基线全绿**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit test/integration -q` 与 `npm --prefix frontend run test`
  Expected: 后端与前端原测试全部 PASS（如遇到 Windows 平台路径特有断言差异，记录并核实原因）。

- [ ] **Step 4: 提交设计文档与实施计划**

  ```powershell
  git add docs/superpowers/specs/2026-12-10-timeline-album-design.md docs/superpowers/plans/2026-12-10-timeline-album-plan.md
  git commit -m "docs: add timeline album design spec and implementation plan"
  ```

---

### Task 2: 数据模型、`0002` Alembic 迁移与核心配置扩展

**Files:**
- Create: `backend/app/models/moment.py`
- Create: `backend/alembic/versions/0002_add_moments_and_video.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `backend/app/models/photo.py`
- Modify: `backend/app/models/user.py`
- Modify: `backend/app/core/config.py`
- Modify: `backend/app/core/migrations.py`
- Test: `test/unit/test_database_migrations.py`, `test/unit/test_storage_paths.py`

**Interfaces:**
- Produces:
  - `Moment` ORM model (`id, user_id, happened_at, location_name, address, city, province, latitude, longitude, note, created_at, updated_at, photos`)
  - Extended `Photo` ORM model (`location_id: int | None`, `moment_id: int | None`, `media_type: str`, `mime_type: str`, `duration: float | None`, `taken_at: datetime | None`, `latitude: float | None`, `longitude: float | None`, `sort_order: int`)
  - `Settings` fields: `MAX_FILE_SIZE: int = 20 * 1024 * 1024`, `MAX_VIDEO_FILE_SIZE: int = 2 * 1024 * 1024 * 1024`, `MAX_REQUEST_BODY_SIZE: int = 2 * 1024 * 1024 * 1024 + 16 * 1024 * 1024`, `ALLOWED_VIDEO_EXTENSIONS: set[str] = {"mp4", "mov", "webm", "m4v"}`, `ALLOW_REGISTRATION: bool = True`, `ENABLE_OSM_GEOCODE: bool = True`, `STREAM_TOKEN_EXPIRE_SECONDS: int = 6 * 3600`.

- [ ] **Step 1: 编写失败的迁移与模型校验单测**

  在 `test/unit/test_database_migrations.py` 新增：
  - `test_upgrade_creates_moments_and_extends_photos`: 对空白库调用 `run_startup_migrations(engine)`，断言 `moments` 表存在且 `photos` 表包含 `moment_id`, `media_type`, `mime_type`, `duration`, `taken_at`, `latitude`, `longitude`, `sort_order`，且可插入 `location_id=None, moment_id=m.id, media_type="video", thumbnail_path=""` 的 `Photo` 记录。
  - `test_legacy_db_without_alembic_version_runs_0002`: 构造只有 `0001` 表的老库（无 `alembic_version`），调用 `run_startup_migrations(engine)`，断言 `moments` 表被创建且版本升到 `head`。
  - `test_photo_validator_rejects_traversal_but_allows_empty_video_thumbnail`: 断言 `Photo(thumbnail_path="../evil.jpg")` 仍抛 `UnsafeStoredPath`，而 `Photo(media_type="video", thumbnail_path="")` 通过校验。

- [ ] **Step 2: 运行测试确认失败**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit/test_database_migrations.py -q`
  Expected: FAIL（缺少 `Moment` 模型与 `0002` 迁移）。

- [ ] **Step 3: 实现 `Moment`、`Photo` 扩展、配置项与 Alembic `0002` 迁移**

  - 在 `backend/app/models/moment.py` 定义 `Moment`（含 `user_id + happened_at + id` 索引与 `photos` 级联关系）。
  - 在 `backend/app/models/photo.py` 扩展列、表级 `CheckConstraint("(location_id IS NOT NULL) != (moment_id IS NOT NULL)", name="ck_photos_owner_xor")` 与 `@validates("thumbnail_path")`（空字符串允许，非空仍走 `validate_stored_path`）。
  - 在 `backend/alembic/versions/0002_add_moments_and_video.py` 使用 `op.create_table("moments", ...)` 与 `op.batch_alter_table("photos", ...)` 完成 SQLite 安全升级与降级。
  - 在 `backend/app/core/migrations.py` 将无 `alembic_version` 分支改为 `command.stamp(cfg, "0001")` 后执行 `command.upgrade(cfg, "head")`。
  - 在 `backend/app/core/config.py` 添加新配置字段（注意不破坏 `test/unit/test_config.py` 对 `MAX_FILE_SIZE` 或 `JWT_SECRET` 的既有断言，若有断言硬编码旧值需核对）。

- [ ] **Step 4: 运行迁移与配置单测验证通过**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit/test_database_migrations.py test/unit/test_config.py test/unit/test_storage_paths.py -q`
  Expected: PASS。

- [ ] **Step 5: Commit**

  ```powershell
  git add backend/app/models backend/app/core/config.py backend/app/core/migrations.py backend/alembic/versions/0002_add_moments_and_video.py test/unit
  git commit -m "feat(backend): add moments model, video photo columns, and alembic 0002 migration"
  ```

---

### Task 3: 坐标纠偏、EXIF 解析、双模式逆地理编码、2GB 流式视频工具与 Range 响应

**Files:**
- Create: `backend/app/utils/coords.py`
- Create: `backend/app/utils/exif.py`
- Create: `backend/app/utils/geocoding.py`
- Create: `backend/app/utils/video.py`
- Modify: `backend/app/utils/storage.py`
- Test: `test/unit/test_coords_exif_video.py`

**Interfaces:**
- Consumes: `settings` from `backend/app/core/config.py`, `open_stored_file` from `backend/app/utils/storage.py`.
- Produces:
  - `coords.wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]` & `coords.gcj02_to_wgs84(lat: float, lng: float) -> tuple[float, float]`
  - `exif.ExifMetadata(taken_at: datetime | None, latitude: float | None, longitude: float | None)` & `exif.extract_photo_exif(file_bytes: bytes) -> ExifMetadata`
  - `geocoding.GeocodeResult(location_name: str, address: str, city: str, province: str)` & `async geocoding.reverse_geocode(lat: float, lng: float) -> GeocodeResult | None`
  - `video.SavedVideo(original_path: str, thumbnail_path: str, file_size: int, mime_type: str, duration: float | None, taken_at: datetime | None, latitude: float | None, longitude: float | None)` & `video.save_video_stream(file_obj: BinaryIO, original_filename: str, max_bytes: int) -> SavedVideo` & `video.parse_iso6709(raw: str) -> tuple[float, float] | None`
  - `storage.stored_file_range_response(root: Path, stored_path: str, range_header: str | None, media_type_override: str | None = None, cache_control: str = "private, max-age=3600") -> Response`

- [ ] **Step 1: 编写失败的单元测试 `test/unit/test_coords_exif_video.py`**

  覆盖以下断言：
  - `test_wgs84_gcj02_roundtrip_china_and_outside`: 北京 `(39.9042, 116.4074)` 正反转换误差 `< 1e-4`；海外点 `(51.5074, -0.1278)` 保持不变。
  - `test_extract_photo_exif_with_gps_and_datetime`: 用 Pillow 构造带 `DateTimeOriginal="2026:05:01 14:20:30"` 和 `GPSInfo`（东经北纬）的 JPEG，验证解析出准确 `taken_at` 与 `lat/lng`。
  - `test_extract_photo_exif_filters_zero_zero_and_no_exif`: 无 EXIF 或 `(0, 0)` GPS 的图片返回 `latitude=None, longitude=None` 且不抛异常。
  - `test_parse_iso6709_coordinates`: 解析 `"+30.2590+120.2150+012.3/"` 与 `"-33.8688+151.2093/"` 成功；非法字符串返回 `None`。
  - `test_save_video_stream_magic_size_and_no_ffmpeg_fallback`:
    - 合法 MP4 头（`b"\x00\x00\x00\x18ftypmp42..."`）在模拟 `shutil.which` 返回 `None` 时成功落盘、返回 `thumbnail_path=""`、`file_size` 正确；
    - 超过 `max_bytes` 时抛 `UploadSizeExceeded` 并清理磁盘临时文件；
    - 非法魔数（伪造 `.mp4` 实为文本）抛 `ValueError` 并清理磁盘临时文件。
  - `test_stored_file_range_response_200_206_416`:
    - 无 `Range` 头返回 `200` + `Accept-Ranges: bytes` + 完整内容；
    - `Range: bytes=2-5` 返回 `206` + `Content-Range: bytes 2-5/10` + 精准 4 字节切片；
    - `Range: bytes=999-` 返回 `416` + `Content-Range: bytes */10`。
  - `test_reverse_geocode_amap_and_osm_fallback`: Mock `httpx`，分别验证配置 `AMAP_KEY` 走高德且坐标经 GCJ-02 转换、无 `AMAP_KEY` 走 OSM Nominatim、以及网络异常静默返回 `None`。

- [ ] **Step 2: 运行单测确认失败**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit/test_coords_exif_video.py -q`
  Expected: FAIL（模块不存在）。

- [ ] **Step 3: 实现 `coords.py`, `exif.py`, `geocoding.py`, `video.py` 与 `storage.stored_file_range_response`**

  - `video.save_video_stream` 按 `1MB` 分块从 `file_obj` 读取：读首块即做魔数校验（MP4/MOV/M4V 检查 `chunk[4:8] == b"ftyp"`，WebM 检查 `chunk[:4] == b"\x1a\x45\xdf\xa3"`），流式写入 `UPLOAD_DIR/videos/<uuid>.<ext>`，超限立即关闭并 `unlink`；完成后用 `subprocess.run`（短超时、禁用 shell）调用可选 `ffprobe` 与 `ffmpeg`（不存在或失败均记录日志并降级）。
  - `storage.stored_file_range_response` 复用 `open_stored_file`，支持 `bytes=start-end`、`bytes=start-`、`bytes=-suffix` 三种标准 HTTP Range 格式。

- [ ] **Step 4: 运行单测确认全部通过**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit/test_coords_exif_video.py -q`
  Expected: PASS。

- [ ] **Step 5: Commit**

  ```powershell
  git add backend/app/utils/coords.py backend/app/utils/exif.py backend/app/utils/geocoding.py backend/app/utils/video.py backend/app/utils/storage.py test/unit/test_coords_exif_video.py
  git commit -m "feat(backend): add coords, exif, geocoding, streaming video saver, and HTTP range storage"
  ```

---

### Task 4: 后端 Moments CRUD、签名流式播放、照片双归属与注册门禁 API

**Files:**
- Create: `backend/app/schemas/moment.py`
- Create: `backend/app/api/moments.py`
- Modify: `backend/app/core/security.py`
- Modify: `backend/app/schemas/photo.py`
- Modify: `backend/app/api/photos.py`
- Modify: `backend/app/api/auth.py`
- Modify: `backend/app/main.py`
- Test: `test/integration/test_moments.py`

**Interfaces:**
- Consumes: Task 2 (`Moment`, `Photo`, `Settings`) & Task 3 (`extract_photo_exif`, `reverse_geocode`, `save_video_stream`, `stored_file_range_response`).
- Produces:
  - `security.create_media_stream_token(photo_id: int, user_id: int, auth_version: int) -> str`
  - `security.verify_media_stream_token(token: str, expected_photo_id: int, db: Session) -> int | None`
  - Endpoints:
    - `POST /api/moments/inspect-exif`
    - `GET /api/moments`, `POST /api/moments`, `PATCH /api/moments/{moment_id}`, `DELETE /api/moments/{moment_id}`
    - `POST /api/moments/{moment_id}/photos?auto_fill_moment=false|true`
    - `DELETE /api/moments/{moment_id}/photos/{photo_id}`
    - `GET /api/photos/{photo_id}/stream?token=...`
    - `GET /api/auth/registration-status`（公开只读，仅返回 `{ allow_registration: bool }`，供登录页决定是否显示注册入口，避免未登录泄露任何地图配置）
    - Extended `GET /api/config`（保持鉴权，返回 `{ amap_key, amap_security_code, amap_configured, allow_registration, max_image_size, max_video_size }`）。

- [ ] **Step 1: 编写失败的集成测试 `test/integration/test_moments.py`**

  覆盖：
  - `test_moment_crud_and_chronological_ordering`: 创建 3 个不同时间节点（含 1 个无坐标节点），验证 `GET /api/moments` 按 `happened_at DESC` 排序、支持 `q`/`year`/`month`/`media_type` 筛选、返回 `years` 与 `recent_locations`，编辑与删除生效。
  - `test_inspect_exif_returns_datetime_and_geocode`: 上传带 EXIF JPEG 到 `/api/moments/inspect-exif`，断言返回解析出的时间、WGS-84 坐标与（mock）地名且不在 `UPLOAD_DIR` 落盘。
  - `test_upload_image_and_video_to_moment_and_delete_cleans_disk`: 同节点上传图片 + 视频，验证 `GET /api/photos/{id}/original`、`GET /api/photos/{id}/thumbnail`（无缩略图视频返回 404 不崩）与删除节点后磁盘原图/视频/缩略图全部清除。
  - `test_video_stream_token_range_206_and_revocation_on_password_change`: 使用 `moment` 响应中的 `stream_url` 带 `Range: bytes=0-7` 请求返回 `206 Partial Content`；跨用户或修改密码后旧 `stream_url` 立即返回 `401`。
  - `test_moment_cross_user_isolation`: 用户 B 无法查看、编辑、删照片或删用户 A 的节点（404）。
  - `test_upload_video_auto_fill_moment`: 节点无坐标/地点时传 `auto_fill_moment=true` 上传带元数据视频（mock ffprobe），验证后端自动回填节点时间与地点。
  - `test_registration_disabled_returns_403`: 将 `settings.ALLOW_REGISTRATION = False`，验证 `POST /api/auth/register` 返回 `403` 且 `GET /api/auth/registration-status` 与 `GET /api/config` 中 `allow_registration` 均为 `False`。

- [ ] **Step 2: 运行测试确认失败**

  Run: `.\.venv\Scripts\python.exe -m pytest test/integration/test_moments.py -q`
  Expected: FAIL（路由未注册）。

- [ ] **Step 3: 实现签名流令牌、Schema、Moments API、Photos 双归属鉴权与注册门禁**

  - 在 `backend/app/core/security.py` 用 HMAC-SHA256 + `JWT_SECRET`（区分 purpose=`"media_stream"`）签发并校验短时效流令牌，校验 `User.auth_version`。
  - 在 `backend/app/api/photos.py` 抽公共辅助 `_get_owned_photo(db, photo_id, user_id)` 支持 `Photo.location_id`（join Location→Trip）和 `Photo.moment_id`（join Moment），新增 `GET /api/photos/{photo_id}/stream` 使用 `stored_file_range_response`。
  - 在 `backend/app/api/moments.py` 实现全部端点；上传端点根据扩展名自动路由到图片分支（`save_image` + `extract_photo_exif`）或视频分支（`save_video_stream`），保持 `def` 同步线程池执行不阻塞事件循环，并把反查地名异步调用封装妥当。
  - 在 `backend/app/api/auth.py` 头部校验 `if not settings.ALLOW_REGISTRATION: raise HTTPException(status_code=403, detail="当前已关闭新用户注册")`。
  - 在 `backend/app/main.py` 注册 `moments.router`，并扩展 `/api/config` 返回新字段。

- [ ] **Step 4: 运行全部后端单元与集成测试验证通过**

  Run: `.\.venv\Scripts\python.exe -m pytest test/unit test/integration -q`
  Expected: 所有原有与新增后端测试全部 PASS。

- [ ] **Step 5: Commit**

  ```powershell
  git add backend/app test/integration/test_moments.py
  git commit -m "feat(backend): add moments API, streaming video playback, and registration gate"
  ```

---

### Task 5: 前端类型、API、Leaflet 轨迹地图 (`MomentRouteMap.vue`) 与混合媒体灯箱 (`PhotoViewer.vue`)

**Files:**
- Modify: `frontend/package.json`（安装 `leaflet` & `@types/leaflet`）
- Create: `frontend/src/api/moments.ts`
- Create: `frontend/src/utils/coords.ts`
- Create: `frontend/src/components/MomentRouteMap.vue`
- Modify: `frontend/src/types/index.ts`
- Modify: `frontend/src/api/config.ts`
- Modify: `frontend/src/components/PhotoViewer.vue`
- Test: `frontend/src/__tests__/components/MomentRouteMap.test.ts`, `frontend/src/__tests__/components/PhotoViewer.test.ts`

**Interfaces:**
- Consumes: Task 4 backend endpoints (`/api/moments`, `/api/photos/{id}/stream`, `/api/config`).
- Produces:
  - `frontend/src/api/moments.ts`: `getMoments(params)`, `inspectExif(file)`, `createMoment(payload)`, `updateMoment(id, payload)`, `deleteMoment(id)`, `uploadMomentMedia(momentId, file, { onProgress, autoFillMoment })`, `deleteMomentMedia(momentId, photoId)`.
  - `MomentRouteMap.vue` props: `moments: Moment[]`, `activeMomentId: number | null`, `pickerMode?: boolean`, `pickedCoords?: { latitude: number; longitude: number } | null`; emits: `select-moment(id: number)`, `pick-coords({ latitude: number; longitude: number })`.
  - `PhotoViewer.vue` props: 兼容既有 `Photo[]` 与带 `media_type: 'image' | 'video'`, `stream_url`, `taken_at`, `duration` 的媒体项。

- [ ] **Step 1: 安装 `leaflet` 与 `@types/leaflet` 并编写失败的前端组件单测**

  在 `frontend/` 执行 `npm install leaflet && npm install -D @types/leaflet`。
  编写 `MomentRouteMap.test.ts`（mock Leaflet 验证：按 `happened_at` 升序过滤无坐标节点并绘制折线、点击节点触发 `select-moment`、点击「沿线回放」按时间顺序推进 `select-moment` 并可暂停）及扩展 `PhotoViewer.test.ts`（验证切换到 `media_type === 'video'` 时渲染 `<video :src="stream_url" controls>` 而不把视频拉成 Blob）。

- [ ] **Step 2: 运行 Vitest 确认新单测失败**

  Run: `npm --prefix frontend run test -- src/__tests__/components/MomentRouteMap.test.ts src/__tests__/components/PhotoViewer.test.ts`
  Expected: FAIL。

- [ ] **Step 3: 实现 `moments.ts`, `coords.ts`, `MomentRouteMap.vue` 与升级 `PhotoViewer.vue`**

  - `MomentRouteMap.vue`：引入 `leaflet/dist/leaflet.css`，使用 CartoDB Voyager / OSM 免费瓦片（支持暗色模式 CSS 柔和滤镜），将有坐标的节点按 `happened_at ASC` 连成虚实结合的轨迹折线 + 带序号圆点标记；提供 `activeMomentId` 监听自动 `flyTo` 与高亮；右上角内置「沿线回放」播放/暂停/速度控制条；`pickerMode` 下允许点击地图直接落点选坐标。
  - `PhotoViewer.vue`：保持对图片使用 `AuthenticatedImage`（原图 Blob/鉴权），遇到 `media_type === 'video'` 时直接渲染 `<video controls playsinline preload="metadata" :src="current.stream_url">`，切图或关闭时自动暂停视频；底部展示文件名、拍摄时间（若有）与下载按钮。

- [ ] **Step 4: 运行组件单测确认通过**

  Run: `npm --prefix frontend run test -- src/__tests__/components/MomentRouteMap.test.ts src/__tests__/components/PhotoViewer.test.ts`
  Expected: PASS。

- [ ] **Step 5: Commit**

  ```powershell
  git add frontend/package.json frontend/package-lock.json frontend/src/api frontend/src/types frontend/src/utils/coords.ts frontend/src/components frontend/src/__tests__/components
  git commit -m "feat(frontend): add moments API, Leaflet route map, and video-capable PhotoViewer"
  ```

---

### Task 6: 前端「时光主轴」首页、一步式上传/编辑弹窗与路由/降级整合

**Files:**
- Create: `frontend/src/components/MomentUploadModal.vue`
- Create: `frontend/src/views/MomentsTimelineView.vue`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/views/MapView.vue`
- Modify: `frontend/src/views/LoginView.vue`
- Modify: existing router/App/MapView tests affected by `/` becoming MomentsTimelineView
- Test: `frontend/src/__tests__/views/MomentsTimelineView.test.ts`

**Interfaces:**
- Consumes: Task 5 (`moments.ts`, `MomentRouteMap.vue`, `PhotoViewer.vue`, `coords.ts`).
- Produces: 完整的时光主轴首页体验、拖拽图/视频一步上传与失败单张重试弹窗、无高德 Key 自动降级地图页与注册开关感知登录页。

- [ ] **Step 1: 编写失败的 `MomentsTimelineView.test.ts`（含上传弹窗与重试逻辑）**

  覆盖断言：
  - 渲染按年月分组的竖向时间主轴节点，展示时间、地点胶囊、图片缩略图、视频时长角标与备注；
  - 点击节点地点胶囊触发地图 `activeMomentId` 更新；
  - 上传弹窗：选中图片时调用 `inspectExif` 自动填充时间与地点；只选视频时不调用 `inspectExif`（防止 2GB 重复上传）；第 2 个文件上传失败时保留 `createdMomentId`，点击重试仅重传失败文件而不再次调用 `createMoment`。

- [ ] **Step 2: 运行测试确认失败**

  Run: `npm --prefix frontend run test -- src/__tests__/views/MomentsTimelineView.test.ts`
  Expected: FAIL。

- [ ] **Step 3: 实现 `MomentUploadModal.vue`, `MomentsTimelineView.vue` 并整合路由、导航与降级**

  - `MomentUploadModal.vue`：支持新建与编辑双模式；图片/视频大小校验读自 `/api/config`；高德 POI 搜索结果经 `gcj02ToWgs84` 转为标准 WGS-84 再提交；内嵌可展开的迷你 Leaflet 选点地图与常用历史地点快捷胶囊；逐文件顺序上传并展示单文件实时百分比进度条，部分失败后进入「失败项重试」态。
  - `MomentsTimelineView.vue`：顶部轻操作栏（搜索、年份胶囊、全部/照片/视频筛选、桌面端分屏开关 / 移动端地图抽屉、`+ 上传记录` 按钮）；左侧连续竖向时间主轴（粘性年月标题、轴线+节点圆点、时间+地点+自适应图/视频网格+备注、编辑/补传/删除操作）；右侧分屏嵌入 `MomentRouteMap`，与主轴点击/滚动双向联动。
  - `router/index.ts` & `App.vue`：`/` 指向 `MomentsTimelineView`（「时光轴」），原地图页改为 `/map`（「地图」），导航栏首位为「时光轴」，页面标题后缀为 `时光相册`。
  - `MapView.vue`：读取 `/api/config`，当 `!amap_configured` 时直接渲染全屏 `MomentRouteMap` 展示时光足迹连线，不再报缺少 `AMAP_KEY`。
  - `LoginView.vue`：调用公开只读的 `GET /api/auth/registration-status`（容错默认允许），在 `allow_registration === false` 时隐藏注册切页入口。
  - 同步更新因 `/` 变更受影响的既有前端测试（`router.test.ts`, `App.test.ts` 等）。

- [ ] **Step 4: 运行全量前端 Vitest 与 TypeScript 构建检查**

  Run: `npm --prefix frontend run test` 与 `npm --prefix frontend run build`
  Expected: 所有 Vitest 测试 PASS，且 `vue-tsc -b && vite build` 零报错。

- [ ] **Step 5: Commit**

  ```powershell
  git add frontend/src
  git commit -m "feat(frontend): add MomentsTimelineView home page, upload modal, and map fallback"
  ```

---

### Task 7: VPS Docker 2GB 流式部署、无 Docker 本地启动脚本与端到端收尾验证

**Files:**
- Modify: `docker-compose.yml`
- Modify: `backend/Dockerfile`
- Modify: `frontend/nginx.conf`
- Modify: `.env.example`
- Modify: `README.md`
- Create: `scripts/dev-local.ps1`
- Create: `scripts/run-local.sh`
- Modify/Verify: `test/unit/test_deployment_config.py`

**Interfaces:**
- Produces: 可在 VPS 上 `docker compose up -d --build` 直接运行的 2GB 流式部署配置，以及在 Windows/Linux 本机无 Docker 一键启动的脚本与使用文档。

- [ ] **Step 1: 补充部署配置回归测试**

  检查并扩展 `test/unit/test_deployment_config.py`，断言：
  - `docker-compose.yml` 使用本地 `build:` 并配置 `TMPDIR=/app/footprint-data/tmp`；
  - `frontend/nginx.conf` 包含 `client_max_body_size 2100m;`、`proxy_request_buffering off;`、`media-src` CSP 与关闭 `/api/photos/.*/stream` 访问日志；
  - `backend/Dockerfile` 安装 `ffmpeg`；
  - `.env.example` 包含 `ALLOW_REGISTRATION` 与 `MAX_VIDEO_FILE_SIZE`（或对应项）且标注 `AMAP_KEY` 为可选。

- [ ] **Step 2: 更新 Docker、Nginx、环境变量模板、本地运行脚本与 README**

  - `docker-compose.yml`：保留所有只读/降权/健康检查加固，切为 `build: ./frontend` 与 `build: ./backend`，注入 `TMPDIR=/app/footprint-data/tmp`、`ALLOW_REGISTRATION=${ALLOW_REGISTRATION:-true}`、`MAX_VIDEO_FILE_SIZE=${MAX_VIDEO_FILE_SIZE:-2147483648}`。
  - `backend/Dockerfile`：运行阶段 `apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*`。
  - `frontend/nginx.conf`：
    - CSP 追加 `media-src 'self' blob:;` 与 `img-src` 中的 `https://*.tile.openstreetmap.org https://*.basemaps.cartocdn.com`；
    - 新增 `location ~ ^/api/photos/\d+/stream$`（`access_log off;`、`proxy_buffering off;`、`proxy_max_temp_file_size 0;`）；
    - 新增或更新 `/api/moments/` 与 `/api/` 的 `client_max_body_size 2100m;`、`proxy_request_buffering off;`、`proxy_read_timeout 600s;`、`proxy_send_timeout 600s;`。
  - 创建 `scripts/dev-local.ps1` 与 `scripts/run-local.sh`：自动初始化 `.venv`、本地 `./data/{db,uploads,tmp}`、自动生成随机 48 字节 `JWT_SECRET`（若 `.env` 尚不存在），一键拉起前后端或本地生产预览。
  - 更新 `README.md`：精简清晰地说明「时光主轴相册」功能、VPS Docker 一键部署、Nginx/Caddy HTTPS 2GB 上传反代配置与本地无 Docker 运行步骤。

- [ ] **Step 3: 全量运行后端 + 前端测试、前端生产构建与本地真机冒烟测试**

  Run:
  - `.\.venv\Scripts\python.exe -m pytest test/unit test/integration -q`
  - `npm --prefix frontend run test`
  - `npm --prefix frontend run build`
  - 启动本地后端 uvicorn 验证 `/api/health`、`/api/config`、注册登录、创建时光节点、上传图片与视频并 `206` Range 拉取成功，随后干净停止进程。
  Expected: 全部测试与构建 100% PASS，无报错无警告残留。

- [ ] **Step 4: Commit**

  ```powershell
  git add docker-compose.yml backend/Dockerfile frontend/nginx.conf .env.example README.md scripts/ test/unit/test_deployment_config.py
  git commit -m "chore(deploy): configure 2GB streaming Docker setup, ffmpeg, and local run scripts"
  ```
