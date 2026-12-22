"""محركات ألعاب ZEENA PLAY — منطق خالص بدون شبكة (السيرفر بس يحدد القانوني والفايز).

كل لعبة تتبع نفس العقد (إضافة لعبة = كلاس + سطر في GAMES):
  new() -> state                         حالة البداية (JSON عادي — تنحفظ بالقاعدة كما هي)
  apply(state, seat, move) -> Outcome    يتحقق من الحركة ويطبقها، أو يرمي MoveError
المتصفح يرسل «نيّة الحركة» بس (عمود / خط)، والنتيجة ما تنحسب أبداً من المتصفح.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class MoveError(ValueError):
    """حركة مرفوضة. reason قصير بالإنجليزي (للاختبارات والسجل)، والنص العربي بالواجهة."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Outcome:
    again: bool = False                 # نفس اللاعب يلعب مرة ثانية (سكوير: قفل مربع)
    winner: int | None = None           # رقم المقعد الفايز (0/1)
    draw: bool = False
    line: list = field(default_factory=list)   # خانات الفوز (للتظليل بالواجهة)

    @property
    def over(self) -> bool:
        return self.draw or self.winner is not None


def _int(value, low: int, high: int, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise MoveError(reason)
    return value


# ═══════════════════════════ كونكت فور ═══════════════════════════
class ConnectFour:
    id = "connect4"
    title = "كونكت فور"
    emoji = "🔴"
    blurb = "أول واحد يصفّ 4 بخط — أفقي أو عمودي أو مائل"
    ROWS, COLS = 6, 7

    def new(self) -> dict:
        return {"board": [[0] * self.COLS for _ in range(self.ROWS)], "moves": 0, "last": None}

    def apply(self, state: dict, seat: int, move) -> Outcome:
        if not isinstance(move, dict):
            raise MoveError("bad_move")
        col = _int(move.get("col"), 0, self.COLS - 1, "bad_col")
        board = state["board"]
        row = next((r for r in range(self.ROWS - 1, -1, -1) if board[r][col] == 0), None)
        if row is None:
            raise MoveError("col_full")
        piece = seat + 1
        board[row][col] = piece
        state["moves"] += 1
        state["last"] = [row, col]
        line = self._line(board, row, col, piece)
        if line:
            return Outcome(winner=seat, line=line)
        if state["moves"] >= self.ROWS * self.COLS:
            return Outcome(draw=True)
        return Outcome()

    def _line(self, board, row: int, col: int, piece: int) -> list:
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            cells = [[row, col]]
            for sign in (1, -1):
                r, c = row + dr * sign, col + dc * sign
                while 0 <= r < self.ROWS and 0 <= c < self.COLS and board[r][c] == piece:
                    cells.append([r, c])
                    r, c = r + dr * sign, c + dc * sign
            if len(cells) >= 4:
                return sorted(cells)
        return []


# ═══════════════════════════ سكوير (المربعات والنقاط) ═══════════════════════════
class Squares:
    """شبكة 5×5 مربعات (6×6 نقاط، 60 خط). كل دور ترسم خط بين نقطتين متجاورتين؛
    اللي يقفل مربع (أو اثنين) ياخذه ويلعب مرة ثانية. لما تنرسم كل الخطوط: الأكثر مربعات يفوز
    (25 مربع = ما فيه تعادل، بس نتعامل معه احتياطاً لو تغيّر الحجم)."""

    id = "squares"
    title = "سكوير"
    emoji = "🟦"
    blurb = "ارسم خط بالدور — اللي يقفل مربع ياخذه ويلعب مرة ثانية"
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


GAMES = {g.id: g for g in (ConnectFour(), Squares())}
# الألعاب الجاية بالخطة (تطلع بالواجهة «قريباً» — بدون منطق)
SOON = (("chess", "شطرنج", "♟"), ("memory", "ذاكرة", "🧠"), ("mines", "شيبس", "💣"), ("numbers", "أرقام", "🔢"))


def catalog() -> list[dict]:
    items = [{"id": g.id, "title": g.title, "emoji": g.emoji, "blurb": g.blurb, "status": "available"}
             for g in GAMES.values()]
    items += [{"id": gid, "title": title, "emoji": emoji, "blurb": "", "status": "soon"} for gid, title, emoji in SOON]
    return items
