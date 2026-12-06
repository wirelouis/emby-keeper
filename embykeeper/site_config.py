"""Scoped editors for the same local TOML file used by Advanced Configuration.

No adapter imports, no network requests and no credential data in status polling.
The Web routes own the revision check and atomic write.
"""
import re
from pathlib import Path

import tomlkit
from tomlkit.items import Array
try:
    import tomllib
except ImportError:
    import tomli as tomllib

from .runtime import account_id
from .checkin_target import normalize_bot_username
from .schema import Config, CheckinerConfig, RegistrarConfig
from .web_runtime import validate_interval, validate_time_range

TELEGRAM_MODULES = ("checkiner", "monitor", "messager", "registrar")
MEDIA_MODULES = ("emby", "subsonic")
SITE_RE = re.compile(r"[A-Za-z0-9_]+|templ_[A-Za-z0-9_]+<@?[A-Za-z0-9_]+>")

# The common controls only expose parameters supported by the existing runtime.
# Adapter-dependent settings live in the scoped TOML editor, not invented defaults.
MEDIA_FIELDS = [
    ("name", "显示名称", "text", "留空使用服务器域名"),
    ("url", "服务器地址", "text", "https://example.com"),
    ("username", "用户名", "text", ""),
    ("password", "密码", "secret", "留空保留原密码"),
    ("enabled", "启用账号", "bool", "默认启用"),
    ("time", "播放时长（秒）", "toml", "300、[300, 600] 或 -1（仅登录）"),
    ("interval_days", "保活间隔（天）", "schedule", "留空使用全局设置"),
    ("time_range", "保活时间", "text", "留空使用全局设置"),
    ("use_proxy", "使用全局代理", "bool", "默认开启"),
    ("client", "客户端名称", "text", ""),
    ("client_version", "客户端版本", "text", ""),
    ("useragent", "User-Agent", "text", ""),
]
FIELDS = {
    "checkiner": [
        ("bot_username", "机器人用户名 / ID", "bot", "例如 @ExampleBot，留空使用原机器人"),
        ("time_range", "签到时间", "text", "例如 12:00 或 <11:00,23:00>"),
        ("interval_days", "签到间隔（天）", "schedule", "例如 1 或 <1,3>"),
    ],
    "checkiner_global": [
        ("time_range", "签到时间", "text", "例如 12:00 或 <11:00,23:00>"),
        ("interval_days", "签到间隔（天）", "schedule", "例如 1 或 <1,3>"),
        ("retries", "重试次数", "int", "0 表示不重试"),
        ("timeout", "超时时间（秒）", "int", "填写大于 0 的整数"),
        ("concurrency", "同时签到数（每账号）", "int", "填写大于 0 的整数"),
        ("random_start", "随机启动延迟（分钟）", "int", "最长延迟时间，0 表示不延迟"),
    ],
    "monitor": [],
    "messager": [],
    "registrar": [
        ("times", "每日执行时间", "toml", '例如 ["09:00", "21:00"]'),
        ("interval_minutes", "执行间隔（分钟）", "int", "与每日执行时间任选一种"),
        ("timeout", "超时（秒）", "int", "默认 120"),
        ("retries", "重试次数", "int", "默认 1"),
    ],
    "emby": MEDIA_FIELDS + [
        ("allow_stream", "允许无时长视频", "bool", "默认关闭"),
        ("allow_multiple", "允许播放多个视频", "bool", "默认开启"),
        ("cf_challenge", "处理 Cloudflare 验证", "bool", "默认开启"),
        ("device", "设备名称", "text", ""),
        ("device_id", "设备 ID", "text", ""),
        ("play_id", "指定视频 ID", "text", ""),
    ],
    "subsonic": MEDIA_FIELDS,
    "notifier": [
        ("enabled", "启用通知", "bool", "默认停用"),
        ("method", "通知方式", "text", "telegram 或 apprise"),
        ("account", "Telegram 通知账号", "toml", "填账号序号（从 1 开始），或带引号的手机号"),
        ("immediately", "即时通知", "bool", "默认汇总"),
        ("once", "启动时执行的任务也发送通知", "bool", "默认不通知"),
        ("apprise_uri", "Apprise 通知地址", "secret", "留空保留原地址"),
    ],
}


def unpack(value):
    return value.unwrap() if hasattr(value, "unwrap") else value


