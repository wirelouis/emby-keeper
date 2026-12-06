from eventlet.patcher import monkey_patch

monkey_patch()

import binascii
import base64
import re
import atexit
import os
import pty
import select
import fcntl
import struct
from subprocess import Popen, PIPE, run as run_subprocess, TimeoutExpired
import json
import sys
import termios
import threading
import time
import signal
from pathlib import Path
import uuid
from datetime import datetime

import tomlkit
import typer
from loguru import logger
from flask import Flask, render_template, request, redirect, url_for, jsonify, abort, Blueprint
from flask_socketio import SocketIO
from flask_login import LoginManager, login_user, login_required, current_user
from werkzeug.middleware.proxy_fix import ProxyFix


try:
    import tomllib
except ImportError:
    import tomli as tomllib

from embykeeper.config import config as ek_config
from embykeeper.cache import cache as ek_cache
from embykeeper.schema import Config
from embykeeper.runtime import atomic_write, read_json, write_json, revision, account_id
from embykeeper.web_runtime import MODULES, module_summary, validate_interval, validate_time_range
from embykeeper.site_config import editor_view, apply_editor, catalog_context

from . import __version__

cli = typer.Typer()
app = Flask(__name__, static_folder="templates/assets", static_url_path=None)

# Apply the ProxyFix middleware to make the app aware of the proxy
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1, x_prefix=1)

app.config["SECRET_KEY"] = os.urandom(24)
app.config["BASE_PREFIX"] = "/"

socketio = SocketIO(app, cors_allowed_origins="*")
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "main.login"

app.config["lock"] = threading.Lock()
app.config["args"] = []
app.config["fd"] = None
app.config["proc"] = None
app.config["hist"] = ""
app.config["faillog"] = []
app.config["config"] = ""

version = f"V{__version__}"


@app.context_processor
def workspace_context():
    vendor = Path(app.static_folder) / "vendor"
    return {
        "version": version,
        "local_web": bool(app.config.get("local_config")),
        "vendor_assets": all((vendor / name).is_file() for name in (
            "xterm.js", "xterm.css", "addon-fit.js", "addon-search.js",
            "socket.io.min.js", "codemirror.js", "codemirror.css", "toml.js",
        )),
    }

# 创建蓝图
bp = Blueprint("main", __name__)


class DummyUser:
    def is_authenticated(self):
        return True

    def is_active(self):
        return True

    def is_anonymous(self):
        return False

    def get_id(self):
        return 0


@login_manager.user_loader
def load_user(_):
    return DummyUser()


def exit_handler():
    proc = app.config["proc"]
    if proc:
        kill_proc(proc)


@bp.route("/")
def index():
    return redirect(url_for("main.dashboard") if app.config.get("local_config") else url_for("main.console"))


def is_authenticated():
    webpass = os.environ.get("EK_WEBPASS")
    if (not webpass) or current_user.is_authenticated:
        return True
    else:
        return False


@bp.route("/console")
@login_required
def console():
    return render_template("console.html", version=version, prefix=app.config["BASE_PREFIX"])


@bp.route("/login", methods=["GET"])
def login():
    return render_template("login.html", version=version, prefix=app.config["BASE_PREFIX"])


@bp.route("/login", methods=["POST"])
def login_submit():
    password = request.form.get("password", "")
    webpass = os.environ.get("EK_WEBPASS", "")
    if not webpass:
        emsg = "后台没有设置控制台密码, 无法登录."
    elif sum(t > time.time() - 3600 for t in app.config["faillog"][-5:]) == 5:
        emsg = "一小时内有过多次失败登录, 请稍后再试."
    else:
        if password == webpass:
            login_user(DummyUser())
            return redirect(request.args.get("next") or url_for("main.index"))
        else:
            emsg = "密码错误, 请重试."
            app.config["faillog"].append(time.time())
    return render_template("login.html", emsg=emsg, version=version, prefix=app.config["BASE_PREFIX"])


@bp.route("/config", methods=["GET"])
@login_required
def config():
    return render_template("config.html", version=version, prefix=app.config["BASE_PREFIX"])


