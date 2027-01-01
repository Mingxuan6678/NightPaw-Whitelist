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


if __name__ == '__main__':
    unittest.main()