def dump_literal(value):
    doc = tomlkit.document()
    doc["value"] = value
    return tomlkit.dumps(doc).split("=", 1)[1].strip()


def parse_literal(text):
    parsed = tomllib.loads("value = " + text)
    if set(parsed) != {"value"}:
        raise ValueError("请输入一个 TOML 值")
    return parsed["value"]


def account_table(doc, kind, index):
    section = doc[kind]
    return section[index] if isinstance(section, list) else section["account"][index]


def apply_media_account_edit(raw, body):
    """Add/remove media accounts without corrupting either TOML array format."""
    module, op = body.get("module"), body.get("operation")
    if module not in MEDIA_MODULES or op not in ("add", "remove"):
        raise ValueError("操作无效")
    doc = tomlkit.parse(raw)
    if module not in doc:
        doc[module] = tomlkit.table()
    section = doc[module]
    if isinstance(section, list):
        accounts = section
    else:
        if "account" not in section:
            section["account"] = tomlkit.aot()
        accounts = section["account"]
    if op == "remove":
        index = body.get("index")
        if type(index) is not int or not 0 <= index < len(accounts):
            raise ValueError("账号不存在")
        del accounts[index]
        if not accounts:
            if isinstance(section, list):
                doc[module] = tomlkit.table()
                doc[module]["account"] = []
            elif not isinstance(accounts, Array):
                section["account"] = []
    else:
        # account=[] and account=[{...}] are TOML value arrays, not arrays
        # of tables. Appending a regular Table emits invalid TOML.
        row = tomlkit.inline_table() if isinstance(accounts, Array) else tomlkit.table()
        for key in ("url", "username", "password"):
            value = body.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                raise ValueError("请填写服务器、账号和密码")
            row[key] = value
        if body.get("name"):
            if not isinstance(body["name"], str) or len(body["name"]) > 120:
                raise ValueError("名称无效")
            row["name"] = body["name"]
        row["enabled"] = True
        for key, validator in (("time_range", validate_time_range), ("interval_days", validate_interval)):
            value = body.get(key, "")
            validator(value)
            if value:
                row[key] = value
        accounts.append(row)
    result = tomlkit.dumps(doc)
    Config.model_validate(tomllib.loads(result))
    return result


def telegram_index(cfg, account):
    matches = [i for i, a in enumerate(cfg.telegram.account or []) if account_id(a.phone) == account]
    if len(matches) != 1:
        raise ValueError("Telegram 账号不存在或重复")
    return matches[0]


def effective_sites(cfg, module, account):
    row = cfg.telegram.account[telegram_index(cfg, account)]
    override = getattr(row.site, module, None)
    inherited = getattr(cfg.site, module, None)
    # Registrar scheduling currently treats an empty override as inheritance.
    if module == "registrar":
        names = override or inherited or []
    else:
        names = override if override is not None else inherited
    return names


def site_name_valid(module, name, existing=False):
    if not isinstance(name, str) or not 1 <= len(name) <= 200 or not SITE_RE.fullmatch(name):
        return False
    if name in ("all", "sgk") or name.startswith("_"):
        return False
    # Module-wide keys must never be replaced by a site editor.
    if name in getattr({"checkiner": CheckinerConfig, "registrar": RegistrarConfig}.get(module), "model_fields", {}):
        return False
    if existing:
        return True
    folder = Path(__file__).parent / "telegram" / module
    match = re.fullmatch(r"templ_(\w+)<@?\w+>", name)
    filename = "_templ_" + match.group(1).lower() if match else name.lower()
    return (folder / (filename + ".py")).is_file()


def site_specs(module, site):
    specs = list(FIELDS[module])
    # Only expose documented controls for adapters that actually consume them.
    if module == "monitor":
        if site in {"bgk", "embyhub", "future", "infinity_fly", "judog", "misty", "polo", "viper"}:
            specs.append(("unique_name", "注册用户名", "text", ""))
        if site == "pornfans_answer":
            specs.append(("only_history", "仅使用历史答案", "bool", "使用默认值"))
        if site in {"pornfans_answer", "pornfans_dragon_rain"}:
            specs.append(("possibility", "执行概率（0～1）", "toml", "例如 0.7"))
    if module in ("monitor", "messager") and site.startswith("templ_"):
        specs.extend([("name", "显示名称", "text", ""), ("chat_name", "群组名称或 ID", "toml", '例如 "group_name"')])
    return specs


