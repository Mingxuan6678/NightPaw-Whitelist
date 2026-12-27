#Requires -Version 5.1
<#
.SYNOPSIS
    启动 NPWL（Windows）。

.DESCRIPTION
    默认通过 WSGI 文件 wsgi.py 以 waitress 单进程多线程启动（仅监听 127.0.0.1:9178）。
    加 -Dev 使用 Flask 开发服务器（默认 http://127.0.0.1:5000），仅供本机调试。
    首次启动没有 .env 时会进入 OOBE，终端会打印 OOBE-Token。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\start.ps1
    .\start.ps1 -Port 9180
    .\start.ps1 -BindAddress 0.0.0.0 -Port 9178 -Threads 8
    .\start.ps1 -Dev
#>
[CmdletBinding()]
param(
    [string]$BindAddress = '127.0.0.1',
    [ValidateRange(1, 65535)]
    [int]$Port = 9178,
    [ValidateRange(1, 128)]
    [int]$Threads = 8,
    [switch]$Dev
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$VenvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $VenvPy)) {
    Write-Host '[ERROR] 还没有安装运行环境：没有找到 .venv\Scripts\python.exe' -ForegroundColor Red
    Write-Host '请先在项目根目录运行： powershell -ExecutionPolicy Bypass -File .\install.ps1'
    exit 1
}

if ($Dev) {
    Write-Host 'NPWL 开发模式（Flask 开发服务器，仅本机调试）；默认地址 http://127.0.0.1:5000' -ForegroundColor Cyan
    Write-Host '生产环境请直接运行 start.ps1（waitress）并配合 Nginx 反代。' -ForegroundColor Yellow
    & $VenvPy -m npwl
    exit $LASTEXITCODE
}

$env:WSGI_HOST = $BindAddress
$env:WSGI_PORT = [string]$Port
$env:WSGI_THREADS = [string]$Threads
$env:NPWL_SUPERVISED = '1'

Write-Host "NPWL 正在启动（waitress 单进程 / $Threads 线程）" -ForegroundColor Cyan
Write-Host "  监听：http://${BindAddress}:${Port}"
if ($BindAddress -eq '127.0.0.1') {
    Write-Host "  本机浏览器打开：http://localhost:${Port}"
} else {
    Write-Host "  浏览器打开：http://${BindAddress}:${Port}（注意防火墙/反代安全设置）"
}
if (-not (Test-Path -LiteralPath (Join-Path $Root '.env'))) {
    Write-Host '  未检测到 .env：首次启动会进入 OOBE，请留意下方打印的 OOBE-Token。' -ForegroundColor Yellow
}
Write-Host '  按 Ctrl+C 停止。' -ForegroundColor DarkGray
Write-Host ''

while ($true) {
    & $VenvPy (Join-Path $Root 'wsgi.py')
    $exitCode = $LASTEXITCODE
    if ($exitCode -eq 75) {
        Write-Host ''
        Write-Host '检测到 .env 保存后的重启请求，1 秒后重新启动...' -ForegroundColor Cyan
        Start-Sleep -Seconds 1
        continue
    }
    exit $exitCode
}
