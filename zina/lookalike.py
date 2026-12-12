"""«شبيهي» / «شبيهتي»: صورة عشوائية (مضحكة أو حلوة) تطلع فوراً — بدون توليد وقت الطلب.

- صور جاهزة داخل المشروع: ``zina/assets/lookalikes/male`` و``female`` (أي صورة jpg/png تنحط هناك تدخل تلقائياً).
- أول مرة تنرسل الصورة يحفظ البوت رقمها بتيليجرام (file_id) بقاعدة البيانات، وبعدها تنرسل طوالي بدون رفع.
- تنويع إضافي: أفاتار كرتوني من DiceBear (رابط صورة PNG جاهز يحمله تيليجرام بنفسه). لو فشل الرابط ← صورة جاهزة.
- ما يكرر نفس الصورة لنفس الشخص ورا بعض.
"""

from __future__ import annotations

import logging
import random
import secrets
from pathlib import Path

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import FSInputFile, Message

from zina.db import execute, one
from zina.member_names import member_link

router = Router(name="lookalike")
log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent / "assets" / "lookalikes"
TEXTS = {"شبيهي": "male", "شبيهتي": "female"}
CAPTIONS = {"male": "🪞 شبيهك يا {name}", "female": "🪞 شبيهتك يا {name}"}
CARTOON_CHANCE = 0.4  # نسبة الأفاتار الكرتوني من الإنترنت

_MALE_TOPS = ("shortFlat", "shortRound", "shortWaved", "shortCurly", "theCaesar", "theCaesarAndSidePart",
              "sides", "frizzle", "shaggy", "turban", "dreads01", "fro")
_FEMALE_TOPS = ("hijab", "hijab", "hijab", "longButNotTooLong", "bob", "bun", "curvy", "miaWallace",
                "straight01", "straight02", "bigHair", "frida")
_MOUTHS = ("smile", "tongue", "twinkle", "default", "eating", "grimace", "screamOpen", "serious", "disbelief")
_EYES = ("happy", "hearts", "squint", "surprised", "winkWacky", "wink", "eyeRoll", "default", "side", "xDizzy")
_BACKGROUNDS = ("b6e3f4", "c0aede", "d1d4f9", "ffd5dc", "ffdfbf", "fff3b0", "c7f9cc", "ffadad")

_last_pick: dict[tuple[int, str], str] = {}
_file_ids: dict[str, str] = {}


def local_images(kind: str) -> list[Path]:
    folder = ASSETS / kind
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))


def cartoon_url(kind: str) -> str:
    male = kind == "male"
    top = random.choice(_MALE_TOPS if male else _FEMALE_TOPS)
    return (
        "https://api.dicebear.com/9.x/avataaars/png"
        f"?seed={secrets.token_hex(6)}&size=512&topProbability=100&top={top}"
        f"&facialHairProbability={60 if male else 0}"
        f"&mouth={random.choice(_MOUTHS)}&eyes={random.choice(_EYES)}"
        f"&backgroundColor={random.choice(_BACKGROUNDS)}"
    )


def _pick_local(user_id: int, kind: str) -> Path | None:
    images = local_images(kind)
    if not images:
        return None
    last = _last_pick.get((user_id, kind))
    choices = [p for p in images if p.name != last] or images
    choice = random.choice(choices)
    _last_pick[(user_id, kind)] = choice.name
    if len(_last_pick) > 20000:
        _last_pick.clear()
    return choice


async def _cached_file_id(key: str) -> str | None:
    if key in _file_ids:
        return _file_ids[key]
    row = await one("SELECT file_id FROM lookalike_file_ids WHERE image_key=?", (key,))
    if row:
        _file_ids[key] = row[0]
        return row[0]
    return None


async def _remember_file_id(key: str, sent) -> None:
    photos = getattr(sent, "photo", None) or []
    if not photos:
        return
    file_id = photos[-1].file_id
    _file_ids[key] = file_id
    await execute(
        "INSERT INTO lookalike_file_ids(image_key,file_id) VALUES(?,?) "
        "ON CONFLICT(image_key) DO UPDATE SET file_id=excluded.file_id",
        (key, file_id),
    )


async def _send_local(message: Message, path: Path, caption: str) -> bool:
    key = f"{path.parent.name}/{path.name}"
    file_id = await _cached_file_id(key)
    if file_id:
        try:
            await message.reply_photo(file_id, caption=caption)
            return True
        except TelegramAPIError:  # رقم قديم/غير صالح ← نرفعها من جديد
            _file_ids.pop(key, None)
            await execute("DELETE FROM lookalike_file_ids WHERE image_key=?", (key,))
    try:
        sent = await message.reply_photo(FSInputFile(path), caption=caption)
    except TelegramAPIError:
        log.exception("Could not send lookalike image %s", key)
        return False
    await _remember_file_id(key, sent)
    return True


class _LookalikeText(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(message.from_user and (message.text or "").strip().lstrip(".") in TEXTS)


@router.message(_LookalikeText())
async def lookalike(message: Message):
    kind = TEXTS[(message.text or "").strip().lstrip(".")]
    user = message.from_user
    caption = CAPTIONS[kind].format(name=member_link(user.id, user.full_name))
    local = local_images(kind)
    if not local or random.random() < CARTOON_CHANCE:
        try:
            await message.reply_photo(cartoon_url(kind), caption=caption)
            return
        except TelegramAPIError:
            log.info("Cartoon lookalike URL failed; falling back to a local image")
    path = _pick_local(user.id, kind)
    if path and await _send_local(message, path, caption):
        return
    await message.reply("ما قدرت أجيب الصورة الحين، جرب مرة ثانية 🙏")
