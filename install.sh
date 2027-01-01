#!/usr/bin/env bash
# NPWL Linux 一键安装脚本（无需预装 Python）
# 用法：bash install.sh [--keep-downloads]
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

RUNTIME="$ROOT/.runtime"
DOWNLOAD_DIR="$RUNTIME/downloads"
VENV_DIR="$ROOT/.venv"
VENV_PY="$VENV_DIR/bin/python"

PIP_PRIMARY="${NPWL_PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
PIP_FALLBACK="${NPWL_PIP_FALLBACK_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}"

# 固定版本，避免 latest 漂移；两个包都来自清华 TUNA 镜像，Base 环境为 Python 3.13。
MINICONDA_VERSION="py313_26.9.4-1"
MINICONDA_FILENAME=""
MINICONDA_INSTALLER=""
KEEP_DOWNLOADS=0

info() { printf '\n==> %s\n' "$*"; }
ok() { printf '    [OK] %s\n' "$*"; }
warn() { printf '    [WARN] %s\n' "$*" >&2; }
fail() { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
NPWL Linux 安装脚本

用法:
  bash install.sh [--keep-downloads]

说明:
  - 不需要 root，不需要预装 Python；全部安装到项目内的 .runtime/ 和 .venv/。
  - 优先复用已有 .venv / 本机 Python 3.10+；没有时从清华镜像下载 Miniconda (Python 3.13)。
  - Python 依赖使用清华 PyPI 镜像，失败自动切换阿里云镜像。
  - 不会创建或覆盖 .env；安装后运行 bash start.sh，在网页 OOBE 完成配置。

环境变量（可选）:
  NPWL_PIP_INDEX_URL / NPWL_PIP_FALLBACK_INDEX_URL  自定义国内 PyPI 镜像
EOF
}

for arg in "$@"; do
    case "$arg" in
        --keep-downloads) KEEP_DOWNLOADS=1 ;;
        -h|--help) usage; exit 0 ;;
        *) printf '未知参数：%s\n' "$arg" >&2; usage >&2; exit 2 ;;
    esac
done

need_cmd() { command -v "$1" >/dev/null 2>&1; }

download_file() {
    local url="$1" dest="$2" tmp="$2.part"
    rm -f -- "$tmp"
    mkdir -p -- "$(dirname -- "$dest")"
    if need_cmd curl; then
        printf '    使用 curl 下载：%s\n' "$url"
        if curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 --max-time 1800 --silent --show-error -o "$tmp" "$url"; then
            mv -f -- "$tmp" "$dest"
            return 0
        fi
        rm -f -- "$tmp"
    fi
    if need_cmd wget; then
        printf '    使用 wget 下载：%s\n' "$url"
        if wget -q --timeout=30 --tries=3 -O "$tmp" "$url"; then
            mv -f -- "$tmp" "$dest"
            return 0
        fi
        rm -f -- "$tmp"
    fi
    if need_cmd busybox; then
        printf '    使用 busybox wget 下载：%s\n' "$url"
        if busybox wget -q -T 30 -O "$tmp" "$url"; then
            mv -f -- "$tmp" "$dest"
            return 0
        fi
        rm -f -- "$tmp"
    fi
    fail "下载失败：$url
请确认服务器能访问清华/阿里云镜像，并安装 curl 或 wget 后重试。"
}

python_version_ok() {
    local exe="$1"
    [ -x "$exe" ] || return 1
    "$exe" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1
}

python_has_venv() {
    "$1" -c 'import venv, ensurepip' >/dev/null 2>&1
}

find_system_python() {
    local name path
    for name in python3.13 python3.12 python3.11 python3.10 python3 python; do
        path="$(command -v "$name" 2>/dev/null || true)"
        [ -n "$path" ] || continue
        if python_version_ok "$path" && python_has_venv "$path"; then
            printf '%s' "$path"
            return 0
        fi
    done
    return 1
}

