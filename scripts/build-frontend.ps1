# 本地一键编译前端静态产物到 frontend/dist，供 git push 后 VPS 秒级免编译部署
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$frontendDir = Join-Path $repoRoot "frontend"

Write-Host "[1/2] 正在本地构建前端生产包 (vue-tsc + vite build)..." -ForegroundColor Cyan
Push-Location $frontendDir
try {
    npm run build
    if ($LASTEXITCODE -ne 0) {
        throw "前端构建失败 (exit=$LASTEXITCODE)"
    }
} finally {
    Pop-Location
}

$distDir = Join-Path $frontendDir "dist"
$files = Get-ChildItem -Path $distDir -Recurse -File
$totalMb = [math]::Round((($files | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
Write-Host "[2/2] 构建完成：$($files.Count) 个文件，共 ${totalMb} MB -> frontend/dist" -ForegroundColor Green
Write-Host "接下来可执行：" -ForegroundColor Yellow
Write-Host "  git add frontend/dist && git commit -m `"chore(frontend): update prebuilt dist`" && git push origin main"
Write-Host "VPS 更新只需：git pull && docker compose up -d --build"
