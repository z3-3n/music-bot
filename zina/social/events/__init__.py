"""فعاليات نايا (المرحلة 4): مع أو ضد ⚖️ · فريق ضد فريق ⚔️ · اكتشف الشخصية المشهورة 🎭 · من معنا؟ 👀 · ملك الضحك 😂
· اكتشف الأغنية 🎵 (R71)
· R72: أكمل المثل 📜 · من القائل؟ 🖋️ · اكتشف المسلسل/الفيلم 🎬 · أكمل الأغنية 🎤 · الكلمة الممنوعة 🚫 · صح ولا خطأ ✅❌
+ نبض القروب ❤️.

- الأدمن (وفوق) يبدأها بأمر أو من قائمة «فعاليات».
- ونايا تبدأ وحدة لحالها لما القروب ميت: سالفتين ورا بعض محد رد عليها ← الدور الجاي فعالية بدل سالفة
  (بالكثير وحدة كل ساعتين بالقروب، وما يتكرر نفس النوع ورا بعض).
"""
from __future__ import annotations

import random
import time

from zina.social import db
from zina.social.events import core, debate, forbidden, guess, jokes, song, teams, truefalse, whois
from zina.social.events.textquiz import QUIZZES

KINDS = {m.KIND: m for m in (debate, teams, guess, whois, jokes, song, forbidden, truefalse, *QUIZZES.values())}
AUTO_KINDS = (debate.KIND, guess.KIND, whois.KIND)      # تمشي حتى لو اللي موجودين قليل
AUTO_AFTER_UNANSWERED = 2
AUTO_GAP = 2 * 3600
_LAST_AUTO: dict[int, float] = {}
_LAST_KIND: dict[int, str] = {}


async def start(kind: str, chat_id: int, started_by: int = 0):
    if core.running(chat_id) or kind not in KINDS:
        return None
    ev = await KINDS[kind].start(chat_id, started_by)
    if ev is not None:
        _LAST_KIND[chat_id] = kind
    return ev


async def _last_auto(chat_id: int) -> float:
    if chat_id not in _LAST_AUTO:
        try:
            row = await db.one("SELECT MAX(started_at) FROM social_events WHERE chat_id=? AND started_by=0", (chat_id,))
            _LAST_AUTO[chat_id] = float(row[0]) if row and row[0] else 0.0
        except Exception:  # noqa: BLE001
            _LAST_AUTO[chat_id] = 0.0
    return _LAST_AUTO[chat_id]


async def auto_due(chat_id: int, unanswered: int, now: float | None = None) -> bool:
    """القروب ميت (سوالفها ما أحد رد عليها) وصار لها فترة بدون فعالية؟"""
    now = time.time() if now is None else now
    if unanswered < AUTO_AFTER_UNANSWERED or core.running(chat_id):
        return False
    return now - await _last_auto(chat_id) >= AUTO_GAP


def auto_kind(chat_id: int, rng=random) -> str:
    choices = [k for k in AUTO_KINDS if k != _LAST_KIND.get(chat_id)] or list(AUTO_KINDS)
    return rng.choice(choices)


async def auto_start(chat_id: int, now: float | None = None) -> bool:
    _LAST_AUTO[chat_id] = time.time() if now is None else now
    return await start(auto_kind(chat_id), chat_id, 0) is not None


def forget(chat_id: int) -> None:
    core.cancel(chat_id)
    _LAST_AUTO.pop(chat_id, None)
    _LAST_KIND.pop(chat_id, None)
