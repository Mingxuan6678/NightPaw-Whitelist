"""管理员修改根目录 ``.env`` 时的安全读写工具。

这里不负责把新值热加载进进程；大多数配置是启动时读取的，保存后需要重启。
敏感值在网页中显示成掩码，提交时如果仍是掩码就保留原值，避免"点一次保存就把密钥清空"。
"""

from __future__ import annotations

import io
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime
from pathlib import Path

from dotenv import dotenv_values

MASK_VALUE = '********'
MAX_ENV_BYTES = 512 * 1024

# 这些键已经迁移到 frontend.json；在 .env 里继续写只会造成两个来源互相打架。
DEPRECATED_FRONTEND_ENV_KEYS = frozenset({
    'SITE_NAME', 'SITE_NAME_EN', 'SITE_TAGLINE', 'SITE_LOGO', 'SITE_LANGUAGE',
    'COMMUNITY_URL', 'DOCS_URL', 'SUPPORT_EMAIL', 'APPEAL_URL',
    'SITE_HOME_URL', 'WIKI_URL', 'RULES_UPDATED',
})

# 这些键不把明文送回浏览器；后台只显示「已设置」（或空值）。
_SENSITIVE_KEY = re.compile(
    r'(?:^|_)(?:SECRET|SECRET_KEY|PASSWORD|PASSWD|TOKEN|PRIVATE|CREDENTIAL|API_KEY|'
    r'ACCESS_KEY|DATABASE_URL)(?:$|_)',
    re.IGNORECASE,
)

# 允许注释行和普通 KEY=VALUE（也兼容 dotenv 的 export 前缀）。
_ENV_LINE = re.compile(r'^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.*)$')


class EnvEditError(ValueError):
    """用户提交的 .env 文本不合法；消息可直接显示在后台表单上。"""


def is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key or ''))


def normalize_newlines(text: str) -> str:
    return (text or '').replace('\r\n', '\n').replace('\r', '\n')


def _raw_values(text: str) -> dict[str, str]:
    """取每一行等号右边的原始文本（保留引号/行尾注释）。重复键以最后一行为准。"""
    values: dict[str, str] = {}
    for line in normalize_newlines(text).split('\n'):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = _ENV_LINE.match(line)
        if match:
            values[match.group(2)] = match.group(4)
    return values


def mask_env_text(text: str) -> str:
    """返回可安全放进后台 textarea 的文本：敏感项有值时只显示掩码。"""
    out = []
    for line in normalize_newlines(text).split('\n'):
        if not line.strip() or line.lstrip().startswith('#'):
            out.append(line)
            continue
        match = _ENV_LINE.match(line)
        if not match:
            out.append(line)
            continue
        key, raw = match.group(2), match.group(4)
        if is_sensitive_key(key) and raw.strip():
            out.append(f'{match.group(1)}{key}{match.group(3)}{MASK_VALUE}')
        else:
            out.append(line)
    return '\n'.join(out)


def merge_env_submission(original: str, submitted: str) -> str:
    """把后台提交的文本合并成最终写入的 .env 内容。

    - ``********`` 只对原本存在且敏感的键生效：还原该键原始值（值里可以有空格/引号）；
    - 其它内容（包括注释、空行和自定义键）按用户提交保留；
    - 基本语法不合法会抛 EnvEditError，不写盘。
    """
    submitted = normalize_newlines(submitted)
    original = normalize_newlines(original)
    if '\x00' in submitted:
        raise EnvEditError('.env 内容不能包含 NUL 字符。')
    if len(submitted.encode('utf-8')) > MAX_ENV_BYTES:
        raise EnvEditError('内容过大（超过 512 KB）。')

    old_raw = _raw_values(original)
    out = []
    has_key = False
    for number, line in enumerate(submitted.split('\n'), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            out.append(line)
            continue
        match = _ENV_LINE.match(line)
        if not match:
            raise EnvEditError(
                f'第 {number} 行格式不正确。每行应为 KEY=VALUE 或 # 注释，KEY 只能包含字母、数字和下划线。'
            )
        prefix, key, sep, raw = match.groups()
        if key.upper() in DEPRECATED_FRONTEND_ENV_KEYS:
            raise EnvEditError(
                f'第 {number} 行 {key} 属于前端设置，不再从 .env 读取；'
                f'请删除这一行，并到「FRONTEND 设置」的 frontend.json 里修改。'
            )
        if is_sensitive_key(key) and raw.strip() == MASK_VALUE:
            if key in old_raw:
                raw = old_raw[key]
            else:
                raise EnvEditError(f'第 {number} 行 {key} 是新键，不能用掩码 ******** 作为真实值。')
        has_key = True
        out.append(f'{prefix}{key}{sep}{raw}')

    if not has_key:
        raise EnvEditError('.env 至少要保留一个 KEY=VALUE，不能保存为空文件。')
    result = '\n'.join(out)
    if not result.endswith('\n'):
        result += '\n'
    return result


def deprecated_frontend_keys(text: str) -> list[str]:
    """返回现有 .env 里残留的旧前端键名，用于后台提示。"""
    found = set()
    for line in normalize_newlines(text).split('\n'):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = _ENV_LINE.match(line)
        if match and match.group(2).upper() in DEPRECATED_FRONTEND_ENV_KEYS:
            found.add(match.group(2))
    return sorted(found, key=str.upper)


def parse_values(text: str) -> dict[str, str]:
    """用 dotenv 的解析规则比较配置值；仅用于提示和判断是否需要重启。"""
    if not (text or '').strip():
        return {}
    parsed = dotenv_values(stream=io.StringIO(normalize_newlines(text)), interpolate=False, verbose=False)
    return {k: ('' if v is None else str(v)) for k, v in parsed.items()}


def changed_keys(original: str, updated: str) -> list[str]:
    """返回值发生变化的键名（只看语义值，注释/换行变化不算）。"""
    before, after = parse_values(original), parse_values(updated)
    return sorted(
        key for key in set(before) | set(after)
        if before.get(key) != after.get(key)
    )


def read_env_file(path: str | os.PathLike) -> str:
    path = Path(path)
    if not path.exists():
        return ''
    try:
        return path.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as exc:
        raise EnvEditError('现有 .env 不是 UTF-8 文本，无法在后台编辑。') from exc


def write_env_file(path: str | os.PathLike, text: str) -> None:
    """原子替换 .env，保留原文件权限；新文件在 POSIX 下为 0600。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o600

    fd, tmp_name = tempfile.mkstemp(prefix='.env.tmp-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def backup_file(path: str | os.PathLike, backup_dir: str | os.PathLike,
                prefix: str | None = None, keep: int = 5) -> Path | None:
    """保存旧配置的一份 0600 备份到 instance 下，并只保留最近 keep 份。"""
    path, backup_dir = Path(path), Path(backup_dir)
    if not path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    prefix = prefix or path.name
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    destination = backup_dir / f'{prefix}.{stamp}.bak'
    shutil.copy2(path, destination)
    try:
        os.chmod(backup_dir, 0o700)
        os.chmod(destination, 0o600)
    except OSError:
        pass
    backups = sorted(backup_dir.glob(f'{prefix}.*.bak'))
    for old in backups[:-max(1, int(keep))]:
        try:
            old.unlink()
        except OSError:
            pass
    return destination


def backup_env_file(path: str | os.PathLike, backup_dir: str | os.PathLike, keep: int = 5) -> Path | None:
    """保存旧 .env 的一份 0600 备份到 instance 下。"""
    return backup_file(path, backup_dir, prefix='.env', keep=keep)
