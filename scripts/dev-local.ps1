<#
.SYNOPSIS
Windows 本地免 Docker 一键启动「时光相册」（后端 FastAPI :8000 + 前端 Vite :5173）
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

# 1. 创建本地单一数据根
foreach ($sub in @("data\db", "data\uploads", "data\tmp")) {
    $dir = Join-Path $RepoRoot $sub
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
}

# 2. 准备 Python 虚拟环境
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/4] 创建本地 Python 虚拟环境..."
    python -m venv .venv
    & (Join-Path $RepoRoot ".venv\Scripts\pip.exe") install -r backend\requirements.txt --prefer-binary
}

# 3. 初始化 .env（自动生成随机 JWT_SECRET）
$EnvFile = Join-Path $RepoRoot ".env"
if (-not (Test-Path $EnvFile)) {
    Write-Host "[2/4] 未检测到 .env，自动生成本地配置与随机 JWT_SECRET..."
    $secret = & $VenvPython -c "import secrets; print(secrets.token_urlsafe(36))"
    $content = Get-Content (Join-Path $RepoRoot ".env.example") -Raw
    $content = $content -replace "(?m)^JWT_SECRET=.*$", "JWT_SECRET=$secret"
    Set-Content -Path $EnvFile -Value $content -Encoding UTF8
}

# 读取 .env 注入当前进程环境
foreach ($line in Get-Content $EnvFile) {
    if ($line -match "^\s*#" -or $line -notmatch "=") { continue }
    $k, $v = $line -split "=", 2
    [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), "Process")
}

# 指定本地数据路径与大文件临时目录
$env:DATABASE_URL = "sqlite:///$(($RepoRoot.Path -replace '\\', '/'))/data/db/footprint.db"
$env:UPLOAD_DIR = Join-Path $RepoRoot "data\uploads"
$env:EXPORT_TMP_DIR = Join-Path $RepoRoot "data\tmp"
$env:TMPDIR = Join-Path $RepoRoot "data\tmp"
$env:TEMP = Join-Path $RepoRoot "data\tmp"

# 4. 安装前端依赖（若未安装）
if (-not (Test-Path (Join-Path $RepoRoot "frontend\node_modules"))) {
    Write-Host "[3/4] 安装前端依赖..."
    Push-Location (Join-Path $RepoRoot "frontend")
    npm install
    Pop-Location
}

Write-Host "[4/4] 启动后端 http://127.0.0.1:8000 与前端 http://127.0.0.1:5173 ..."
$backendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload" `
    -WorkingDirectory (Join-Path $RepoRoot "backend") `
    -PassThru

try {
    Push-Location (Join-Path $RepoRoot "frontend")
    npm run dev -- --host 127.0.0.1 --port 5173
} finally {
    Pop-Location
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