@bp.route("/config/current", methods=["GET"])
def config_current():
    if not is_authenticated():
        return "Not authenticated", 401
    if app.config.get("local_config") and app.config["local_config"].is_file():
        raw = app.config["local_config"].read_bytes()
        response = jsonify(raw.decode("utf-8"))
        response.headers["X-Config-Revision"] = revision(raw)
        response.headers["Cache-Control"] = "no-store"
        return response, 200
    if not app.config["mongodb"]:
        data = app.config["config"]
    else:
        data = ek_cache.get("config", None)
    if not data:
        return "Config missing", 404
    try:
        data = base64.b64decode(re.sub(r"\s+", "", data).encode()).decode()
    except binascii.Error:
        logger.error("Config string malformed.")
        return "Config malformed", 400
    if isinstance(data, bytes):
        logger.error("Config string malformed.")
        return "Config malformed", 400
    return jsonify(data), 200


@bp.route("/config/example", methods=["GET"])
def config_example():
    if not is_authenticated():
        return "Not authenticated", 401
    example, _ = Popen(["embykeeper", "--example-config"], stdout=PIPE, text=True).communicate()
    return jsonify(example), 200


@bp.route("/config/save", methods=["POST"])
def config_save():
    if not is_authenticated():
        return "Not authenticated", 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "请求格式无效"}), 400
    data = body.get("config")
    # Parse with tomllib to get clean dict without comments
    try:
        clean_dict = tomllib.loads(data)
        Config.model_validate(clean_dict)
    except (TypeError, ValueError):
        return jsonify({"error": "配置格式或字段无效"}), 400
    if app.config.get("local_config"):
        with app.config["lock"]:
            local = app.config["local_config"]
            if body.get("revision") != revision(local.read_bytes()):
                return jsonify({"error": "配置已变化，请重新加载后保存"}), 409
            atomic_write(local, data.encode("utf-8"))
        return jsonify({"revision": revision(data.encode("utf-8")), "saved": True}), 200
    # Use tomlkit to convert back to TOML string
    clean_data = tomlkit.dumps(clean_dict)
    encoded_data = base64.b64encode(clean_data.encode()).decode()
    if not app.config["mongodb"]:
        app.config["config"] = encoded_data
        return jsonify(encoded_data), 200
    else:
        ek_cache.set("config", encoded_data)
        return "", 200


@bp.route("/checkins", methods=["GET"])
@login_required
def checkins():
    return render_template("checkins.html", prefix=app.config["BASE_PREFIX"])


def local_status():
    local = app.config.get("local_config")
    proc = app.config.get("proc")
    if not local:
        return {"available": False, "error": "签到面板目前仅支持本地 Docker 配置"}
    status = read_json(app.config["runtime_dir"] / "status.json", {}) or {}
    try:
        current = revision(local.read_bytes())
    except OSError:
        return {"available": True, "online": False, "applied": False, "error": "配置文件暂不可读"}
    try:
        fresh = 0 <= (datetime.now() - datetime.fromisoformat(status["at"])).total_seconds() < 12
    except (KeyError, ValueError, TypeError):
        fresh = False
    online = bool(proc and proc.poll() is None and status.get("pid") == proc.pid and fresh
                  and status.get("instance") == app.config.get("runtime_instance")
                  and app.config.get("runtime_instance"))
    return {**status, "available": True, "online": online, "desired": current,
            "applied": online and status.get("revision") == current and not status.get("error")}


@bp.route("/checkins/status")
@login_required
def checkin_status():
    status = local_status()
    if status.get("available"):
        try:
            cfg = Config.model_validate(tomllib.loads(app.config["local_config"].read_text(encoding="utf-8")))
            status["accounts"] = [{"id": account_id(a.phone), "name": a.get_phone_masked(a.phone),
                                   "enabled": bool(a.enabled and a.checkiner)}
                                  for a in cfg.telegram.account or []]
            status["configured_sites"] = {}
            for a in cfg.telegram.account or []:
                settings = a.checkiner_config or cfg.checkiner
                status["configured_sites"][account_id(a.phone)] = sorted(
                    k for k, v in (settings.model_extra or {}).items() if isinstance(v, dict)
                ) if settings else []
        except Exception:
            status["accounts"] = []
        status.setdefault("catalog", [])
    worker = worker_status()
    status["restart_required"] = bool(worker.get("restart_required"))
    status["restore_available"] = bool(worker.get("restore_available"))
    if worker.get("online") and worker.get("modules", {}).get("checkiner") == "not_loaded":
        status["error"] = "当前启动参数未加载签到模块"
        status["applied"] = False
    response = jsonify(status)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/checkins/change", methods=["POST"])
