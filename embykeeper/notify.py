import asyncio
import logging

from loguru import logger

from embykeeper.log import formatter
from embykeeper.config import config
from embykeeper.apprise import AppriseStream

debug_logger = logger.bind(scheme="debugtool")
logger = logger.bind(scheme="notifier", nonotify=True)

stream_log = None
stream_msg = None
handler_log_id = None
handler_msg_id = None
change_handle_telegram = None
change_handle_notifier = None


async def _stop_notifier():
    global stream_log, stream_msg, handler_log_id, handler_msg_id

    # Remove sinks before draining queues; no new messages can enter old sinks.
    for handler, stream in ((handler_log_id, stream_log), (handler_msg_id, stream_msg)):
        if handler is not None:
            if isinstance(stream, AppriseStream):
                # Loguru's enqueued sink may wait for a network request.
                await asyncio.get_running_loop().run_in_executor(None, logger.remove, handler)
            else:
                logger.remove(handler)
    handler_log_id = handler_msg_id = None
    streams = [s for s in (stream_log, stream_msg) if s is not None]
    stream_log = stream_msg = None
    for stream in streams:
        stream.close()
    if streams:
        try:
            await asyncio.wait_for(asyncio.gather(*(s.join() for s in streams)), 25)
        except asyncio.TimeoutError:
            logger.warning("旧通知队列清理超时，已停止旧通知通道.")


def _handle_config_change(*args):
    async def _async():
        global stream_log, stream_msg

        await _stop_notifier()
        if config.notifier and config.notifier.enabled:
            streams = await start_notifier()
            if streams:
                stream_log, stream_msg = streams

    logger.debug("正在刷新 Telegram 消息通知.")
    asyncio.create_task(_async())


def _handle_telegram_config_change(old, new):
    # A site's checkin selection is unrelated to the notifier's login identity.
    def identities(accounts):
        return [(a.phone, a.api_id, a.api_hash, a.session, a.enabled) for a in (accounts or [])]
    if identities(old) != identities(new):
        _handle_config_change(old, new)


async def start_notifier(*, register_callbacks=True, snapshot=None):
    """消息通知初始化函数."""
    global stream_log, stream_msg, handler_log_id, handler_msg_id, change_handle_telegram, change_handle_notifier

    def _filter_log(record):
        notify = record.get("extra", {}).get("log", None)
        nonotify = record.get("extra", {}).get("nonotify", None)
        if (not nonotify) and (notify or record["level"].no == logging.ERROR):
            return True
        else:
            return False

    def _filter_msg(record):
        notify = record.get("extra", {}).get("msg", None)
        nonotify = record.get("extra", {}).get("nonotify", None)
        if (not nonotify) and notify:
            return True
        else:
            return False

    def _formatter(record):
        return "{level}#" + formatter(record)

    cfg = config if snapshot is None else snapshot
    notifier = cfg.notifier
    if not notifier or not notifier.enabled:
        if register_callbacks and not change_handle_notifier:
            change_handle_notifier = config.on_change("notifier", _handle_config_change)
        return None

    if notifier.method == "apprise":
        if not notifier.apprise_uri:
            logger.error("Apprise URI 未配置, 无法发送消息推送.")
            return None

        logger.info("关键消息将通过 Apprise 推送.")
        stream_log = AppriseStream(uri=notifier.apprise_uri)
        handler_log_id = logger.add(
            stream_log,
            format=_formatter,
            filter=_filter_log,
            enqueue=True,
        )
        stream_msg = AppriseStream(uri=notifier.apprise_uri)
        handler_msg_id = logger.add(
            stream_msg,
            format=_formatter,
            filter=_filter_msg,
            enqueue=True,
        )
        if register_callbacks and not change_handle_notifier:
            change_handle_notifier = config.on_change("notifier", _handle_config_change)
        return stream_log, stream_msg

    # Default to telegram
    accounts = (cfg.telegram.account or []) if cfg.telegram else []
    account = None
    if isinstance(notifier.account, int) and notifier.account > 0:
        try:
            account = accounts[notifier.account - 1]
        except IndexError:
            pass
    elif isinstance(notifier.account, str):
        for a in accounts:
            if a.phone == notifier.account:
                account = a
                break

    if account:
        from .telegram.session import ClientsSession
        from .telegram.log import TelegramStream

        async with ClientsSession([account]) as clients:
            async for a, tg in clients:
                logger.info(f'计划任务的关键消息将通过 Embykeeper Bot 发送至 "{account.phone}" 账号.')
                break
            else:
                logger.error(f'无法连接到 "{account.phone}" 账号, 无法发送日志推送.')
                return None

        stream_log = TelegramStream(
            account=account,
            instant=notifier.immediately,
        )
        handler_log_id = logger.add(
            stream_log,
            format=_formatter,
            filter=_filter_log,
        )
        stream_msg = TelegramStream(
            account=account,
            instant=True,
        )
        handler_msg_id = logger.add(
            stream_msg,
            format=_formatter,
            filter=_filter_msg,
        )
        if register_callbacks and not change_handle_telegram:
            change_handle_telegram = config.on_change("telegram.account", _handle_telegram_config_change)
        if register_callbacks and not change_handle_notifier:
            change_handle_notifier = config.on_change("notifier", _handle_config_change)
        return stream_log, stream_msg
    else:
        logger.error(f"无法找到消息推送所配置的 Telegram 账号.")
        if register_callbacks and not change_handle_notifier:
            change_handle_notifier = config.on_change("notifier", _handle_config_change)
        return None