def select_target(doc, cfg, body, create=False):
    """Return (target, path label, scope, field specs, inherited defaults)."""
    module = body.get("module")
    if module in TELEGRAM_MODULES:
        index = telegram_index(cfg, body.get("account"))
        account = cfg.telegram.account[index]
        site = body.get("site")
        settings = getattr(cfg, module)
        personal = module == "checkiner" and account.checkiner_config is not None
        if personal:
            settings = account.checkiner_config
            parent = account_table(doc, "telegram", index)
            section_key = "checkiner_config"
            label = f"telegram.account[{index + 1}].checkiner_config"
            scope = "account"
        else:
            parent, section_key = doc, module
            label, scope = module, "shared"
        section = parent.get(section_key)
        if section is not None and not isinstance(section, dict):
            raise ValueError("服务配置不是表格")
        extras = settings.model_extra or {} if settings else {}
        existing = isinstance(site, str) and site in extras
        if not site_name_valid(module, site, existing):
            raise ValueError("站点名称无效或适配器不存在")
        target = section.get(site) if section is not None else None
        if target is not None and not isinstance(target, dict):
            raise ValueError("站点配置不是表格，请在高级配置中修复")
        if create and target is None:
            if section is None:
                parent[section_key] = tomlkit.table()
                section = parent[section_key]
            section[site] = tomlkit.table()
            target = section[site]
        defaults = {}
        if module == "checkiner" and settings:
            defaults = {"time_range": settings.time_range, "interval_days": settings.interval_days}
        return target, f'{label}."{site}"', scope, site_specs(module, site), defaults

    if module in MEDIA_MODULES:
        index = body.get("index")
        settings = getattr(cfg, module)
        if type(index) is not int or not settings or not 0 <= index < len(settings.account or []):
            raise ValueError("媒体账号不存在")
        target = account_table(doc, module, index)
        specs = FIELDS[module]
        # Preserve the original keys in legacy [[emby]] / [[subsonic]] arrays.
        if isinstance(doc[module], list):
            aliases = {"useragent": "ua", "client_version": "version"} if module == "subsonic" else {"useragent": "ua"}
            specs = [(aliases[k] if k in aliases and aliases[k] in target else k, l, t, p)
                     for k, l, t, p in specs]
        defaults = {"time_range": settings.time_range, "interval_days": settings.interval_days}
        return target, f"{module}.account[{index + 1}]", "account", specs, defaults

    if module == "notifier":
        target = doc.get("notifier")
        if not isinstance(target, dict):
            values = cfg.notifier.model_dump(exclude_none=True) if cfg.notifier else {}
            target = tomlkit.inline_table()
            for key, value in values.items():
                target[key] = value
            if create:
                doc["notifier"] = target
                target = doc["notifier"]
        return target, "notifier", "shared", FIELDS[module], {}
    raise ValueError("服务类型无效")


# These old top-level keys override the new table in Config.handle_aliases.
# Update/remove only the aliases belonging to a field being edited.
CHECKIN_ALIASES = {
    "time_range": "time", "retries": "retries", "timeout": "timeout",
    "concurrency": "concurrent", "random_start": "random",
}


def global_checkin_view(raw):
    cfg = Config.model_validate(tomllib.loads(raw))
    settings = cfg.checkiner or CheckinerConfig()
    defaults = CheckinerConfig()
    fields = []
    for key, label, kind, hint in FIELDS["checkiner_global"]:
        value = getattr(settings, key)
        default = getattr(defaults, key)
        fields.append({"key": key, "label": label, "kind": kind,
                       "value": str(value) if value is not None else "",
                       "hint": f"默认：{default}；{hint}", "present": True})
    return {"path": "checkiner", "scope": "shared", "fields": fields,
            "extra": "", "module": "checkiner_global", "allow_extra": False}


