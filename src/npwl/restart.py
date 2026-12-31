"""由 start.ps1 / start.sh 托管时的进程重启约定。"""

import os
import sys
import threading


def schedule_supervised_restart(delay=2.0):
    """让托管循环重启进程；未由 start 脚本启动时返回 False。

    ``NPWL_SUPERVISED=1`` 表示外层有启动脚本等待本进程退出。
    退出码 75 是双方约定的“配置已更新，请重新拉起我”。
    延迟让当前 HTTP 响应先发完；外部 systemd / waitress 直接启动不会触发。
    """
    if os.environ.get('NPWL_SUPERVISED') != '1':
        return False

    def _leave_for_supervisor():
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(75)

    timer = threading.Timer(delay, _leave_for_supervisor)
    timer.daemon = True
    timer.start()
    return True
