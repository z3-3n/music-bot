"""ذكاء نايا: أكثر من مزوّد وأكثر من مفتاح، ويتنقل لحاله لما واحد يخلص حده أو يتعطل.

الترتيب (يتغير من SOCIAL_AI_ORDER):
  1. Gemini      — GEMINI_API_KEY, GEMINI_API_KEY_2 ...      (مجاني بدون بطاقة)
                   النموذج: GEMINI_MODEL (أو SOCIAL_GEMINI_MODELS)، وبعده gemini-flash-lite-latest احتياطي
  2. OpenRouter  — OPENROUTER_API_KEY, OPENROUTER_API_KEY_2 ... (نماذج :free)
  3. Groq        — نفس مفاتيح زينا (GROQ_API_KEY ...) — آخر شي، عشان ما ناخذ حصة ألعاب زينا
- كل نموذج له حده اليومي لحاله: لما واحد يخلص (429 حد اليوم) يتبرّد ساعة وننتقل للي بعده على طول.
- Gemini كمان احتياطي لتحويل الصوت لنص (transcribe) لما Groq Whisper يخلص أو يتعطل.

- نستخدم مجمّع زينا (zina/ai_pool.py) نفسه بدون أي تعديل عليه: نفس التبريد ومعالجة الأخطاء.
- حد يومي لكل نايا (SOCIAL_AI_DAILY_LIMIT) عشان نبقى داخل الحدود المجانية بدون تحايل.
- المفاتيح من .env بس، وما تنطبع بالسجل أبداً.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import logging
import os
import re
import time
from dataclasses import dataclass, field

from zina.ai_pool import error_snippet
from zina.ai_pool import (GROQ_BASE_URL, NVIDIA_BASE_URL, AIUnavailable, Pool, Provider, _split, _unique, groq_keys,
                          nvidia_keys, nvidia_models)

log = logging.getLogger("zina.social.ai")

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# كل نموذج له حده اليومي المجاني لحاله: لما واحد يخلص ننتقل للي بعده على طول
DEFAULT_GEMINI_MODELS = ("gemini-flash-lite-latest,gemini-flash-latest,"
                         "gemini-3.1-flash-lite,gemini-3.6-flash,gemini-3.8-flash")
DEFAULT_OPENROUTER_MODELS = "openrouter/free"
DEFAULT_GROQ_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b"
DEFAULT_ORDER = "gemini,nvidia,openrouter,groq"   # NVIDIA (مجاني وقوي) يشتغل بس لو فيه NVIDIA_API_KEY
DEFAULT_DAILY_LIMIT = 1500
NO_REASONING: set[str] = set()                 # نماذج Gemini رفضت reasoning_effort (نرسل لها بدونه)
CALL_HEDGE_AFTER = 1.0                         # بالمكالمة: الأساسي ما رد خلال ثانية ← نبدأ الاحتياطي معه وناخذ الأسرع (R51: الرد بأول 3 ثواني)
_SKIP_GEMINI: contextvars.ContextVar[bool] = contextvars.ContextVar("naya_skip_gemini", default=False)
_CALL_MODE: contextvars.ContextVar[bool] = contextvars.ContextVar("naya_call_mode", default=False)


def _is_nvidia(provider: Provider) -> bool:
    return provider.name.startswith("nvidia")


def call_brain_nvidia(env=None) -> bool:
    """مخ نايا بالمكالمة: NVIDIA أول (لو مفتاحه موجود). SOCIAL_CALL_AI=gemini يرجّع Gemini أول."""
    env = os.environ if env is None else env
    return str(env.get("SOCIAL_CALL_AI", "nvidia")).strip().lower() != "gemini"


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
        nvidia_first = _CALL_MODE.get() and self.nvidia_leads_calls()
        if _SKIP_GEMINI.get():                      # طلب الاحتياطي بسباق المكالمة
            if nvidia_first:                        # الأساسي كان NVIDIA ← الاحتياطي: Gemini ثم الباقي
                return [x for x in out if not _is_nvidia(x[0])]
            out = [(p, m) for p, m in out if not p.name.startswith("gemini")]
            # المكالمة تبي رد سريع: نماذج NVIDIA القوية تفكر وتتأخر، فتجي آخر شي بالسباق
            out = [x for x in out if not _is_nvidia(x[0])] + [x for x in out if _is_nvidia(x[0])]
        elif nvidia_first:                          # R47: مخ المكالمة NVIDIA — النماذج السريعة (flash) أول
            nv = [x for x in out if _is_nvidia(x[0])]
            out = [x for x in nv if "flash" in x[1]] + [x for x in nv if "flash" not in x[1]]
        return out

    def nvidia_leads_calls(self) -> bool:
        return call_brain_nvidia() and any(_is_nvidia(p) for p, _m in self.routes)

    def _payload(self, provider: Provider, model: str, kwargs: dict, reasoning: str | None) -> dict:
        payload = Pool._payload(provider, model, kwargs, reasoning)
        if _is_nvidia(provider) and payload.get("messages"):   # NVIDIA ما يسمع الصوت: نرسل النص بس
            payload["messages"] = [_text_only(m) for m in payload["messages"]]
        if provider.name.startswith("gemini") and reasoning and model not in NO_REASONING:
            # مجمّع زينا يشيل reasoning_effort لغير Groq، فكان Gemini يفكر بمستواه الافتراضي (عالي بـGemini 3)
            # وهذا يأخر الرد ثواني. «low» مدعوم بكل عائلات Gemini (2.5 = ميزانية صغيرة)، و2.5 نطفيه فيها كامل.
            payload["reasoning_effort"] = "none" if "2.5" in model else reasoning
        if not provider.name.startswith("gemini") and any(
                isinstance(m.get("content"), list) for m in payload.get("messages") or []):
            # صوت المكالمة يفهمه Gemini بس: الباقين ياخذون النص لحاله (أول جزء)
            payload["messages"] = [{**m, "content": _text_part(m["content"])} for m in payload["messages"]]
        return payload

    def _handle_error(self, provider: Provider, model: str, status: int, body: str, headers) -> None:
        if (status == 400 and provider.name.startswith("gemini") and model not in NO_REASONING
                and any(word in body.lower() for word in ("reasoning", "thinking"))):
            NO_REASONING.add(model)                 # النموذج ما يقبل مستوى التفكير: نكمل بدونه (بدون تبريد)
            log.info("🌸 %s ما يقبل reasoning_effort — نرسل بدونه", model)
            return
        if status == 429 and _daily_exhausted(body):
            # خلص حد اليوم لهالنموذج (Groq: TPD/RPD، Gemini: PerDay): نتركه ساعة ونكمل بغيره على طول
            self._cool(provider, model, DAILY_COOLDOWN, "خلص حد اليوم")
            log.info("🌸 %s / %s خلص حده اليومي — ننتقل للنموذج اللي بعده", provider.name.split("#")[0], model)
            return
        super()._handle_error(provider, model, status, body, headers)

    def has_backup(self) -> bool:
        """فيه مزود أساسي وفيه غيره (يقدر يسابقه بالمكالمة)؟ (الأساسي: Gemini، أو NVIDIA بمخ المكالمة)"""
        lead = _is_nvidia if (_CALL_MODE.get() and self.nvidia_leads_calls()) else \
            (lambda p: p.name.startswith("gemini"))
        names = {bool(lead(p)) for p, _m in self.routes}
        return names == {True, False}

    def describe(self) -> str:
        if not self.routes:
            return "ما فيه ولا مفتاح ذكاء"
        counts: dict[str, int] = {}
        for provider, _models in self.routes:
            name = provider.name.split("#")[0]
            counts[name] = counts.get(name, 0) + 1
        labels = {"gemini": "Gemini", "nvidia": "NVIDIA", "openrouter": "OpenRouter", "groq": "Groq"}
        return " ← ".join(f"{labels.get(name, name)} ({count})" for name, count in counts.items())


DAILY_COOLDOWN = 3600.0


def _daily_exhausted(body: str) -> bool:
    low = (body or "").lower()
    squashed = low.replace(" ", "").replace("_", "")
    return ("per day" in low or "perday" in squashed or "(tpd)" in low or "(rpd)" in low
            or "tokens per day" in low or "requests per day" in low)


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
        "nvidia": (
            nvidia_keys(env), NVIDIA_BASE_URL,
            _unique([*_split(env.get("SOCIAL_NVIDIA_MODELS")), *nvidia_models(env)]),
        ),
        "groq": (
            groq_keys(env), GROQ_BASE_URL,
            # الأكبر أول: عربيته ولهجته أحسن بكثير من 20b
            _split(env.get("SOCIAL_GROQ_MODELS", DEFAULT_GROQ_MODELS)),
        ),
    }
    routes: list[tuple[Provider, list[str]]] = []
    names = [name.lower() for name in _split(env.get("SOCIAL_AI_ORDER", DEFAULT_ORDER))]
    if "nvidia" not in names and names:        # ترتيب قديم بالـ.env: NVIDIA ينضاف بعد الأول (الأساسي يبقى أساسي)
        names.insert(1, "nvidia")
    for name in names:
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
    if current.nvidia_leads_calls():
        line += "\nمخ المكالمة: NVIDIA ← Gemini · البصمات والكتابة: Gemini أول"
    if LAST_OK["model"]:
        line += f"\nآخر رد من: {LAST_OK['provider'].split('#')[0]} / {LAST_OK['model']}"
    return line


# ═══════════════ «فحص الذكاء»: طلب صغير لكل مزود ويقول شغال ولا لا ═══════════════
PROBE_LABELS = {"gemini": "Gemini", "nvidia": "NVIDIA", "openrouter": "OpenRouter", "groq": "Groq"}
PROBE_REASONS = {401: "المفتاح غلط", 403: "المفتاح مرفوض/مو مفعّل", 404: "النموذج مو موجود",
                 410: "النموذج انشال", 429: "خلص الحد الحين"}


async def probe(families=("nvidia", "gemini", "groq", "openrouter"), timeout: float = 30.0) -> list[str]:
    """لكل مزود: أول مفتاح، ونجرب لين نموذجين. سطر ✅/❌ لكل واحد (بدون ما نطبع المفاتيح)."""
    current = pool()
    lines = []
    for family in families:
        routes = [(p, m) for p, m in current.routes if p.name.split("#")[0] == family]
        label = PROBE_LABELS.get(family, family)
        if not routes:
            lines.append(f"⚪ {label}: ما فيه مفتاح بالإعدادات"
                         + (" (NVIDIA_API_KEY)" if family == "nvidia" else ""))
            continue
        provider, models = routes[0]
        result = ""
        for model in models[:2]:
            started = time.monotonic()
            payload = current._payload(provider, model, {"messages": [{"role": "user", "content": "قولي: تمام"}],
                                                         "max_tokens": 20}, "low")
            try:
                resp = await current._post(provider, "/chat/completions", timeout, json=payload)
            except Exception as exc:  # noqa: BLE001
                result = f"❌ {label}: ما رد ({exc.__class__.__name__})"
                continue
            if resp.status_code == 200:
                result = f"✅ {label} شغال — {model.split('/')[-1]} ({time.monotonic() - started:.1f} ثانية)"
                break
            reason = PROBE_REASONS.get(resp.status_code, "خطأ بالخدمة")
            detail = error_snippet(resp)                # R77: السبب نفسه من المزود (عشان نعرف وش نصلح)
            result = f"❌ {label}: {reason} (HTTP {resp.status_code})" + (f"\n   ↳ {model.split('/')[-1]}: {detail}"
                                                                          if detail else "")
            if resp.status_code in (401, 403):
                break                               # المفتاح نفسه: ما له داعي نجرب نموذج ثاني
        lines.append(result)
    return lines


# ═══════════════ صوت المكالمة مع النص ═══════════════
# Whisper يغلط باللهجة، فنرسل لـGemini صوته نفسه مع النص ويفهم منه. لو Gemini ما قبل الصوت
# (أو ما رد) كم مرة ورا بعض، نوقف إرسال الصوت ساعة ونكمل بالنص بس.
AUDIO_HINT = ("\n(مرفق صوته نفسه بالمكالمة: اسمعيه وافهمي كلامه منه — النص فوق تحويل آلي ممكن يغلط "
              "باللهجة. ردي على اللي قاله فعلاً بالصوت.)")
AUDIO_FAILS_LIMIT = 3
AUDIO_PAUSE_SECONDS = 3600.0
_AUDIO_STATE = {"fails": 0, "off_until": float("-inf")}


def _text_part(content) -> str:
    if isinstance(content, list):
        texts = [part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"]
        return texts[0] if texts else ""
    return content


def audio_on(now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    return now >= _AUDIO_STATE["off_until"] and any(p.name.startswith("gemini") for p, _m in pool().routes)


def with_audio(messages: list[dict], audio: bytes) -> list[dict]:
    """آخر رسالة (كلامه) تصير: النص + تلميح + صوته WAV. الأصل ما يتغير."""
    if not messages or not audio:
        return messages
    last = messages[-1]
    parts = [{"type": "text", "text": _text_part(last.get("content") or "")},
             {"type": "text", "text": AUDIO_HINT},
             {"type": "input_audio", "input_audio": {"data": base64.b64encode(audio).decode(), "format": "wav"}}]
    return [*messages[:-1], {**last, "content": parts}]


def _text_only(message: dict) -> dict:
    content = message.get("content")
    if not isinstance(content, list):
        return message
    text = "".join(part.get("text", "") for part in content
                   if isinstance(part, dict) and part.get("type") == "text" and part.get("text") != AUDIO_HINT)
    return {**message, "content": text}


def _audio_result(provider: str) -> None:
    if provider.startswith("nvidia"):              # NVIDIA ما ينرسل له صوت أصلاً — ما ينحسب فشل لـGemini
        return
    if provider.startswith("gemini"):
        _AUDIO_STATE["fails"] = 0
        return
    _AUDIO_STATE["fails"] += 1
    if _AUDIO_STATE["fails"] >= AUDIO_FAILS_LIMIT:
        _AUDIO_STATE.update(fails=0, off_until=time.monotonic() + AUDIO_PAUSE_SECONDS)
        log.info("🎙 Gemini ما رد على صوت المكالمة %d مرات — نكمل بالنص بس ساعة", AUDIO_FAILS_LIMIT)


async def _backup_chat(current: SocialPool, **kwargs):
    _SKIP_GEMINI.set(True)                      # يخص هالمهمة بس (كل مهمة لها نسختها من السياق)
    return await current.chat(**kwargs)


async def _hedged(current: SocialPool, hedge_after: float, **kwargs):
    """نبدأ بالترتيب العادي (Gemini أول)؛ لو ما رد خلال hedge_after نبدأ الاحتياطي (بدون Gemini) معه،
    وأول رد فيه كلام ناخذه ونلغي الثاني. لو واحد فشل ننتظر الثاني."""
    primary = asyncio.create_task(current.chat(**kwargs))
    if not current.has_backup():
        return await primary
    done, _ = await asyncio.wait({primary}, timeout=hedge_after)
    if done:
        failed = primary.exception() is not None
        if not failed and (primary.result().choices[0].message.content or "").strip():
            return primary.result()
        if not failed and not current.nvidia_leads_calls():
            return primary.result()                 # (الترتيب القديم: الأساسي جرّب الكل — نرجّع مثل قبل)
        # R48: الأساسي (NVIDIA) فشل بسرعة (حد/نموذج انشال) أو رد فاضي ← الاحتياطي على طول بدل ما تسكت
        _USAGE["count"] += 1
        return await _backup_chat(current, **kwargs)
    _USAGE["count"] += 1
    backup = asyncio.create_task(_backup_chat(current, **kwargs))
    running = {primary, backup}
    failure: BaseException | None = None
    result = None
    try:
        while running:
            done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.exception() is not None:
                    failure = task.exception()
                    continue
                result = task.result()
                if (result.choices[0].message.content or "").strip():
                    if task is backup:
                        log.info("🎙 Gemini تأخر بالمكالمة — رد الاحتياطي (%s) أسرع", result.provider)
                    return result
        if result is not None:
            return result                       # الاثنين فاضيين: نرجع الفاضي (المنادي يتعامل معه)
        raise failure or AIUnavailable("فشل الذكاء")
    finally:
        for task in running:
            task.cancel()


async def chat(messages: list[dict], *, max_tokens: int = 220, temperature: float = 0.9,
               timeout: float = 15.0, audio: bytes | None = None, hedge_after: float | None = None) -> str:
    """يرجّع رد نايا كنص. يرمي AIUnavailable لو كل المزودين فشلوا أو خلص الحد اليومي.
    audio: صوت كلامه بالمكالمة (WAV) — يوصل لـGemini مع النص عشان يفهم اللهجة.
    hedge_after: (المكالمة) لو الأول ما رد خلال كذا ثانية نسابقه بالاحتياطي."""
    current = pool()
    if not current.configured:
        raise AIUnavailable("ما فيه مفاتيح ذكاء لنايا")
    if budget_left() <= 0:
        raise AIUnavailable("خلص حد نايا اليومي")
    if audio and audio_on():
        messages = with_audio(messages, audio)
    else:
        audio = None
    for _attempt in range(2):
        _USAGE["count"] += 1
        params = dict(messages=messages, max_tokens=max_tokens, temperature=temperature, timeout=timeout,
                      reasoning="low")
        if hedge_after:                             # المكالمة: مخها NVIDIA أول (لو موجود) ويسابقه Gemini
            token = _CALL_MODE.set(True)
            try:
                result = await _hedged(current, hedge_after, **params)
            finally:
                _CALL_MODE.reset(token)
        else:
            result = await current.chat(**params)
        text = (result.choices[0].message.content or "").strip()
        if text:
            LAST_OK.update(provider=str(getattr(result, "provider", "")), model=str(getattr(result, "model", "")))
            if audio:
                _audio_result(str(getattr(result, "provider", "")))
            return text
        # رد فاضي (بعض النماذج تصرف التوكنات على التفكير): نبرّد هذا النموذج شوي ونجرب غيره
        for provider, models in current.routes:
            if provider.name == result.provider and result.model in models:
                current._cool(provider, result.model, 120, "رد فاضي")
                break
    raise AIUnavailable("الردود طلعت فاضية")


# ═══════════════ صوت ← نص بـGemini (احتياطي لما Groq Whisper يخلص أو يتعطل) ═══════════════
GEMINI_STT_PROMPT = (
    "اكتب الكلام اللي بالتسجيل حرفياً مثل ما انقال بالضبط (لهجة يمنية صنعانية، وممكن فيه اسم «نايا»). "
    "اكتب الكلام بس، بدون شرح ولا ترجمة ولا تصحيح. لو ما فيه كلام واضح اكتب - بس."
)
GEMINI_STT_ATTEMPTS = 3


def gemini_ready() -> bool:
    return any(p.name.startswith("gemini") for p, _m in pool().routes)


async def transcribe(wav: bytes, *, timeout: float = 10.0) -> str:
    """صوت WAV ← نص بنماذج Gemini (الأخف أول). يرمي AIUnavailable لو كلها فشلت."""
    import httpx

    current = pool()
    attempts = [(p, m) for p, m in current.candidates() if p.name.startswith("gemini")]
    attempts.sort(key=lambda attempt: 0 if "lite" in attempt[1] else 1)
    if not attempts:
        raise AIUnavailable("ما فيه Gemini متاح لتحويل الصوت")
    audio = base64.b64encode(wav).decode()
    last = "no attempt"
    for provider, model in attempts[:GEMINI_STT_ATTEMPTS]:
        payload = {
            "model": model, "temperature": 0, "max_tokens": 400,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": GEMINI_STT_PROMPT},
                {"type": "input_audio", "input_audio": {"data": audio, "format": "wav"}},
            ]}],
        }
        if model not in NO_REASONING:
            payload["reasoning_effort"] = "none" if "2.5" in model else "low"
        try:
            resp = await current._post(provider, "/chat/completions", timeout, json=payload)
        except httpx.HTTPError as exc:
            last = f"{provider.name}/{model}: {exc.__class__.__name__}"
            continue
        if resp.status_code == 200:
            try:
                text = (resp.json()["choices"][0]["message"].get("content") or "").strip()
            except (ValueError, KeyError, IndexError, TypeError):
                last = f"{provider.name}/{model}: bad json"
                continue
            return "" if text.strip(" -.\n") == "" else text
        current._handle_error(provider, model, resp.status_code, resp.text[:500], resp.headers)
        last = f"{provider.name}/{model}: HTTP {resp.status_code}"
    raise AIUnavailable(f"فشل تحويل الصوت بـGemini ({last})")
