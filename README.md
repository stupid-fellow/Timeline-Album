# 时光相册（Timeline Album）

基于 [baoxinwen/footprint](https://github.com/baoxinwen/footprint)（MIT）二次定制的**个人日常时光主轴相册**：以**时间为主轴**，在每个时间点把**时间、地点、照片与视频（最高 2GB 单文件）**串联在同一条线上，并配备可折叠的时空轨迹连线地图。

## 核心能力

- **时光主轴首页（`/`）**：按年月分组的竖向连续时间主轴，每个节点展示时间标牌、地点胶囊、自适应照片/视频网格与可选备注；支持按关键词、年份、仅照片/仅视频快速筛选。
- **时空轨迹连线与双向联动**：右侧分屏（移动端顶栏可展开）使用 **Leaflet** 按时间顺序把所有带坐标节点连成一条轨迹线，点击主轴地点飞跃地图定位，点击地图标点滚动高亮主轴节点，支持一键**沿线回放**。
- **一步式上传（图片 + 2GB 轻量视频）**：
  - 照片（JPG/PNG/GIF/WebP，单文件默认 ≤ 20MB）选入即自动解析 EXIF 拍摄时间与 GPS 坐标并反查中文地址；
  - 视频（MP4/MOV/WebM/M4V，**单文件上限 2GB**）采用 1MB 分块流式落盘（不撑爆内存或容器 64MB `/tmp`），自动调用 `ffmpeg/ffprobe` 抽取封面缩略图与内嵌时间/定位（本机无 `ffmpeg` 时平滑降级），通过短时效签名令牌走 **HTTP `206` Range** 流式播放；
  - 无 GPS 或无第三方 Key 时可手填地点、点选历史常用地点或直接在迷你地图落点；部分文件上传失败可断点重试而不重复创建节点。
- **免 Key 开箱可用 + 可选高德增强**：留空 `AMAP_KEY` 即可完整使用 Leaflet 地图与 OSM 逆地理编码；填入 `AMAP_KEY` 自动增强高德中文地址解析与 POI 关键词搜索（内置 WGS-84 ↔ GCJ-02 纠偏）。
- **私有安全**：支持 `ALLOW_REGISTRATION=false` 在注册完个人账号后关闭公开注册；保留原底座 JWT 登录、单数据根隔离、只读容器加固、PWA 与旧旅行/统计/分享功能。

---

## 部署方式一：VPS Docker Compose 一键部署（推荐，1C1G 可跑）

### 1. 准备环境变量

```bash
cp .env.example .env
# 生成 32+ 字节随机密钥填入 JWT_SECRET（唯一必填项）
python3 -c "import secrets; print(secrets.token_urlsafe(36))"
```

编辑 `.env` 填入 `JWT_SECRET`（其余 `AMAP_KEY` 等均为可选）。

### 2. 本地构建并启动

```bash
docker compose up -d --build
```

- 前端入口：`http://<VPS_IP>:8001`
- 后端 API：`http://<VPS_IP>:8002`（生产环境建议仅放行外层 HTTPS 反代，不直接对公网暴露 8002）
- 首次注册完你的个人账号后，将 `.env` 中 `ALLOW_REGISTRATION=false`，再执行 `docker compose up -d` 即可关闭公网注册入口。

### 3. 外层 HTTPS 反代（支持 2GB 视频直传）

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

    client_max_body_size 2100m;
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

全部数据库（`db/footprint.db`）与上传原图/视频（`uploads/`）均位于 `./data` 单一目录根，备份或迁移至本地机器只需完整复制 `./data` 目录即可。

---

## 部署方式二：本地免 Docker 直接运行（Windows / Linux / macOS）

本机已装 Python 3.12+ 与 Node.js 20+（可选安装 `ffmpeg` 以自动生成视频封面与提取视频元数据）：

- **Windows (PowerShell)**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\dev-local.ps1
  ```
- **Linux / macOS**：
  ```bash
  chmod +x scripts/run-local.sh
  ./scripts/run-local.sh
  ```

启动后浏览器访问 `http://127.0.0.1:5173`，首次运行会自动创建 `.venv`、`./data/` 与随机 `JWT_SECRET`。

---

## 开发与测试

```bash
# 后端单元测试 + 集成测试
.venv/Scripts/python.exe -m pytest test/unit test/integration -q --no-cov

# 前端单元测试 + 生产构建
cd frontend && npm run test && npm run build
```
