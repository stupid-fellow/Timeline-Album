# 推送前一键体检：后端全量测试 + 前端单测 + frontend/dist 一致性校验
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    Write-Host "=== [1/3] 后端单元测试 + 集成测试 ===" -ForegroundColor Cyan
    & .\.venv\Scripts\python.exe -m pytest test/unit test/integration -q --no-cov
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "=== [2/3] 前端单元测试 ===" -ForegroundColor Cyan
    Push-Location (Join-Path $repoRoot "frontend")
    try {
        npx vitest run
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }

    Write-Host "=== [3/3] 校验 frontend/dist 与源码一致性 ===" -ForegroundColor Cyan
    powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "check-frontend-dist.ps1")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "全部体检通过，可安全推送。" -ForegroundColor Green
} finally {
    Pop-Location
}
