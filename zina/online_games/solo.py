"""الألعاب الفردية (أنت ضد زينا): «خمن الرقم» و«كلمة السر». («اكس او» ضد الذكاء موجودة من قبل.)"""

from __future__ import annotations

import random
import re

from zina.online_games.core import ARABIC_DIGITS, Game, normalize_ar

_NUMBER = re.compile(r"^\s*(\d{1,3})\s*$")


class GuessNumber(Game):
    kind = "guess"
    title = "🔢 خمن الرقم"
    rules = "زينا اختارت رقم من 1 إلى 100، وعندك 7 محاولات. اكتب الرقم بالشات وزينا تقول لك أكبر أو أصغر."
    solo = True
    min_players = max_players = 1
    MAX_TRIES = 7

    def setup(self) -> None:
        self.secret = random.randint(1, 100)
        self.tries: list[int] = []
        self.low, self.high = 1, 100

    def body(self) -> str:
        lines = [self.rules, "", f"🎯 الرقم بين <b>{self.low}</b> و<b>{self.high}</b>",
                 f"محاولاتك: {len(self.tries)}/{self.MAX_TRIES}"]
        if self.tries:
            lines.append("جربت: " + "، ".join(str(n) for n in self.tries))
        if self.phase == "play":
            lines.append(f"\n✍️ {self.players[0].mention} اكتب رقمك.")
        return "\n".join(lines)

    def wants_text(self, uid: int, chat_id: int, text: str) -> bool:
        owner = self.players[0]
        return (self.phase == "play" and uid == owner.id and chat_id == owner.chat_id
                and bool(_NUMBER.match((text or "").translate(ARABIC_DIGITS))))

    async def on_text(self, message) -> None:
        number = int(_NUMBER.match(message.text.translate(ARABIC_DIGITS)).group(1))
        if not 1 <= number <= 100:
            await message.reply("الرقم لازم من 1 إلى 100.")
            return
        self.tries.append(number)
        left = self.MAX_TRIES - len(self.tries)
        if number == self.secret:
            points = 3 + left
            await self.finish(self.players, f"🎉 صح! الرقم هو <b>{self.secret}</b> من {len(self.tries)} محاولة.",
                              points=points)
            await message.reply(f"🎉 صح عليك! الرقم <b>{self.secret}</b> — +{points} نقطة بالبنك.")
            return
        if number < self.secret:
            self.low = max(self.low, number + 1)
            hint = f"🔼 أكبر من {number}"
        else:
            self.high = min(self.high, number - 1)
            hint = f"🔽 أصغر من {number}"
        if left <= 0:
            await self.finish([], f"😅 خلصت المحاولات. الرقم كان <b>{self.secret}</b>.")
            await message.reply(f"😅 خلصت محاولاتك — الرقم كان <b>{self.secret}</b>.")
            return
        self.notice = hint
        await self.refresh()
        await message.reply(f"{hint} — باقي لك {left} محاولة.")


# كلمات من 5 حروف (بعد التوحيد). اللي مو 5 حروف تنشال تلقائي.
_WORDS = """
مدرسة سيارة طائرة مكتبة حديقة تفاحة بطاطس ملعقة مفتاح حقيبة نافذة جزيرة صحراء عاصفة فراشة دجاجة
زرافة غزالة تمساح عصفور حمامة مدينة ملابس فستان رسالة كتابة قراءة رياضة سباحة بطولة جائزة ذهبية
قبيلة عائلة صديقة جيران معلمة طبيبة مهندس طيارة سفينة دراجة حافلة ميناء بحيرة زيتون ليمون طماطم
فطيرة كنافة قلادة وسادة سجادة ثلاجة غسالة مكنسة شاحنة مزرعة بستان جريدة صاروخ امطار سحابة زلزال
بركان جوهرة خزانة ستارة مدفأة شمسية ممرضة نجارة مسطرة ممحاة محفظة بطانية مروحة
"""
WORDS = sorted({w for w in (normalize_ar(x) for x in _WORDS.split()) if len(w) == 5})


def score_guess(guess: str, answer: str) -> str:
    """🟩 الحرف بمكانه، 🟨 موجود بمكان ثاني، ⬛ مو موجود (مع حساب التكرار)."""
    result = ["⬛"] * 5
    rest: dict[str, int] = {}
    for i, (g, a) in enumerate(zip(guess, answer)):
        if g == a:
            result[i] = "🟩"
        else:
            rest[a] = rest.get(a, 0) + 1
    for i, g in enumerate(guess):
        if result[i] != "🟩" and rest.get(g, 0) > 0:
            result[i] = "🟨"
            rest[g] -= 1
    return "".join(result)


_AR_WORD = re.compile(r"^[\u0621-\u064A]{5}$")


class SecretWord(Game):
    kind = "word"
    title = "🔤 كلمة السر"
    rules = ("زينا اختارت كلمة من 5 حروف، وعندك 6 محاولات. اكتب كلمة من 5 حروف:\n"
             "🟩 الحرف صح وبمكانه · 🟨 الحرف موجود بمكان ثاني · ⬛ مو موجود")
    solo = True
    min_players = max_players = 1
    MAX_TRIES = 6

    def setup(self) -> None:
        self.answer = random.choice(WORDS)
        self.guesses: list[tuple[str, str]] = []

    def grid(self) -> str:
        return "\n".join(f"{marks}  {' '.join(word)}" for word, marks in self.guesses) or "—"

    def body(self) -> str:
        lines = [self.rules, "", self.grid(), f"\nمحاولاتك: {len(self.guesses)}/{self.MAX_TRIES}"]
        if self.phase == "play":
            lines.append(f"✍️ {self.players[0].mention} اكتب كلمتك.")
        return "\n".join(lines)

    def wants_text(self, uid: int, chat_id: int, text: str) -> bool:
        owner = self.players[0]
        return (self.phase == "play" and uid == owner.id and chat_id == owner.chat_id
                and bool(_AR_WORD.match(normalize_ar(text or ""))))

    async def on_text(self, message) -> None:
        guess = normalize_ar(message.text)
        marks = score_guess(guess, self.answer)
        self.guesses.append((guess, marks))
        left = self.MAX_TRIES - len(self.guesses)
        if guess == self.answer:
            points = 3 + left
            await self.finish(self.players, f"🎉 صح! الكلمة <b>{self.answer}</b>.", points=points)
            await message.reply(f"{self.grid()}\n\n🎉 صح عليك! +{points} نقطة بالبنك.")
            return
        if left <= 0:
            await self.finish([], f"😅 خلصت المحاولات. الكلمة كانت <b>{self.answer}</b>.")
            await message.reply(f"{self.grid()}\n\n😅 خلصت محاولاتك — الكلمة كانت <b>{self.answer}</b>.")
            return
        await self.refresh()
        await message.reply(f"{self.grid()}\n\nباقي لك {left} محاولة.")
