"""Exercise the real managers using deterministic offline stand-ins."""
import asyncio
from types import SimpleNamespace

import pytest

from embykeeper.config import ConfigManager
from embykeeper.schema import Config
from embykeeper.schedule import Scheduler
from embykeeper.emby import main as em
from embykeeper import notify
from embykeeper.telegram.checkiner._base import BotCheckin


def media_config(rows):
    return Config.model_validate({"emby": {"account": rows}})


def row(host, **kw):
    return {"url": "https://" + host, "username": "test", "password": "test",
            "interval_days": "10", **kw}


def test_emby_reconcile_preserves_unchanged_tasks_and_reactivates_empty(monkeypatch):
    async def scenario():
        cfg = ConfigManager()
        cfg.set(media_config([row("example.org"), row("example.net")]))
        cfg.file_revision = "v1"
        monkeypatch.setattr(em, "config", cfg)

        async def schedule(self):
            await asyncio.Event().wait()

        monkeypatch.setattr(Scheduler, "schedule", schedule)
        manager = em.HotEmbyManager()
        worker = asyncio.create_task(manager.schedule_all())

        async def applied(rev):
            for _ in range(80):
                if manager.applied_revision == rev:
                    return
                await asyncio.sleep(0.025)
            raise AssertionError("manager did not acknowledge revision")

        try:
            await applied("v1")
            original = dict(manager._tasks)
            first, second = list(original)
            cfg.set(media_config([row("example.org", password="updated"), row("example.net")]))
            cfg.file_revision = "v2"
            await applied("v2")
            assert original[first].cancelled()
            assert manager._tasks[second] is original[second]
            cfg.set(media_config([]))
            cfg.file_revision = "v3"
            await applied("v3")
            assert not manager._tasks
            assert original[second].cancelled()
            assert manager.runtime_status()["state"] == "idle"
            assert not worker.done()
            cfg.set(media_config([row("example.org")]))
            cfg.file_revision = "v4"
            await applied("v4")
            assert len(manager._tasks) == 1
            assert manager.runtime_status()["state"] == "active"
            with pytest.raises(ValueError):
                manager.plan(media_config([row("example.org"), row("example.org")]))
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            assert not manager._tasks

    asyncio.run(scenario())


def test_notifier_reconcile_serializes_and_reports_initialization_failure(monkeypatch):
    async def scenario():
        cfg = ConfigManager()
        cfg.set(Config())
        cfg.file_revision = "v1"
        monkeypatch.setattr(notify, "config", cfg)
        calls = []

        async def stop():
            calls.append("stop")

        async def start(*, register_callbacks, snapshot):
            assert not register_callbacks
            calls.append("start")
            if not snapshot.notifier.enabled:
                return None
            if snapshot.notifier.immediately:
                return None
            return object(), object()

        monkeypatch.setattr(notify, "_stop_notifier", stop)
        monkeypatch.setattr(notify, "start_notifier", start)
        monkeypatch.setattr(notify.HotNotifierManager, "validate_settings", staticmethod(lambda cfg: None))
        manager = notify.HotNotifierManager()
        await manager.reconcile()
        assert manager.runtime_status()["state"] == "disabled"
        assert manager.applied_revision == "v1"
        cfg.set(Config.model_validate({"notifier": {"enabled": True}}))
        cfg.file_revision = "v2"
        await manager.reconcile()
        assert manager.runtime_status()["state"] == "active"
        assert manager.applied_revision == "v2"
        count = len(calls)
        cfg.file_revision = "v3"
        await manager.reconcile()
        assert len(calls) == count
        assert manager.applied_revision == "v3"
        cfg.set(Config.model_validate({"notifier": {"enabled": True, "immediately": True}}))
        cfg.file_revision = "v4"
        await manager.reconcile()
        assert manager.runtime_status()["state"] == "unavailable"
        assert manager.runtime_status()["error"]
        assert manager.applied_revision == "v3"
        cfg.set(Config())
        cfg.file_revision = "v5"
        await manager.reconcile()
        assert manager.runtime_status()["state"] == "disabled"
        assert manager.applied_revision == "v5"

    asyncio.run(scenario())


def test_bot_target_is_instance_override_and_zero_retries_is_respected():
    async def scenario():
        class Checker(BotCheckin):
            bot_username = "OriginalBot"

        client = SimpleNamespace(me=SimpleNamespace(full_name="offline"))
        context = SimpleNamespace(bind_logger=lambda value: value)
        one = Checker(client, context=context, retries=0, config={"bot_username": "@UpdatedBot"})
        other = Checker(client, context=context, retries=4, config={})
        assert one.bot_username == "UpdatedBot"
        assert other.bot_username == "OriginalBot"
        assert Checker.bot_username == "OriginalBot"
        assert one.retries == 0

    asyncio.run(scenario())