@login_required
def checkin_change():
    local = app.config.get("local_config")
    if not local:
        return jsonify({"error": "当前部署方式不支持"}), 409
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "请求格式无效"}), 400
    changes = body.get("changes")
    if changes is None:
        changes = [{"site": body.get("site"), "enabled": body.get("enabled")}]
    if not isinstance(changes, list) or not 1 <= len(changes) <= 200:
        return jsonify({"error": "站点选择无效"}), 400
    for change in changes:
        if not isinstance(change, dict):
            return jsonify({"error": "站点选择无效"}), 400
        site = change.get("site")
        if not isinstance(site, str) or not re.fullmatch(r"\w+|templ_\w+<@?\w+>", site) or site in ("all", "sgk"):
            return jsonify({"error": "站点名称无效"}), 400
        if not isinstance(change.get("enabled"), bool):
            return jsonify({"error": "启用状态无效"}), 400
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return jsonify({"error": "配置已变化，请刷新后重试"}), 409
            doc = tomlkit.parse(raw.decode("utf-8"))
            cfg = Config.model_validate(tomllib.loads(raw.decode("utf-8")))
            for i, a in enumerate(cfg.telegram.account or []):
                if account_id(a.phone) != body.get("account"):
                    continue
                if not a.enabled or not a.checkiner:
                    return jsonify({"error": "请先启用账号签到功能"}), 409
                names = a.site.checkiner if a.site and a.site.checkiner is not None else (
                    cfg.site.checkiner if cfg.site else None)
                # Telegram adapters import asyncio-dependent libraries. Never import
                # them in an Eventlet request greenlet: use a clean Python process.
                result = run_subprocess(
                    [sys.executable, "-m", "embykeeper.telegram.checkin_selection"],
                    input=json.dumps({"names": names, "changes": changes}),
                    capture_output=True, text=True, timeout=25,
                )
                if result.returncode:
                    logger.warning("签到站点校验子进程异常退出: {}", result.returncode)
                    return jsonify({"error": "站点校验服务暂不可用"}), 503
                try:
                    resolved = json.loads(result.stdout)
                except ValueError:
                    logger.warning("签到站点校验子进程返回了无效响应")
                    return jsonify({"error": "站点校验服务返回异常"}), 503
                if "error" in resolved:
                    return jsonify({"error": resolved["error"]}), 400
                selected = resolved["selected"]
                # Preserve both modern [[telegram.account]] and legacy [[telegram]].
                telegram = doc["telegram"]
                account = telegram["account"][i] if isinstance(telegram, dict) else telegram[i]
                if "site" not in account:
                    account["site"] = tomlkit.inline_table()
                account["site"]["checkiner"] = selected
                data = tomlkit.dumps(doc).encode("utf-8")
                Config.model_validate(tomllib.loads(data.decode("utf-8")))
                atomic_write(local, data)
                return jsonify({"saved": True, "revision": revision(data)})
            return jsonify({"error": "账号不存在"}), 404
    except TimeoutExpired:
        return jsonify({"error": "站点校验超时，请稍后重试"}), 503
    except Exception as exc:
        logger.warning("签到配置修改失败: {}", type(exc).__name__)
        return jsonify({"error": "站点配置无法校验或写入，请检查控制台"}), 400


@bp.route("/checkins/run", methods=["POST"])
@login_required
def checkin_run():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "请求格式无效"}), 400
    status = local_status()
    if not status.get("applied"):
        return jsonify({"error": "运行进程未确认当前配置"}), 409
    row = next((r for r in status["sites"] if all(r.get(k) == body.get(k)
                for k in ("account", "site", "variant"))), None)
    if not row or row["running"] or not row.get("scheduled"):
        return jsonify({"error": "站点未启用或正在执行"}), 409
    cid = "command-" + uuid.uuid4().hex
    write_json(app.config["runtime_dir"] / (cid + ".json"),
               {**{k: row[k] for k in ("account", "site", "variant")},
                "pid": status["pid"], "instance": status["instance"],
                "revision": status["revision"], "at": datetime.now().isoformat()})
    return jsonify({"command": cid}), 202


