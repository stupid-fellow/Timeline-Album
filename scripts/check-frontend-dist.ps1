# 校验仓库内预编译产物 frontend/dist 与前端源码是否完全一致，防止修改源码后遗漏打包
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$frontendDir = Join-Path $repoRoot "frontend"
$distDir = Join-Path $frontendDir "dist"

if (-not (Test-Path $distDir)) {
    Write-Error "未找到 frontend/dist，请先运行 .\scripts\build-frontend.ps1"
    exit 1
}

$tmpOut = Join-Path ([System.IO.Path]::GetTempPath()) ("timeline-album-dist-check-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $tmpOut | Out-Null

try {
    Write-Host "[1/2] 正在临时目录执行前端校验构建..." -ForegroundColor Cyan
    Push-Location $frontendDir
    try {
        npx vue-tsc -b
        if ($LASTEXITCODE -ne 0) {
            throw "vue-tsc 类型检查失败 (exit=$LASTEXITCODE)"
        }
        npx vite build --outDir $tmpOut --emptyOutDir | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "vite build 失败 (exit=$LASTEXITCODE)"
        }
    } finally {
        Pop-Location
    }

    Write-Host "[2/2] 正在比对文件清单与 SHA-256 哈希..." -ForegroundColor Cyan
    function Get-DirHashMap([string]$baseDir) {
        $baseFull = (Resolve-Path $baseDir).Path.TrimEnd('\', '/')
        $map = @{}
        Get-ChildItem -Path $baseFull -Recurse -File | ForEach-Object {
            $rel = $_.FullName.Substring($baseFull.Length + 1).Replace('\', '/')
            $hash = (Get-FileHash -Path $_.FullName -Algorithm SHA256).Hash
            $map[$rel] = $hash
        }
        return $map
    }

    $expected = Get-DirHashMap $tmpOut
    $actual = Get-DirHashMap $distDir

    $diffs = New-Object System.Collections.Generic.List[string]
    foreach ($k in $expected.Keys) {
        if (-not $actual.ContainsKey($k)) {
            $diffs.Add("缺失文件: $k")
        } elseif ($actual[$k] -ne $expected[$k]) {
            $diffs.Add("内容不一致: $k")
        }
    }
    foreach ($k in $actual.Keys) {
        if (-not $expected.ContainsKey($k)) {
            $diffs.Add("多余旧文件: $k")
        }
    }

    if ($diffs.Count -gt 0) {
        Write-Host "frontend/dist 与当前前端源码不一致（共 $($diffs.Count) 处差异）：" -ForegroundColor Red
        $diffs | Select-Object -First 20 | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
        Write-Host "请运行：.\scripts\build-frontend.ps1" -ForegroundColor Yellow
        exit 1
    }

    Write-Host "校验通过：frontend/dist ($($actual.Count) 个文件) 与源码完全一致。" -ForegroundColor Green
} finally {
    if (Test-Path $tmpOut) {
        Remove-Item -Path $tmpOut -Recurse -Force -ErrorAction SilentlyContinue
    }
}