install_managed_python() {
    local machine arch installer url size
    machine="$(uname -s)"
    if [ "$machine" != "Linux" ]; then
        fail "本脚本只支持 Linux（当前：$machine）。Windows 请运行 install.ps1。"
    fi
    case "$(uname -m)" in
        x86_64|amd64) arch="x86_64" ;;
        aarch64|arm64) arch="aarch64" ;;
        *) fail "暂不支持当前 CPU 架构：$(uname -m)。仅提供 Linux x86_64 / aarch64 安装包。" ;;
    esac

    local miniconda_dir="$RUNTIME/miniconda"
    if python_version_ok "$miniconda_dir/bin/python"; then
        ok "复用项目内置 Python：$miniconda_dir/bin/python"
        MANAGED_PYTHON="$miniconda_dir/bin/python"
        return 0
    fi
    if [ -e "$miniconda_dir" ] && [ ! -x "$miniconda_dir/bin/python" ]; then
        warn "发现不完整的 $miniconda_dir，清理后重新安装"
        rm -rf -- "$miniconda_dir"
    fi

    MINICONDA_FILENAME="Miniconda3-${MINICONDA_VERSION}-Linux-${arch}.sh"
    MINICONDA_INSTALLER="$DOWNLOAD_DIR/$MINICONDA_FILENAME"
    url="https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/${MINICONDA_FILENAME}"

    info "下载 Python 3.13 运行环境（清华 TUNA 镜像，约 200 MB）"
    printf '    %s\n' "$url"
    if [ ! -s "$MINICONDA_INSTALLER" ]; then
        download_file "$url" "$MINICONDA_INSTALLER"
    else
        ok "复用已下载的 Miniconda 安装包"
    fi
    size="$(wc -c < "$MINICONDA_INSTALLER" | tr -d '[:space:]')"
    if [ "${size:-0}" -lt 50000000 ]; then
        rm -f -- "$MINICONDA_INSTALLER"
        fail "Miniconda 安装包太小（$size 字节），疑似下载不完整。请重试。"
    fi

    info "安装 Miniconda 到项目内目录（不修改系统 Python / 不写 shell 配置）"
    rm -rf -- "$miniconda_dir"
    if ! bash "$MINICONDA_INSTALLER" -b -p "$miniconda_dir"; then
        rm -rf -- "$miniconda_dir"
        fail "Miniconda 安装失败。请检查磁盘空间和上方输出。"
    fi
    [ -x "$miniconda_dir/bin/python" ] || fail "Miniconda 安装后没有找到 $miniconda_dir/bin/python"
    python_version_ok "$miniconda_dir/bin/python" || fail "项目内置 Python 版本低于 3.10。"
    MANAGED_PYTHON="$miniconda_dir/bin/python"
    ok "Python 已安装：$("$MANAGED_PYTHON" --version 2>&1)"
}

run_pip() {
    local index="$1" subcommand="$2"; shift 2
    "$VENV_PY" -m pip --isolated --disable-pip-version-check --no-input "$subcommand" \
        --index-url "$index" --timeout 60 --retries 3 "$@"
}

printf '\nNPWL Linux 安装程序\n'
printf '项目目录：%s\n' "$ROOT"
printf '所有下载均使用国内镜像（清华 TUNA / 阿里云）。\n'

# frontend.json 由 OOBE 首次运行时根据模板生成，全新 clone 中只有模板文件。
for required in requirements.txt pyproject.toml frontend.example.json src/npwl/app.py; do
    [ -f "$ROOT/$required" ] || fail "没有找到 $required。请在完整项目根目录运行本脚本。"
done
[ -w "$ROOT" ] || fail "当前用户对项目目录没有写权限：$ROOT"

VENV_READY=0
if [ -x "$VENV_PY" ]; then
    python_version_ok "$VENV_PY" || fail "已存在 .venv，但其中的 Python 不是 3.10+ 或已损坏。请备份后删除 .venv 再重试。"
    VENV_READY=1
    ok "复用已有虚拟环境：$VENV_DIR"