def worker_status():
    local = app.config.get("local_config")
    proc = app.config.get("proc")
    if not local:
        return {"available": False, "online": False, "applied": False}
    root = app.config["runtime_dir"]
    status = read_json(root / "worker.json", {}) or {}
    try:
        desired = revision(local.read_bytes())
    except OSError:
        return {"available": True, "online": False, "applied": False, "error": "配置文件暂不可读"}
    try:
        fresh = 0 <= (datetime.now() - datetime.fromisoformat(status["at"])).total_seconds() < 12
    except (KeyError, ValueError, TypeError):
        fresh = False
    online = bool(proc and proc.poll() is None and fresh and status.get("pid") == proc.pid
                  and status.get("instance") == app.config.get("runtime_instance"))
    restore = False
    try:
        restore = revision((root / "last-good.toml").read_bytes()) != desired
    except OSError:
        pass
    return {**status, "available": True, "online": online,
            "process_running": bool(proc and proc.poll() is None),
            "desired": desired, "restore_available": restore,
            "applied": bool(online and status.get("revision") == desired and status.get("ack") and not status.get("error"))}


@bp.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html", prefix=app.config["BASE_PREFIX"], version=version)


@bp.route("/modules/status")
@login_required
def modules_status():
    state = worker_status()
    if state.get("available"):
        try:
            cfg = Config.model_validate(tomllib.loads(app.config["local_config"].read_text(encoding="utf-8")))
            state["settings"] = module_summary(cfg)
        except Exception:
            state["config_error"] = "当前保存的配置无法解析，请修复或恢复上次有效配置"
    response = jsonify(state)
    response.headers["Cache-Control"] = "no-store"
    return response


def account_doc(doc, kind, index):
    section = doc[kind]
    return section[index] if isinstance(section, list) else section["account"][index]


@bp.route("/modules/change", methods=["POST"])
@login_required
def modules_change():
    local = app.config.get("local_config")
    if not local:
        return jsonify({"error": "当前部署方式不支持"}), 409
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "请求格式无效"}), 400
    module, enabled = body.get("module"), body.get("enabled")
    if module not in MODULES or module == "checkiner" or not isinstance(enabled, bool):
        return jsonify({"error": "模块或启用状态无效"}), 400
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return jsonify({"error": "配置已变化，请刷新后重试"}), 409
            cfg = Config.model_validate(tomllib.loads(raw.decode("utf-8")))
            doc = tomlkit.parse(raw.decode("utf-8"))
            if module == "notifier":
                # Normalize legacy scalar forms, preserve any configured endpoint.
                if "notifier" not in doc or not isinstance(doc["notifier"], dict):
                    doc["notifier"] = tomlkit.inline_table()
                    for key, value in (cfg.notifier.model_dump(exclude_none=True) if cfg.notifier else {}).items():
                        doc["notifier"][key] = value
                doc["notifier"]["enabled"] = enabled
                if "immediately" in body:
                    if not isinstance(body["immediately"], bool):
                        raise ValueError("通知设置无效")
                    doc["notifier"]["immediately"] = body["immediately"]
                if "method" in body:
                    if body["method"] not in ("telegram", "apprise"):
                        raise ValueError("通知方式无效")
                    doc["notifier"]["method"] = body["method"]
                if "account" in body:
                    index = body["account"]
                    if type(index) is not int or index < 1 or index > len(cfg.telegram.account or []):
                        raise ValueError("通知账号无效")
                    doc["notifier"]["account"] = index
                if body.get("apprise_uri"):
                    uri = body["apprise_uri"]
                    if not isinstance(uri, str) or len(uri) > 4096 or "://" not in uri:
                        raise ValueError("通知地址无效")
                    doc["notifier"]["apprise_uri"] = uri
                if enabled and doc["notifier"].get("method") == "apprise" and not doc["notifier"].get("apprise_uri"):
                    raise ValueError("请设置 Apprise URI")
            else:
                index = body.get("index")
                if type(index) is not int or index < 0:
                    raise ValueError("账号选择无效")
                if module in ("emby", "subsonic"):
                    accounts = getattr(cfg, module).account or []
                    if index >= len(accounts):
                        raise ValueError("账号不存在")
                    account = account_doc(doc, module, index)
                    account["enabled"] = enabled
                    for key, validator in (("interval_days", validate_interval), ("time_range", validate_time_range)):
                        if key in body:
                            value = body[key]
                            validator(value)
                            if value:
                                account[key] = value
                            else:
                                account.pop(key, None)
                else:
                    accounts = cfg.telegram.account or []
                    if index >= len(accounts):
                        raise ValueError("账号不存在")
                    account = account_doc(doc, "telegram", index)
                    account[module] = enabled
                    if "sites" in body:
                        names = body["sites"]
                        if not isinstance(names, list) or len(names) > 200 or not all(
                            isinstance(name, str) and re.fullmatch(r"[+-]?(?:\w+|templ_\w+<@?\w+>)", name)
                            for name in names
                        ):
                            raise ValueError("站点列表格式无效")
                        if names:
                            if "site" not in account:
                                account["site"] = tomlkit.inline_table()
                            account["site"][module] = list(dict.fromkeys(names))
                        elif "site" in account:
                            account["site"].pop(module, None)
            data = tomlkit.dumps(doc).encode("utf-8")
            Config.model_validate(tomllib.loads(data.decode("utf-8")))
            atomic_write(local, data)
            return jsonify({"saved": True, "revision": revision(data)})
    except ValueError:
        return jsonify({"error": "设置无效，请检查账号、时间或站点格式"}), 400
    except Exception as exc:
        logger.warning("模块配置修改失败: {}", type(exc).__name__)
        return jsonify({"error": "无法保存模块配置"}), 400


