"""Shared local-Web configuration and module status helpers.

No Telegram adapter imports here: the Web process runs Eventlet, the worker asyncio.
"""
import asyncio
from datetime import datetime
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .runtime import account_id, atomic_write, read_json, revision, write_json

RESTART_REQUIRED = "部分配置需要重启运行进程后应用"
MODULES = ("checkiner", "emby", "subsonic", "monitor", "messager", "registrar", "notifier")


def non_checkin_signature(cfg):
    """Exclude only fields owned by the three managed hot-reload services.

    Other modules and shared connection settings still require a restart.
    """
    data = cfg.model_dump()
    for field in ("checkiner", "time", "timeout", "retries", "concurrent", "random",
                  "emby", "watchtime", "watch_concurrent", "interval", "notifier"):
        data.pop(field, None)

    def strip_site(container, key):
        site = container.get(key)
        if site:
            site.pop("checkiner", None)
            container[key] = site if any(v is not None for v in site.values()) else None

    strip_site(data, "site")
    strip_site(data, "service")
    telegram = data.get("telegram") or {}
    for account in telegram.get("account") or []:
        account.pop("checkiner", None)
        account.pop("checkiner_config", None)
        strip_site(account, "site")
    return data


def validate_hot_change(current, candidate):
    if non_checkin_signature(current) != non_checkin_signature(candidate):
        raise ValueError(RESTART_REQUIRED)


def module_summary(cfg):
    """Return only non-secret configuration fields for the management screen."""
    accounts = (cfg.telegram.account or []) if cfg.telegram else []
    telegram = []
    for index, account in enumerate(accounts):
        row = {"index": index, "id": account_id(account.phone),
               "name": account.get_phone_masked(account.phone),
               "enabled": bool(account.enabled), "features": {}}
        for module in ("checkiner", "monitor", "messager", "registrar"):
            override = getattr(account.site, module, None)
            inherited = getattr(cfg.site, module, None)
            row["features"][module] = {
                "enabled": bool(getattr(account, module)),
                "sites": override,
                "inherited": inherited,
            }
        telegram.append(row)
    media = {}
    for module in ("emby", "subsonic"):
        settings = getattr(cfg, module)
        rows = []
        if settings:
            for index, account in enumerate(settings.account or []):
                host = urlsplit(str(account.url)).hostname or "媒体服务器"
                rows.append({
                    "index": index, "name": account.name or host,
                    "host": host, "enabled": bool(account.enabled),
                    "time_range": account.time_range,
                    "interval_days": account.interval_days,
                    "default_time_range": settings.time_range,
                    "default_interval_days": settings.interval_days,
                })
        media[module] = rows
    n = cfg.notifier
    return {"telegram": telegram, **media, "notifier": {
        "enabled": bool(n and n.enabled),
        "method": n.method if n else "telegram",
        "immediately": bool(n and n.immediately),
        "has_apprise_uri": bool(n and n.apprise_uri),
        "account": (n.account if isinstance(n.account, int) else next((i+1 for i, a in enumerate(accounts) if a.phone == n.account), None)) if n else 1,
    }}


def validate_interval(value):
    if value == "":
        return
    if not isinstance(value, str):
        raise ValueError("执行间隔格式无效")
    if re.fullmatch(r"[0-9]+", value):
        if int(value) > 0:
            return
    match = re.fullmatch(r"<\s*([0-9]+)\s*,\s*([0-9]+)\s*>", value)
    if match and 0 < int(match[1]) <= int(match[2]):
        return
    raise ValueError("间隔请输入正整数或 <最小天数,最大天数>")


def validate_time_range(value):
    if value == "":
        return
    from dateutil import parser
    if not isinstance(value, str) or len(value) > 80:
        raise ValueError("执行时间格式无效")
    match = re.fullmatch(r"<\s*(.*?)\s*,\s*(.*?)\s*>", value)
    values = [match[1], match[2]] if match else [value]
    for item in values:
        if not re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?\s*(?:[aApP][mM])?", item):
            raise ValueError("时间请输入 HH:MM 或 <HH:MM,HH:MM>")
        parser.parse(item).time()


def task_state(task):
    if task is None:
        return "not_loaded"
    if not task.done():
        return "active"
    if task.cancelled():
        return "stopped"
    return "error" if task.exception() else "idle"


async def publish_worker_status(cfg, tasks, notifier, root, emby_manager=None):
    """Publish process/module state separately from the checkin worker's ack."""
    root = Path(root)
    instance = os.environ.get("EK_RUNTIME_INSTANCE")
    last_good_revision = None
    while True:
        checkin = read_json(root / "status.json", {}) or {}
        states = {module: task_state(tasks.get(module)) for module in MODULES if module != "notifier"}
        managed = {}
        if emby_manager is not None:
            managed["emby"] = emby_manager.runtime_status()
        if hasattr(notifier, "runtime_status"):
            managed["notifier"] = notifier.runtime_status()
        else:
            states["notifier"] = notifier
        for module, status in managed.items():
            task = tasks.get(module)
            states[module] = status["state"] if task and not task.done() else task_state(task)
        checkin_loaded = "checkiner" in tasks
        ack = not checkin_loaded or (
            states["checkiner"] == "active"
            and checkin.get("instance") == instance
            and checkin.get("revision") == cfg.file_revision
            and not checkin.get("error")
        )
        checkin_error = checkin.get("error") if checkin_loaded and checkin.get("instance") == instance else None
        module_revisions = {"checkiner": checkin.get("revision")} if checkin_loaded else {}
        module_errors = {}
        for module, status in managed.items():
            module_revisions[module] = status["revision"]
            if status.get("error") and status.get("attempted") == cfg.file_revision:
                module_errors[module] = status["error"]
            elif states[module] in ("error", "stopped", "not_loaded"):
                module_errors[module] = f"{module} 运行任务已停止"
            ack = ack and status["revision"] == cfg.file_revision and not status.get("error") and states[module] in ("active", "idle", "disabled")
        error = cfg.file_error or checkin_error or next(iter(module_errors.values()), None)
        try:
            path = cfg._conf_file
            if ack and not cfg.file_error and cfg.file_revision and cfg.file_revision != last_good_revision and path:
                raw = path.read_bytes()
                if revision(raw) == cfg.file_revision:
                    atomic_write(root / "last-good.toml", raw)
                    last_good_revision = cfg.file_revision
            write_json(root / "worker.json", {
                "instance": instance, "pid": os.getpid(),
                "at": datetime.now().isoformat(), "revision": cfg.file_revision,
                "requested": cfg.file_requested_revision, "error": error,
                "restart_required": cfg.file_error == RESTART_REQUIRED,
                "modules": states, "module_revisions": module_revisions,
                "module_errors": module_errors, "ack": ack and not error,
            })
        except OSError:
            # An unavailable runtime directory must not terminate actual modules.
            pass
        await asyncio.sleep(2)
