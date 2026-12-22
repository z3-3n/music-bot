"""عقد ألعاب ZEENA PLAY (المرحلة 2.1) — يدعم لاعبين اثنين أو أكثر.

كل لعبة = كلاس يورث Game + سطر في games/__init__.py:
  id / title / emoji / blurb        الاسم والوصف القصير
  min_players / max_players         عدد اللاعبين (2..2 = تبدأ أول ما يدخل الثاني؛ أكثر = صاحب الغرفة يضغط «ابدأ»)
  rules                             الشرح اللي يطلع بزر «❔ شرح اللعبة» (عربي وبسيط)
  start(players) -> state           حالة البداية (JSON عادي، ولازم فيها "moves" = عدد الحركات)
  apply(state, seat, move)          يتحقق من «نيّة الحركة» ويطبقها أو يرمي MoveError ← Outcome
  view(state, seat)                 اللي يشوفه هالمقعد (للألعاب اللي فيها معلومات مخفية؛ الافتراضي: كل شي)
  skip(state, seat)                 لاعب طلع من مباراة فيها أكثر من اثنين (انسحب / خلص وقته) — الافتراضي: ولا شي

المتصفح يرسل نيّة الحركة بس، والسيرفر هو اللي يقرر القانوني والفايز.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TURN_SECONDS = 90                  # مهلة الدور (قرار المطور) — نفسها لكل الألعاب
AWAY_SECONDS = 60                  # مهلة الرجوع بعد الانقطاع


class MoveError(ValueError):
    """حركة مرفوضة. reason قصير بالإنجليزي (للاختبارات والسجل)، والنص العربي بالواجهة."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Outcome:
    again: bool = False                 # نفس اللاعب يلعب مرة ثانية (سكوير: قفل مربع)
    winner: int | None = None           # رقم المقعد الفايز
    draw: bool = False
    line: list = field(default_factory=list)   # خانات الفوز (للتظليل بالواجهة)

    @property
    def over(self) -> bool:
        return self.draw or self.winner is not None


def _int(value, low: int, high: int, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise MoveError(reason)
    return value


def players_text(low: int, high: int) -> str:
    if low == high == 2:
        return "لاعبين اثنين"
    if low == high:
        return f"{low} لاعبين"
    return f"من {low} إلى {high} لاعبين"


class Game:
    id = ""
    title = ""
    emoji = ""
    blurb = ""
    min_players = 2
    max_players = 2
    # goal: الهدف بجملة | how: طريقة اللعب (خطوات) | win: كيف تفوز | draw: التعادل (اختياري) | example: مثال (اختياري)
    rules: dict = {}

    def new(self) -> dict:              # ألعاب اللاعبين الاثنين (كونكت فور / سكوير / XO)
        raise NotImplementedError

    def start(self, players: int) -> dict:
        """حالة البداية لعدد اللاعبين. ألعاب أكثر من اثنين تعيد تعريفها."""
        return self.new()

    def apply(self, state: dict, seat: int, move) -> Outcome:
        raise NotImplementedError

    def view(self, state: dict | None, seat: int | None):
        return state

    def skip(self, state: dict, seat: int) -> None:
        return None

    def explain(self) -> dict:
        """الشرح كامل (يطلع بالواجهة): القواعد + عدد اللاعبين + مدة الدور + مهلة الرجوع."""
        rules = dict(self.rules)
        rules["players"] = players_text(self.min_players, self.max_players)
        rules["round"] = (f"كل دور {TURN_SECONDS} ثانية — اللي يخلص وقته قبل ما يلعب يخسر. "
                          f"ولو انقطع النت عندك {AWAY_SECONDS} ثانية ترجع فيها للمباراة.")
        return rules

    def info(self) -> dict:
        return {"id": self.id, "title": self.title, "emoji": self.emoji, "blurb": self.blurb, "status": "available",
                "min": self.min_players, "max": self.max_players, "rules": self.explain()}
