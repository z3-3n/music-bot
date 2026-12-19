"""التحقق من Telegram WebApp initData بالسيرفر (حسب توثيق تلجرام الرسمي).

secret = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
hash   = hex(HMAC_SHA256(key=secret, msg=data_check_string))
data_check_string = كل الحقول ما عدا hash (signature تبقى داخلها) مرتبة أبجدياً key=value بسطر لكل حقل.
initDataUnsafe حق المتصفح ما نثق فيه أبداً — الهوية تطلع من هنا بس.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE_SECONDS = 24 * 3600


class InitDataError(ValueError):
    """initData مرفوضة. reason: empty / malformed / duplicate / no_hash / bad_hash / expired / future / no_user."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _fields(raw: str) -> dict[str, str]:
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise InitDataError("malformed") from exc
    fields: dict[str, str] = {}
    for key, value in pairs:
        if key in fields:                      # مفتاح مكرر = محاولة تلاعب (محلل ياخذ الأول وثاني ياخذ الأخير)
            raise InitDataError("duplicate")
        fields[key] = value
    return fields


def sign(fields: dict[str, str], bot_token: str) -> str:
    check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields) if key != "hash")
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()


def verify_init_data(raw: str, bot_token: str, *, max_age: int = MAX_AGE_SECONDS,
                     now: float | None = None) -> dict:
    """يرجع {"user", "auth_date", "start_param", "chat_type"} أو يرمي InitDataError."""
    if not raw or not bot_token:
        raise InitDataError("empty")
    fields = _fields(raw)
    received = fields.get("hash", "")
    if not received:
        raise InitDataError("no_hash")
    if not hmac.compare_digest(sign(fields, bot_token), received.lower()):
        raise InitDataError("bad_hash")
    now = time.time() if now is None else now
    try:
        auth_date = int(fields.get("auth_date", "0"))
    except ValueError as exc:
        raise InitDataError("malformed") from exc
    if auth_date <= 0 or now - auth_date > max_age:
        raise InitDataError("expired")
    if auth_date > now + 60:
        raise InitDataError("future")
    try:
        user = json.loads(fields.get("user") or "null")
    except ValueError as exc:
        raise InitDataError("malformed") from exc
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        raise InitDataError("no_user")
    return {"user": user, "auth_date": auth_date, "start_param": fields.get("start_param", ""),
            "chat_type": fields.get("chat_type", "")}
