"""轻量的 JSON 文案包。

默认读取项目根目录的 ``locales/zh-CN.json``。frontend.json 的 ``server.language`` 可以换成
``locales/<值>.json``；自定义文件只需写想改的 key，缺的会回退到 zh-CN。

站名等展示信息由 ``frontend.json`` 的 server 区提供，app.py 会把它们作为 overrides 传入；
``t()`` 会在格式化时自动带上这些品牌变量。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

DEFAULT_LANGUAGE = 'zh-CN'
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # src/npwl/i18n.py -> 项目根
LOCALES_DIR = PROJECT_ROOT / 'locales'

_flat: dict[str, str] = {}
_language = DEFAULT_LANGUAGE
_locale_file = ''


def _flatten(value, prefix=''):
    result = {}
    if isinstance(value, dict):
        for key, child in value.items():
            name = f'{prefix}.{key}' if prefix else str(key)
            result.update(_flatten(child, name))
    elif isinstance(value, list):
        # 列表保持为 JSON 文本，便于高级文案放多行条目；t() 按字符串返回。
        result[prefix] = '\n'.join(str(x) for x in value)
    else:
        result[prefix] = '' if value is None else str(value)
    return result


def _read_json(path):
    with open(path, 'r', encoding='utf-8') as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError('语言文件顶层必须是对象')
    return _flatten(data)


def _read_locale_file(path):
    try:
        return _read_json(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, json.JSONDecodeError):
        # 自定义语言文件写坏了不能把整个站点拖垮：回退到基础语言文件。
        return {}


def load_locale(language=None, directory=None, overrides=None):
    """加载文案包，合并默认语言和语言覆盖，再叠加代码传入的 overrides。

    返回界面需要的品牌信息。未知/非法的语言名直接回退到 zh-CN。
    """
    global _flat, _language, _locale_file
    directory = Path(directory) if directory else LOCALES_DIR
    default_path = directory / f'{DEFAULT_LANGUAGE}.json'
    base = _read_locale_file(default_path)

    requested = (language or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{2,32}', requested or ''):
        requested = DEFAULT_LANGUAGE
    selected_path = directory / f'{requested}.json'
    locale_overrides = _read_locale_file(selected_path) if requested != DEFAULT_LANGUAGE else {}

    merged = dict(base)
    merged.update(locale_overrides)
    for key, value in (overrides or {}).items():
        if key == 'brand.name' and not str(value).strip():
            continue  # 站名不能为空；其他字段（英文名/标语）允许空字符串隐藏
        merged[key] = str(value).strip()

    _flat = merged
    _language = requested
    _locale_file = str(selected_path) if locale_overrides else str(default_path)
    return {
        'language': _language,
        'locale_file': _locale_file,
        'site_name': merged.get('brand.name', 'NPWL'),
        'site_name_en': merged.get('brand.name_en', ''),
        'site_tagline': merged.get('brand.tagline', ''),
    }


class _Fallback(dict):
    def __missing__(self, key):
        return '{' + key + '}'


def t(key, **kwargs):
    """取一条文案并格式化 ``{site_name}`` / ``{brand_en}`` 等占位符。"""
    if not _flat:
        load_locale()
    value = _flat.get(key)
    if value is None:
        return key
    variables = {
        'site_name': _flat.get('brand.name', ''),
        'site_name_en': _flat.get('brand.name_en', ''),
        'brand_en': _flat.get('brand.name_en', ''),
        'tagline': _flat.get('brand.tagline', ''),
    }
    for name, key in (
        ('network', 'brand.network_name'),
        ('signature', 'brand.signature'),
        ('starlight', 'brand.starlight_name'),
    ):
        raw = _flat.get(key, '')
        variables[name] = raw.format_map(_Fallback(variables)).strip() if raw else ''
    variables.update(kwargs)
    if '{' in value:
        try:
            return value.format_map(_Fallback(variables))
        except (IndexError, ValueError):
            return value
    return value


def current_language():
    return _language


def available_languages(directory=None):
    """列出 locales/ 下可直接使用的语言文件，供 OOBE 下拉选择。"""
    directory = Path(directory) if directory else LOCALES_DIR
    result = []
    for path in sorted(directory.glob('*.json')):
        code = path.stem
        if not re.fullmatch(r'[A-Za-z0-9_-]{2,32}', code):
            continue
        name = code
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            name = str((data.get('meta') or {}).get('language_name') or code)
        except (OSError, ValueError, AttributeError):
            pass
        result.append((code, name))
    return result
