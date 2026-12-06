"""Resolve site selections in an isolated asyncio process.

Only site names, never account credentials, are passed through stdin/stdout.
The long-running worker still validates the entire candidate before applying it.
"""
import asyncio
import json
import re
import sys
from contextlib import redirect_stdout


async def resolve_selection(payload):
    from embykeeper.config import config
    from embykeeper.schema import Config
    from .dynamic import get_cls

    config.set(Config())
    names = payload.get("names")
    changes = payload.get("changes")
    if changes is None:
        changes = [{"site": payload.get("site"), "enabled": payload.get("enabled")}]
    if (
        not isinstance(changes, list) or not 1 <= len(changes) <= 200
        or (names is not None and (not isinstance(names, list) or not all(isinstance(n, str) for n in names)))
    ):
        raise ValueError("站点选择无效")

    def canonical(cls):
        return getattr(cls, "templ_name", None) or cls.__module__.rsplit(".", 1)[-1]

    selected = {canonical(cls) for cls in get_cls("checkiner", names, strict=True)}
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("站点选择无效")
        site, enabled = change.get("site"), change.get("enabled")
        if (
            not isinstance(site, str)
            or not re.fullmatch(r"\w+|templ_\w+<@?\w+>", site)
            or site in ("all", "sgk")
            or not isinstance(enabled, bool)
        ):
            raise ValueError("站点选择无效")
        requested = get_cls("checkiner", [site], strict=True)
        if not requested:
            raise ValueError("无法加载该站点")
        site = canonical(requested[0])
        if enabled:
            selected.add(site)
        else:
            selected.discard(site)
    return {"selected": sorted(selected)}


def main():
    # Some adapters print during import. Keep stdout exclusively for the JSON protocol.
    with redirect_stdout(sys.stderr):
        try:
            payload = json.load(sys.stdin)
            result = asyncio.run(resolve_selection(payload))
        except ValueError:
            result = {"error": "站点不存在、无法加载或当前站点列表无效"}
        except Exception:
            # Do not return arbitrary exceptions or configuration data to the Web client.
            result = {"error": "站点校验失败，请检查签到器依赖"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