async def debug_notifier():
    streams = await start_notifier()
    if streams:
        logger.info("以下是发送的日志:")
        debug_logger.bind(msg=True).info("这是一条用于测试的即时消息, 使用 debug_notify 触发 😉.")
        debug_logger.bind(log=True).info("这是一条用于测试的日志消息, 使用 debug_notify 触发 😉.")
        if config.notifier.method == "apprise":
            logger.info("已尝试发送, 请至 Apprise 配置的接收端查看.")
        elif config.notifier.method == "telegram":
            logger.info("已尝试发送, 请至 @embykeeper_bot 查看.")
        await asyncio.gather(*[stream.join() for stream in streams if stream])
    else:
        logger.error("您当前没有配置有效的日志通知 (未启用日志通知或未配置账号), 请检查配置文件.")



class HotNotifierManager:
    """Single owner for all notification sinks in the local Web worker."""

    def __init__(self):
        self.applied_revision = None
        self.attempted_revision = None
        self.signature = object()
        self.state = "updating"
        self.error = None
        config.on_validate(self.validate)

    @staticmethod
    def validate_settings(cfg):
        notifier = cfg.notifier
        if not notifier or not notifier.enabled:
            return
        if notifier.method == "apprise":
            import apprise
            try:
                valid = bool(notifier.apprise_uri and apprise.Apprise().add(notifier.apprise_uri))
            except Exception:
                valid = False
            if not valid:
                raise ValueError("Apprise 通知地址无效或不受支持")
        elif notifier.method == "telegram":
            accounts = (cfg.telegram.account or []) if cfg.telegram else []
            key = notifier.account
            valid = (0 < key <= len(accounts)) if isinstance(key, int) else any(
                a.phone == key for a in accounts
            )
            if not valid:
                raise ValueError("Telegram 通知账号不存在")
        else:
            raise ValueError("通知方式仅支持 Telegram 或 Apprise")

    def validate(self, candidate):
        if candidate.notifier != config.notifier:
            self.validate_settings(candidate)

    def runtime_status(self):
        return {"state": self.state, "revision": self.applied_revision,
                "attempted": self.attempted_revision, "error": self.error}

    async def reconcile(self):
        from types import SimpleNamespace
        snapshot = SimpleNamespace(notifier=config.notifier, telegram=config.telegram)
        target = config.file_revision
        settings = snapshot.notifier
        signature = settings.model_dump() if settings else None
        self.attempted_revision = target
        if signature == self.signature and not self.error:
            self.applied_revision = target
            return
        self.state = "updating"
        self.error = None
        try:
            self.validate_settings(snapshot)
            await _stop_notifier()
            # All settings are captured before awaiting network initialization.
            streams = await asyncio.wait_for(
                start_notifier(register_callbacks=False, snapshot=snapshot), 50
            )
            if settings and settings.enabled and not streams:
                raise RuntimeError("notification initialization failed")
            self.signature = signature
            self.state = "active" if streams else "disabled"
            self.applied_revision = target
        except Exception as exc:
            await _stop_notifier()
            self.state = "unavailable"
            self.error = "消息通知初始化失败，请检查通知配置及运行日志"
            logger.error("消息通知配置更新失败: {}", type(exc).__name__)

    async def run(self):
        first = True
        try:
            while True:
                if first or self.attempted_revision != config.file_revision:
                    first = False
                    await self.reconcile()
                await asyncio.sleep(0.25)
        finally:
            await _stop_notifier()
