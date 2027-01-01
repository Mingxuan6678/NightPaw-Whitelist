#Requires -Version 5.1
<#
.SYNOPSIS
    NPWL Windows 一键安装脚本（无需预装 Python）。

.DESCRIPTION
    1. 优先复用本项目已有的可用 .venv；
    2. 其次尝试使用本机已有的 Python 3.10+；
    3. 都没有时，从阿里云镜像下载官方 Python 3.13.7 安装包（校验内置 SHA-256），
       静默安装到项目内 .runtime\python-3.13.7，不修改系统 PATH；
    4. 创建 .venv，从清华 PyPI 镜像安装 requirements.txt（失败自动切换阿里云镜像），
       再以可编辑方式安装本项目。

    不会创建 .env，也不会覆盖已有配置。安装后运行 start.ps1，首次打开网页按 OOBE 向导完成配置。

.PARAMETER KeepDownloads
    保留下载的 Python 安装包（默认安装成功后删除，节省空间）。
#>
[CmdletBinding()]
param(
    [switch]$KeepDownloads
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$RuntimeDir = Join-Path $Root '.runtime'
$DownloadDir = Join-Path $RuntimeDir 'downloads'
$VenvDir = Join-Path $Root '.venv'
$VenvPy = Join-Path $VenvDir 'Scripts\python.exe'

$PipPrimary = 'https://pypi.tuna.tsinghua.edu.cn/simple'
$PipFallback = 'https://mirrors.aliyun.com/pypi/simple/'
$PythonVersion = '3.13.7'
$PythonInstallerName = "python-$PythonVersion-amd64.exe"
$PythonInstallerUrl = "https://mirrors.aliyun.com/python-release/windows/$PythonInstallerName"
# 官方 python-3.13.7-amd64.exe 的 SHA-256（python.org 发布值）
$PythonInstallerSha256 = 'b12e2e82461ac8e51fc43289050bc8eb937a32d84ce4d242e2c88258c37cf2bb'

function Write-Step([string]$Message) {
    Write-Host ''
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "    [OK] $Message" -ForegroundColor Green
}

function Fail([string]$Message) {
    Write-Host ''
    Write-Host "[ERROR] $Message" -ForegroundColor Red
    exit 1
}

function Get-PythonVersion([string]$Exe) {
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe)) { return $null }
    try {
        $raw = & $Exe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $raw) { return $null }
        $text = (($raw | Select-Object -First 1) -as [string]).Trim()
        $parsed = $null
        if ([version]::TryParse($text, [ref]$parsed)) { return $parsed }
    } catch { }
    return $null
}

function Test-PythonUsable([string]$Exe) {
    $ver = Get-PythonVersion $Exe
    return ($null -ne $ver -and $ver -ge [version]'3.10')
}

function Test-PythonHasVenv([string]$Exe) {
    try {
        & $Exe -c "import venv, ensurepip" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-SystemPython {
    # 不能只看 PATH：官方 Python 安装器可能把解释器登记在 py 启动器 / 注册表里，
    # 而 PATH 上只有 Microsoft Store 的占位别名。
    $candidates = New-Object System.Collections.ArrayList

    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source) { [void]$candidates.Add($cmd.Source) }
    }

    $launcher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher -and $launcher.Source) {
        try {
            $lines = & $launcher.Source -0p 2>$null
            foreach ($line in @($lines)) {
                $text = [string]$line
                if ($text -match '([A-Za-z]:\\.*?python\.exe)\s*$') {
                    [void]$candidates.Add($Matches[1])
                }
            }
        } catch { }
    }

    $registryRoots = @(
        'HKCU:\Software\Python\PythonCore',
        'HKLM:\Software\Python\PythonCore',
        'HKLM:\Software\WOW6432Node\Python\PythonCore'
    )
    foreach ($root in $registryRoots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        try {
            $versions = Get-ChildItem -LiteralPath $root -ErrorAction Stop | Sort-Object PSChildName -Descending
            foreach ($version in $versions) {
                $installPath = Join-Path $version.PSPath 'InstallPath'
                $entry = Get-ItemProperty -LiteralPath $installPath -ErrorAction SilentlyContinue
                if (-not $entry) { continue }
                if ($entry.ExecutablePath) {
                    [void]$candidates.Add([string]$entry.ExecutablePath)
                } elseif ($entry.'(default)') {
                    [void]$candidates.Add((Join-Path ([string]$entry.'(default)') 'python.exe'))
                }
            }
        } catch { }
    }

    $seen = @{}
    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        $key = $candidate.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        if ((Test-PythonUsable $candidate) -and (Test-PythonHasVenv $candidate)) {
            return $candidate
        }
    }
    return $null
}

