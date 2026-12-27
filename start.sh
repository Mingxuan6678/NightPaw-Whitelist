#!/usr/bin/env bash
# NPWL Linux 启动脚本
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

HOST="${WSGI_HOST:-127.0.0.1}"
PORT="${WSGI_PORT:-9178}"
THREADS="${WSGI_THREADS:-8}"
DEV=0

usage() {
    cat <<'EOF'
NPWL 启动脚本（Linux）

用法:
  bash start.sh [--bind 127.0.0.1] [--port 9178] [--threads 8]
  bash start.sh --dev

说明:
  - 默认使用 waitress 单进程多线程启动（wsgi.py:application）。
  - --dev 使用 Flask 开发服务器（http://127.0.0.1:5000），只用于本机调试。
  - 默认只监听 127.0.0.1，由 Nginx 反代；确需直连可 --bind 0.0.0.0。
  - 首次启动没有 .env 时会进入 OOBE，终端会打印 OOBE-Token（也在 logs/app.log）。
  - 需要在项目根目录先运行 bash install.sh。
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --bind)
            [ "$#" -ge 2 ] || { echo '--bind 缺少参数' >&2; exit 2; }
            HOST="$2"; shift 2 ;;
        --bind=*) HOST="${1#*=}"; shift ;;
        --port)
            [ "$#" -ge 2 ] || { echo '--port 缺少参数' >&2; exit 2; }
            PORT="$2"; shift 2 ;;
        --port=*) PORT="${1#*=}"; shift ;;
        --threads)
            [ "$#" -ge 2 ] || { echo '--threads 缺少参数' >&2; exit 2; }
            THREADS="$2"; shift 2 ;;
        --threads=*) THREADS="${1#*=}"; shift ;;
        --dev) DEV=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "未知参数：$1" >&2; usage >&2; exit 2 ;;
    esac
done

case "$PORT" in ''|*[!0-9]*) echo "端口必须是 1-65535 的数字：$PORT" >&2; exit 2 ;; esac
if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then echo "端口必须是 1-65535：$PORT" >&2; exit 2; fi
case "$THREADS" in ''|*[!0-9]*) echo "线程数必须是数字：$THREADS" >&2; exit 2 ;; esac
if [ "$THREADS" -lt 1 ] || [ "$THREADS" -gt 128 ]; then echo "线程数应为 1-128：$THREADS" >&2; exit 2; fi

PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
    printf '[ERROR] 还没有安装运行环境：没有找到 %s\n' "$PY" >&2
    printf '请先在项目根目录运行： bash install.sh\n' >&2
    exit 1
fi

if [ "$DEV" -eq 1 ]; then
    printf 'NPWL 开发模式（Flask 开发服务器，仅本机调试）；默认地址 http://127.0.0.1:5000\n'
    printf '生产环境请直接运行 bash start.sh（waitress）并配合 Nginx 反代。\n'
    exec "$PY" -m npwl
fi

export WSGI_HOST="$HOST" WSGI_PORT="$PORT" WSGI_THREADS="$THREADS"
export NPWL_SUPERVISED=1
printf 'NPWL 正在启动（waitress 单进程 / %s 线程）\n' "$THREADS"
printf '  监听：http://%s:%s\n' "$HOST" "$PORT"
if [ "$HOST" = "127.0.0.1" ]; then
    printf '  本机浏览器打开：http://localhost:%s\n' "$PORT"
else
    printf '  浏览器打开：http://%s:%s（注意防火墙/反代安全设置）\n' "$HOST" "$PORT"
fi
if [ ! -f "$ROOT/.env" ]; then
    printf '  未检测到 .env：首次启动会进入 OOBE，请留意下方打印的 OOBE-Token。\n'
fi
printf '  按 Ctrl+C 停止。\n\n'
while true; do
    # 退出码 75：管理员在后台保存 .env 后请求重启，由本脚本拉起新进程。
    # 其它退出码（包括 Ctrl+C 的 130）保持原样退出，避免误重启。
    set +e
    "$PY" "$ROOT/wsgi.py"
    code=$?
    set -e
    if [ "$code" -eq 75 ]; then
        printf '\n检测到 .env 保存后的重启请求，1 秒后重新启动...\n'
        sleep 1
        continue
    fi
    exit "$code"
done
