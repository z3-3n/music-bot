"""كونكت فور 7×6 — نفس قواعد المرحلة 1 بالضبط (المنطق ما تغيّر؛ انضاف الشرح بس)."""
from __future__ import annotations

from zina.gamehub.play.games.base import Game, MoveError, Outcome, _int


class ConnectFour(Game):
    id = "connect4"
    title = "كونكت فور"
    emoji = "🔴"
    blurb = "أول واحد يصفّ 4 بخط — أفقي أو عمودي أو مائل"
    rules = {
        "goal": "تصفّ 4 من قطعك بخط واحد قبل خصمك.",
        "how": ["اللوحة 7 أعمدة × 6 صفوف.",
                "القرعة تحدد مين يبدأ. لون كل لاعب يطلع جنب اسمه.",
                "كل دور تضغط عمود، وقطعتك تنزل لأسفل خانة فاضية فيه.",
                "العمود المليان ما ينفع تلعب فيه."],
        "win": "أول واحد يصفّ 4 قطع ورا بعض: أفقي أو عمودي أو مائل.",
        "draw": "إذا امتلت اللوحة كلها (42 خانة) وما أحد صفّ 4 ← تعادل.",
        "example": "عندك 3 قطع جنب بعض بالصف الأخير والخانة الرابعة فاضية ← حط قطعتك فيها وتفوز.",
    }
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