def apply_global_checkin(raw, body):
    doc = tomlkit.parse(raw)
    original = Config.model_validate(tomllib.loads(raw))
    updates = body.get("updates", {})
    types = {key: kind for key, _, kind, _ in FIELDS["checkiner_global"]}
    if not isinstance(updates, dict) or set(updates) - set(types) or "extra" in body:
        raise ValueError("全局签到设置仅允许修改六个常用字段")
    if not updates:
        return raw
    for key, text in updates.items():
        value = decode_field(types[key], text)
        if value is not None:
            if key == "time_range":
                validate_time_range(value)
            elif key == "interval_days":
                validate_interval(str(value))
            elif type(value) is not int or value < (1 if key in ("timeout", "concurrency") else 0):
                raise ValueError("签到数值参数超出有效范围")
        if "checkiner" not in doc:
            doc["checkiner"] = tomlkit.table()
        section = doc["checkiner"]
        alias = CHECKIN_ALIASES.get(key)
        # Existing aliases have priority: remove only this alias so the
        # canonical setting is effective, including when resetting to default.
        if alias:
            doc.pop(alias, None)
        if value is None:
            section.pop(key, None)
        else:
            patch_value(section, key, value)
    result = tomlkit.dumps(doc)
    candidate = Config.model_validate(tomllib.loads(result))
    # Never change account-specific configuration or per-site nested tables.
    if candidate.telegram != original.telegram:
        raise ValueError("全局设置不能修改账号配置")
    return result


def editor_view(raw, body):
    if body.get("module") == "checkiner_global":
        return global_checkin_view(raw)
    doc = tomlkit.parse(raw)
    cfg = Config.model_validate(tomllib.loads(raw))
    target, path, scope, specs, defaults = select_target(doc, cfg, body)
    values = unpack(target) if target is not None else {}
    fields = []
    for key, label, kind, hint in specs:
        value = values.get(key)
        if key in defaults and defaults[key] is not None:
            hint = "默认值：" + str(defaults[key])
        if kind == "secret":
            displayed = ""
        elif value is None:
            displayed = ""
        elif kind == "bool":
            displayed = "true" if value is True else "false"
        elif kind == "toml":
            displayed = dump_literal(value)
        else:
            displayed = str(value)
        fields.append({"key": key, "label": label, "kind": kind, "value": displayed,
                       "hint": hint, "present": key in values})
    common = {spec[0] for spec in specs}
    extra = {k: v for k, v in values.items() if k not in common}
    return {"path": path, "scope": scope, "fields": fields,
            "extra": tomlkit.dumps(extra), "module": body["module"]}


def decode_field(kind, text):
    if not isinstance(text, str) or len(text) > 65536:
        raise ValueError("参数值无效")
    if kind == "secret":
        return text
    if kind == "bot":
        return normalize_bot_username(text) if text.strip() else None
    if not text.strip():
        return None
    if kind == "bool":
        if text not in ("true", "false"):
            raise ValueError("布尔值无效")
        return text == "true"
    if kind == "int":
        return int(text)
    if kind == "toml":
        return parse_literal(text)
    if kind == "schedule":
        validate_interval(text)
        return int(text) if text.isdecimal() else text
    return text.strip()


def patch_value(table, key, value):
    """Preserve unchanged siblings, comments, and existing table representation."""
    if key in table and type(unpack(table[key])) is type(value) and unpack(table[key]) == value:
        return
    if isinstance(value, dict) and isinstance(table.get(key), dict):
        child = table[key]
        for old in list(child):
            if old not in value:
                del child[old]
        for k, v in value.items():
            patch_value(child, k, v)
    else:
        table[key] = value


