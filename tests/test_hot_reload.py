"""Offline regression tests; no Telegram calls or real credentials."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from embykeeper.config import ConfigManager
from embykeeper.runtime import account_id, atomic_write, read_json, revision
from embykeeper.schema import Config
from embykeeper.schedule import Scheduler
from embykeeper.telegram import checkin_main as cm


def make_config(sites, **kwargs):
    return Config.model_validate({
        "telegram": {"account": [{"phone": "+10000000000", "site": {"checkiner": sites}}]},
        "checkiner": {"random_start": 0, **kwargs},
    })


def fake_classes(_, names=None, strict=False):
    names = ["alpha", "beta"] if names is None else names
    classes = []
    for name in names:
        if name not in ("alpha", "beta"):
            raise ValueError("unknown site")
        classes.append(type(name.title() + "Checkin", (), {
            "__module__": "embykeeper.telegram.checkiner." + name, "name": name,
        }))
    return classes


def test_config_reload_keeps_last_good(tmp_path):
    async def scenario():
        path = tmp_path / "config.toml"
        first = b'[site]\ncheckiner = ["alpha"]\n'
        atomic_write(path, first)
        cfg = ConfigManager(path)
        try:
            assert await cfg.reload_conf()
            assert cfg._observer is not None
            assert cfg.file_revision == revision(first)
            cfg.on_validate(lambda candidate: (_ for _ in ()).throw(ValueError("bad site"))
                            if candidate.site.checkiner == ["bad"] else None)
            broken = b'[site\n'
            atomic_write(path, broken)
            assert not await cfg.reload_conf(path)
            assert cfg.site.checkiner == ["alpha"]
            assert cfg.file_revision == revision(first)
            assert cfg.file_requested_revision == revision(broken)
            assert cfg.file_error
            assert not await cfg.reload_conf(path, data=b'[site]\ncheckiner = ["bad"]')
            assert cfg.site.checkiner == ["alpha"]
            second = b'[site]\ncheckiner = ["beta"]\n'
            atomic_write(path, second)
            # Verify the actual polling observer handles atomic replacement.
            for _ in range(40):
                if cfg.file_revision == revision(second):
                    break
                await asyncio.sleep(0.1)
            assert cfg.file_revision == revision(second)
            assert cfg.site.checkiner == ["beta"]
            assert cfg.file_error is None
        finally:
            if cfg._observer:
                cfg._observer.cancel()
                await asyncio.gather(cfg._observer, return_exceptions=True)
    asyncio.run(scenario())


def test_checkin_only_change_does_not_restart_other_modules():
    cfg = ConfigManager()
    cfg.set(make_config(["alpha"]))
    calls = []
    cfg.on_list_change("telegram.account", lambda a, d: calls.append((a, d)))
    cfg.set(make_config(["beta"]))
    assert calls == []
    changed = make_config(["beta"])
    changed.telegram.account[0].monitor = True
    cfg.set(changed)
    assert len(calls) == 1


def test_reconcile_is_incremental_and_cancels_removed(tmp_path, monkeypatch):
    async def scenario():
        cfg = ConfigManager()
        cfg.set(make_config(["alpha"]))
        cfg.file_revision = "v1"
        monkeypatch.setattr(cm, "config", cfg)
        monkeypatch.setattr(cm, "get_cls", fake_classes)
        monkeypatch.setenv("EK_RUNTIME_DIR", str(tmp_path))

        async def sleeping(self):
            await asyncio.Event().wait()

        monkeypatch.setattr(Scheduler, "schedule", sleeping)
        monkeypatch.setattr(Scheduler, "next_time", property(lambda self: datetime(2030, 1, 1)))
        manager = cm.CheckinerManager()
        try:
            await manager.reconcile()
            alpha = next(iter(manager.tasks))
            original = manager.tasks[alpha]
            await asyncio.sleep(0)
            assert read_json(tmp_path / "status.json")["revision"] == "v1"
            cfg.set(make_config(["alpha", "beta"]))
            cfg.file_revision = "v2"
            await manager.reconcile()
            assert manager.tasks[alpha] is original
            assert len(manager.tasks) == 2
            assert read_json(tmp_path / "status.json")["revision"] == "v2"
            cfg.set(make_config(["beta"]))
            cfg.file_revision = "v3"
            await manager.reconcile()
            assert original.cancelled()
            assert alpha not in manager.tasks
            beta = next(iter(manager.tasks))
            before = manager.tasks[beta]
            await manager.reconcile()
            assert manager.tasks[beta] is before
            cfg.set(make_config([]))
            cfg.file_revision = "v4"
            await manager.reconcile()
            assert before.cancelled()
            assert not manager.tasks
            assert read_json(tmp_path / "status.json")["sites"] == []
            assert read_json(tmp_path / "status.json")["revision"] == "v4"
            cfg.set(make_config(["alpha"]))
            cfg.file_revision = "v5"
            await manager.reconcile()
            assert len(manager.tasks) == 1
            assert next(iter(manager.tasks.values())) is not original
        finally:
            for task in manager.tasks.values():
                task.cancel()
            await asyncio.gather(*manager.tasks.values(), return_exceptions=True)
    asyncio.run(scenario())


def test_plan_rejects_invalid_site_and_concurrency(monkeypatch):
    monkeypatch.setattr(cm, "get_cls", fake_classes)
    with pytest.raises(ValueError):
        cm.CheckinerManager.plan(make_config(["bad"]))
    with pytest.raises(ValueError):
        cm.CheckinerManager.plan(make_config(["alpha"], concurrency=0))
    assert not cm.CheckinerManager.plan(make_config([]))


def test_scheduler_cancel_propagates_to_running_task():
    async def scenario():
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def work(_):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        scheduler = Scheduler(work, debug_cron=False, cancel_running=True)
        scheduler._get_next_time = lambda: datetime.now() - timedelta(seconds=1)
        task = asyncio.create_task(scheduler.schedule())
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert cancelled.is_set()
    asyncio.run(scenario())


def test_range_validation():
    with pytest.raises(ValueError):
        Scheduler.from_str(lambda _: None, "<9,2>", "12:00", debug_cron=False)
    scheduler = Scheduler.from_str(lambda _: None, "<2,9>", "12:00", debug_cron=False)
    assert scheduler.days == [2, 9]


def test_manual_duplicate_and_history(monkeypatch, tmp_path):
    async def scenario():
        cfg = ConfigManager()
        cfg.set(make_config(["alpha"]))
        monkeypatch.setattr(cm, "config", cfg)
        monkeypatch.setattr(cm, "get_cls", fake_classes)
        monkeypatch.setenv("EK_RUNTIME_DIR", str(tmp_path))
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        class Session:
            def __init__(self, accounts): self.accounts = accounts
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def __aiter__(self):
                yield self.accounts[0], object()
        class Link:
            def __init__(self, client): pass
            async def auth(self, *args, **kwargs): return True
        class Checker:
            name = "alpha"
            def __init__(self, *args, **kwargs): pass
            async def _start(self):
                calls.append(1)
                entered.set()
                await release.wait()
                return SimpleNamespace(status=cm.RunStatus.SUCCESS, status_info="ok", next_time=None)
        monkeypatch.setattr(cm, "ClientsSession", Session)
        monkeypatch.setattr(cm, "Link", Link)
        monkeypatch.setattr(cm.RunContext, "prepare", lambda *args, **kwargs: SimpleNamespace(reschedule=0))
        manager = cm.CheckinerManager()
        manager.specs = manager.plan(cfg)
        key = next(iter(manager.specs))
        spec = manager.specs[key]
        manager.specs[key] = (*spec[:2], Checker, *spec[3:])
        task = manager.launch(key, instant=True)
        await asyncio.wait_for(entered.wait(), 1)
        await manager.execute(key, instant=True)
        release.set()
        await task
        await manager.execute(key, instant=False)
        assert len(calls) == 1
        assert read_json(tmp_path / "history.json")[manager.history_key(key)][-1]["status"] == "SUCCESS"
    asyncio.run(scenario())
