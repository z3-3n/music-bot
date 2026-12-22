"""سكوير (المربعات والنقاط) 5×5 — نفس قواعد المرحلة 1 بالضبط (المنطق ما تغيّر؛ انضاف الشرح بس)."""
from __future__ import annotations

from zina.gamehub.play.games.base import Game, MoveError, Outcome, _int


class Squares(Game):
    """شبكة 5×5 مربعات (6×6 نقاط، 60 خط). كل دور ترسم خط بين نقطتين متجاورتين؛
    اللي يقفل مربع (أو اثنين) ياخذه ويلعب مرة ثانية. لما تنرسم كل الخطوط: الأكثر مربعات يفوز
    (25 مربع = ما فيه تعادل، بس نتعامل معه احتياطاً لو تغيّر الحجم)."""

    id = "squares"
    title = "سكوير"
    emoji = "🟦"
    blurb = "ارسم خط بالدور — اللي يقفل مربع ياخذه ويلعب مرة ثانية"
    rules = {
        "goal": "تجمع مربعات أكثر من خصمك.",
        "how": ["اللوحة 6×6 نقاط = 25 مربع (60 خط).",
                "القرعة تحدد مين يبدأ.",
                "كل دور ترسم خط واحد بين نقطتين جنب بعض (أفقي أو عمودي).",
                "إذا خطك قفل الضلع الرابع لمربع (أو مربعين) ← تاخذهم بلونك وتلعب مرة ثانية.",
                "إذا ما قفلت مربع ← الدور ينتقل لخصمك."],
        "win": "لما تنرسم الخطوط كلها: اللي عنده مربعات أكثر يفوز.",
        "draw": "إذا تساوت المربعات ← تعادل.",
        "example": "مربع مرسوم له 3 أضلاع ← ارسم الضلع الرابع: تاخذ المربع وتلعب دور ثاني على طول.",
    }
    SIZE = 5

    def new(self) -> dict:
        n = self.SIZE
        return {"size": n,
                "h": [[0] * n for _ in range(n + 1)],        # خطوط أفقية: (n+1) صف × n
                "v": [[0] * (n + 1) for _ in range(n)],      # خطوط عمودية: n صف × (n+1)
                "boxes": [[0] * n for _ in range(n)],        # صاحب المربع (1/2) أو 0
                "score": [0, 0], "moves": 0, "last": None}

    def apply(self, state: dict, seat: int, move) -> Outcome:
        if not isinstance(move, dict) or move.get("k") not in ("h", "v"):
            raise MoveError("bad_move")
        n, kind = state["size"], move["k"]
        rows, cols = (n + 1, n) if kind == "h" else (n, n + 1)
        r = _int(move.get("r"), 0, rows - 1, "bad_line")
        c = _int(move.get("c"), 0, cols - 1, "bad_line")
        lines = state[kind]
        if lines[r][c]:
            raise MoveError("taken")
        piece = seat + 1
        lines[r][c] = piece
        state["moves"] += 1
        state["last"] = [kind, r, c]
        # المربعات اللي ممكن يقفلها هالخط: خط أفقي ← فوقه وتحته؛ عمودي ← يساره ويمينه
        around = [(r - 1, c), (r, c)] if kind == "h" else [(r, c - 1), (r, c)]
        closed = 0
        for br, bc in around:
            if 0 <= br < n and 0 <= bc < n and not state["boxes"][br][bc] and self._full(state, br, bc):
                state["boxes"][br][bc] = piece
                state["score"][seat] += 1
                closed += 1
        if state["moves"] >= 2 * n * (n + 1):
            a, b = state["score"]
            return Outcome(draw=True) if a == b else Outcome(winner=0 if a > b else 1)
        return Outcome(again=closed > 0)

    @staticmethod
    def _full(state: dict, r: int, c: int) -> bool:
        return bool(state["h"][r][c] and state["h"][r + 1][c] and state["v"][r][c] and state["v"][r][c + 1])