elif [ -e "$VENV_DIR" ]; then
    fail "存在 .venv 目录但缺少 bin/python。请删除该目录后重试。"
fi

if [ "$VENV_READY" -eq 0 ]; then
    BASE_PYTHON="$(find_system_python || true)"
    if [ -n "$BASE_PYTHON" ]; then
        info "使用系统 Python 创建虚拟环境"
        printf '    %s (%s)\n' "$BASE_PYTHON" "$("$BASE_PYTHON" --version 2>&1)"
        if ! "$BASE_PYTHON" -m venv "$VENV_DIR"; then
            warn "系统 Python 创建虚拟环境失败，改用项目内置 Python"
            rm -rf -- "$VENV_DIR"
            BASE_PYTHON=""
        fi
    fi
    if [ -z "${BASE_PYTHON:-}" ]; then
        MANAGED_PYTHON=""
        install_managed_python
        BASE_PYTHON="$MANAGED_PYTHON"
        info "创建虚拟环境 .venv"
        if ! "$BASE_PYTHON" -m venv "$VENV_DIR"; then
            fail "创建虚拟环境失败：$VENV_DIR"
        fi
    fi
fi

[ -x "$VENV_PY" ] || fail "找不到虚拟环境 Python：$VENV_PY"
if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
    "$VENV_PY" -m ensurepip --default-pip >/dev/null 2>&1 || fail "虚拟环境里没有 pip，且 ensurepip 失败。"
fi
ok "虚拟环境 Python：$("$VENV_PY" --version 2>&1)"

info "从国内 PyPI 镜像安装依赖"
USED_INDEX=""
for index in "$PIP_PRIMARY" "$PIP_FALLBACK"; do
    printf '    镜像：%s\n' "$index"
    if run_pip "$index" install -r "$ROOT/requirements.txt"; then
        USED_INDEX="$index"
        break
    fi
    warn "此镜像安装失败，尝试备用国内镜像..."
done
[ -n "$USED_INDEX" ] || fail "依赖安装失败：清华与阿里云 PyPI 镜像均未成功。请检查网络、代理或磁盘空间。"
ok "requirements.txt 安装完成"

info "以可编辑方式安装当前项目"
if ! run_pip "$USED_INDEX" install --no-deps --editable "$ROOT"; then
    fail "安装当前项目失败（pip install -e .）。"
fi
ok "npwl 包可导入"

if "$VENV_PY" -m pip config --site set global.index-url "$USED_INDEX" >/dev/null 2>&1; then
    ok "已把国内 PyPI 镜像写入 .venv 的 pip 配置"
else
    warn "未能写入 .venv 的 pip 持久配置，但本次安装已完成"
fi

if ! "$VENV_PY" -c "import flask, flask_sqlalchemy, flask_wtf, flask_admin, waitress, requests, dotenv, sqlalchemy, npwl; print('imports ok, npwl=' + npwl.__version__)"; then
    fail "依赖导入验证失败，请查看上方错误。"
fi
if ! "$VENV_PY" -m pip check; then
    warn "pip check 报告了依赖冲突，请检查；若为新环境请联系维护者。"
fi

if [ "$KEEP_DOWNLOADS" -eq 0 ] && [ -d "$DOWNLOAD_DIR" ]; then
    rm -rf -- "$DOWNLOAD_DIR"
fi

printf '\n==============================================================\n'
printf '  NPWL 安装完成\n'
printf '==============================================================\n\n'
printf '下一步（在项目根目录执行）：\n'
printf '  bash start.sh\n\n'
printf '然后浏览器打开：http://localhost:9178\n'
printf '首次启动没有 .env 时会进入 OOBE；终端会打印 OOBE-Token（也在 logs/app.log 里）。\n'
printf 'OOBE 会引导你写 .env、frontend.json 并配置管理员/邮箱/验证。\n'
printf '如果 9178 被占用：bash start.sh --port 9180；公网访问请让 Nginx 反代 127.0.0.1:9178。\n\n'
