"""كشف السب بقائمة كلمات (words.txt) مع تطبيع الحروف.

يستخدمه قفل «السب» في الشات (zina/command_locks.py) ومراقب السب في المكالمات
(zina/music/voice_guard.py). الملف ينقرأ من جديد تلقائياً لما يتعدّل.

يكتشف:
- التشكيل والتطويل والهمزات والأحرف المخفية (كَلْب، كلـــب، أ/إ/آ)
- تكرار الحروف (كلللب = كلب)
- الحروف المفصولة بمسافات أو رموز (ك ل ب، ك.ل.ب، ك_ل_ب)
- البادئات (ال، يا، و، وال) واللواحق (ه، ها، هم، ك، كم، ين، ات)
والمطابقة على الكلمة كاملة، فـ «كس» ما تمسك «كسر».
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
WORDS_FILE = Path(os.getenv("BAD_WORDS_FILE") or (BASE_DIR / "words.txt"))

_AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_INVISIBLE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2060-\u2064\uFEFF]")
_AR_MAP = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
    "گ": "ك", "ک": "ك", "ڪ": "ك", "ی": "ي", "ې": "ي", "ۈ": "و", "ۇ": "و", "ۆ": "و", "ۉ": "و", "ۋ": "و",
    "ھ": "ه", "ہ": "ه", "ە": "ه",
})
# بادئات/لواحق مختارة بعناية عشان ما نمسك كلمات عادية (مثل: بكس، زبون)
_PREFIX = r"(?:وال|ال|يا|و)?"
_SUFFIX = r"(?:ه|ها|هم|ك|كم|ين|ات|s|es|ed|er|ing)?"
_RELOAD_EVERY = 5.0


def normalize(text: str) -> str:
    text = _INVISIBLE.sub("", text or "")
    text = _AR_DIACRITICS.sub("", text)
    text = text.lower().translate(_AR_MAP)
    text = re.sub(r"[^\w\s]|_", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def collapse_spaced_letters(norm: str) -> str:
    """«ك ل ب» ← «كلب»: يدمج أي سلسلة حروف مفردة (2 أو أكثر) مفصولة بمسافات."""
    out: list[str] = []
    run: list[str] = []
    for token in norm.split():
        if len(token) == 1:
            run.append(token)
            continue
        if run:
            out.append("".join(run))
            run = []
        out.append(token)
    if run:
        out.append("".join(run))
    return " ".join(out)


def _word_pattern(word: str) -> str:
    """كل حرف ممكن يتكرر (كلللب = كلب)، وبين كلمات العبارة مسافة أو لا («يا كلب» = «ياكلب»)."""
    pieces = []
    for token in word.split():
        groups = re.findall(r"((.)\2*)", token)
        pieces.append("".join(f"{re.escape(ch)}{{{len(run)},}}" for run, ch in groups))
    return r"\s*".join(pieces)


class WordFilter:
    def __init__(self, path: Path):
        self.path = path
        self.mtime: float | None = None
        self.checked_at = 0.0
        self.patterns: list[tuple[str, re.Pattern]] = []

    def _reload_if_changed(self) -> None:
        now = time.monotonic()
        if self.mtime is not None and now - self.checked_at < _RELOAD_EVERY:
            return
        self.checked_at = now
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            if self.patterns:
                log.warning("ملف كلمات السب %s غير موجود", self.path)
            self.patterns, self.mtime = [], -1.0
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        patterns = []
        try:
            with open(self.path, encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError as exc:
            log.warning("تعذّر قراءة %s: %s", self.path, exc)
            return
        for line in lines:
            word = line.strip()
            if not word or word.startswith("#"):
                continue
            norm = normalize(word)
            if not norm:
                continue
            regex = re.compile(rf"(?<!\w){_PREFIX}{_word_pattern(norm)}{_SUFFIX}(?!\w)")
            patterns.append((word, regex))
        self.patterns = patterns
        log.info("🛡 تم تحميل %d كلمة سب من %s", len(patterns), self.path.name)

    def check(self, text: str | None) -> str | None:
        """يرجّع الكلمة الممنوعة اللي لقاها، أو None."""
        if not text:
            return None
        self._reload_if_changed()
        if not self.patterns:
            return None
        norm = normalize(text)
        if not norm:
            return None
        variants = [norm]
        collapsed = collapse_spaced_letters(norm)
        if collapsed != norm:
            variants.append(collapsed)
        for word, regex in self.patterns:
            if any(regex.search(variant) for variant in variants):
                return word
        return None


BAD_WORDS = WordFilter(WORDS_FILE)


def find_insult(text: str | None) -> str | None:
    try:
        return BAD_WORDS.check(text)
    except Exception:  # noqa: BLE001 — الفلتر ما يكسر الرسائل أبداً
        log.exception("profanity check failed")
        return None
