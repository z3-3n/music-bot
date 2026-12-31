"""أسماء الألعاب الأونلاين وأوامرها."""

from zina.online_games.arcade import ColorRush, HotPotato, Memory, OddOne, OrderRace, Treasure
from zina.online_games.duel import ConnectFour, QuizDuel, RockPaperScissors
from zina.online_games.grid import Match, Mines
from zina.online_games.party import EliminationRoulette, Spy, WordChain
from zina.online_games.solo import GuessNumber, SecretWord

SOLO = (GuessNumber, SecretWord)
DUEL = (RockPaperScissors, ConnectFour, QuizDuel)
PARTY = (Spy, EliminationRoulette, WordChain, Mines, Match, Treasure, OrderRace, Memory, OddOne, ColorRush, HotPotato)
KINDS = {cls.kind: cls for cls in (*SOLO, *DUEL, *PARTY)}

# الأمر ← اللعبة (بالقروب تجي بنقطة قدامها من CommandTextMiddleware — نشيلها)
COMMANDS = {
    "خمن الرقم": "guess",
    "كلمة السر": "word", "كلمه السر": "word",
    "حجرة ورقة مقص": "rps", "حجره ورقه مقص": "rps",
    "اربعة بخط": "c4", "أربعة بخط": "c4", "اربعه بخط": "c4",
    "تحدي اسئلة": "quiz", "تحدي أسئلة": "quiz", "تحدي اسئله": "quiz",
    "الجاسوس": "spy",
    "روليت الاقصاء": "rr", "روليت الإقصاء": "rr",
    "سلسلة الكلمات": "chain", "سلسله الكلمات": "chain",
    "الغام": "mines", "ألغام": "mines", "الالغام": "mines", "الألغام": "mines",
    "المشابه": "match",
    # «الأسرع» و«المختلف» ألعاب أسئلة من قبل ← أوامر هذي غير
    "الكنز": "treasure",
    "رتب الارقام": "order", "رتب الأرقام": "order",
    "الذاكرة": "memory", "الذاكره": "memory",
    "وين المختلف": "odd",
    "اللون": "color",
    "البطاطا": "potato", "البطاطا الحارة": "potato", "البطاطا الحاره": "potato",
}
COMMAND_OF = {
    "guess": "خمن الرقم", "word": "كلمة السر", "rps": "حجرة ورقة مقص", "c4": "اربعة بخط",
    "quiz": "تحدي اسئلة", "spy": "الجاسوس", "rr": "روليت الاقصاء", "chain": "سلسلة الكلمات",
    "mines": "الغام", "match": "المشابه",
    "treasure": "الكنز", "order": "رتب الارقام", "memory": "الذاكرة", "odd": "وين المختلف", "color": "اللون",
    "potato": "البطاطا",
}
# R80: هذي مو أونلاين (بالمحادثة) ← صارت «ألعاب التحدي» ضمن ألعاب زينا. «العاب اونلاين» = مملكة زينا و ZEENA PLAY (online_hub)، و«ارسم وخمن» ضمن «الالعاب»
MENU_COMMANDS = ("العاب التحدي", "ألعاب التحدي")
ALL_COMMANDS = (*MENU_COMMANDS, *COMMANDS)
