from __future__ import annotations

import asyncio
import os
import random
from datetime import datetime
from pathlib import Path

from loguru import logger

from embykeeper.config import config
from embykeeper.schedule import Scheduler
from embykeeper.runinfo import RunContext, RunStatus
from embykeeper.runtime import account_id, read_json, write_json
from .dynamic import extract, get_cls, get_names
from .link import Link
from .session import ClientsSession


class CheckinerManager:
    """Reconcile individual account/site schedules without restarting the worker."""

    def __init__(self):
        self.tasks = {}
        self.schedulers = {}
        self.specs = {}
        self.running = {}
        self.locks = {}
        self.history = {}
        self.changed = asyncio.Event()
        self.root = Path(os.environ["EK_RUNTIME_DIR"]) if os.environ.get("EK_RUNTIME_DIR") else None
        if self.root:
            self.history = read_json(self.root / "history.json", {}) or {}
        config.on_validate(self.validate)
        config.on_change("site", self.mark_changed)
        config.on_change("checkiner", self.mark_changed)
        config.on_change("telegram", self.mark_changed)

    def mark_changed(self, *args):
        self.changed.set()

    @staticmethod
    def plan(cfg):
        result = {}
        for a in cfg.telegram.account or []:
            if not a.enabled or not a.checkiner:
                continue
            sites = a.site.checkiner if a.site and a.site.checkiner is not None else (
                cfg.site.checkiner if cfg.site else None
            )
            settings = a.checkiner_config or cfg.checkiner
            if settings.concurrency is None or settings.concurrency < 1:
                raise ValueError("签到并发数必须大于零")
            for cls in extract(get_cls("checkiner", names=sites, strict=sites is not None)):
                site = getattr(cls, "templ_name", None) or cls.__module__.rsplit(".", 1)[-1]
                detail = settings.get_site_config(site)
                key = (a.phone, site, cls.__name__)
                # Compare actual settings, not class identity (templates create classes).
                signature = (a.model_dump(exclude={"site", "checkiner_config"}),
                             settings.model_dump(exclude_none=True, exclude=set(settings.model_extra or {})),
                             detail)
                scheduler = Scheduler.from_str(
                    lambda ctx: None, str(detail.get("interval_days", settings.interval_days)),
                    detail.get("time_range", settings.time_range),
                    sid=f"checkiner.{a.phone}.{site}.{cls.__name__}", cancel_running=True,
                )
                if isinstance(scheduler.days, list) and scheduler.days[0] > scheduler.days[1]:
                    raise ValueError("签到间隔范围无效")
                result[key] = (signature, a, cls, settings, detail, scheduler)
        return result

    def validate(self, candidate):
        self.plan(candidate)

    def history_key(self, key):
        return ":".join((account_id(key[0]), key[1], key[2]))

    def publish(self):
        if not self.root:
            return
        rows = []
        for key, spec in sorted(self.specs.items()):
            scheduler = self.schedulers.get(key)
            rows.append({
                "account": account_id(key[0]), "site": key[1], "name": getattr(spec[2], "name", None) or key[1],
                "variant": key[2], "running": key in self.running,
                "next": scheduler.next_time.isoformat() if scheduler else None,
                "history": self.history.get(self.history_key(key), [])[-30:],
            })
        write_json(self.root / "status.json", {
            "pid": os.getpid(), "at": datetime.now().isoformat(),
            "revision": config.file_revision, "requested": config.file_requested_revision,
            "error": config.file_error, "sites": rows,
            "commands": getattr(self, "commands", {}),
        })

    async def reconcile(self):
        plan = self.plan(config)
        removed = [k for k in self.specs if k not in plan or self.specs[k][0] != plan[k][0]]
        pending = []
        for key in removed:
            for task in (self.tasks.pop(key, None), self.running.get(key)):
                if task and not task.done():
                    task.cancel()
                    pending.append(task)
            self.schedulers.pop(key, None)
            self.specs.pop(key, None)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        added = 0
        for key, spec in plan.items():
            if key in self.specs:
                continue
            added += 1
            self.specs[key] = spec
            scheduler = spec[-1]
            scheduler.func = lambda ctx, k=key: self.execute(k)
            self.schedulers[key] = scheduler
            self.tasks[key] = asyncio.create_task(scheduler.schedule())
        logger.info(f"签到计划同步完成: 新增/更新 {added}, 移除/更新 {len(removed)}, 当前 {len(plan)} 个签到器.")
        self.publish()

    async def execute(self, key, instant=False):
        if key not in self.specs or key in self.running:
            return
        task = asyncio.current_task()
        self.running[key] = task
        _, account, cls, settings, detail, _ = self.specs[key]
        ctx = None
        status, info = "ERROR", "签到未完成"
        try:
            if not instant and settings.random_start:
                await asyncio.sleep(random.uniform(0, settings.random_start) * 60)
            lock = self.locks.setdefault(account.phone, asyncio.Semaphore(settings.concurrency))
            async with lock:
                async with ClientsSession([account]) as clients:
                    async for _, client in clients:
                        if not await Link(client).auth("checkiner"):
                            info = "签到服务授权失败"
                            break
                        ctx = RunContext.prepare(f"{key[1]} 站点签到")
                        checker = cls(client, context=ctx, retries=settings.retries,
                                      timeout=settings.timeout, config=detail)
                        result = await checker._start()
                        status = result.status.name
                        info = result.status_info or status
                        # Respect existing checker-requested retry time.
                        while result.status == RunStatus.RESCHEDULE and result.next_time:
                            delay = (result.next_time - datetime.now()).total_seconds()
                            await asyncio.sleep(max(0, delay))
                            retry = RunContext.prepare(f"{key[1]} 站点重新签到")
                            retry.reschedule = (result.reschedule or 0) + 1
                            checker = cls(client, context=retry, retries=settings.retries,
                                          timeout=settings.timeout, config=detail)
                            result = await checker._start()
                            status, info = result.status.name, result.status_info or result.status.name
                        break
        except asyncio.CancelledError:
            status, info = "CANCELLED", "任务已取消"
            if ctx and not ctx.end_time:
                ctx.finish(RunStatus.CANCELLED)
            raise
        except Exception:
            logger.exception("签到任务异常")
            if ctx and not ctx.end_time:
                ctx.finish(RunStatus.ERROR)
        finally:
            self.running.pop(key, None)
            history = self.history.setdefault(self.history_key(key), [])
            history.append({"at": datetime.now().isoformat(), "status": status})
            del history[:-90]
            if self.root:
                write_json(self.root / "history.json", self.history)
            logger.info(f"{key[1]}: {info}")
            self.publish()

    async def run_all(self, instant=False):
        self.specs = self.plan(config)
        await asyncio.gather(*(self.execute(k, instant=True) for k in list(self.specs)))
        self.specs.clear()

    async def schedule_all(self):
        self.commands = {}
        self.specs.clear()
        try:
            await self.reconcile()
            while True:
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=2)
                except asyncio.TimeoutError:
                    pass
                if self.changed.is_set():
                    self.changed.clear()
                    await self.reconcile()
                if self.root:
                    for path in sorted(self.root.glob("command-*.json")):
                        command = read_json(path, {}) or {}
                        cid = path.stem
                        path.unlink()
                        key = next((k for k in self.specs if account_id(k[0]) == command.get("account")
                                    and k[1] == command.get("site") and k[2] == command.get("variant")), None)
                        if key and key not in self.running:
                            task = asyncio.create_task(self.execute(key, instant=True))
                            self.running[key] = task
                            # execute reserves the slot itself; release reservation just before entry.
                            self.running.pop(key, None)
                            await asyncio.sleep(0)
                            self.commands[cid] = "accepted"
                        else:
                            self.commands[cid] = "unavailable"
                        while len(self.commands) > 100:
                            self.commands.pop(next(iter(self.commands)))
                self.publish()
        finally:
            tasks = set(self.tasks.values()) | set(self.running.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
