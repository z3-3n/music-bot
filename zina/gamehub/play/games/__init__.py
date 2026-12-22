"""ألعاب ZEENA PLAY. لعبة جديدة = ملف فيه كلاس يورث Game (شوف base.py) + سطر بـ GAMES تحت."""
from __future__ import annotations

from zina.gamehub.play.games.base import AWAY_SECONDS, TURN_SECONDS, Game, MoveError, Outcome
from zina.gamehub.play.games.connect4 import ConnectFour
from zina.gamehub.play.games.squares import Squares
from zina.gamehub.play.games.xo import XO

GAMES: dict[str, Game] = {g.id: g for g in (ConnectFour(), Squares(), XO())}
# الألعاب الجاية بالخطة (تطلع بالواجهة «قريباً» — بدون منطق)
SOON = (("chess", "شطرنج", "♟"), ("memory", "ذاكرة", "🧠"), ("mines", "شيبس", "💣"), ("numbers", "أرقام", "🔢"))


def catalog() -> list[dict]:
    items = [g.info() for g in GAMES.values()]
    items += [{"id": gid, "title": title, "emoji": emoji, "blurb": "", "status": "soon"} for gid, title, emoji in SOON]
    return items


__all__ = ["AWAY_SECONDS", "GAMES", "SOON", "TURN_SECONDS", "ConnectFour", "Game", "MoveError", "Outcome",
           "Squares", "XO", "catalog"]