function Download-File([string]$Url, [string]$Destination) {
    $tmp = "$Destination.part"
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination) | Out-Null

    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        Write-Host "    使用 curl 下载：$Url"
        & $curl.Source -fL --retry 3 --retry-delay 2 --connect-timeout 20 --max-time 900 --silent --show-error -o $tmp $Url
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $tmp)) {
            Move-Item -LiteralPath $tmp -Destination $Destination -Force
            return
        }
        Write-Host '    curl 下载失败，尝试 PowerShell 下载...' -ForegroundColor Yellow
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Write-Host "    使用 Invoke-WebRequest 下载：$Url"
        Invoke-WebRequest -Uri $Url -OutFile $tmp -UseBasicParsing -TimeoutSec 600
        if (Test-Path -LiteralPath $tmp) {
            Move-Item -LiteralPath $tmp -Destination $Destination -Force
            return
        }
    } catch {
        Write-Host "    PowerShell 下载失败：$($_.Exception.Message)" -ForegroundColor Yellow
    }
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    Fail "下载失败：$Url`n请确认服务器能访问国内镜像，或手动下载后重试。"
}

function Install-LocalPython {
    $arch = $env:PROCESSOR_ARCHITECTURE
    if ($env:PROCESSOR_ARCHITEW6432) { $arch = $env:PROCESSOR_ARCHITEW6432 }
    if ($arch -notin @('AMD64', 'x86_64')) {
        Fail "自动安装仅支持 64 位 Windows（当前架构：$arch）。请手动安装 Python 3.10+ 后重新运行本脚本。"
    }

    $pythonDir = Join-Path $RuntimeDir "python-$PythonVersion"
    $localPy = Join-Path $pythonDir 'python.exe'
    if (Test-PythonUsable $localPy) {
        Write-Ok "复用项目内置 Python：$localPy"
        return $localPy
    }
    if (Test-Path -LiteralPath $pythonDir) {
        Fail "目录已存在但 Python 不可用：$pythonDir。请先删除该目录后重试。"
    }

    Write-Step "下载 Python $PythonVersion（阿里云镜像）"
    New-Item -ItemType Directory -Force -Path $DownloadDir | Out-Null
    $installer = Join-Path $DownloadDir $PythonInstallerName
    $needDownload = $true
    if (Test-Path -LiteralPath $installer) {
        $existingHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($existingHash -eq $PythonInstallerSha256) {
            Write-Ok '发现已下载且校验通过的安装包，跳过下载'
            $needDownload = $false
        } else {
            Write-Host '    已存在的安装包校验失败，重新下载...' -ForegroundColor Yellow
            Remove-Item -LiteralPath $installer -Force
        }
    }
    if ($needDownload) {
        Write-Host "    $PythonInstallerUrl"
        Download-File -Url $PythonInstallerUrl -Destination $installer
    }

    $hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $PythonInstallerSha256) {
        Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
        Fail "Python 安装包 SHA-256 校验失败，已删除下载文件。请稍后重试。"
    }
    Write-Ok '安装包 SHA-256 校验通过'
    try {
        $sig = Get-AuthenticodeSignature -FilePath $installer
        if ($sig.Status -eq 'Valid') {
            Write-Ok "官方数字签名有效：$($sig.SignerCertificate.Subject)"
        } else {
            Write-Host "    [提示] 签名状态为 $($sig.Status)，继续以已固定的 SHA-256 为准。" -ForegroundColor Yellow
        }
    } catch { }

    Write-Step "静默安装 Python 到项目内目录（不修改系统 PATH）"
    Write-Host "    $pythonDir"
    $logFile = Join-Path $DownloadDir 'python-install.log'
    $argLine = '/quiet InstallAllUsers=0 Include_pip=1 Include_launcher=0 AssociateFiles=0 Shortcuts=0 PrependPath=0 Include_doc=0 Include_test=0 Include_tcltk=0 ' +
               'TargetDir="' + $pythonDir + '" /log "' + $logFile + '"'
    $proc = Start-Process -FilePath $installer -ArgumentList $argLine -Wait -PassThru
    if (($proc.ExitCode -ne 0) -and ($proc.ExitCode -ne 3010)) {
        Fail "Python 安装程序返回错误码 $($proc.ExitCode)。安装日志：$logFile"
    }
    if (-not (Test-PythonUsable $localPy)) {
        if ((Test-Path -LiteralPath $logFile) -and
            ([IO.File]::ReadAllText($logFile) -match 'WixBundleInstalled = 1')) {
            Fail "本机已经安装过 Python $PythonVersion，官方安装程序不会在另一个目录重复安装同一版本，因此本次没有写入 $pythonDir。请先在终端运行 py -0p 查看已有解释器，或卸载原有 Python $PythonVersion 后重试。安装日志：$logFile"
        }
        Fail "Python 安装未完成：没有找到可用的 $localPy。安装日志：$logFile"
    }
    if (-not $KeepDownloads) { Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue }
    Write-Ok "Python $PythonVersion 已安装到 $pythonDir"
    return $localPy
}