def validate_target(module, values, changed, cfg):
    if module == "checkiner" and "bot_username" in values:
        normalize_bot_username(values["bot_username"])
    if module in ("checkiner", *MEDIA_MODULES):
        if "interval_days" in changed and "interval_days" in values:
            validate_interval(str(values["interval_days"]))
        if "time_range" in changed and "time_range" in values:
            validate_time_range(values["time_range"])
    if "possibility" in changed and "possibility" in values:
        value = values["possibility"]
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError("概率须在 0 到 1 之间")
    if module == "registrar":
        for key in ("timeout", "retries", "interval_minutes"):
            if key in changed and key in values:
                value = values[key]
                if type(value) is not int or value < (0 if key == "retries" else 1):
                    raise ValueError("超时、重试或执行间隔无效")
        if "times" in changed and "times" in values:
            times = values["times"]
            if not isinstance(times, list) or not times or not all(isinstance(v, str) for v in times):
                raise ValueError("每日执行时间必须为非空时间列表")
            for value in times:
                if value.startswith("<") or not value:
                    raise ValueError("每日执行时间需要单个时间")
                validate_time_range(value)
        if changed & {"times", "interval_minutes"} and values.get("times") and values.get("interval_minutes"):
            raise ValueError("每日执行时间与执行间隔只能设置一种")
    if module in MEDIA_MODULES:
        for key in ("url", "username", "password"):
            if key in changed and (not isinstance(values.get(key), str) or not values[key].strip()):
                raise ValueError("服务器、用户名和密码不可为空")
        if "time" in changed and "time" in values:
            value = values["time"]
            if type(value) is not int and not (isinstance(value, list) and len(value) == 2
                    and all(type(v) is int for v in value) and 0 <= value[0] <= value[1]):
                raise ValueError("播放时长须为整数或两个递增的非负整数")
    if module == "notifier":
        if "method" in changed and values.get("method") not in (None, "telegram", "apprise"):
            raise ValueError("通知方式须为 telegram 或 apprise")
        if "apprise_uri" in changed and values.get("apprise_uri") and "://" not in values["apprise_uri"]:
            raise ValueError("Apprise URI 格式无效")
        if "account" in changed and "account" in values:
            value = values["account"]
            accounts = cfg.telegram.account or []
            if not (type(value) is int and 1 <= value <= len(accounts) or
                    isinstance(value, str) and any(a.phone == value.replace(" ", "") for a in accounts)):
                raise ValueError("通知账号不存在")
        if values.get("enabled") and values.get("method") == "apprise" and not values.get("apprise_uri"):
            raise ValueError("请设置 Apprise URI")


def apply_editor(raw, body):
    if body.get("module") == "checkiner_global":
        return apply_global_checkin(raw, body)
    doc = tomlkit.parse(raw)
    cfg = Config.model_validate(tomllib.loads(raw))
    target, _, _, specs, _ = select_target(doc, cfg, body)
    current = unpack(target) if target is not None else {}
    updates = body.get("updates", {})
    if not isinstance(updates, dict):
        raise ValueError("参数格式无效")
    types = {key: kind for key, _, kind, _ in specs}
    if set(updates) - set(types):
        raise ValueError("未知表单字段")
    desired = dict(current)
    changed = set()
    for key, text in updates.items():
        kind = types[key]
        if kind == "secret" and text == "":
            continue
        value = decode_field(kind, text)
        if value is None:
            if key in desired:
                del desired[key]
                changed.add(key)
        elif key not in desired or type(desired[key]) is not type(value) or desired[key] != value:
            desired[key] = value
            changed.add(key)
    if "extra" in body:
        extra = body["extra"]
        if not isinstance(extra, str) or len(extra.encode("utf-8")) > 131072:
            raise ValueError("自定义参数过长")
        values = tomllib.loads(extra)
        if set(values) & set(types):
            raise ValueError("常用字段请在表单中修改，不要在自定义参数中重复填写")
        old = {k for k in current if k not in types}
        for key in old - set(values):
            del desired[key]
            changed.add(key)
        for key, value in values.items():
            if key not in current or type(current[key]) is not type(value) or current[key] != value:
                desired[key] = value
                changed.add(key)
    module = body["module"]
    validate_target(module, desired, changed, cfg)
    if not changed:
        return raw
    target, _, _, _, _ = select_target(doc, cfg, body, create=True)
    for key in sorted(changed):
        if key not in desired:
            target.pop(key, None)
        else:
            patch_value(target, key, desired[key])
    result = tomlkit.dumps(doc)
    # Validate the entire candidate, not just the edited fragment.
    Config.model_validate(tomllib.loads(result))
    return result


def catalog_context(raw, body):
    cfg = Config.model_validate(tomllib.loads(raw))
    module = body.get("module")
    if module not in TELEGRAM_MODULES:
        raise ValueError("服务类型无效")
    index = telegram_index(cfg, body.get("account"))
    account = cfg.telegram.account[index]
    settings = (account.checkiner_config or cfg.checkiner) if module == "checkiner" else getattr(cfg, module)
    configured = sorted(name for name, value in (settings.model_extra or {}).items()
                        if isinstance(value, dict) and site_name_valid(module, name, existing=True)) if settings else []
    folder = Path(__file__).parent / "telegram" / module
    catalog = sorted(p.stem for p in folder.glob("*.py") if not p.stem.startswith(("_", "test")))
    return {"module": module, "names": effective_sites(cfg, module, body.get("account")),
            "configured": configured, "catalog": catalog,
            "scope": "account" if module == "checkiner" and account.checkiner_config is not None else "shared"}
