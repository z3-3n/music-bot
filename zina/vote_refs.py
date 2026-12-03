"""روابط الروليت لمتسابقي التصويت.

الفكرة (طلب صاحب البوت):
- عندك مسابقة تصويت (❤️ أو «يستحق») فيها متسابقين.
- صديقك عنده بوت روليت خارجي، وفيه زر إلزامي «صوّت للمتسابق فلان» قبل الدخول للروليت.
- بدل ما يحط رابط القناة مباشرة، يحط **رابط المتسابق** اللي يطلعه بوتنا:
  ``https://t.me/<bot>?start=cv_<code>``.
- أي شخص يضغط الزر يدخل بوتنا أولاً، فينحسب «دخل من الروليت» لذاك المتسابق،
  وبعدين يوجهه البوت لمنشور المتسابق عشان يصوّت (أو يصوّت بزر ❤️ مباشرة).
- إحصائيات لكل متسابق بالاسم: كم شخص دخل من رابطه، وكم واحد منهم صوّت له فعلاً،
  وأسماء المصوتين.

هذا الملف فيه الجداول والاستعلامات والنصوص فقط؛ الأزرار وصلاحيات الإدارة في
``competition_hub``.
"""

from __future__ import annotations

import html
import re
import secrets
import time

from zina.db import all_rows, execute, one

PREFIX = "cv_"
CODE_RE = re.compile(r"[0-9a-f]{8}")
NAMES_PER_CANDIDATE = 25


async def init_vote_refs_db():
    await execute("""CREATE TABLE IF NOT EXISTS vote_ref_codes(
        candidate_id INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL,
        code TEXT NOT NULL UNIQUE,
        created_at REAL NOT NULL
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS vote_ref_visits(
        campaign_id INTEGER NOT NULL,
        candidate_id INTEGER NOT NULL,
        visitor_id INTEGER NOT NULL,
        visitor_name TEXT NOT NULL DEFAULT '',
        is_new INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        PRIMARY KEY(candidate_id,visitor_id)
    )""")
    await execute("CREATE INDEX IF NOT EXISTS idx_vote_ref_visits_campaign ON vote_ref_visits(campaign_id)")


def link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start={PREFIX}{code}"


def display_name(user) -> str:
    name = getattr(user, "full_name", None) or getattr(user, "first_name", None) or ""
    username = getattr(user, "username", None)
    return (name or (f"@{username}" if username else str(user.id)))[:64]


async def code_for(campaign_id: int, candidate_id: int) -> str:
    """كود ثابت لكل متسابق (ينشأ أول مرة ويبقى نفسه)."""
    row = await one("SELECT code FROM vote_ref_codes WHERE candidate_id=?", (candidate_id,))
    if row:
        return row[0]
    for _ in range(8):
        code = secrets.token_hex(4)
        try:
            await execute(
                "INSERT INTO vote_ref_codes(candidate_id,campaign_id,code,created_at) VALUES(?,?,?,?)",
                (candidate_id, campaign_id, code, time.time()),
            )
            return code
        except Exception:  # UNIQUE: code collision or a concurrent insert for the same candidate
            row = await one("SELECT code FROM vote_ref_codes WHERE candidate_id=?", (candidate_id,))
            if row:
                return row[0]
    raise RuntimeError("could not allocate a referral code")


async def candidate_links(campaign_id: int) -> list[tuple[int, str, str]]:
    """[(candidate_id, name, code)] لكل متسابق منشور (غير المعلق)."""
    rows = await all_rows(
        "SELECT id,display_name FROM vote_candidates WHERE campaign_id=? AND status NOT IN ('pending','publishing') "
        "ORDER BY id",
        (campaign_id,),
    )
    return [(cid, name, await code_for(campaign_id, cid)) for cid, name in rows]


async def resolve(payload: str):
    """``cv_<code>`` → (campaign_id, candidate_id, name, candidate_status) أو None."""
    code = payload[len(PREFIX):]
    if not CODE_RE.fullmatch(code):
        return None
    return await one(
        "SELECT r.campaign_id,r.candidate_id,c.display_name,c.status FROM vote_ref_codes r "
        "JOIN vote_candidates c ON c.id=r.candidate_id WHERE r.code=?",
        (code,),
    )