function Invoke-PipWithMirror([string]$Index, [string[]]$PipArgs) {
    $installArgs = @('install', '--index-url', $Index, '--timeout', '60', '--retries', '3') +
                   @($PipArgs | Select-Object -Skip 1)
    & $VenvPy -m pip --isolated --disable-pip-version-check --no-input @installArgs | Out-Host
    return $LASTEXITCODE
}

try {
    Write-Host ''
    Write-Host 'NPWL Windows 安装程序' -ForegroundColor Cyan
    Write-Host "项目目录：$Root"
    Write-Host '所有下载均使用国内镜像（阿里云 / 清华 TUNA）。'

    # frontend.json 是 OOBE 首次运行时根据模板生成的，全新 clone 中只有模板文件。
    foreach ($required in @('requirements.txt', 'pyproject.toml', 'frontend.example.json', 'src\npwl\app.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root $required))) {
            Fail "没有找到 $required。请在完整项目根目录运行本脚本。"
        }
    }

    $venvReady = $false
    if (Test-Path -LiteralPath $VenvPy) {
        if (-not (Test-PythonUsable $VenvPy)) {
            Fail "已存在 .venv，但其中的 Python 不是 3.10+ 或已损坏。请备份需要的内容后删除 .venv 再重试。"
        }
        $venvReady = $true
        Write-Ok "复用已有虚拟环境：$VenvDir"
    } elseif (Test-Path -LiteralPath $VenvDir) {
        Fail "存在 .venv 目录但缺少 Scripts\python.exe。请删除该目录后重试。"
    }

    if (-not $venvReady) {
        $basePython = Find-SystemPython

        if ($basePython) {
            Write-Step "使用系统 Python 创建虚拟环境"
            Write-Host "    $basePython"
            & $basePython -m venv $VenvDir
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPy)) {
                Write-Host '    系统 Python 创建 venv 失败，改用项目内置 Python。' -ForegroundColor Yellow
                if (Test-Path -LiteralPath $VenvDir) { Remove-Item -LiteralPath $VenvDir -Recurse -Force }
                $basePython = $null
            } else {
                $venvReady = $true
            }
        }

        if (-not $venvReady) {
            $basePython = Install-LocalPython
            Write-Step "创建虚拟环境 .venv"
            & $basePython -m venv $VenvDir
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPy)) {
                Fail "创建虚拟环境失败：$VenvDir"
            }
            $venvReady = $true
        }
    }

    if (-not (Test-Path -LiteralPath $VenvPy)) { Fail "找不到虚拟环境 Python：$VenvPy" }
    & $VenvPy -m pip --version | Out-Null
    if ($LASTEXITCODE -ne 0) {
        & $VenvPy -m ensurepip --default-pip
        if ($LASTEXITCODE -ne 0) { Fail '虚拟环境里没有 pip，且 ensurepip 失败。' }
    }
    Write-Ok "虚拟环境 Python：$((Get-PythonVersion $VenvPy))"

    Write-Step '从国内 PyPI 镜像安装依赖'
    $usedIndex = $null
    foreach ($index in @($PipPrimary, $PipFallback)) {
        Write-Host "    镜像：$index"
        $code = Invoke-PipWithMirror -Index $index -PipArgs @('install', '-r', (Join-Path $Root 'requirements.txt'))
        if ($code -eq 0) { $usedIndex = $index; break }
        Write-Host "    此镜像安装失败（退出码 $code），尝试备用国内镜像..." -ForegroundColor Yellow
    }
    if (-not $usedIndex) { Fail '依赖安装失败：清华与阿里云 PyPI 镜像均未成功。请检查网络、代理或磁盘空间。' }
    Write-Ok 'requirements.txt 安装完成'

    Write-Step '以可编辑方式安装当前项目'
    $code = Invoke-PipWithMirror -Index $usedIndex -PipArgs @('install', '--no-deps', '--editable', $Root)
    if ($code -ne 0) { Fail '安装当前项目失败（pip install -e .）。' }
    Write-Ok 'npwl 包可导入'

    # 把选中的国内镜像写入 .venv 的 pip 配置，之后手工 pip install 也默认走国内源。
    & $VenvPy -m pip config --site set global.index-url $usedIndex | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host '    [提示] 未能写入 .venv 的 pip 持久配置，但本次安装已完成。' -ForegroundColor Yellow }

    & $VenvPy -c "import flask, flask_sqlalchemy, flask_wtf, flask_admin, waitress, requests, dotenv, sqlalchemy, npwl; print('imports ok, npwl=' + npwl.__version__)"
    if ($LASTEXITCODE -ne 0) { Fail '依赖导入验证失败，请查看上方错误。' }
    & $VenvPy -m pip check
    if ($LASTEXITCODE -ne 0) { Write-Host '    [提示] pip check 报告了依赖冲突，请检查；若为新环境请联系维护者。' -ForegroundColor Yellow }

    if (-not $KeepDownloads -and (Test-Path -LiteralPath $DownloadDir)) {
        Remove-Item -LiteralPath $DownloadDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    Write-Host ''
    Write-Host '==============================================================' -ForegroundColor Green
    Write-Host '  NPWL 安装完成' -ForegroundColor Green
    Write-Host '==============================================================' -ForegroundColor Green
    Write-Host ''
    Write-Host "下一步（在项目根目录执行）：" -ForegroundColor Cyan
    Write-Host '  powershell -ExecutionPolicy Bypass -File .\start.ps1'
    Write-Host ''
    Write-Host '然后浏览器打开：http://localhost:9178'
    Write-Host '首次启动没有 .env 时会进入 OOBE；控制台会打印 OOBE-Token（也在 logs\app.log 里）。'
    Write-Host 'OOBE 会引导你写 .env、frontend.json 并配置管理员/邮箱/验证。'
    Write-Host ''
    Write-Host '如果 PowerShell 提示脚本被禁止执行，用上面带 -ExecutionPolicy Bypass 的完整命令即可。'
    exit 0
} catch {
    Write-Host ''
    Write-Host "[ERROR] 安装中断：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
