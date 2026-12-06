"""ذكاء نايا: أكثر من مزوّد وأكثر من مفتاح، ويتنقل لحاله لما واحد يخلص حده أو يتعطل.

الترتيب (يتغير من SOCIAL_AI_ORDER):
  1. Gemini      — GEMINI_API_KEY, GEMINI_API_KEY_2 ...      (مجاني بدون بطاقة)
                   النموذج: GEMINI_MODEL (أو SOCIAL_GEMINI_MODELS)، وبعده gemini-flash-lite-latest احتياطي
  2. OpenRouter  — OPENROUTER_API_KEY, OPENROUTER_API_KEY_2 ... (نماذج :free)
  3. Groq        — نفس مفاتيح زينا (GROQ_API_KEY ...) — آخر شي، عشان ما ناخذ حصة ألعاب زينا

- نستخدم مجمّع زينا (zina/ai_pool.py) نفسه بدون أي تعديل عليه: نفس التبريد ومعالجة الأخطاء.
- حد يومي لكل نايا (SOCIAL_AI_DAILY_LIMIT) عشان نبقى داخل الحدود المجانية بدون تحايل.
- المفاتيح من .env بس، وما تنطبع بالسجل أبداً.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field

from zina.ai_pool import GROQ_BASE_URL, AIUnavailable, Pool, Provider, _split, _unique, groq_keys

log = logging.getLogger("zina.social.ai")

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_GEMINI_MODELS = "gemini-flash-lite-latest,gemini-flash-latest"
DEFAULT_OPENROUTER_MODELS = "openrouter/free"
DEFAULT_GROQ_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b"
DEFAULT_ORDER = "gemini,openrouter,groq"
DEFAULT_DAILY_LIMIT = 400


def _numbered_keys(env, base: str) -> list[str]:
    keys = [env.get(base, "")]
    numbered = sorted(
        (int(m.group(1)), value)
        for name, value in env.items()
        if (m := re.fullmatch(rf"{base}_?(\d+)", name))
    )
    keys += [value for _, value in numbered]
    keys += _split(env.get(base + "S"))
    return _unique(key.strip() for key in keys)


@dataclass
class SocialPool(Pool):
    """نفس مجمّع زينا، بس بقائمة مزوّدين مرتّبة (كل مزوّد بنماذجه)."""

    routes: list[tuple[Provider, list[str]]] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        return bool(self.routes)

    def candidates(self, model: str | None = None, *, stt: bool = False):
        now = time.monotonic()
        # تناوب بين مفاتيح نفس المزوّد عشان الضغط يتوزع
        start = self._turn
        self._turn += 1
        groups: dict[str, list[tuple[Provider, list[str]]]] = {}
        for provider, models in self.routes:
            groups.setdefault(provider.name.split("#")[0], []).append((provider, models))
        out = []
        for routes in groups.values():
            shift = start % len(routes)
            routes = routes[shift:] + routes[:shift]
            for index in range(max(len(models) for _p, models in routes)):
                for provider, models in routes:
                    if index < len(models) and not self._cooled(provider, models[index], now):
                        out.append((provider, models[index]))
        return out

    def describe(self) -> str:
        if not self.routes:
            return "ما فيه ولا مفتاح ذكاء"
        counts: dict[str, int] = {}
        for provider, _models in self.routes:
            name = provider.name.split("#")[0]
            counts[name] = counts.get(name, 0) + 1
        labels = {"gemini": "Gemini", "openrouter": "OpenRouter", "groq": "Groq"}
        return " ← ".join(f"{labels.get(name, name)} ({count})" for name, count in counts.items())


def build_pool(env=None) -> SocialPool:
    env = os.environ if env is None else env
    available = {
        "gemini": (
            _numbered_keys(env, "GEMINI_API_KEY"), GEMINI_BASE_URL,
            # النموذج اللي يحدده المالك أول (SOCIAL_GEMINI_MODELS أو GEMINI_MODEL)، وبعده الاحتياطي:
            # لو اسمه غلط أو انحذف، يتبرّد لحاله ونكمل على اللي بعده.
            _unique([*_split(env.get("SOCIAL_GEMINI_MODELS") or env.get("GEMINI_MODEL") or env.get("GEMINI_MODELS")),
                     *_split(DEFAULT_GEMINI_MODELS)]),
        ),
        "openrouter": (
            _numbered_keys(env, "OPENROUTER_API_KEY"), OPENROUTER_BASE_URL,
            _split(env.get("SOCIAL_OPENROUTER_MODELS", DEFAULT_OPENROUTER_MODELS)),
        ),
        "groq": (
            groq_keys(env), GROQ_BASE_URL,
            # الأكبر أول: عربيته ولهجته أحسن بكثير من 20b
            _split(env.get("SOCIAL_GROQ_MODELS", DEFAULT_GROQ_MODELS)),
        ),
    }
    routes: list[tuple[Provider, list[str]]] = []
    for name in _split(env.get("SOCIAL_AI_ORDER", DEFAULT_ORDER)):
        keys, url, models = available.get(name.lower(), ([], "", []))
        for index, key in enumerate(keys):
            if models:
                routes.append((Provider(f"{name.lower()}#{index + 1}", url, key, is_groq=name.lower() == "groq"),
                               list(models)))
    return SocialPool(routes=routes)


POOL: SocialPool | None = None
_USAGE = {"day": "", "count": 0}
LAST_OK = {"provider": "", "model": ""}       # آخر مزوّد/نموذج رد بنجاح (يظهر في «حالة نايا»)


def pool() -> SocialPool:
    global POOL
    if POOL is None:
        POOL = build_pool()
        log.info("🌸 ذكاء نايا: %s", POOL.describe())
    return POOL


def daily_limit() -> int:
    try:
        return max(0, int(os.getenv("SOCIAL_AI_DAILY_LIMIT") or DEFAULT_DAILY_LIMIT))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def budget_left() -> int:
    if _USAGE["day"] != _today():
        _USAGE.update(day=_today(), count=0)
    return daily_limit() - _USAGE["count"]


def status_line() -> str:
    current = pool()
    if not current.configured:
        return "🔴 ما فيه مفاتيح ذكاء (GEMINI_API_KEY أو GROQ_API_KEY)"
    line = f"🟢 {current.describe()} · باقي اليوم {max(0, budget_left())}"
    if LAST_OK["model"]:
        line += f"\nآخر رد من: {LAST_OK['provider'].split('#')[0]} / {LAST_OK['model']}"
    return line


async def chat(messages: list[dict], *, max_tokens: int = 220, temperature: float = 0.9,
               timeout: float = 15.0) -> str:
    """يرجّع رد نايا كنص. يرمي AIUnavailable لو كل المزودين فشلوا أو خلص الحد اليومي."""
    current = pool()
    if not current.configured:
        raise AIUnavailable("ما فيه مفاتيح ذكاء لنايا")
    if budget_left() <= 0:
        raise AIUnavailable("خلص حد نايا اليومي")
    for _attempt in range(2):
        _USAGE["count"] += 1
        result = await current.chat(messages=messages, max_tokens=max_tokens, temperature=temperature,
                                    timeout=timeout, reasoning="low")
        text = (result.choices[0].message.content or "").strip()
        if text:
            LAST_OK.update(provider=str(getattr(result, "provider", "")), model=str(getattr(result, "model", "")))
            return text
        # رد فاضي (بعض النماذج تصرف التوكنات على التفكير): نبرّد هذا النموذج شوي ونجرب غيره
        for provider, models in current.routes:
            if provider.name == result.provider and result.model in models:
                current._cool(provider, result.model, 120, "رد فاضي")
                break
    raise AIUnavailable("الردود طلعت فاضية")