@bp.route("/modules/media", methods=["POST"])
@login_required
def modules_media():
    local = app.config.get("local_config")
    body = request.get_json(silent=True) or {}
    if not local or not isinstance(body, dict):
        return jsonify({"error": "当前部署方式不支持"}), 409
    module, op = body.get("module"), body.get("operation")
    if module not in ("emby", "subsonic") or op not in ("add", "remove"):
        return jsonify({"error": "操作无效"}), 400
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return jsonify({"error": "配置已变化，请刷新后重试"}), 409
            doc = tomlkit.parse(raw.decode("utf-8"))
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
                    else:
                        section["account"] = []
            else:
                row = tomlkit.table()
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
            data = tomlkit.dumps(doc).encode("utf-8")
            Config.model_validate(tomllib.loads(data.decode("utf-8")))
            atomic_write(local, data)
            return jsonify({"saved": True, "revision": revision(data)})
    except Exception as exc:
        logger.warning("媒体账号修改失败: {}", type(exc).__name__)
        return jsonify({"error": "媒体账号设置无效，请检查地址、账号和执行时间"}), 400


def scoped_response(payload, code=200):
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response, code


def scoped_config_request():
    if not is_authenticated():
        return None, None, scoped_response({"error": "请先登录"}, 401)
    local = app.config.get("local_config")
    body = request.get_json(silent=True)
    if not local:
        return None, None, scoped_response({"error": "当前部署方式不支持"}, 409)
    if not isinstance(body, dict):
        return None, None, scoped_response({"error": "请求格式无效"}, 400)
    return local, body, None


@bp.route("/sites/editor", methods=["POST"])
def site_editor():
    local, body, error = scoped_config_request()
    if error:
        return error
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return scoped_response({"error": "配置已变化，请刷新后重新编辑"}, 409)
            result = editor_view(raw.decode("utf-8"), body)
        if body.get("module") == "checkiner":
            # Resolve inherited adapter targets in the isolated asyncio process.
            # Only the validated public site code leaves this Web process.
            try:
                proc = run_subprocess(
                    [sys.executable, "-m", "embykeeper.telegram.site_catalog"],
                    input=json.dumps({"module": "checkiner", "names": [body["site"]],
                                      "bot_defaults": True}),
                    capture_output=True, text=True, timeout=25,
                )
                defaults = json.loads(proc.stdout).get("bot_defaults", []) if not proc.returncode else []
            except (OSError, ValueError, TimeoutExpired):
                defaults = []
            for field in result["fields"]:
                if field["key"] == "bot_username":
                    names = " / ".join("@" + n.lstrip("@") if isinstance(n, str) else str(n) for n in defaults)
                    field["hint"] = ("内置目标：" + names + "；留空恢复默认") if names else "留空使用原适配器目标；部分自定义签到器可能不支持覆盖"
                    field["default_display"] = names
                    break
        return scoped_response({**result, "revision": revision(raw)})
    except Exception as exc:
        logger.warning("站点配置读取失败: {}", type(exc).__name__)
        return scoped_response({"error": "无法读取所选站点配置，请检查高级配置"}, 400)


