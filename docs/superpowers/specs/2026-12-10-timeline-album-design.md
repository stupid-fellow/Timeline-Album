# 私人时光主轴相册（基于 `baoxinwen/footprint` 二次定制）设计文档

- **日期**：2026-12-10
- **基础仓库**：[baoxinwen/footprint](https://github.com/baoxinwen/footprint)（MIT，Vue 3 + TypeScript + FastAPI + SQLite + Docker Compose）
- **目标部署环境**：个人 VPS（最低 1C1G 内存可运行，Docker Compose 一键构建启动）及**本地直接部署**（Windows / Linux / NAS 无 Docker 也能直接运行）

---

## 1. 意图与背景（Intent & Why）

用户需要一个部署在个人 VPS（后续也支持本地部署）的**私人日常照片与视频留档回看相册**：
- 仅供自己日常留档回看（登录后访问，不面向公开社交或多人协作）；
- **以时间为唯一主轴**，在某个时间点上传照片或视频后，直接在该时间节点上把 **「时间 · 地点 · 照片/视频」** 串联在同一条线上呈现；
- 支持最高 **2GB 单文件**的日常视频留档直传与流式播放；
- 基于成熟轻量的 GitHub 开源底座二次定制，先快速落地可用版本，后续按使用体感持续迭代微调。

---

## 2. 目标、非目标与反目标（Goals / Non-Goals / Anti-Goals）

### Goals（核心目标）
1. **时光主轴为首页（`/`）**：登录后直接进入连续竖向时间主轴，按时间倒序组织所有记录节点，每个节点清晰呈现 **拍摄/记录时间 + 地点标记 + 自适应照片/视频网格 + 可选简短备注**。
2. **一步式上传（图片 + 视频）+ 自动提取时空元数据**：
   - 支持同时上传图片（JPG/PNG/GIF/WebP，单文件默认上限 20MB，可配置）与视频（MP4/MOV/WebM/M4V，**单文件上限 2GB**，可配置）；
   - 图片选入即自动解析 EXIF 拍摄时间与 GPS 坐标并反查中文地点；视频避免重复上传，落盘后自动用 `ffprobe` 提取拍摄时间、GPS、时长，并用 `ffmpeg` 抽取封面缩略图（本机无 `ffmpeg` 时平滑降级）；
   - 无 GPS 或识别不准时，支持手填地点、复用历史地点、地图点选或（配高德 Key 时）搜索 POI。
3. **时间与地点真正在“一根线上”联动**：
   - 主轴页面内置**可展开/分屏的轨迹地图面板**（桌面端右侧分屏可折叠，移动端抽屉切换）；
   - 将当前筛选范围内的带坐标时间节点按时间顺序连成一条连续轨迹线；
   - 点击主轴节点的地点胶囊 → 地图平滑飞跃并高亮该点；点击地图上的节点标点 → 主轴平滑滚动并高亮对应记录；支持一键按时间顺序沿线回放。
4. **免 Key 开箱可用 + 可选高德增强**：VPS 或本地不申请任何第三方地图 Key 也能正常使用地图与轨迹连线（统一使用 Leaflet + 开源底图）；配置 `AMAP_KEY` 后后端自动启用高德逆地理编码与 POI 搜索（内置 WGS-84 ↔ GCJ-02 纠偏，解决国内定位漂移）。
5. **VPS Docker + 本地无 Docker 双模式部署 & 向后兼容**：保留原仓库 JWT 登录、图片鉴权、缩略图、暗色模式、PWA、容器加固及旧旅行/统计/分享能力；新增注册开关 `ALLOW_REGISTRATION` 防公网陌生人注册，并提供本地一键启动脚本。

### Non-Goals（本期不做）
- 多人社交、评论点赞、公开社区或复杂多人权限体系；
- 后台视频重编码转码（避免把小 VPS CPU 打满；采用原文件流式直传与 `206` 分片播放）；
- AI 人脸识别、智能语义搜图、iPhone Live Photo / RAW 修图工作流；
- 手机后台常驻实时 GPS 轨迹追踪。

### Anti-Goals（绝不能出现的问题）
- **2GB 视频撑爆内存或容器 64MB `/tmp`**：绝不允许把上传视频整包读入 Python 内存或缓存在 nginx/64MB tmpfs 中，必须端到端流式落盘到数据卷；
- **2GB 视频被重复上传两次**：绝不允许 `inspect-exif` 先把 2GB 视频传一遍、发布时再传一遍；
- **浏览器播放视频 OOM**：绝不允许用 `axios` 把 2GB 视频拉成 Blob 塞进浏览器内存，必须使用 `<video>` 原生 HTTP Range `206` 流式播放；
- **流程繁琐 / 无 GPS 卡死 / 无高德 Key 白屏**：日常传图/传视频一步直达主轴，无坐标与无 Key 均平滑工作。

---

## 3. 备选方案回顾与选型理由（Approaches）

对比了 3 个实测可用的 GitHub 开源底座（排除了 Go 后端且无地理/EXIF 体系的 `kingwrcy/moments`）：

| 方案 | 开源底座 | 优势 | 权衡与局限 |
| :--- | :--- | :--- | :--- |
| **方案 A（已选）** | [baoxinwen/footprint](https://github.com/baoxinwen/footprint)（MIT，Vue 3 + FastAPI + SQLite） | 822KB 极简代码库，自带登录/照片/缩略图/时间线/高德/PWA/全套单测；本机 Node+Python 环境可直接本地开发与运行；1C1G VPS 轻松运行 | 原版以“旅行→地点”为主且无 EXIF/视频支持，需新增“时光节点”模型、EXIF 管线与流式视频链路 |
| 方案 B | [HoshinoSuzumi/chronoframe](https://github.com/HoshinoSuzumi/chronoframe)（AGPL-3.0，Nuxt monorepo） | 自带成熟 EXIF、中文逆地理编码、Live Photo、WebGL 渲染 | 43MB 7 子包大型 pnpm monorepo，二次改造和构建成本高，VPS 内存需求更大 |
| 方案 C | [tma66/PhotoMap](https://github.com/tma66/PhotoMap)（AGPL-3.0，Next.js + Prisma） | 零 Key 离线城市库 + EXIF 自动按天连线 | 原版为 0★ 只读项目，无登录与网页上传，离线城市库偏英文全球大城市 |

**最终选择**：用户确认采用 **方案 A**，并明确加入 **2GB 单文件轻量视频直传流式播放** 与 **本地部署友好性**。

---

## 4. 关键工程约束（Constraints）

1. **2GB 大文件流式上传链路（全链路防爆内存/防爆 tmpfs）**：
   - `frontend/nginx.conf`：针对上传路径开启 `client_max_body_size 2100m;`、`proxy_request_buffering off;`、`proxy_read_timeout 600s;`、`proxy_send_timeout 600s;`，避免 nginx 在只读容器内缓存 2GB 请求体；
   - `docker-compose.yml` / `backend/Dockerfile`：设置 `TMPDIR=/app/footprint-data/tmp`，使 `python-multipart` 超过内存阈值的临时分片落到挂载的持久化磁盘卷而非 64MB `/tmp` tmpfs；
   - `backend/app/main.py`：`RequestBodyLimitMiddleware` 上限调整为可配置的 `MAX_REQUEST_BODY_SIZE`（默认 `2164260864`，约 2.02GB，兼容 2GB 单文件 + multipart 头），而纯图片/JSON 端点各自保持精细体积校验；
   - 视频保存采用 **1MB 分块流式读取写入目标文件** + 首块魔数校验（ISO BMFF `ftyp` / WebM EBML），全程内存占用 < 10MB；超限立即中断并删除临时文件。
2. **2GB 视频鉴权与 HTTP `206` 流式播放**：
   - 新增短时效签名流令牌（HMAC-SHA256，绑定 `photo_id + user_id + auth_version + exp`，默认 6 小时有效，改密即全部失效）；
   - `<video controls preload="metadata">` 直接指向 `/api/photos/{id}/stream?token=...`，后端通过 Starlette `FileResponse` 原生支持 `Accept-Ranges: bytes` 与 `206 Partial Content` 拖动跳转；nginx 对 `/api/photos/.*/stream` 关闭带 query 的访问日志并保持 `Referrer-Policy: no-referrer`。
3. **坐标系一致性**：
   - 数据库统一存储标准 **WGS-84** `(latitude, longitude)`；Leaflet 直接使用 WGS-84；仅在高德 API（逆地理编码、POI 搜索）与高德地图渲染边界做纯 Python / TS 的 **WGS-84 ↔ GCJ-02** 双向转换。
4. **单一数据根**：
   - 严格保持 `data/db`、`data/uploads`、`data/tmp` 单一数据目录布局，VPS 或本地迁移备份只需打包 `./data`。

---

## 5. 详细设计

### 5.1 数据模型演进（Alembic 增量迁移 `0002_add_moments_and_video.py`）

保留现有 `users`、`trips`、`locations`、`shares` 表结构不变，新增 **`moments`（时光节点）** 表并向后兼容扩展 **`photos`** 表：

1. **新增 `moments` 表**：
   - `id`: `Integer` PK
   - `user_id`: `Integer` FK(`users.id`), `NOT NULL`, indexed
   - `happened_at`: `DateTime`（UTC 存储，前端按本地时区展示/编辑）, `NOT NULL`, indexed
   - `location_name`: `String(200)`, `NOT NULL`, default `""`
   - `address`: `String(500)`, `NOT NULL`, default `""`
   - `city`: `String(50)`, `NOT NULL`, default `""`
   - `province`: `String(50)`, `NOT NULL`, default `""`
   - `latitude`: `Float`, `nullable=True`（标准 WGS-84，无定位为 `NULL`）
   - `longitude`: `Float`, `nullable=True`
   - `note`: `Text`, `nullable=True`
   - `created_at`, `updated_at`: `DateTime`, `NOT NULL`
   - 索引：`(user_id, happened_at DESC, id DESC)`。

2. **扩展 `photos` 表**（Alembic `batch_alter_table` 兼容 SQLite）：
   - `location_id`: 改为 `nullable=True`（旧旅行照片继续使用）
   - `moment_id`: `Integer` FK(`moments.id`, ondelete=`CASCADE`), `nullable=True`, indexed
   - `media_type`: `String(16)`, `NOT NULL`, default `"image"`（`"image"` | `"video"`）
   - `mime_type`: `String(100)`, `NOT NULL`, default `"image/jpeg"`
   - `duration`: `Float`, `nullable=True`（视频时长，单位秒）
   - `taken_at`: `DateTime`, `nullable=True`（EXIF / QuickTime 原始拍摄时间）
   - `latitude`, `longitude`: `Float`, `nullable=True`（单文件 WGS-84 坐标）
   - `sort_order`: `Integer`, `NOT NULL`, default `0`
   - `thumbnail_path`: 保持 `String(500), NOT NULL, default ""`（允许视频无 `ffmpeg` 时为空字符串，路径校验对空字符串放行但仍拒绝任何非法路径）；
   - CHECK 约束：`(location_id IS NOT NULL) != (moment_id IS NOT NULL)`。

3. **启动迁移修正**：
   - 检查 `backend/app/core/migrations.py`：若遇到无 `alembic_version` 的存量老库，先 `stamp 0001` 再 `upgrade head`，确保增量迁移稳定执行。

### 5.2 EXIF / 视频元数据提取与双模式地址解析

1. **坐标纠偏 (`app/utils/coords.py`)**：纯 Python `wgs84_to_gcj02` / `gcj02_to_wgs84`。
2. **图片 EXIF (`app/utils/exif.py`)**：使用 Pillow `getexif()` + `Exif` / `GPSInfo` IFD 提取 `taken_at`（`DateTimeOriginal` → `DateTimeDigitized` → `DateTime`）与有效 WGS-84 坐标（过滤越界与 `(0, 0)`）。
3. **视频保存与元数据 (`app/utils/video.py`)**：
   - 流式校验扩展名（`mp4/mov/webm/m4v`）、魔数（`ftyp` / EBML）与 2GB 上限，分块写入 `UPLOAD_DIR/videos/`；
   - 若系统存在 `ffprobe`：解析时长（`duration`）、拍摄时间（`creation_time` / `com.apple.quicktime.creationdate`）与 ISO-6709 GPS（`location` / `com.apple.quicktime.location.ISO6709`）；
   - 若系统存在 `ffmpeg`：截取第 1 秒（不足 1 秒回退第 0 秒）生成宽 480px 的 JPEG 封面缩略图存至 `UPLOAD_DIR/thumbnails/`；
   - 若本机无 `ffmpeg/ffprobe`：记录 info 日志并平滑降级（`thumbnail_path=""`），视频照常保存与流式播放；`backend/Dockerfile` 默认安装 `ffmpeg`（约几十 MB，无重依赖）。
4. **双模式逆地理编码 (`app/utils/geocoding.py`)**：
   - 有 `AMAP_KEY` 时：先 WGS-84→GCJ-02，调用高德 `v3/geocode/regeo` 解析省/市/精准地名与地址；
   - 无 `AMAP_KEY` 且 `ENABLE_OSM_GEOCODE=true`（默认）时：调用 OSM Nominatim（`accept-language=zh-CN`，5s 超时 + 简单内存缓存）；
   - 任何网络失败均静默降级，绝不阻断上传。

### 5.3 后端 API 设计

均受 JWT 鉴权保护（`stream` 端点使用短时效签名流令牌校验）：

- `POST /api/moments/inspect-exif`：仅用于**图片**快速预检（≤20MB），不落盘返回 `{ taken_at, latitude, longitude, geocode }`；
- `GET /api/moments`：支持 `q`（地点/地址/城市/备注搜索）、`year`、`month`、`media_type`（`all` / `image` / `video`）、`has_location`；返回倒序节点列表（每个节点含 `photos[]`，视频项自动附带短时效 `stream_url` 与 `has_thumbnail`）、可用 `years[]` 以及 `recent_locations[]`；
- `POST /api/moments`：创建节点（`happened_at, location_name, address, city, province, latitude, longitude, note`）；
- `PATCH /api/moments/{moment_id}`：编辑节点时间、地点、坐标、备注；
- `DELETE /api/moments/{moment_id}`：先收集名下所有媒体与缩略图路径 → 删除数据库记录并 commit → 逐一删除磁盘文件；
- `POST /api/moments/{moment_id}/photos`：单文件上传图片（≤20MB）或视频（≤2GB，流式落盘）；支持查询参数 `auto_fill_moment=false|true`（当仅上传视频且用户未手填坐标/地点时，后端提取到视频 GPS/拍摄时间后自动反查地名并回填节点，避免 2GB 视频传两遍！）；
- `DELETE /api/moments/{moment_id}/photos/{photo_id}`：删除单条媒体及磁盘文件；
- `GET /api/photos/{photo_id}/original` 与 `/thumbnail`：兼容 `location_id` 与 `moment_id` 归属校验，支持 `FileResponse` 原生 Range；
- `GET /api/photos/{photo_id}/stream?token=...`：校验 HMAC 签名流令牌（含 `auth_version` 与过期时间），返回带 `Accept-Ranges: bytes` 的 `FileResponse` 供 `<video>` 流式拖动播放；
- **扩展 `GET /api/config`**：保留 `amap_key`、`amap_security_code`，新增 `amap_configured`、`allow_registration`、`max_image_size`、`max_video_size`；
- **注册保护**：`Settings.ALLOW_REGISTRATION: bool = True`（默认兼容首次注册与测试；公网 VPS 注册完个人账号后在 `.env` 改为 `false`，`POST /api/auth/register` 返回 `403`）。

### 5.4 前端页面与交互设计

1. **路由与导航**：
   - `/` 默认进入 **「时光轴」(`MomentsTimelineView.vue`)**；
   - 原 `/map` 保留并在无 `AMAP_KEY` 时自动降级展示 Leaflet 时光足迹地图；`/trips`、`/stats`、`/settings` 保留，导航栏将「时光轴」排首位；页面标题后缀统一为 `时光相册`。
2. **首页「时光主轴」(`MomentsTimelineView.vue`)**：
   - **顶部轻操作栏**：搜索框（地点/备注）、年份快速切换胶囊、媒体筛选（全部/仅照片/仅视频）、视图切换（`仅主轴` / `主轴 + 地图分屏`）、醒目的 **`+ 上传记录`** 按钮；
   - **主区：连续竖向时间主轴**：
     - 按 `YYYY年MM月` 粘性分组头显示节点数与照片/视频计数；
     - 左侧贯通细轴线 + 实心时间节点圆点；
     - 每个节点卡片依次展示：**时间标牌**（日期时间 + 星期 + 编辑/补传/删除菜单）→ **地点胶囊**（`📍 地点名`，悬停/副标显示详细地址，有坐标可点击直达地图定位）→ **照片/视频自适应网格**（视频卡片带播放角标与时长标签，封面优先展示抽帧缩略图，无缩略图时优雅展示视频首帧/占位卡）→ **备注文字**；
     - 升级 **`PhotoViewer.vue`**：支持图片高清预览与 `<video controls>` 流式播放混合切换（键盘左右键无缝浏览节点内的所有图片与视频，切换时自动暂停上一条视频，支持查看拍摄时间与下载原文件）。
   - **右侧分屏（可折叠）/ 移动端抽屉：`MomentRouteMap.vue`**：
     - 统一使用 **Leaflet** 渲染（无 Key 即用，零双 SDK 维护负担），将当前筛选结果的带坐标节点按 **`happened_at ASC`** 串联成连续轨迹折线与序号节点；
     - 双向联动（点主轴地点飞跃地图并弹出预览；点地图圆点滚动并高亮左侧主轴节点）；
     - 内置 **「沿线回放」** 控制器（播放/暂停/调速，按时间顺序沿着轨迹线一站站回顾）。
3. **一步式上传 / 编辑弹窗 (`MomentUploadModal.vue`)**：
   - 支持拖拽或多选照片 + 视频（显示每个文件类型、大小、校验 20MB 图片 / 2GB 视频上限）；
   - 选入图片时自动取第一张图静默调 `/api/moments/inspect-exif` 回填时间与地点；若只选了视频，先用文件修改时间预填并提示“上传完成后将自动补充视频内嵌拍摄时间与地点”，**绝不重复上传 2GB 文件**；
   - 地点支持：自动反查微调/手填 + 最近常用地点快捷点选 + 高德 POI 搜索（配 Key 时可用）+ 弹窗内迷你 Leaflet 地图点击落点；
   - 逐文件顺序上传，展示单文件实时百分比进度条（`正在上传 VID_001.mp4 · 42% (2/3)`）；中途若某文件失败，保留已建 `moment_id` 与弹窗支持「仅重试失败项」。

### 5.5 VPS Docker 与本地直接部署

1. **VPS Docker Compose 部署**：
   - `docker-compose.yml` 改为本地构建（`build: ./frontend`、`build: ./backend`），设置 `TMPDIR=/app/footprint-data/tmp`，保留全部容器安全加固；
   - `backend/Dockerfile` 安装轻量 `ffmpeg`；
   - `frontend/nginx.conf` 配置 `client_max_body_size 2100m;`、`proxy_request_buffering off;`、600s 读写超时与关闭 `/api/photos/.*/stream` 访问日志；
   - `.env.example` 明确标注 `JWT_SECRET` 为唯一必填，`AMAP_KEY` 可选，`ALLOW_REGISTRATION` 注册后可关闭，`MAX_VIDEO_SIZE_MB=2048`。
2. **本地直接部署（无需 Docker）**：
   - 提供 `scripts/dev-local.ps1`（Windows）与 `scripts/run-local.sh`（Linux/macOS）：自动创建本地 `.venv`、`./data/{db,uploads,tmp}`、生成本地随机 `JWT_SECRET`（如 `.env` 不存在），启动 FastAPI + 前端（开发或静态托管），打开浏览器即用。

---

## 6. 留给实现阶段的自由裁量（Left to the Builder）

- Leaflet 开源底图瓦片源选择与暗色模式样式微调（优先稳定加载并提供瓦片异常提示）；
- 主轴视觉配色与微交互（延续原仓库克制干净的卡片与排版质感，让照片与视频成为视觉主角）；
- 测试套件更新策略（保证原仓库既有前后端单元测试全部通过或按新首页路由合理同步，并新增 `moments` CRUD、EXIF 提取、坐标纠偏、2GB 流式限制与 `206` Range 视频播放、注册开关、前端主轴/弹窗/地图联动的单元测试）。
