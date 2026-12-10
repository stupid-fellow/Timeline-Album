# 时光相册（Timeline Album）

基于 [baoxinwen/footprint](https://github.com/baoxinwen/footprint)（MIT）二次定制的**自托管个人时光主轴相册**：以**时间为主轴**，在每个时间点将**时间、地点、照片与视频**串联在同一根线上，联动全球时空轨迹地图，并内置智能批量按日/地归组导入、WebDAV 自动增量同步与初次安装一次性账户初始化。

---

## 界面预览

### 1. 时光主轴首页 + 全球时空轨迹地图
左侧按时间主轴串联国内与海外记录（自动同步「旅行」中的地点与照片），右侧联动全球底图（支持 **全球 / OSM / 卫星 / 国内高德** 四图层一键切换与**沿线回放**）：

![时光主轴与全球时空轨迹地图](./assets/screenshots/02-timeline-map.png)

### 2. 智能批量导入 & 无信息照片自动挑出提示
一次拖入多张照片时，浏览器本地秒读 EXIF 时间与 GPS，自动按「同一天 + 邻近地点」归类并解析地名；缺少时间/地点的照片（如微信转发图）会**单独置顶高亮并弹出清单提醒**，支持一键补填或移入其他分组：

![智能批量导入与无信息照片提醒](./assets/screenshots/03-batch-import.png)

### 3. 旅行详情页 & 拖拽上传（无单文件大小限制）
在旅行地点下支持直接从本地拖入多张照片或视频，不限单文件大小，上传后自动同步进统一时光主轴：

![旅行详情与拖拽上传](./assets/screenshots/04-trip-detail.png)

### 4. WebDAV 自动增量同步与一键恢复
支持坚果云、Alist / OpenList、Nextcloud、群晖 NAS 等标准 WebDAV，支持数据变更自动防抖同步 + 定时增量同步、原图/视频流式上传以及换机一键恢复：

![WebDAV 自动同步设置](./assets/screenshots/05-webdav-sync.png)

### 5. 初次安装一次性账户初始化（关闭公开注册）
首次启动全新实例时自动弹出管理员账户设置页，完成后永久关闭注册入口，仅限本人登录：

![初次安装管理员账户设置页](./assets/screenshots/01-first-setup.png)

---

## 核心特性

### 1. 统一时光主轴（`/`）与旅行双向串联
- 按年月分组的竖向连续时间主轴，每个节点展示时间标牌、地点胶囊、照片/视频网格与随笔备注；支持按关键词（含旅行名）、年份、仅照片 / 仅视频筛选。
- **旅行自动同步到时间轴**：在「旅行」板块创建的行程地点与上传的照片/视频会自动按时间合并进入统一时光主轴（显示可点击的 `旅行 · 标题` 徽章）并接入同一条轨迹连线。

### 2. 全球时空轨迹地图（国内 + 海外无缝覆盖）
- 右侧分屏（移动端可收起/展开）及「地图」页均采用免 Key 的 **Leaflet** 轨迹地图，按时间顺序把所有带坐标节点连成轨迹线，支持双向点击联动与一键**沿线回放**。
- 内置 4 组免费底图一键切换：
  - **全球**（默认，ArcGIS World Street Map，WGS-84，国内与海外旅行均可正常显示）；
  - **OSM**（OpenStreetMap，全球本地语言标注）；
  - **卫星**（ArcGIS World Imagery，全球高清卫星影像）；
  - **国内**（高德中文精细街道，自动执行 WGS-84 ↔ GCJ-02 坐标转换，国内与海外点均无偏移）。
- 留空 `AMAP_KEY` 即可免 Key 开箱使用（内置 OSM Nominatim 全球逆地理编码与地点关键词搜索）；填入 `AMAP_KEY` 可进一步增强国内中文 POI 搜索。

### 3. 智能批量导入 & 无大小限制流式上传
- **批量智能导入**：一次拖入或多选几十张照片/视频，浏览器本地只读文件头秒级解析 EXIF 拍摄时间与 GPS（支持标准 JPEG、现代手机 HDR/人像 MPO 多图容器、WebP、PNG），不重复上传原图；服务端按 **「同一天 + 邻近距离」**（可切 `1 km / 3 km / 20 km` 半径）自动聚类并按簇去重解析地名，同时自动检测并提示合并到已有同日同地节点。
- **无信息照片自动挑出并提醒**：遇到缺少 EXIF 时间或 GPS 定位的照片（如微信/社交软件转发图），绝不误混入正常分组，而是弹窗提醒并在顶部高亮置顶列出文件名，支持快捷补填时间/搜索地点、单张或整组一键移入其他分组，或直接移除跳过。
- **旅行页拖拽上传**：旅行详情页各地点上传区支持直接从本地拖入多张图片与视频，与地点拖拽排序互不冲突。
- **无单文件大小限制**：图片（JPG/JPEG/MPO/PNG/GIF/WebP）与视频（MP4/MOV/WebM/M4V）默认取消单文件大小上限（可通过环境变量显式限制）；视频采用 1MB 分块流式落盘（不爆内存、不写爆容器 64MB `/tmp`），并通过短时效 HMAC 签名令牌走 **HTTP `206` Range** 流式播放；支持可选 `ffmpeg/ffprobe` 自动提取视频封面与内嵌元数据。

### 4. WebDAV 自动同步与一键恢复
- 在「设置 → WebDAV 同步」中配置任意标准 WebDAV 服务（支持**坚果云、Alist / OpenList、Nextcloud、群晖 NAS** 等）。
- **同步全部数据与媒体**：远端按人类可读结构自动归档：
  - `photos/<日期>_<地点>/<原始文件名>`：原图与视频按对应时间地址自动分文件夹存放（自动清洗非法字符并处理同名文件）；
  - `data/`：包含 `album_snapshot.json`、`sync_manifest.json` 以及缩略图缓存 `data/thumbnails/`（集中隐藏收纳在 `data/` 内，保持根目录清爽，未变更文件秒级跳过）。
- **双触发自动同步 + 大视频加固与实时进度**：支持**数据/照片变更后 10 秒防抖自动增量同步** + **后台定时轮询同步**（15 分钟 ~ 24 小时可选），以及一键**测试连接**、**后台异步立即同步**（展示总进度条、当前文件 MB/s 网速、等待远端落盘状态与**一键停止同步**）和换机后的**一键幂等恢复**；优先同步常规图片与缩略图、最后流式同步大视频（短连接 + `HEAD` 超时确认免重传 + 单文件失败不阻断全局与断点续传）。
- WebDAV 密码在 SQLite 中采用基于 `JWT_SECRET` 派生的 Encrypt-then-MAC（SHA-256 CTR + HMAC-SHA256）加密存储，接口永不回传明文密码；默认关闭远端镜像删除以防误删。

### 5. 私人安全：取消公开注册 + 初次安装账户设置页
- **彻底关闭公开注册**：前端登录页无注册入口，后端 `ALLOW_REGISTRATION` 默认 `false`（直接请求 `/api/auth/register` 返回 `403`）。
- **初次安装一次性初始化**：首次部署到新 VPS 或空库启动时，打开页面自动进入 `/setup` **「初次安装引导 · 设置管理员账户」** 页面，完成用户名与密码设置后自动登录并永久锁定初始化接口。
- 保留原底座只读容器加固、单数据根隔离、防缓存串图版本戳与 PWA 离线浏览能力。

---

## 部署方式一：VPS Docker Compose 免前端编译极速部署（推荐，512MB 内存即可秒跑）

仓库已内置本地预编译好的前端静态产物（`frontend/dist`），`docker-compose.yml` 默认通过 [frontend/Dockerfile.prebuilt](./frontend/Dockerfile.prebuilt) 直接打包进轻量 `nginx` 镜像，**无需在 VPS 上安装 Node 或执行耗时的 Vite 编译**，小内存 VPS 也能几秒完成首次部署与后续更新：

### 1. 拉取代码并生成 `.env`

```bash
git clone https://github.com/stupid-fellow/Timeline-Album.git album && cd album
cp .env.example .env
SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(36))")
sed -i "s|^JWT_SECRET=.*|JWT_SECRET=${SECRET}|" .env
sed -i "s|^PUID=.*|PUID=$(id -u)|; s|^PGID=.*|PGID=$(id -g)|" .env
```

*(其余 `AMAP_KEY` 等均为可选；若服务器未装 `python3`，可用 `openssl rand -base64 36` 生成 32 字节以上随机串填入 `JWT_SECRET=`。)*

### 2. 构建并启动

```bash
docker compose up -d --build
```

- 前端入口：`http://<VPS_IP>:8001`
- 后端 API：默认仅监听宿主机本机 `http://127.0.0.1:8002`（不暴露公网，前端容器已通过 Docker 内网转发 `/api/`）
- 首次打开网页会自动弹出 **「初次安装 · 设置管理员账户」** 页面，设置好用户名与密码即可开始使用。
- **后续一键极速升级**（数据完整保留在 `./data`，通常只需几秒）：
  ```bash
  cd album && git pull && docker compose up -d --build
  ```
- **二次开发说明**：
  - 如在本地修改了前端代码，提交推送前运行一次 `cd frontend && npm run build`（Windows 也可直接执行 `.\scripts\build-frontend.ps1`，约 1~2 秒）更新 `frontend/dist` 即可；可用 `.\scripts\check-frontend-dist.ps1` 校验 `frontend/dist` 与源码是否一致，或用 `.\scripts\pre-push.ps1` 一键跑完前后端测试与构建校验。
  - 如确实需要在服务器容器内从源码全量编译前端，保留有原始 [frontend/Dockerfile](./frontend/Dockerfile)，将 `docker-compose.yml` 中前端的 `dockerfile` 改为 `Dockerfile` 即可。

---

## 部署方式二（可选）：直接拉取预构建 Docker 镜像

若已启用 GitHub Actions（[.github/workflows/docker-build.yml](./.github/workflows/docker-build.yml) 自动发布多架构镜像到 GHCR），或通过阿里云 ACR / Docker Hub 推送了预构建镜像，可使用 [docker-compose.pull.yml](./docker-compose.pull.yml) 免编译直接拉取：

```bash
mkdir -p album && cd album
curl -fsSLO https://raw.githubusercontent.com/stupid-fellow/Timeline-Album/main/docker-compose.pull.yml
curl -fsSLO https://raw.githubusercontent.com/stupid-fellow/Timeline-Album/main/.env.example
cp .env.example .env
# 编辑 .env 填入 JWT_SECRET（以及自定义镜像仓库 GHCR_REPO / IMAGE_TAG）
docker compose -f docker-compose.pull.yml pull
docker compose -f docker-compose.pull.yml up -d
```

### 3. 外层 HTTPS 反代（支持大视频无上限流式直传）

**Caddy 示例**：
```caddyfile
album.example.com {
    reverse_proxy 127.0.0.1:8001
}
```

**Nginx 示例**：
```nginx
server {
    listen 443 ssl http2;
    server_name album.example.com;

    client_max_body_size 0;
    proxy_request_buffering off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;

    location / {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### 4. 数据备份与迁移

- **本地目录备份**：数据库（`db/footprint.db`）与全部媒体文件（`uploads/`）均位于 `./data` 单一目录根，迁移整站只需复制 `./data` 目录。
- **云端自动同步**：也可直接在「设置 → WebDAV 同步」绑定坚果云 / NAS / Alist，新机器启动后一键点击 **「从 WebDAV 恢复」** 即可还原全部数据与照片视频。

---

## 部署方式三：本地免 Docker 运行（Windows / Linux / macOS）

环境要求：Python 3.12+、Node.js 20+（可选安装 `ffmpeg` 以自动生成视频封面与提取视频内嵌拍摄时间/定位）。

- **Windows (PowerShell)**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\dev-local.ps1
  ```
- **Linux / macOS**：
  ```bash
  chmod +x scripts/run-local.sh
  ./scripts/run-local.sh
  ```

启动后浏览器访问 `http://127.0.0.1:5173`，首次运行会自动创建 `.venv`、`./data/` 与随机 `JWT_SECRET`，并弹出初次安装账户设置页面。

---

## 环境变量说明（`.env.example`）

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `JWT_SECRET` | （必填） | 至少 32 字节随机密钥，用于签发 JWT 与加密存储 WebDAV 凭据 |
| `FOOTPRINT_DATA_DIR` | `./data` | 持久化数据根目录（含 `db/`、`uploads/`、`tmp/`） |
| `ALLOW_REGISTRATION` | `false` | 公开注册开关，默认关闭；初次安装请直接通过 `/setup` 创建账户 |
| `MAX_FILE_SIZE` | `0` | 旅行图片单文件上限（字节），`0` 表示不限制 |
| `MAX_MOMENT_IMAGE_SIZE` | `0` | 时光轴图片单文件上限（字节），`0` 表示不限制 |
| `MAX_VIDEO_FILE_SIZE` | `0` | 视频单文件上限（字节），`0` 表示不限制（流式落盘） |
| `AMAP_KEY` / `AMAP_SECURITY_CODE` | 空 | 可选高德地图 Web 服务/JS Key，留空时免 Key 使用全球底图与 OSM 解析 |
| `ENABLE_OSM_GEOCODE` | `true` | 无高德 Key 时是否启用 OSM Nominatim 全球地址解析与地点搜索 |

---

## 开发与测试

```bash
# 后端单元测试 + 集成测试
.venv/Scripts/python.exe -m pytest test/unit test/integration -q --no-cov

# 前端单元测试 + TypeScript 检查与生产构建
cd frontend && npm run test && npm run build
```

## 开源致谢

本项目基于 MIT 协议开源项目 [baoxinwen/footprint](https://github.com/baoxinwen/footprint) 进行二次定制开发，遵守并保留原项目 MIT 许可协议（见 [LICENSE](./LICENSE)）。