@bp.route("/sites/save", methods=["POST"])
def site_save():
    local, body, error = scoped_config_request()
    if error:
        return error
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return scoped_response({"error": "配置已变化，请刷新后重新编辑"}, 409)
            data = apply_editor(raw.decode("utf-8"), body).encode("utf-8")
            if data != raw:
                atomic_write(local, data)
        return scoped_response({"saved": True, "changed": data != raw, "revision": revision(data)})
    except Exception as exc:
        # Validation exceptions can contain the actual password or other settings.
        # Never include arbitrary exceptions or submitted TOML in logs or responses.
        logger.warning("站点配置保存失败: {}", type(exc).__name__)
        return scoped_response({"error": "参数无效，未写入配置。请检查字段类型、时间范围及 TOML 语法"}, 400)


@bp.route("/sites/catalog", methods=["POST"])
def site_catalog():
    local, body, error = scoped_config_request()
    if error:
        return error
    try:
        with app.config["lock"]:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return scoped_response({"error": "配置已变化，请刷新后重新打开"}, 409)
            context = catalog_context(raw.decode("utf-8"), body)
        # No credentials or site configuration values are sent to the subprocess.
        result = run_subprocess(
            [sys.executable, "-m", "embykeeper.telegram.site_catalog"],
            input=json.dumps({"module": context["module"], "names": context["names"]}),
            capture_output=True, text=True, timeout=25,
        )
        if result.returncode:
            return scoped_response({"error": "站点目录暂不可用"}, 503)
        resolved = json.loads(result.stdout)
        if "error" in resolved:
            # Keep explicit configured names editable even when adapter resolution fails.
            sites = [{"site": name, "name": name, "selected": None} for name in
                     sorted(set(context["catalog"]) | set(context["configured"]) | {n.lstrip("+") for n in context["names"] or []
                         if not n.startswith("-") and n not in ("all", "sgk")})]
            return scoped_response({"sites": sites, "configured": context["configured"], "warning": resolved["error"],
                                    "scope": context["scope"], "revision": revision(raw)})
        sites = {r["site"]: r for r in resolved["sites"]}
        for name in context["configured"]:
            sites.setdefault(name, {"site": name, "name": name, "selected": False})
        return scoped_response({"sites": list(sites.values()), "configured": context["configured"],
                                "scope": context["scope"], "revision": revision(raw)})
    except TimeoutExpired:
        return scoped_response({"error": "站点目录解析超时"}, 503)
    except Exception as exc:
        logger.warning("站点目录读取失败: {}", type(exc).__name__)
        return scoped_response({"error": "无法读取站点目录，请检查配置"}, 400)


@bp.route("/config/restore", methods=["POST"])
@login_required
def config_restore():
    local = app.config.get("local_config")
    body = request.get_json(silent=True) or {}
    if not local or not isinstance(body, dict):
        return jsonify({"error": "当前部署方式不支持"}), 409
    try:
        with app.config["lock"]:
            if revision(local.read_bytes()) != body.get("revision"):
                return jsonify({"error": "配置已变化，请刷新后重试"}), 409
            previous = (app.config["runtime_dir"] / "last-good.toml").read_bytes()
            Config.model_validate(tomllib.loads(previous.decode("utf-8")))
            atomic_write(local, previous)
            return jsonify({"saved": True, "revision": revision(previous)})
    except (OSError, ValueError):
        return jsonify({"error": "没有可用的上次有效配置"}), 409


