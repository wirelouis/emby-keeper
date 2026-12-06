from __future__ import annotations

import asyncio
import os
import random
from datetime import datetime
from pathlib import Path

from loguru import logger

from embykeeper.config import config
from embykeeper.checkin_target import normalize_bot_username
from embykeeper.schedule import Scheduler
from embykeeper.runinfo import RunContext, RunStatus
from embykeeper.runtime import account_id, read_json, write_json
from .dynamic import extract, get_cls, get_names
from .link import Link
from .session import ClientsSession

logger = logger.bind(scheme="telechecker")


class CheckinerManager:
    """Reconcile individual account/site schedules without restarting the worker."""

    def __init__(self):
        self.tasks = {}
        self.schedulers = {}
        self.specs = {}
        self.running = {}
        self.locks = {}
        self.history = {}
        self.retry_at = {}
        self.applied_revision = None
        self.reconcile_error = None
        self.commands = {}
        self.startup_retries = {}
        self.manual_tasks = set()
        self.changed = asyncio.Event()
        self.root = Path(os.environ["EK_RUNTIME_DIR"]) if os.environ.get("EK_RUNTIME_DIR") else None
        self.instance = os.environ.get("EK_RUNTIME_INSTANCE")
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
        accounts = (cfg.telegram.account or []) if cfg.telegram else []
        if len({a.phone for a in accounts}) != len(accounts):
            raise ValueError("Telegram 账号重复")
        for a in accounts:
            if not a.enabled or not a.checkiner:
                continue
            sites = a.site.checkiner if a.site and a.site.checkiner is not None else (
                cfg.site.checkiner if cfg.site else None
            )
            settings = a.checkiner_config or cfg.checkiner
            if settings is None or settings.concurrency is None or settings.concurrency < 1:
                raise ValueError("签到并发数必须大于零")
            if settings.random_start is None or settings.random_start < 0:
                raise ValueError("签到随机延迟不能为负数")
            if settings.timeout is None or settings.timeout <= 0 or settings.retries is None or settings.retries < 0:
                raise ValueError("签到超时必须大于零, 重试次数不能为负数")
            for cls in extract(get_cls("checkiner", names=sites, strict=sites is not None)):
                site = getattr(cls, "templ_name", None) or cls.__module__.rsplit(".", 1)[-1]
                detail = settings.get_site_config(site)
                if not isinstance(detail, dict):
                    raise ValueError(f"站点 {site} 的配置必须是表格")
                if "bot_username" in detail:
                    normalize_bot_username(detail["bot_username"])
                key = (a.phone, site, cls.__name__)
                # Compare actual settings, not class identity (templates create classes).
                effective = settings.model_dump(exclude_none=True, exclude=set(settings.model_extra or {}))
                for field in ("time_range", "interval_days"):
                    if field in detail:
                        effective[field] = detail[field]
                if "time_range" in detail:
                    effective["random_start"] = 0
                signature = (a.model_dump(exclude={"site", "checkiner_config"}), effective, detail)
                scheduler = Scheduler.from_str(
                    lambda ctx: None, str(detail.get("interval_days", settings.interval_days)),
                    detail.get("time_range", settings.time_range),
                    sid=f"checkiner.{a.phone}.{site}.{cls.__name__}", cancel_running=True,
                    debug_cron=bool(cfg.debug_cron),
                )
                if isinstance(scheduler.days, list) and scheduler.days[0] > scheduler.days[1]:
                    raise ValueError("签到间隔范围无效")
                result[key] = (signature, a, cls, settings, detail, scheduler)
        return result

    def validate(self, candidate):
        self.plan(candidate)
        old = (config.telegram.account or []) if config.telegram else []
        new = (candidate.telegram.account or []) if candidate.telegram else []
        # Session credentials and proxy changes require a fresh shared Telegram pool.
        old_identity = {a.phone: (a.api_id, a.api_hash, a.session) for a in old}
        new_identity = {a.phone: (a.api_id, a.api_hash, a.session) for a in new}
        changed_credentials = any(old_identity[p] != new_identity[p] for p in old_identity.keys() & new_identity.keys())
        if self.root and (changed_credentials or config.proxy != candidate.proxy or config.mongodb != candidate.mongodb):
            raise ValueError("账号凭据、代理或缓存连接变更需要重启，签到站点增减无需重启")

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
                "next": scheduler.next_time.isoformat() if scheduler and not self.tasks[key].done() else None,
                "retry_at": self.retry_at.get(key),
                "scheduled": bool(scheduler and not self.tasks[key].done()),
                "history": self.history.get(self.history_key(key), [])[-30:],
            })
        write_json(self.root / "status.json", {
            "pid": os.getpid(), "instance": self.instance, "at": datetime.now().isoformat(),
            "revision": self.applied_revision, "requested": config.file_requested_revision,
            "error": config.file_error or self.reconcile_error or ("有签到调度任务已停止" if any(t.done() for t in self.tasks.values()) else None), "sites": rows,
            "commands": getattr(self, "commands", {}),
            "catalog": sorted(get_names("checkiner", allow_ignore=True)),
        })

    async def reconcile(self):
        target_revision = config.file_revision
        plan = self.plan(config)
        removed = [k for k in self.specs if k not in plan or self.specs[k][0] != plan[k][0]]
        pending = set()
        for key in removed:
            for task in (self.tasks.pop(key, None), self.running.get(key)):
                if task and not task.done():
                    task.cancel()
                    pending.add(task)
            self.schedulers.pop(key, None)
            self.specs.pop(key, None)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for phone in {k[0] for k in removed}:
            old = self.locks.get(phone)
            current = next((spec[3].concurrency for k, spec in plan.items() if k[0] == phone), None)
            if old and old[0] != current:
                self.locks.pop(phone, None)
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
        self.applied_revision = target_revision
        self.reconcile_error = None
        logger.info(f"签到计划同步完成: 新增/更新 {added}, 移除/更新 {len(removed)}, 当前 {len(plan)} 个签到器.")
        self.publish()

    async def execute(self, key, instant=False, defer_retry=False, retry_count=0, retry_at=None):
        if key not in self.specs or key in self.running:
            return
        history = self.history.setdefault(self.history_key(key), [])
        if not instant and retry_at is None and history:
            last = history[-1]
            if last.get("manual") and last.get("status") in ("SUCCESS", "NONEED") and last.get("at", "")[:10] == datetime.now().date().isoformat():
                logger.info(f"{key[1]} 今日已手动签到, 跳过本次计划.")
                return
        self.running[key] = asyncio.current_task()
        _, account, cls, settings, detail, _ = self.specs[key]
        ctx = None
        status, info = "ERROR", "签到未完成"
        try:
            if retry_at is not None:
                self.retry_at[key] = retry_at.isoformat()
                await asyncio.sleep(max(0, (retry_at - datetime.now()).total_seconds()))
                self.retry_at.pop(key, None)
            elif not instant and settings.random_start and "time_range" not in detail:
                await asyncio.sleep(random.uniform(0, settings.random_start) * 60)
            if account.phone not in self.locks:
                self.locks[account.phone] = (settings.concurrency, asyncio.Semaphore(settings.concurrency))
            _, semaphore = self.locks[account.phone]
            while key in self.specs:
                result = None
                async with semaphore:
                    async with ClientsSession([account]) as clients:
                        async for _, client in clients:
                            if not await Link(client).auth("checkiner", log_func=logger.error):
                                info = "签到服务授权失败"
                                break
                            ctx = RunContext.prepare(f"{key[1]} 站点签到")
                            ctx.reschedule = retry_count
                            checker = cls(client, context=ctx, retries=settings.retries,
                                          timeout=settings.timeout, config=detail)
                            result = await checker._start()
                            status = result.status.name
                            info = result.status_info or status
                            break
                        if result is None and info == "签到未完成":
                            info = "Telegram 账号登录失败或不可用"
                if result is None or result.status != RunStatus.RESCHEDULE or not result.next_time:
                    break
                retry_count += 1
                if defer_retry:
                    self.startup_retries[key] = (retry_count, result.next_time)
                    break
                self.retry_at[key] = result.next_time.isoformat()
                self.publish()
                await asyncio.sleep(max(0, (result.next_time - datetime.now()).total_seconds()))
                self.retry_at.pop(key, None)
        except asyncio.CancelledError:
            status, info = "CANCELLED", "任务已取消"
            if ctx and not ctx.end_time:
                ctx.finish(RunStatus.CANCELLED)
            raise
        except Exception:
            logger.exception("签到任务异常")
            if ctx and not ctx.end_time:
                ctx.finish(RunStatus.ERROR)
            if not config.nofail:
                raise
        finally:
            self.running.pop(key, None)
            self.retry_at.pop(key, None)
            history.append({"at": datetime.now().isoformat(), "status": status,
                            "reason": str(info)[:300], "manual": instant})
            del history[:-90]
            if self.root:
                write_json(self.root / "history.json", self.history)
            log = logger.bind(log=status != "CANCELLED")
            (log.error if status in ("FAIL", "ERROR") else log.info)(f"{key[1]}: {info}")
            self.publish()

    def launch(self, key, **kwargs):
        task = asyncio.create_task(self.execute(key, **kwargs))
        self.manual_tasks.add(task)

        def done(t):
            self.manual_tasks.discard(t)
            if not t.cancelled() and t.exception():
                logger.error("独立签到任务异常")

        task.add_done_callback(done)
        return task

    async def run_all(self, instant=False):
        self.specs = self.plan(config)
        await asyncio.gather(*(self.execute(k, instant=True, defer_retry=True) for k, spec in list(self.specs.items())
                               if "time_range" not in spec[4]))
        self.specs.clear()

    async def schedule_all(self):
        self.commands = {}
        self.specs.clear()
        try:
            await self.reconcile()
            for key, (count, when) in self.startup_retries.items():
                if key in self.specs:
                    self.launch(key, instant=True, retry_count=count, retry_at=when)
            self.startup_retries.clear()
            while True:
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=2)
                except asyncio.TimeoutError:
                    pass
                if self.changed.is_set() or self.applied_revision != config.file_revision:
                    self.changed.clear()
                    try:
                        await self.reconcile()
                    except Exception:
                        self.reconcile_error = "签到任务同步失败，请查看控制台"
                        logger.exception(self.reconcile_error)
                if self.root:
                    for path in sorted(self.root.glob("command-*.json")):
                        command = read_json(path, {}) or {}
                        cid = path.stem
                        path.unlink()
                        key = next((k for k in self.specs if account_id(k[0]) == command.get("account")
                                    and k[1] == command.get("site") and k[2] == command.get("variant")), None)
                        fresh = False
                        try:
                            fresh = 0 <= (datetime.now() - datetime.fromisoformat(command["at"])).total_seconds() <= 30
                        except (KeyError, ValueError, TypeError):
                            pass
                        if (key and key not in self.running and fresh and command.get("pid") == os.getpid()
                                and command.get("instance") == self.instance
                                and command.get("revision") == self.applied_revision
                                and self.applied_revision == config.file_revision and not config.file_error):
                            self.launch(key, instant=True)
                            await asyncio.sleep(0)
                            self.commands[cid] = "accepted"
                        else:
                            self.commands[cid] = "unavailable"
                        while len(self.commands) > 100:
                            self.commands.pop(next(iter(self.commands)))
                self.publish()
        finally:
            tasks = set(self.tasks.values()) | set(self.running.values()) | self.manual_tasks
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
