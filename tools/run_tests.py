#!/usr/bin/env python3
"""NPWL 本地 / CI 统一测试入口（只依赖 Python 标准库作为调度器）。

用法：
    python tools/run_tests.py                 # Python 全套 + 两个 Java/Gradle 工程
    python tools/run_tests.py --suite python  # 只跑 Python 测试（Gitee Go / 最小环境）
    python tools/run_tests.py --suite java    # 只构建并测试 Bukkit 插件与 NeoForge Mod

Python 套件会以确定性的测试环境变量启动独立子进程，不会读取或污染开发者的真实账号配置。
"""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JAVA_PROJECTS = (
    ("Bukkit plugin", ROOT / "mc-plugins" / "whitelist"),
    ("NeoForge mod", ROOT / "mc-mods" / "neoforge"),
)


def _configure_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _python_env():
    env = os.environ.copy()
    # 覆盖而不是 setdefault：本地 .env 或 CI Secrets 不应影响测试结果。
    env["ADMIN_USERNAME"] = "Root_01"
    env["ADMIN_PASSWORD"] = "SmokeAdmin-pass-2026"
    env["SECRET_KEY"] = "00" * 32
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run(label, command, *, cwd=ROOT, env=None):
    print(f"\n=== {label} ===", flush=True)
    print("$ " + subprocess.list2cmdline([str(x) for x in command]), flush=True)
    started = time.monotonic()
    try:
        result = subprocess.run([str(x) for x in command], cwd=str(cwd), env=env)
        code = result.returncode
    except FileNotFoundError as exc:
        print(f"ERROR: command not found: {exc}", flush=True)
        code = 127
    except KeyboardInterrupt:
        print("Interrupted.", flush=True)
        code = 130
    elapsed = time.monotonic() - started
    print(f"[{'PASS' if code == 0 else 'FAIL'}] {label} ({elapsed:.1f}s, exit {code})", flush=True)
    return label, code


def run_python_suite():
    env = _python_env()
    results = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        results.append(_run(f"Python unit: {path.relative_to(ROOT).as_posix()}", [sys.executable, path], env=env))
    results.append(_run("Python smoke", [sys.executable, ROOT / "tests" / "smoke_test.py"], env=env))
    results.append(_run("Python security scan", [sys.executable, ROOT / "tools" / "security_scan.py"], env=env))
    return results


def run_java_suite():
    results = []
    env = os.environ.copy()
    for label, project in JAVA_PROJECTS:
        wrapper = project / ("gradlew.bat" if os.name == "nt" else "gradlew")
        if not wrapper.is_file():
            results.append((f"{label} build", 127))
            print(f"\nERROR: Gradle wrapper not found: {wrapper}", flush=True)
            continue
        if os.name != "nt" and not os.access(wrapper, os.X_OK):
            wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        command = [wrapper, "--no-daemon", "--console=plain", "clean", "build"]
        if os.name == "nt":
            command = ["cmd.exe", "/d", "/s", "/c", str(wrapper), "--no-daemon", "--console=plain", "clean", "build"]
        results.append(_run(f"{label} build + tests ({project.relative_to(ROOT).as_posix()})", command, cwd=project, env=env))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="NPWL test runner for local development and CI")
    parser.add_argument("--suite", choices=("all", "python", "java"), default="all",
                        help="which suite to run (default: all)")
    args = parser.parse_args(argv)
    _configure_console()

    print("NPWL test runner", flush=True)
    print(f"root: {ROOT}", flush=True)
    print(f"python: {sys.executable} ({sys.version.split()[0]})", flush=True)
    if args.suite in ("all", "java"):
        print(f"JAVA_HOME: {os.environ.get('JAVA_HOME', '(not set; Gradle uses PATH)')}", flush=True)

    started = time.monotonic()
    results = []
    if args.suite in ("all", "python"):
        results.extend(run_python_suite())
    if args.suite in ("all", "java"):
        results.extend(run_java_suite())

    failed = [(label, code) for label, code in results if code != 0]
    print("\n" + "=" * 72, flush=True)
    print(f"CI summary: {len(results) - len(failed)}/{len(results)} steps passed in {time.monotonic() - started:.1f}s", flush=True)
    for label, code in failed:
        print(f"  FAILED [{code}] {label}", flush=True)
    print("=" * 72, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