@bp.route("/modules/restart", methods=["POST"])
@login_required
def modules_restart():
    local = app.config.get("local_config")
    body = request.get_json(silent=True) or {}
    if not local or not isinstance(body, dict) or body.get("confirmed") is not True:
        return jsonify({"error": "请确认重启运行进程"}), 400
    with app.config["lock"]:
        try:
            raw = local.read_bytes()
            if revision(raw) != body.get("revision"):
                return jsonify({"error": "配置已变化，请刷新后重试"}), 409
            Config.model_validate(tomllib.loads(raw.decode("utf-8")))
            status = worker_status()
            if status.get("online") and status.get("error") and not status.get("restart_required"):
                return jsonify({"error": "当前配置存在错误，请先修复或恢复有效配置"}), 409
            proc = app.config["proc"]
            old_fd = app.config["fd"]
            app.config["fd"] = None
            app.config["proc"] = None
            if proc and proc.poll() is None:
                kill_proc(proc)
                if proc.poll() is None:
                    app.config["proc"] = proc
                    app.config["fd"] = old_fd
                    return jsonify({"error": "旧进程尚未停止"}), 503
            if old_fd is not None:
                try:
                    os.close(old_fd)
                except OSError:
                    pass
            app.config["hist"] = ""
            start_proc(instant=False)
            return jsonify({"started": True, "instance": app.config["runtime_instance"]}), 202
        except Exception as exc:
            logger.warning("运行进程重启失败: {}", type(exc).__name__)
            return jsonify({"error": "启动失败，请查看控制台"}), 500


@bp.route("/healthz")
def healthz():
    return "200 OK"


@bp.route("/heartbeat")
def heartbeat():
    if app.config["proc"] is None or app.config["proc"].poll() is not None:
        start_proc()
        return jsonify({"status": "restarted", "pid": app.config["proc"].pid}), 201
    else:
        return jsonify({"status": "running", "pid": app.config["proc"].pid}), 200


@app.errorhandler(404)
def page_not_found(e):
    return render_template("404.html", version=version, prefix=app.config["BASE_PREFIX"]), 404


@socketio.on("pty-input", namespace="/pty")
def pty_input(data):
    if not is_authenticated():
        return
    with app.config["lock"]:
        if app.config["fd"]:
            i = data["input"].encode()
            os.write(app.config["fd"], i)


def set_size(fd, row, col, xpix=0, ypix=0):
    logger.debug(f"Resizing pty to: {row} {col}.")
    size = struct.pack("HHHH", row, col, xpix, ypix)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, size)


@socketio.on("resize", namespace="/pty")
def resize(data):
    logger.debug("Received resize socketio signal.")
    if not is_authenticated():
        return
    with app.config["lock"]:
        if app.config["fd"]:
            set_size(app.config["fd"], data["rows"], data["cols"])


@socketio.on("connect", namespace="/pty")
def handle_connect(auth=None):
    if not is_authenticated():
        return False
    logger.debug(f"Console connected from {request.sid}")


@socketio.on("disconnect", namespace="/pty")
def handle_disconnect(reason=""):
    logger.debug(f"Console disconnected from {request.sid} ({reason})")


@socketio.on_error_default
def default_error_handler(e):
    logger.error(f"SocketIO error occurred: {str(e)}")


def read_and_forward_pty_output(instance):
    threading.current_thread().name = "pty_reader"
    max_read_bytes = 1024 * 20
    while app.config.get("runtime_instance") == instance:
        if app.config["fd"]:
            try:
                with app.config["lock"]:
                    if app.config["fd"] and app.config.get("runtime_instance") == instance:
                        (data, _, _) = select.select([app.config["fd"]], [], [], 1.0)
                        if data:
                            output = os.read(app.config["fd"], max_read_bytes).decode(errors="ignore")
                            app.config["hist"] += output
                            socketio.emit("pty-output", {"output": output}, namespace="/pty")
                    else:
                        break
            except (select.error, OSError):
                break
        else:
            break
    logger.debug("PTY reader task ended")


def disconnect_on_proc_exit(proc: Popen):
    returncode = proc.wait()
    if proc == app.config["proc"]:
        logger.debug(f"Command exited with return code {returncode}.")
        output = f"\r\n\n程序已退出, 返回值 {returncode}. " "\r\n请您刷新页面以重新启动程序."
        app.config["hist"] += output
        socketio.emit("pty-output", {"output": output}, namespace="/pty")


