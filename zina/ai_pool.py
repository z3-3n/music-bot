"""مجمّع الذكاء الاصطناعي: كل مفاتيح Groq + كل النماذج + مزوّد احتياطي اختياري.

كل أجزاء البوت (سؤال+، الرد العام، الهمسات، المسابقات، سؤال الذكاء، بحث يوت، سب المكالمات)
تمر من هنا. لو نموذج أو مفتاح خلص حده المجاني (429) أو تعطل، ينتقل فوراً للي بعده،
ويتذكر إنه «مبرّد» لين يرجع، فما يضيع وقت عليه بالطلبات الجاية.

الترتيب (الأسرع أول):
  1. AI_MODEL على مفاتيح Groq بالتناوب (يوزّع الضغط على المفاتيح)
  2. نماذج AI_FALLBACK_MODELS على مفاتيح Groq
  3. المزوّد الاحتياطي EXTRA_AI_* (أي خدمة متوافقة مع OpenAI) إذا موجود

المتغيرات (كلها اختيارية ما عدا مفتاح واحد على الأقل):
  GROQ_API_KEY, GROQ_API_KEY_2, GROQ_API_KEY_3 ...  (أو GROQ_API_KEYS=key1,key2)
  AI_MODEL=openai/gpt-oss-20b
  AI_FALLBACK_MODELS=openai/gpt-oss-120b,qwen/qwen3.8-27b
  EXTRA_AI_API_KEY, EXTRA_AI_BASE_URL, EXTRA_AI_MODEL
  NVIDIA_API_KEY (مجاني من build.nvidia.com) ← احتياطي قوي لو ما فيه EXTRA_AI_*، ونماذجه NVIDIA_MODELS
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
# نماذج NVIDIA المجانية القوية (Free Endpoint). لو واحد انشال (404/410) يتبرّد ونكمل على اللي بعده.
DEFAULT_NVIDIA_MODELS = ("moonshotai/kimi-k3.1-pro,nvidia/nemotron-3-ultra-550b-a55b,"
                         "minimaxai/minimax-m3.1-flash,z-ai/glm-5.3-flash")
NVIDIA_MIN_TOKENS = 1500   # نماذجه تفكر قبل الرد: حد صغير يخلص بالتفكير ويرجع رد فاضي (الحد بالدقيقة مش بالتوكن)


def nvidia_keys(env=None) -> list[str]:
    env = os.environ if env is None else env
    keys = [env.get("NVIDIA_API_KEY", ""), env.get("NVIDIA_NIM_API_KEY", "")]
    keys += [value for name, value in sorted(env.items()) if re.fullmatch(r"NVIDIA_API_KEY_?\d+", name)]
    return _unique(key.strip() for key in keys if key and key.strip())


def nvidia_models(env=None) -> list[str]:
    env = os.environ if env is None else env
    return _unique([*_split(env.get("NVIDIA_MODELS")), *_split(DEFAULT_NVIDIA_MODELS)])
DEFAULT_MODEL = "openai/gpt-oss-20b"            # الأسرع في Groq (~1000 توكن/ثانية)
DEFAULT_FALLBACKS = "openai/gpt-oss-120b,qwen/qwen3.8-27b"
DEFAULT_STT_MODELS = ("whisper-large-v3-turbo", "whisper-large-v3")
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S | re.I)
# أخطاء تعني إن النموذج نفسه مو متاح (انحذف أو صار للمؤسسات فقط)
_MODEL_GONE_HINTS = ("model_not_found", "model_decommissioned", "does not exist", "not available",
                     "decommissioned", "no access", "not found", "unsupported model")


class AIUnavailable(RuntimeError):
    """كل المفاتيح والنماذج فشلت أو مبرّدة."""


def _split(value: str | None) -> list[str]:
    return [part.strip() for part in re.split(r"[,\s]+", value or "") if part.strip()]


def _unique(items) -> list:
    seen, out = set(), []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def groq_keys(env=None) -> list[str]:
    env = os.environ if env is None else env
    keys = [env.get("GROQ_API_KEY", "")]
    numbered = sorted(
        (int(m.group(1)), value)
        for name, value in env.items()
        if (m := re.fullmatch(r"GROQ_API_KEY_?(\d+)", name))
    )
    keys += [value for _, value in numbered]
    keys += _split(env.get("GROQ_API_KEYS"))
    return _unique(key.strip() for key in keys)


def groq_key_names(env=None) -> list[str]:
    """R77: اسم متغير كل مفتاح Groq بنفس ترتيب groq_keys (للفحص — بدون ما نطبع المفتاح)."""
    env = os.environ if env is None else env
    pairs = [("GROQ_API_KEY", env.get("GROQ_API_KEY", ""))]
    pairs += sorted(((name, value) for name, value in env.items() if re.fullmatch(r"GROQ_API_KEY_?(\d+)", name)),
                    key=lambda item: int(re.sub(r"\D", "", item[0]) or 0))
    pairs += [(f"GROQ_API_KEYS#{i + 1}", value) for i, value in enumerate(_split(env.get("GROQ_API_KEYS")))]
    names, seen = [], set()
    for name, value in pairs:
        value = (value or "").strip()
        if value and value not in seen:
            seen.add(value)
            names.append(name)
    return names


_SECRET_RE = re.compile(r"(nvapi-|gsk_|sk-|AIza)[A-Za-z0-9_\-]{6,}")


def error_snippet(resp, limit: int = 110) -> str:
    """R77: سبب الرفض من رد المزود (رسالة الخطأ) — سطر قصير بدون مفاتيح."""
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        data = None
    text = ""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("code") or "")
        elif err:
            text = str(err)
        text = text or str(data.get("detail") or data.get("message") or data.get("title") or "")
    if not text:
        try:
            text = resp.text or ""
        except Exception:  # noqa: BLE001
            text = ""
    text = _SECRET_RE.sub("…", " ".join(str(text).split()))
    return text[:limit]


@dataclass
class Provider:
    name: str           # للسجل فقط — ما نطبع المفتاح أبداً
    base_url: str
    key: str
    is_groq: bool = True


@dataclass
class Pool:
    providers: list[Provider] = field(default_factory=list)   # مفاتيح Groq
    models: list[str] = field(default_factory=list)
    extra: Provider | None = None
    extra_models: list[str] = field(default_factory=list)
    stt_models: list[str] = field(default_factory=lambda: list(DEFAULT_STT_MODELS))
    cooldown: dict[tuple[str, str], float] = field(default_factory=dict)
    _turn: int = 0

    @property
    def configured(self) -> bool:
        return bool(self.providers or (self.extra and self.extra_models))

    # ─────────────── اختيار المرشحين ───────────────
    def _cooled(self, provider: Provider, model: str, now: float) -> bool:
        return self.cooldown.get((provider.name, model), float("-inf")) > now or \
            self.cooldown.get((provider.name, "*"), float("-inf")) > now

    def candidates(self, model: str | None = None, *, stt: bool = False) -> list[tuple[Provider, str]]:
        now = time.monotonic()
        keys = list(self.providers)
        if keys:  # تناوب: كل طلب يبدأ بمفتاح مختلف عشان الضغط يتوزع
            start = self._turn % len(keys)
            self._turn += 1
            keys = keys[start:] + keys[:start]
        models = list(self.stt_models) if stt else _unique([model, *self.models])
        out = [(p, m) for m in models for p in keys if not self._cooled(p, m, now)]
        if not stt and self.extra:
            out += [(self.extra, m) for m in self.extra_models if not self._cooled(self.extra, m, now)]
        return out

    def _cool(self, provider: Provider, model: str, seconds: float, why: str) -> None:
        seconds = max(1.0, min(seconds, 24 * 3600))
        self.cooldown[(provider.name, model)] = time.monotonic() + seconds
        logger.warning("🤖 %s / %s مبرّد %d ثانية (%s) — ننتقل للي بعده", provider.name, model, seconds, why)

    def _handle_error(self, provider: Provider, model: str, status: int, body: str, headers) -> None:
        low = body.lower()
        if status == 429:
            try:
                wait = float(headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            daily = "per day" in low or "(rpd)" in low or "(tpd)" in low
            self._cool(provider, model, wait or (600 if daily else 30), "خلص حد اليوم" if daily else "حد الدقيقة")
        elif status in (401, 403) and not any(h in low for h in _MODEL_GONE_HINTS):
            self.cooldown[(provider.name, "*")] = time.monotonic() + 3600
            logger.error("🤖 مفتاح %s مرفوض (HTTP %s) — نتجاهله ساعة. تأكد منه في .env", provider.name, status)
        elif status == 410 or (status in (400, 403, 404) and any(h in low for h in _MODEL_GONE_HINTS)):
            self._cool(provider, model, 6 * 3600, "النموذج مو متاح")
        elif status >= 500:
            self._cool(provider, model, 20, f"خطأ بالخدمة {status}")
        # 400/413 العادية (طلب كبير مثلاً) تخص هذا الطلب بس: نجرب اللي بعده بدون تبريد

    # ─────────────── HTTP ───────────────
    _clients: dict = field(default_factory=dict)

    def _http(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(id(loop))
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=5.0),
                limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=60),
            )
            self._clients = {id(loop): client}
        return client

    async def _post(self, provider: Provider, path: str, timeout: float, **kwargs) -> httpx.Response:
        return await self._http().post(
            provider.base_url.rstrip("/") + path,
            headers={"Authorization": f"Bearer {provider.key}"},
            timeout=httpx.Timeout(timeout, connect=5.0),
            **kwargs,
        )

    @staticmethod
    def _payload(provider: Provider, model: str, kwargs: dict, reasoning: str | None) -> dict:
        payload = {k: v for k, v in kwargs.items() if v is not None}
        payload["model"] = model
        is_gpt_oss = "gpt-oss" in model
        if not (provider.is_groq and is_gpt_oss):
            payload.pop("reasoning_effort", None)
        elif reasoning and "reasoning_effort" not in payload:
            payload["reasoning_effort"] = reasoning
        if provider.is_groq and "qwen" in model:
            payload.setdefault("reasoning_format", "hidden")
        if not provider.is_groq:
            payload.pop("reasoning_format", None)
            payload.pop("response_format", None)
        if provider.name.startswith("nvidia") and int(payload.get("max_tokens") or 0) < NVIDIA_MIN_TOKENS:
            payload["max_tokens"] = NVIDIA_MIN_TOKENS
        return payload

    async def chat(self, *, model: str | None = None, timeout: float = 25.0,
                   reasoning: str | None = None, **kwargs) -> SimpleNamespace:
        attempts = self.candidates(model)
        if not attempts:
            raise AIUnavailable("كل مفاتيح ونماذج الذكاء مبرّدة أو غير مضبوطة")
        deadline = time.monotonic() + timeout * 1.6
        last = "no attempt"
        for provider, name in attempts:
            left = deadline - time.monotonic()
            if left <= 1:
                break
            try:
                resp = await self._post(provider, "/chat/completions", min(timeout, left),
                                        json=self._payload(provider, name, kwargs, reasoning))
            except httpx.TimeoutException:
                self._cool(provider, name, 15, "بطيء/مهلة")
                last = f"{provider.name}/{name}: timeout"
                continue
            except httpx.HTTPError as exc:
                last = f"{provider.name}/{name}: {exc.__class__.__name__}"
                continue
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    content = data["choices"][0]["message"].get("content") or ""
                except (ValueError, KeyError, IndexError, TypeError):
                    last = f"{provider.name}/{name}: bad json"
                    continue
                content = _THINK_RE.sub("", content).strip()
                if not content and provider.name.startswith("nvidia"):   # خلص بالتفكير بدون رد ← اللي بعده
                    self._cool(provider, name, 60, "رد فاضي")
                    last = f"{provider.name}/{name}: empty"
                    continue
                return SimpleNamespace(
                    model=name, provider=provider.name,
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content, role="assistant"))],
                )
            self._handle_error(provider, name, resp.status_code, resp.text[:500], resp.headers)
            last = f"{provider.name}/{name}: HTTP {resp.status_code}"
        raise AIUnavailable(f"فشل الذكاء ({last})")

    async def transcribe(self, audio: bytes, filename: str = "speech.wav", timeout: float = 20.0,
                         prefer: list[str] | tuple[str, ...] | None = None, **params) -> str:
        attempts = self.candidates(stt=True)
        if prefer:  # نموذج مفضل يتجرب أول (والباقي احتياط بنفس الترتيب)
            rank = {model: i for i, model in enumerate(prefer)}
            attempts.sort(key=lambda attempt: rank.get(attempt[1], len(rank)))
        if not attempts:
            raise AIUnavailable("مفاتيح تحويل الصوت كلها مبرّدة")
        data = {k: str(v) for k, v in params.items() if v is not None}
        last = "no attempt"
        for provider, name in attempts:
            try:
                resp = await self._post(provider, "/audio/transcriptions", timeout,
                                        data={**data, "model": name},
                                        files={"file": (filename, audio, "audio/wav")})
            except httpx.HTTPError as exc:
                last = f"{provider.name}/{name}: {exc.__class__.__name__}"
                continue
            if resp.status_code == 200:
                try:
                    return (resp.json().get("text") or "").strip()
                except ValueError:
                    return resp.text.strip()
            self._handle_error(provider, name, resp.status_code, resp.text[:500], resp.headers)
            last = f"{provider.name}/{name}: HTTP {resp.status_code}"
        raise AIUnavailable(f"فشل تحويل الصوت ({last})")

    def describe(self) -> str:
        parts = [f"{len(self.providers)} مفتاح Groq", "النماذج: " + " ← ".join(self.models)]
        if self.extra:
            parts.append(f"احتياطي: {self.extra.name} ({', '.join(self.extra_models) or 'بدون نموذج!'})")
        return " | ".join(parts)


def build_pool(env=None) -> Pool:
    env = os.environ if env is None else env
    keys = groq_keys(env)
    providers = [Provider(f"groq#{i + 1}", GROQ_BASE_URL, key) for i, key in enumerate(keys)]
    models = _unique([(env.get("AI_MODEL") or DEFAULT_MODEL).strip(),
                      *_split(env.get("AI_FALLBACK_MODELS", DEFAULT_FALLBACKS))])
    extra = None
    extra_key = (env.get("EXTRA_AI_API_KEY") or "").strip()
    extra_url = (env.get("EXTRA_AI_BASE_URL") or "").strip()
    if extra_key and extra_url:
        extra = Provider("extra", extra_url, extra_key, is_groq=False)
    elif extra_key:
        logger.warning("🤖 EXTRA_AI_API_KEY موجود بس ناقص EXTRA_AI_BASE_URL — المزوّد الاحتياطي متوقف")
    extra_models = _split(env.get("EXTRA_AI_MODEL")) if extra else []
    if extra is None and nvidia_keys(env):     # مفتاح NVIDIA المجاني = احتياطي قوي لزينا
        extra, extra_models = Provider("nvidia#1", NVIDIA_BASE_URL, nvidia_keys(env)[0], is_groq=False), nvidia_models(env)
    stt = _split(env.get("CALL_STT_MODEL")) or list(DEFAULT_STT_MODELS)
    return Pool(providers=providers, models=models, extra=extra,
                extra_models=extra_models,
                stt_models=_unique([*stt, *DEFAULT_STT_MODELS]))


POOL = build_pool()


class _Completions:
    def __init__(self, client: "AIClient"):
        self._client = client

    async def create(self, **kwargs) -> Any:
        kwargs.setdefault("timeout", self._client.timeout)
        if self._client.reasoning:
            kwargs.setdefault("reasoning", self._client.reasoning)
        return await self._client.pool.chat(**kwargs)


class AIClient:
    """نفس شكل AsyncGroq (client.chat.completions.create) عشان الكود القديم يشتغل بدون تغيير."""

    def __init__(self, pool: Pool, timeout: float = 25.0, reasoning: str | None = None):
        self.pool, self.timeout, self.reasoning = pool, timeout, reasoning
        self.chat = SimpleNamespace(completions=_Completions(self))


def client(timeout: float = 25.0, reasoning: str | None = None) -> AIClient | None:
    """يرجّع None إذا ما فيه ولا مفتاح — نفس سلوك `_ai = None` القديم."""
    return AIClient(POOL, timeout, reasoning) if POOL.configured else None