async def record_visit(campaign_id: int, candidate_id: int, user, is_new: bool) -> bool:
    """يسجل دخول الشخص من رابط المتسابق. False إذا كان محسوب من قبل."""
    try:
        await execute(
            "INSERT INTO vote_ref_visits(campaign_id,candidate_id,visitor_id,visitor_name,is_new,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (campaign_id, candidate_id, user.id, display_name(user), int(is_new), time.time()),
        )
        return True
    except Exception:
        return False


async def stats(campaign_id: int) -> list[dict]:
    """لكل متسابق: الداخلين من رابطه، الجدد على البوت، ومن صوّت له منهم (بالأسماء)."""
    candidates = await all_rows(
        "SELECT id,display_name FROM vote_candidates WHERE campaign_id=? AND status NOT IN ('pending','publishing') ORDER BY id",
        (campaign_id,),
    )
    result = []
    for candidate_id, name in candidates:
        visits = await all_rows(
            "SELECT v.visitor_id,v.visitor_name,v.is_new,"
            "EXISTS(SELECT 1 FROM vote_campaign_votes w WHERE w.campaign_id=v.campaign_id "
            "AND w.candidate_id=v.candidate_id AND w.user_id=v.visitor_id) "
            "FROM vote_ref_visits v WHERE v.candidate_id=? ORDER BY v.created_at",
            (candidate_id,),
        )
        voters = [(uid, vname) for uid, vname, _new, voted in visits if voted]
        result.append({
            "candidate_id": candidate_id,
            "name": name,
            "visits": len(visits),
            "new": sum(1 for row in visits if row[2]),
            "voted": len(voters),
            "voters": voters,
            "not_voted": [(uid, vname) for uid, vname, _new, voted in visits if not voted],
        })
    result.sort(key=lambda row: (-row["voted"], -row["visits"], row["candidate_id"]))
    return result


def _mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{html.escape(name or str(user_id))}</a>'


def stats_text(campaign_id: int, rows: list[dict], *, with_names: bool = True) -> str:
    lines = [f"🎡 <b>إحصائيات الروليت — المسابقة #{campaign_id}</b>"]
    if not rows:
        lines.append("ما فيه متسابقين منشورين للحين.")
        return "\n".join(lines)
    total_visits = sum(row["visits"] for row in rows)
    total_voted = sum(row["voted"] for row in rows)
    medals = ("🥇", "🥈", "🥉")
    for index, row in enumerate(rows, 1):
        badge = medals[index - 1] if index <= 3 and row["voted"] else f"{index}."
        block = [
            "",
            f"{badge} <b>{html.escape(row['name'])}</b>",
            f"   🔗 دخلوا من رابطه: {row['visits']} (جدد على البوت: {row['new']})",
            f"   🗳 صوّتوا له منهم: {row['voted']}",
        ]
        if with_names and row["voters"]:
            shown = row["voters"][:NAMES_PER_CANDIDATE]
            names = "، ".join(_mention(uid, name) for uid, name in shown)
            more = len(row["voters"]) - len(shown)
            block.append(f"   ✅ المصوتون: {names}" + (f" و{more} غيرهم" if more > 0 else ""))
        if with_names and row["not_voted"]:
            block.append(f"   ⏳ دخلوا وما صوّتوا للحين: {len(row['not_voted'])}")
        lines += block
    lines += [
        "",
        f"🔗 مجموع الداخلين من الروليت: {total_visits}",
        f"🗳 مجموع اللي صوّتوا منهم: {total_voted}",
    ]
    return "\n".join(lines)


def links_text(campaign_id: int, bot_username: str, items: list[tuple[int, str, str]]) -> str:
    lines = [
        f"🎡 <b>روابط الروليت — المسابقة #{campaign_id}</b>",
        "حط رابط كل متسابق في زر التصويت حقه داخل بوت الروليت.",
        "أي شخص يدخل من الرابط ينحسب لذاك المتسابق، وبعدها البوت يوديه يصوّت له.",
    ]
    if not items:
        lines.append("\nما فيه متسابقين منشورين للحين؛ انشر المتسابقين أولاً.")
        return "\n".join(lines)
    for _cid, name, code in items:
        lines.append(f"\n👤 <b>{html.escape(name)}</b>\n<code>{html.escape(link(bot_username, code))}</code>")
    return "\n".join(lines)
