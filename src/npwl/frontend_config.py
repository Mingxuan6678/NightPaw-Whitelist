"""前端配置文件（项目根目录 ``frontend.json``）。

只放和表现有关的东西：站名/描述、Logo、语言、导航栏、入口链接、守则更新日期。
后端开关、密钥、数据库、邮件服务器、反代等仍属于 ``.env``。

读取失败不会让站点崩溃：会回退到内置默认值并记录 warning；字段缺省时逐项回退。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # src/npwl/frontend_config.py -> 项目根
FRONTEND_CONFIG_PATH = PROJECT_ROOT / 'frontend.json'
DEFAULT_RULES_UPDATED = '2026-10-18'
_LANG_RE = re.compile(r'[A-Za-z0-9_-]{2,32}')


class _KeepMissing(dict):
    def __missing__(self, key):
        return '{' + key + '}'


def _builtin_defaults():
    """默认导航/品牌来自 zh-CN 文案包，避免两份默认中文各写各的。"""
    from .i18n import DEFAULT_LANGUAGE, load_locale, t

    info = load_locale(DEFAULT_LANGUAGE)
    links = {
        'site_home': t('links.site_home'),
        'wiki': t('links.wiki'),
        'appeal': t('links.appeal'),
        'community': '',
        'docs': '',
        'support_email': '',
    }
    return {
        'server': {
            'name': info.get('site_name') or 'NPWL',
            'name_en': info.get('site_name_en', ''),
            'description': info.get('site_tagline', ''),
            'logo': '',
            'language': info.get('language') or DEFAULT_LANGUAGE,
        },
        'links': links,
        # 吉祥物是纯可选项：没配置 / 删掉 mascot / image 留空都不显示。
        # 默认不再自动加载欢迎猫，避免服主没填却突然出现一个陌生吉祥物。
        'mascot': {'image': '', 'alt': ''},
        'rules_updated': DEFAULT_RULES_UPDATED,
        'nav': [
            {'label': '首页', 'href': '{site_home}'},
            {'label': '公告', 'href': '{site_home}/announcements.php'},
            {
                'label': '账号管理', 'href': '/',
                'active_on': ['/', '/login', '/register', '/forgot_password',
                              '/find_username', '/complete-signup'],
            },
            {'label': '星光手册', 'href': '{wiki}'},
            {'label': 'LittleSkin', 'href': 'https://littleskin.cn',
             'new_tab': True, 'hide_mobile': True},
        ],
    }


def default_frontend_config():
    """返回一份完整的内置默认前端配置（OOBE 生成新文件时用）。"""
    return _builtin_defaults()


class FrontendConfigError(ValueError):
    """后台编辑 frontend.json 时发现的语法/字段错误。"""


def validate_frontend_text(text):
    """严格校验后台提交的 frontend.json（不允许带 warning 的半坏配置）。

    返回 (原始对象, 规范化后的实际生效配置)。只校验，不写盘。
    """
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FrontendConfigError(
            f'JSON 格式错误：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}'
        ) from exc
    except TypeError as exc:
        raise FrontendConfigError('内容必须是 JSON 文本。') from exc
    if not isinstance(raw, dict):
        raise FrontendConfigError('frontend.json 顶层必须是 JSON 对象（大括号包裹）。')
    defaults = _builtin_defaults()
    warnings = []
    merged = _merge(defaults, raw)
    _normalise(merged, defaults, warnings)
    if warnings:
        raise FrontendConfigError('字段校验失败：' + '；'.join(warnings))
    return raw, _normalise(merged, defaults, [])


def format_frontend_text(text):
    """校验并输出格式统一的 frontend.json 文本（UTF-8，2 空格缩进）。"""
    raw, _normalised = validate_frontend_text(text)
    return json.dumps(raw, ensure_ascii=False, indent=2) + '\n'


def _merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        result = {key: _merge(None, value) if not isinstance(value, dict) else _merge({}, value)
                  for key, value in base.items()}
        for key, value in override.items():
            if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                result[key] = _merge(base[key], value)
            else:
                result[key] = value
        return result
    return override if override is not None else base


def _clean_text(value, fallback=''):
    return value.strip() if isinstance(value, str) else fallback


def _truthy(value):
    return value is True or (isinstance(value, str) and value.strip().lower() in ('1', 'true', 'yes'))


def _normalise(raw, defaults, warnings):
    raw_server = raw.get('server') if isinstance(raw.get('server'), dict) else {}
    server = {}
    for key in ('name', 'name_en', 'description', 'logo'):
        value = raw_server.get(key)
        if not isinstance(value, str):
            if value is not None:
                warnings.append(f'frontend.server.{key} 应为字符串，已使用默认值')
            value = defaults['server'][key]
        server[key] = value.strip() if key != 'description' else value.strip()
    if not server['name']:
        server['name'] = defaults['server']['name']
    language = raw_server.get('language')
    server['language'] = (language.strip() if isinstance(language, str) and _LANG_RE.fullmatch(language.strip())
                          else defaults['server']['language'])

    raw_links = raw.get('links') if isinstance(raw.get('links'), dict) else {}
    links = {}
    for key, default in defaults['links'].items():
        value = raw_links.get(key, default)
        if not isinstance(value, str):
            warnings.append(f'frontend.links.{key} 应为字符串，已使用默认值')
            value = default
        links[key] = value.strip()

    raw_mascot = raw.get('mascot')
    if raw_mascot is None:
        mascot = {'image': '', 'alt': ''}   # "mascot": null / 省略图片 = 不显示吉祥物
    elif isinstance(raw_mascot, str):
        mascot = {'image': raw_mascot.strip(), 'alt': ''}
    elif isinstance(raw_mascot, dict):
        image = raw_mascot.get('image', defaults['mascot']['image'])
        alt = raw_mascot.get('alt', defaults['mascot']['alt'])
        if not isinstance(image, str) or not isinstance(alt, str):
            warnings.append('frontend.mascot.image/alt 应为字符串，已使用默认吉祥物')
            mascot = dict(defaults['mascot'])
        else:
            mascot = {'image': image.strip(), 'alt': alt.strip() if image.strip() else ''}
    else:
        warnings.append('frontend.mascot 应为对象或 null，已使用默认吉祥物')
        mascot = dict(defaults['mascot'])

    rules = raw.get('rules_updated')
    if not isinstance(rules, str) or not rules.strip():
        rules = defaults['rules_updated']
    tokens = dict(links)

    raw_nav = raw.get('nav')
    if raw_nav is None:
        raw_nav = []  # 显式 null 表示不显示导航
    if not isinstance(raw_nav, list):
        warnings.append('frontend.nav 应为数组，已使用默认导航')
        raw_nav = defaults['nav']
    nav = []
    for index, item in enumerate(raw_nav):
        if not isinstance(item, dict):
            warnings.append(f'frontend.nav[{index}] 应为对象，已跳过')
            continue
        label = item.get('label', item.get('lable'))  # 兼容手滑把 label 拼成 lable
        href = item.get('href')
        if not isinstance(label, str) or not label.strip() or not isinstance(href, str) or not href.strip():
            warnings.append(f'frontend.nav[{index}] 缺 label/href，已跳过')
            continue
        try:
            href = href.strip().format_map(_KeepMissing(tokens))
        except (ValueError, IndexError):
            warnings.append(f'frontend.nav[{index}].href 占位符写错，已按原文保留')
        active_on = item.get('active_on')
        if isinstance(active_on, str):
            active_on = [active_on]
        elif not isinstance(active_on, list):
            active_on = []
        nav.append({
            'label': label.strip(),
            'href': href,
            'active_on': [str(x).strip() for x in active_on if str(x).strip()],
            'new_tab': _truthy(item.get('new_tab')),
            'hide_mobile': _truthy(item.get('hide_mobile')),
        })
    if raw_nav and not nav:
        warnings.append('frontend.nav 没有有效条目，已使用默认导航')
        nav = _normalise({'nav': defaults['nav']}, defaults, [])['nav']

    return {
        'server': server,
        'links': links,
        'mascot': mascot,
        'rules_updated': rules.strip(),
        'nav': nav,
    }


def load_frontend_config(path=None):
    """读取并校验 frontend.json；返回 dict（含 ``warnings`` 列表）。"""
    path = Path(path) if path else FRONTEND_CONFIG_PATH
    defaults = _builtin_defaults()
    warnings = []
    raw = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                warnings.append('frontend.json 顶层必须是对象，已使用内置默认配置')
                raw = {}
        except (OSError, ValueError) as exc:
            warnings.append(f'frontend.json 读取失败（{exc}），已使用内置默认配置')
            raw = {}
    merged = _merge(defaults, raw)
    result = _normalise(merged, defaults, warnings)
    result['warnings'] = warnings
    result['path'] = str(path)
    return result


def nav_for_request(nav, path):
    """给每个导航项补上 active；仅用于模板渲染，不修改配置文件。"""
    result = []
    for item in nav:
        entry = dict(item)
        entry['active'] = path in item.get('active_on', []) or path == item['href']
        result.append(entry)
    return result
