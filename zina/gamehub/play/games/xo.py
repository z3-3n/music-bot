"""XO (إكس أو) 3×3 — لاعبين اثنين. اللي يبدأ (بالقرعة) ياخذ X، والثاني O.
ثلاث علامات بخط (أفقي / عمودي / مائل) = فوز. اللوحة امتلت بدون خط = تعادل."""
from __future__ import annotations

from zina.gamehub.play.games.base import Game, MoveError, Outcome, _int

LINES = ([(0, 0), (0, 1), (0, 2)], [(1, 0), (1, 1), (1, 2)], [(2, 0), (2, 1), (2, 2)],
         [(0, 0), (1, 0), (2, 0)], [(0, 1), (1, 1), (2, 1)], [(0, 2), (1, 2), (2, 2)],
         [(0, 0), (1, 1), (2, 2)], [(0, 2), (1, 1), (2, 0)])


class XO(Game):
    id = "xo"
    title = "XO"
    emoji = "❌"
    blurb = "أول واحد يصفّ 3 علامات بخط يفوز"
    rules = {
        "goal": "تصفّ 3 من علاماتك بخط واحد قبل خصمك.",
        "how": ["اللوحة 3×3 (تسع خانات).",
                "القرعة تحدد مين يبدأ، واللي يبدأ ياخذ ❌ والثاني ياخذ ⭕.",
                "كل دور تضغط خانة فاضية وتنحط فيها علامتك.",
                "ما ينفع تلعب بخانة فيها علامة."],
        "win": "أول واحد يصفّ 3 علامات بخط: أفقي أو عمودي أو مائل.",
        "draw": "إذا امتلت الخانات التسع وما أحد صفّ 3 ← تعادل.",
        "example": "❌ بالخانات الثلاث اللي بالصف الأول (فوق) ← ❌ فاز.",
    }

    def new(self) -> dict:
        return {"board": [[0] * 3 for _ in range(3)], "moves": 0, "last": None, "x": None}

    def apply(self, state: dict, seat: int, move) -> Outcome:
        if not isinstance(move, dict):
            raise MoveError("bad_move")
        r = _int(move.get("r"), 0, 2, "bad_cell")
        c = _int(move.get("c"), 0, 2, "bad_cell")
        board = state["board"]
        if board[r][c]:
            raise MoveError("taken")
        if state["x"] is None:                   # أول حركة: اللي بدأ هو X
            state["x"] = seat
        piece = seat + 1
        board[r][c] = piece
        state["moves"] += 1
        state["last"] = [r, c]
        for line in LINES:
            if all(board[rr][cc] == piece for rr, cc in line):
                return Outcome(winner=seat, line=[list(cell) for cell in line])
        if state["moves"] >= 9:
            return Outcome(draw=True)
        return Outcome()