def start_proc(instant=False):
    master_fd, slave_fd = pty.openpty()
    args = ["embykeeper", *app.config["args"]]
    if instant:
        args.append("--instant")
    local = app.config.get("local_config")
    if local and local.is_file():
        args = [a for a in args if a not in ("--public", "-P")]
        args.append(str(local))
    app.config["runtime_instance"] = uuid.uuid4().hex
    p = Popen(
        args,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env={
            **os.environ,
            "EK_CONFIG": "" if local and local.is_file() else app.config["config"],
            "EK_RUNTIME_DIR": str(app.config["runtime_dir"]) if local and local.is_file() else "",
            "EK_RUNTIME_INSTANCE": app.config["runtime_instance"],
            "EK_MONGODB": app.config["mongodb"],
            "TZ": "Asia/Shanghai",
        },
        preexec_fn=os.setsid,
    )
    os.close(slave_fd)
    socketio.start_background_task(target=disconnect_on_proc_exit, proc=p)
    atexit.register(exit_handler)
    app.config["fd"] = master_fd
    app.config["proc"] = p
    logger.debug(f"Embykeeper started at: {p.pid}.")
    socketio.start_background_task(target=read_and_forward_pty_output, instance=app.config["runtime_instance"])


@socketio.on("embykeeper_start", namespace="/pty")
def start(data, auth=True):
    logger.debug(f"Received embykeeper_start socketio signal from {request.sid}.")
    if not is_authenticated():
        logger.debug("Authentication failed.")
        return
    with app.config["lock"]:
        if app.config["fd"] and app.config["proc"] and app.config["proc"].poll() is None:
            logger.debug("Existing process found, resizing and sending history.")
            set_size(app.config["fd"], data["rows"], data["cols"])
            socketio.sleep(0.1)
            socketio.emit("pty-output", {"output": app.config["hist"]}, namespace="/pty", to=request.sid)
            logger.debug(f"Sent pty-output to {request.sid}, length: {len(app.config['hist'])}.")
        else:
            logger.debug("Starting new process.")
            start_proc(instant=data.get("instant", False))
            set_size(app.config["fd"], data["rows"], data["cols"])


@socketio.on("embykeeper_kill", namespace="/pty")
def kill():
    logger.debug("Received embykeeper_kill socketio signal.")
    if not is_authenticated():
        return
    with app.config["lock"]:
        proc = app.config["proc"]
        if proc is not None:
            app.config["fd"] = None
            app.config["proc"] = None
            app.config["hist"] = ""
            kill_proc(proc)
            proc.wait()


def kill_proc(proc: Popen):
    try:
        proc.send_signal(signal.SIGINT)
        for _ in range(50):
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        logger.debug(f"Embykeeper killed: {proc.pid}.")
    except Exception as e:
        logger.error(f"Error killing process: {e}")


def set_static_url_path(app, prefix):
    app.static_url_path = f"{prefix}/assets"
    app.view_functions.pop("static", None)
    app.add_url_rule(
        f"{app.static_url_path}/<path:filename>", endpoint="static", view_func=app.send_static_file
    )


@cli.command(context_settings={"ignore_unknown_options": True, "allow_extra_args": True})
def run(
    ctx: typer.Context,
    port: int = typer.Option(1818, envvar="PORT", show_envvar=False),
    host: str = "0.0.0.0",
    debug: bool = False,
    wait: bool = False,
    prefix: str = typer.Option("", envvar="EK_BASE_PREFIX", help="Base URL prefix (e.g. /ek)"),
):
    app.config["args"] = ctx.args
    app.config["BASE_PREFIX"] = prefix.rstrip("/")
    set_static_url_path(app, app.config["BASE_PREFIX"])
    # 注册蓝图时设置 url_prefix
    app.register_blueprint(bp, url_prefix=app.config["BASE_PREFIX"])
    app.config["config"] = os.environ.get("EK_CONFIG", "")
    app.config["mongodb"] = os.environ.get("EK_MONGODB", "")
    if os.environ.get("EK_IN_DOCKER") and not app.config["mongodb"]:
        local = Path("/app/config.toml")
        app.config["local_config"] = local
        app.config["runtime_dir"] = Path("/app/.ek-runtime")
        if not local.is_file() or not local.stat().st_size:
            if app.config["config"]:
                raw = base64.b64decode(app.config["config"])
                Config.model_validate(tomllib.loads(raw.decode("utf-8")))
                atomic_write(local, raw)
            else:
                atomic_write(local, b"[telegram]\naccount = []\n")
    if app.config["mongodb"]:
        ek_config.set(Config())
        ek_config.mongodb = app.config["mongodb"]
    if not wait:
        start_proc(instant=not bool(app.config.get("local_config")))
    logger.info(f"Embykeeper webserver started at {host}:{port} with prefix {prefix or '/'}")
    socketio.run(app, port=port, host=host, debug=debug)


if __name__ == "__main__":
    cli()
