"""Shared, side-effect-free normalization for a configurable Telegram target."""
import re


def normalize_bot_username(value):
    if type(value) is int and value != 0:
        return value
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("https://t.me/"):
            value = value[len("https://t.me/"):]
        if value.startswith("@"):
            value = value[1:]
        if re.fullmatch(r"-?[0-9]+", value) and int(value) != 0:
            return int(value)
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", value):
            return value
    raise ValueError("Bot 用户名或 ID 无效，请输入 @用户名或数字 ID")
