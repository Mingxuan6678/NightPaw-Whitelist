"""安装脚本的前置文件检查必须适用于全新 clone。

frontend.json 是 OOBE 运行时根据 frontend.example.json 生成的，不入库；
安装脚本如果把它列为必需文件，全新 clone 会在安装第一步就被拒绝。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallPrereqTests(unittest.TestCase):
    def _assert_requirements_work_on_fresh_clone(self, required):
        self.assertIn('frontend.example.json', required)
        self.assertNotIn('frontend.json', required)
        for relative in required:
            self.assertTrue(
                (ROOT / relative.replace('\\', '/')).is_file(),
                f'安装脚本要求的前置文件未入库：{relative}',
            )

    def test_windows_install_checks_tracked_template(self):
        text = (ROOT / 'install.ps1').read_text(encoding='utf-8')
        match = re.search(r'foreach \(\$required in @\(([^)]+)\)\)', text)
        self.assertIsNotNone(match, '找不到 install.ps1 的前置文件检查')
        required = re.findall(r"'([^']+)'", match.group(1))
        self._assert_requirements_work_on_fresh_clone(required)

    def test_linux_install_checks_tracked_template(self):
        text = (ROOT / 'install.sh').read_text(encoding='utf-8')
        match = re.search(r'^for required in (.+); do$', text, re.MULTILINE)
        self.assertIsNotNone(match, '找不到 install.sh 的前置文件检查')
        required = match.group(1).split()
        self._assert_requirements_work_on_fresh_clone(required)

    def test_windows_install_finds_python_registered_outside_path(self):
        # 官方 Python 安装器会按版本登记为 per-user bundle：同一版本已在别处安装时，
        # 再次指定 TargetDir 静默运行只会返回 0 而不复制文件。因此下载安装器前
        # 必须先通过 py 启动器和注册表查找已有解释器，不能只扫描 PATH。
        raw = (ROOT / 'install.ps1').read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'), 'install.ps1 需要 UTF-8 BOM 供 Windows PowerShell 5.1 读取')
        text = raw.decode('utf-8-sig')
        self.assertIn('$basePython = Find-SystemPython', text)
        self.assertIn('& $launcher.Source -0p', text)
        self.assertIn(r'HKCU:\Software\Python\PythonCore', text)
        self.assertIn('WixBundleInstalled = 1', text)


if __name__ == '__main__':
    unittest.main()
