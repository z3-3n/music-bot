import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from zina.config import OWNER_IDS
from zina.db import all_rows, execute, one

# Higher number = higher authority. The group creator and the two Basic deputies
# have owner-level moderation powers; only the actual group owner appoints Basic.
# «استثناء» is deliberately NOT a rank: it is a protection exemption stored in
# the separate ``exemptions`` table (see is_exempt) and grants no authority.
ROLE_POWER = {
    "مميز": 100,
    "ادمن": 200,
    "مدير": 300,
    "منشئ": 400,
    "مالك": 500,
    "مالك اساسي": 600,
    "أساسي": 800,
    "اساسي": 800,
    "مالك المجموعة": 800,
    "مطور": 900,
    "مطور ثانوي": 1000,
}
ROLE_NAMES = ("مطور ثانوي", "مطور", "مالك المجموعة", "اساسي", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز")
EXEMPTION_NAME = "استثناء"
GLOBAL_DEVELOPER_POWER = ROLE_POWER["مطور"]
GROUP_OWNER_POWER = ROLE_POWER["مالك المجموعة"]
BASIC_POWER = ROLE_POWER["اساسي"]
_MEMBER_STATUS_CACHE: dict[tuple[int, int, int], tuple[float, str | None]] = {}
_MEMBER_CACHE_TTL = 3.0


async def _get_member_status(bot: Bot, chat_id: int, user_id: int) -> str | None:
    key = (id(bot), chat_id, user_id)
    now = time.monotonic()
    cached = _MEMBER_STATUS_CACHE.get(key)
    if cached and now - cached[0] < _MEMBER_CACHE_TTL:
        return cached[1]
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        status = member.status
    except TelegramAPIError:
        status = None
    if len(_MEMBER_STATUS_CACHE) > 4096:
        expired = [cache_key for cache_key, value in _MEMBER_STATUS_CACHE.items()
                   if now - value[0] >= _MEMBER_CACHE_TTL]
        for cache_key in expired:
            _MEMBER_STATUS_CACHE.pop(cache_key, None)
    _MEMBER_STATUS_CACHE[key] = (now, status)
    return status


# القنوات: ما فيها أعضاء يتكلمون، بس مشرفين ينشرون ← مشرف القناة = مالكها في البوت.
CHANNEL_IDS: set[int] = set()
_NOT_CHANNEL_IDS: set[int] = set()


def remember_channel(chat_id: int) -> None:
    CHANNEL_IDS.add(chat_id)
    _NOT_CHANNEL_IDS.discard(chat_id)


async def is_channel(bot: Bot, chat_id: int) -> bool:
    if chat_id in CHANNEL_IDS:
        return True
    if chat_id in _NOT_CHANNEL_IDS or chat_id > 0:
        return False
    try:
        chat_type = getattr(await bot.get_chat(chat_id), "type", None)
    except Exception:  # noqa: BLE001 — أي فشل = مو قناة (ما نحفظه؛ نجرب المرة الجاية)
        return False
    if chat_type == "channel":
        remember_channel(chat_id)
        return True
    if len(_NOT_CHANNEL_IDS) > 20000:
        _NOT_CHANNEL_IDS.clear()
    _NOT_CHANNEL_IDS.add(chat_id)
    return False


# «تغير يوزر المالك»: مالك القروب داخل البوت بس (حتى لو عضو عادي بتيليجرام).
_BOT_OWNER_CACHE: dict[int, tuple[float, int | None]] = {}
_BOT_OWNER_TTL = 30.0


def clear_bot_owner_cache(chat_id: int | None = None) -> None:
    if chat_id is None:
        _BOT_OWNER_CACHE.clear()
    else:
        _BOT_OWNER_CACHE.pop(chat_id, None)


async def bot_group_owner(chat_id: int) -> int | None:
    """مالك القروب اللي انحدد بالبوت (None = مالك تيليجرام الأصلي)."""
    now = time.monotonic()
    cached = _BOT_OWNER_CACHE.get(chat_id)
    if cached and now - cached[0] < _BOT_OWNER_TTL:
        return cached[1]
    try:
        row = await one("SELECT user_id FROM group_bot_owner WHERE chat_id=?", (chat_id,))
    except Exception:  # noqa: BLE001 — جدول ناقص ما يوقف الصلاحيات
        row = None
    value = int(row[0]) if row else None
    if len(_BOT_OWNER_CACHE) > 4096:
        _BOT_OWNER_CACHE.clear()
    _BOT_OWNER_CACHE[chat_id] = (now, value)
    return value


async def _owner_status(bot: Bot, chat_id: int, user_id: int) -> str | None:
    """حالة العضو بعد «تغير يوزر المالك»: المحدد = creator، ومالك تيليجرام الأصلي = مشرف."""
    status = await _get_member_status(bot, chat_id, user_id)
    owner = await bot_group_owner(chat_id) if chat_id < 0 else None
    if owner is None:
        return status
    if user_id == owner:
        return "creator"
    return "administrator" if status == "creator" else status


async def is_group_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    return await _get_member_status(bot, chat_id, user_id) in ("creator", "administrator")


async def get_role(chat_id: int, user_id: int):
    row = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return row[0] if row else None


async def is_exempt(chat_id: int, user_id: int) -> bool:
    """Exempt from protection deletes/mutes (banned words, cleaning, quiz mute...)."""
    return bool(await one(
        "SELECT 1 FROM exemptions WHERE chat_id=? AND user_id=?", (chat_id, user_id)
    ))


async def can_manage_exemptions(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Only the group owner, «اساسي» and the bot developers grant exemptions."""
    return await power(bot, chat_id, user_id) >= BASIC_POWER


# ═══════════ أكثر من رتبة للعضو ═══════════
# جدول roles فيه أعلى رتبة (هي اللي تحدد الصلاحيات)، وextra_roles فيه الرتب الثانية المحفوظة.
# رفع لرتبة أعلى ← الرتبة القديمة تنحفظ؛ رفع لرتبة أقل ← تنضاف وتبقى الأعلى؛ تنزيل الأعلى ← اللي بعدها ترجع.
ALL_ROLE_ROWS = "(SELECT chat_id,user_id,role FROM roles UNION SELECT chat_id,user_id,role FROM extra_roles)"


async def member_roles(chat_id: int, user_id: int) -> list[str]:
    """كل رتب العضو بهالقروب (من الأعلى للأقل)."""
    rows = await all_rows(f"SELECT role FROM {ALL_ROLE_ROWS} WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return sorted({row[0] for row in rows}, key=lambda name: ROLE_POWER.get(name, 0), reverse=True)


async def add_member_role(chat_id: int, user_id: int, role_name: str) -> tuple[bool, list[str]]:
    """يضيف رتبة مع حفظ اللي قبلها. يرجّع (انضافت؟، الرتب الثانية اللي عنده)."""
    current = await member_roles(chat_id, user_id)
    if role_name in current:
        return False, [name for name in current if name != role_name]
    main = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    if not main:
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (chat_id, user_id, role_name))
    elif ROLE_POWER.get(role_name, 0) > ROLE_POWER.get(main[0], 0):
        await execute("INSERT OR IGNORE INTO extra_roles(chat_id,user_id,role) VALUES(?,?,?)",
                      (chat_id, user_id, main[0]))
        await execute("UPDATE roles SET role=? WHERE chat_id=? AND user_id=?", (role_name, chat_id, user_id))
    else:
        await execute("INSERT OR IGNORE INTO extra_roles(chat_id,user_id,role) VALUES(?,?,?)",
                      (chat_id, user_id, role_name))
    return True, current


async def _promote_next(chat_id: int, user_id: int) -> str | None:
    """الرتبة الأعلى انشالت: أعلى رتبة محفوظة ترجع هي الأساسية."""
    rows = await all_rows("SELECT role FROM extra_roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    if not rows:
        return None
    best = max((row[0] for row in rows), key=lambda name: ROLE_POWER.get(name, 0))
    await execute("DELETE FROM extra_roles WHERE chat_id=? AND user_id=? AND role=?", (chat_id, user_id, best))
    await execute("INSERT OR REPLACE INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (chat_id, user_id, best))
    return best


async def remove_member_role(chat_id: int, user_id: int, role_name: str) -> bool:
    """يشيل رتبة وحدة بس (الباقي يبقى). False لو ما عنده هالرتبة."""
    main = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    if main and main[0] == role_name:
        await execute("DELETE FROM roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        await _promote_next(chat_id, user_id)
        return True
    cur = await execute("DELETE FROM extra_roles WHERE chat_id=? AND user_id=? AND role=?",
                        (chat_id, user_id, role_name))
    return bool(cur.rowcount)


async def remove_role_everywhere(user_id: int, role_name: str) -> bool:
    """رتب المطور عامة: تنزيلها يشيلها من كل القروبات (والرتب الثانية تبقى)."""
    rows = await all_rows(f"SELECT DISTINCT chat_id FROM {ALL_ROLE_ROWS} WHERE user_id=? AND role=?",
                          (user_id, role_name))
    for (chat_id,) in rows:
        await remove_member_role(chat_id, user_id, role_name)
    return bool(rows)


async def has_bot_role(chat_id: int, user_id: int) -> bool:
    """Return whether the member has any ZEENA-assigned group role."""
    return await get_role(chat_id, user_id) is not None


async def is_group_creator(bot: Bot, chat_id: int, user_id: int) -> bool:
    return await _owner_status(bot, chat_id, user_id) == "creator"


# فريق مطوري زينا (developer_team) لهم صلاحية «مطور» بكل القروبات — حتى لو مو مشرفين فيها.
# من «مطور ثانوي» بالفريق وفوق؛ الرتب الخدمية (دعم، إعلانات، VIP...) ما تاخذ صلاحيات بالقروبات.
DEV_TEAM_MIN_POWER = 300
# «رفع مطور / رفع مطور ثانوي» بأي قروب = رتبة عامة لكل القروبات (حتى اللي دخلها بعدين).
GROUP_DEVELOPER_ROLES = ("مطور", "مطور ثانوي")
_DEV_CACHE: dict[int, tuple[float, int]] = {}
_DEV_CACHE_TTL = 60.0


def clear_developer_cache(user_id: int | None = None) -> None:
    if user_id is None:
        _DEV_CACHE.clear()
    else:
        _DEV_CACHE.pop(user_id, None)


async def developer_group_power(user_id: int) -> int:
    """صلاحية عضو فريق المطورين داخل أي قروب (0 لو مو مطور)."""
    now = time.monotonic()
    cached = _DEV_CACHE.get(user_id)
    if cached and now - cached[0] < _DEV_CACHE_TTL:
        return cached[1]
    try:
        from zina.developers import get_developer_power

        dev_power = await get_developer_power(user_id)
    except Exception:  # noqa: BLE001 — مشكلة بالقاعدة ما توقف الأوامر
        dev_power = 0
    value = GLOBAL_DEVELOPER_POWER if dev_power >= DEV_TEAM_MIN_POWER else 0
    value = max(value, ROLE_POWER.get(await group_developer_role(user_id) or "", 0))
    if len(_DEV_CACHE) > 4096:
        _DEV_CACHE.clear()
    _DEV_CACHE[user_id] = (now, value)
    return value


async def group_developer_role(user_id: int) -> str | None:
    """أعلى رتبة مطور انرفع لها العضو بأي قروب (مطور ثانوي > مطور)."""
    try:
        row = await one(
            f"SELECT role FROM {ALL_ROLE_ROWS} WHERE user_id=? AND role IN (?,?) "      # الرتبة الأعلى أو المحفوظة
            "ORDER BY CASE role WHEN 'مطور ثانوي' THEN 0 ELSE 1 END LIMIT 1",
            (user_id, *GROUP_DEVELOPER_ROLES),
        )
    except Exception:  # noqa: BLE001
        return None
    return row[0] if row else None


async def rank_label(bot: Bot, chat_id: int, user_id: int) -> str:
    """الرتبة بكلمة وحدة: الرتبة المرفوع لها بالقروب أولاً، وإلا المطور / مالك المجموعة / مشرف / عضو."""
    role = await get_role(chat_id, user_id) if chat_id < 0 else None
    if role:
        return "اساسي" if role == "أساسي" else role
    if user_id in OWNER_IDS:
        return "المطور"
    dev_role = await group_developer_role(user_id)
    if dev_role:
        return dev_role
    if await developer_group_power(user_id):
        return "مطور"
    if chat_id < 0:
        status = await _owner_status(bot, chat_id, user_id)
        if status == "creator":
            return "مالك المجموعة"
        if status == "administrator":
            return "مشرف"
    return "عضو"


async def power(bot: Bot, chat_id: int, user_id: int) -> int:
    if user_id in OWNER_IDS:
        return 1100
    role = await get_role(chat_id, user_id)
    telegram_power = 0
    status = await _owner_status(bot, chat_id, user_id)
    if status == "creator":
        telegram_power = GROUP_OWNER_POWER
    elif status == "administrator":
        # مشرف القناة = مالكها (بالقناة ما يقدر ينشر إلا المشرفين)
        telegram_power = GROUP_OWNER_POWER if await is_channel(bot, chat_id) else ROLE_POWER["مدير"]
    return max(effective_power(telegram_power, role), await developer_group_power(user_id))


async def can_manage_group(bot: Bot, chat_id: int, user_id: int) -> bool:
    return await power(bot, chat_id, user_id) >= ROLE_POWER["مدير"]


def effective_power(telegram_power: int, role: str | None) -> int:
    """Resolve group rank (an exemption is not a rank and adds no power)."""
    custom_power = ROLE_POWER.get(role, 0) if role else 0
    return max(telegram_power, custom_power)


def can_unlock_command(actor_power: int, min_role: str) -> bool:
    """Return whether the actor meets the role required to remove a command lock.

    Unknown stored role names fail closed instead of accidentally granting access.
    """
    required_power = ROLE_POWER.get(min_role, 10**9)
    return actor_power >= required_power


def can_change_group_role(actor_power: int, target_power: int, role_name: str,
                          actor_is_group_creator: bool = False,
                          target_is_basic: bool = False) -> bool:
    """Check rank changes, preserving the creator's special Basic-rank authority."""
    if actor_power <= target_power and not (actor_is_group_creator and target_is_basic):
        return False
    if role_name in ("اساسي", "أساسي"):
        return actor_is_group_creator and actor_power > target_power
    return actor_power > ROLE_POWER.get(role_name, 10**9)
