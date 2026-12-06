"""إعدادات نايا لكل قروب (مستقلة عن بقية القروبات)."""
from __future__ import annotations

from dataclasses import dataclass

from zina.social import config, db

# القروبات المفعّل فيها نايا — بالذاكرة عشان الفحص السريع لكل رسالة
ENABLED: set[int] = set()
MEMORY_OFF: set[int] = set()            # القروبات اللي صاحبها وقّف ذاكرة نايا
_LOADED = {"done": False}


@dataclass
class GroupSettings:
    chat_id: int
    enabled: bool = False
    activity_level: str = config.DEFAULT_LEVEL
    initiatives: bool = True            # تفتح سوالف لحالها لما يهدأ القروب
    memory: bool = True                 # تتذكر (سوالفها مع الأعضاء، مواقفها، ملخص القروب)

    @property
    def level_label(self) -> str:
        return config.ACTIVITY_LEVELS.get(self.activity_level, config.ACTIVITY_LEVELS[config.DEFAULT_LEVEL])


async def load() -> None:
    rows = await db.all_rows("SELECT chat_id FROM social_groups WHERE enabled=1")
    ENABLED.clear()
    ENABLED.update(int(row[0]) for row in rows)
    rows = await db.all_rows("SELECT chat_id FROM social_groups WHERE memory=0")
    MEMORY_OFF.clear()
    MEMORY_OFF.update(int(row[0]) for row in rows)
    _LOADED["done"] = True


async def ensure_loaded() -> None:
    if not _LOADED["done"]:
        await load()


def is_enabled_cached(chat_id: int) -> bool:
    return chat_id in ENABLED


def memory_on_cached(chat_id: int) -> bool:
    return chat_id not in MEMORY_OFF


async def get(chat_id: int) -> GroupSettings:
    row = await db.one("SELECT enabled, activity_level, initiatives, memory FROM social_groups WHERE chat_id=?",
                       (chat_id,))
    if not row:
        return GroupSettings(chat_id)
    level = row[1] if row[1] in config.ACTIVITY_LEVELS else config.DEFAULT_LEVEL
    return GroupSettings(chat_id, bool(row[0]), level, bool(row[2]), bool(row[3]))


async def enabled_groups() -> list[GroupSettings]:
    """كل القروبات المفعّل فيها نايا بإعداداتها (استعلام واحد — للمراقب الدوري)."""
    rows = await db.all_rows("SELECT chat_id, activity_level, initiatives, memory FROM social_groups WHERE enabled=1")
    return [GroupSettings(int(r[0]), True, r[1] if r[1] in config.ACTIVITY_LEVELS else config.DEFAULT_LEVEL,
                          bool(r[2]), bool(r[3])) for r in rows]


async def _audit(chat_id: int, actor: int | None, action: str) -> None:
    await db.execute("INSERT INTO social_audit(chat_id, actor, action) VALUES(?,?,?)", (chat_id, actor, action))


async def set_enabled(chat_id: int, enabled: bool, actor: int | None) -> None:
    await db.execute(
        "INSERT INTO social_groups(chat_id, enabled, updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled, updated_by=excluded.updated_by, "
        "updated_at=strftime('%s','now')",
        (chat_id, int(enabled), actor),
    )
    (ENABLED.add if enabled else ENABLED.discard)(chat_id)
    await _audit(chat_id, actor, "enable" if enabled else "disable")


async def set_level(chat_id: int, level: str, actor: int | None) -> None:
    if level not in config.ACTIVITY_LEVELS:
        raise ValueError(level)
    await db.execute(
        "INSERT INTO social_groups(chat_id, activity_level, updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET activity_level=excluded.activity_level, "
        "updated_by=excluded.updated_by, updated_at=strftime('%s','now')",
        (chat_id, level, actor),
    )
    await _audit(chat_id, actor, f"level:{level}")


async def set_initiatives(chat_id: int, on: bool, actor: int | None) -> None:
    await db.execute(
        "INSERT INTO social_groups(chat_id, initiatives, updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET initiatives=excluded.initiatives, "
        "updated_by=excluded.updated_by, updated_at=strftime('%s','now')",
        (chat_id, int(on), actor),
    )
    await _audit(chat_id, actor, f"initiatives:{int(on)}")


async def set_memory(chat_id: int, on: bool, actor: int | None) -> None:
    await db.execute(
        "INSERT INTO social_groups(chat_id, memory, updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET memory=excluded.memory, "
        "updated_by=excluded.updated_by, updated_at=strftime('%s','now')",
        (chat_id, int(on), actor),
    )
    (MEMORY_OFF.discard if on else MEMORY_OFF.add)(chat_id)
    await _audit(chat_id, actor, f"memory:{int(on)}")
