"""Resolve the existing Telegram selection rules outside the Eventlet process."""
import asyncio
import json
import sys
from contextlib import redirect_stdout


async def resolve(payload):
    from embykeeper.config import config
    from embykeeper.schema import Config
    from .dynamic import get_names, get_cls, extract

    module = payload.get("module")
    names = payload.get("names")
    if module not in ("checkiner", "monitor", "messager", "registrar"):
        raise ValueError("Unknown service")
    if names is not None and (not isinstance(names, list) or len(names) > 1000
                              or not all(isinstance(name, str) for name in names)):
        raise ValueError("Invalid selection")
    config.set(Config())
    classes = get_cls(module, names=names, strict=True)
    if payload.get("bot_defaults") and module == "checkiner":
        defaults = []
        for cls in extract(classes):
            target = getattr(cls, "bot_username", None)
            if isinstance(target, (str, int)) and target not in defaults:
                defaults.append(target)
        return {"bot_defaults": defaults}
    selected = {}
    for cls in classes:
        name = getattr(cls, "templ_name", None) or cls.__module__.rsplit(".", 1)[-1]
        display = getattr(cls, "name", None)
        selected[name] = display if isinstance(display, str) and display else name
    catalog = sorted(set(get_names(module, allow_ignore=True)) | set(selected))
    return {"sites": [{"site": n, "name": selected.get(n, n), "selected": n in selected}
                      for n in catalog]}


def main():
    with redirect_stdout(sys.stderr):
        try:
            result = asyncio.run(resolve(json.load(sys.stdin)))
        except Exception:
            result = {"error": "部分站点无法解析，请检查服务的站点选择规则"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
