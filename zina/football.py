"""⚽ نتائج الكرة المباشرة.

- ``تفعيل نتائج الكرة`` / ``تعطيل نتائج الكرة`` (للمالك الأساسي وفوق): البوت يتابع مباريات دوريات القروب
  ويرسل أول بأول: بداية المباراة، كل هدف (مع اسم اللاعب والدقيقة)، نهاية الشوط الأول، والنتيجة النهائية.
- ``دوريات الكرة``: الدوريات المختارة. ``اضف دوري <الاسم>`` / ``حذف دوري <الاسم>`` (للمالك الأساسي وفوق).
- ``مباريات اليوم`` (للكل): مباريات اليوم بدوريات القروب — الشغالة بنتيجتها، والجاية بوقتها (بتوقيت اليمن).

المصدر: لوحة نتائج ESPN العامة (بدون مفتاح ولا تسجيل). عشان النتائج تكون مضمونة:
- تغيّر النتيجة ما ينرسل إلا لما يتأكد بفحصين ورا بعض (غلطة مؤقتة بالمصدر ما توصلكم)، والنهائية من حالة «انتهت» الرسمية.
- الهدف الملغي (الفار) ينرسل كتصحيح، والمؤجلة/الملغية ما تنحسب «انتهت».
- لو المصدر ما رد أو رد بشي غلط، ما يتغير شي ولا ينرسل شي — ونعيد المحاولة بعد شوي.
- بعد إعادة تشغيل البوت، المباريات الشغالة تبدأ متابعتها من حالتها الحالية (ما يعيد إرسال القديم).
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import Message

from zina.db import all_rows, execute, one
from zina.football_names import arabic_team
from zina.roles import ROLE_POWER, power

router = Router(name="football")
log = logging.getLogger(__name__)

BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer"
CONTROL_POWER = ROLE_POWER["مالك اساسي"]
YEMEN = timezone(timedelta(hours=3))
LIVE_EVERY = 20.0              # ثواني بين كل فحص والثاني وفيه مباراة شغالة (أو بتبدأ قريب)
SOON_WINDOW = 15 * 60          # مباراة بتبدأ خلال كذا ← فحص كل LIVE_EVERY
IDLE_EVERY = 30 * 60           # ما فيه مباريات قريبة
FAIL_RETRY = 60.0              # المصدر ما رد ← نعيد بعد كذا
CONFIRM_CHECKS = 2             # تغيّر النتيجة لازم يتكرر كذا فحص ورا بعض قبل ما ينرسل
CACHE_SECONDS = 60.0           # «مباريات اليوم» تستخدم آخر بيانات لو أحدث من كذا
SETTINGS_RELOAD = 60.0
TICK = 5.0
MAX_MESSAGE = 3900

# slug → (الاسم بالعربي، أسماء يكتبها الناس)
LEAGUES: dict[str, tuple[str, tuple[str, ...]]] = {
    "eng.1": ("الدوري الإنجليزي", ("الانجليزي", "الدوري الانجليزي", "البريميرليغ", "البريمرليج")),
    "esp.1": ("الدوري الإسباني", ("الاسباني", "الدوري الاسباني", "الليغا", "الليجا")),
    "ita.1": ("الدوري الإيطالي", ("الايطالي", "الدوري الايطالي", "الكالتشيو")),
    "ger.1": ("الدوري الألماني", ("الالماني", "الدوري الالماني", "البوندسليغا", "البوندسليجا")),
    "fra.1": ("الدوري الفرنسي", ("الفرنسي", "الدوري الفرنسي")),
    "uefa.champions": ("دوري أبطال أوروبا", ("ابطال اوروبا", "دوري ابطال اوروبا", "دوري الابطال", "الابطال", "التشامبيونز")),
    "uefa.europa": ("الدوري الأوروبي", ("الدوري الاوروبي", "اليوروبا ليغ", "اليوروبا")),
    "uefa.europa.conf": ("دوري المؤتمر الأوروبي", ("دوري المؤتمر", "المؤتمر الاوروبي", "الكونفرنس")),
    "ksa.1": ("الدوري السعودي", ("السعودي", "الدوري السعودي", "دوري روشن", "روشن")),
    "afc.champions": ("دوري أبطال آسيا", ("ابطال اسيا", "دوري ابطال اسيا", "النخبة الاسيوية")),
    "fifa.world": ("كأس العالم", ("كاس العالم", "المونديال")),
    "fifa.worldq.afc": ("تصفيات كأس العالم (آسيا)", ("تصفيات كاس العالم", "تصفيات اسيا", "التصفيات")),
    "afc.asian.cup": ("كأس آسيا", ("كاس اسيا",)),
}
# «الكبار + العربي» — الافتراضي لكل قروب (يقدر يضيف/يشيل)
DEFAULT_LEAGUES = ("eng.1", "esp.1", "ita.1", "ger.1", "fra.1", "uefa.champions", "ksa.1", "afc.champions",
                   "fifa.world", "fifa.worldq.afc", "afc.asian.cup")

ENABLE_COMMANDS = ("تفعيل نتائج الكرة", "تفعيل نتايج الكرة")
DISABLE_COMMANDS = ("تعطيل نتائج الكرة", "تعطيل نتايج الكرة")
LEAGUES_COMMANDS = ("دوريات الكرة",)
TODAY_COMMANDS = ("مباريات اليوم", "نتائج الكرة", "نتايج الكرة")
ADD_PREFIXES = ("اضف دوري", "أضف دوري", "اضافة دوري", "إضافة دوري")
REMOVE_PREFIXES = ("حذف دوري", "شيل دوري")
FOOTBALL_COMMANDS = (*ENABLE_COMMANDS, *DISABLE_COMMANDS, *LEAGUES_COMMANDS, *TODAY_COMMANDS,
                     *ADD_PREFIXES, *REMOVE_PREFIXES)


# ═══════════════════════════ قراءة النتائج ═══════════════════════════
@dataclass
class Goal:
    team_id: str
    minute: str
    player: str
    own_goal: bool = False
    penalty: bool = False


@dataclass
class Match:
    key: str
    league: str
    state: str                     # pre / in / post
    status: str                    # STATUS_FIRST_HALF / STATUS_HALFTIME / STATUS_FULL_TIME ...
    completed: bool
    clock: str
    period: int
    home: str
    away: str
    home_id: str
    away_id: str
    home_score: int
    away_score: int
    start: datetime | None
    goals: list[Goal] = field(default_factory=list)
    shootout: tuple[int, int] | None = None

    @property
    def score(self) -> tuple[int, int]:
        return self.home_score, self.away_score


def _score(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _start(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_scoreboard(data, league: str) -> list[Match] | None:
    """رد ESPN ← مباريات. None لو الرد مو بالشكل المتوقع (ما نعتمد على بيانات ناقصة)."""
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        return None
    matches: list[Match] = []
    for event in data["events"]:
        try:
            comp = event["competitions"][0]
            status = comp.get("status") or event.get("status") or {}
            kind = status.get("type") or {}
            sides = {c.get("homeAway"): c for c in comp.get("competitors") or []}
            home, away = sides["home"], sides["away"]
        except (KeyError, IndexError, TypeError):
            continue
        state = kind.get("state")
        home_score, away_score = _score(home.get("score")), _score(away.get("score"))
        if state not in ("pre", "in", "post"):
            continue
        if state != "pre" and (home_score is None or away_score is None):
            continue                                            # نتيجة مو واضحة: ما نعتمدها
        goals = []
        for detail in comp.get("details") or []:
            if not detail.get("scoringPlay") or detail.get("shootout"):
                continue
            athletes = detail.get("athletesInvolved") or [{}]
            goals.append(Goal(team_id=str((detail.get("team") or {}).get("id") or ""),
                              minute=str((detail.get("clock") or {}).get("displayValue") or ""),
                              player=str(athletes[0].get("displayName") or ""),
                              own_goal=bool(detail.get("ownGoal")), penalty=bool(detail.get("penaltyKick"))))
        shootout = None
        if home.get("shootoutScore") is not None and away.get("shootoutScore") is not None:
            shootout = (_score(home.get("shootoutScore")) or 0, _score(away.get("shootoutScore")) or 0)
        matches.append(Match(
            key=f"{league}:{event.get('id')}", league=league, state=state, status=str(kind.get("name") or ""),
            completed=bool(kind.get("completed")), clock=str(status.get("displayClock") or ""),
            period=int(status.get("period") or 0),
            home=arabic_team(home.get("team") or {}), away=arabic_team(away.get("team") or {}),
            home_id=str(home.get("id") or (home.get("team") or {}).get("id") or ""),
            away_id=str(away.get("id") or (away.get("team") or {}).get("id") or ""),
            home_score=home_score or 0, away_score=away_score or 0,
            start=_start(comp.get("date") or event.get("date")), goals=goals, shootout=shootout))
    return matches


# ═══════════════════════════ متابعة المباريات ═══════════════════════════
@dataclass
class Track:
    score: tuple[int, int]
    started: bool
    half_time: bool
    finished: bool
    pending: tuple[int, int] | None = None
    pending_count: int = 0


TRACKS: dict[str, Track] = {}


def _e(text: str) -> str:
    return html.escape(text or "", quote=False)


def _line_score(m: Match, score: tuple[int, int] | None = None) -> str:
    home, away = score or m.score
    return f"{_e(m.home)} <b>{home} - {away}</b> {_e(m.away)}"


def _goal_line(m: Match, team_id: str, number: int, score: tuple[int, int]) -> str:
    """الهدف رقم number للفريق ← اسم اللاعب والدقيقة (لو المصدر عطاها)."""
    team_goals = [g for g in m.goals if g.team_id == team_id]
    goal = team_goals[number - 1] if 0 < number <= len(team_goals) else None
    team = m.home if team_id == m.home_id else m.away
    extra = ""
    if goal and goal.player:
        tags = " (هدف عكسي)" if goal.own_goal else " (ضربة جزاء)" if goal.penalty else ""
        extra = f"\n   👟 {_e(goal.player)}{tags}" + (f" — {_e(goal.minute)}" if goal.minute else "")
    elif m.clock and m.state == "in":
        extra = f"\n   ⏱ {_e(m.clock)}"
    return f"⚽ <b>هدف لـ{_e(team)}!</b> {_line_score(m, score)}{extra}"


def _scorers(m: Match) -> str:
    if not m.goals:
        return ""
    parts = []
    for goal in m.goals:
        if goal.player:
            mark = " (عكسي)" if goal.own_goal else " (جزاء)" if goal.penalty else ""
            parts.append(f"{_e(goal.player)}{mark} {_e(goal.minute)}".strip())
    return ("\n   الأهداف: " + "، ".join(parts)) if parts else ""


def track(m: Match) -> list[str]:
    """حالة المباراة الجديدة ← سطور تنرسل (فاضي لو ما تغير شي مؤكد)."""
    t = TRACKS.get(m.key)
    if t is None:                                   # أول مرة نشوفها: نبدأ من حالتها الحالية بدون إرسال
        TRACKS[m.key] = Track(score=m.score, started=m.state != "pre",
                              half_time=m.status == "STATUS_HALFTIME" or m.period >= 2 or m.state == "post",
                              finished=m.state == "post")
        return []
    lines: list[str] = []
    if not t.started and m.state != "pre":
        t.started = True
        if m.state == "in":
            lines.append(f"🟢 <b>بدأت المباراة:</b> {_e(m.home)} × {_e(m.away)}")
    if m.state in ("in", "post") and m.score != t.score:
        if t.pending == m.score:
            t.pending_count += 1
        else:
            t.pending, t.pending_count = m.score, 1
        if t.pending_count >= CONFIRM_CHECKS or (m.state == "post" and m.completed):
            old, new = t.score, m.score
            t.score, t.pending, t.pending_count = new, None, 0
            running = list(old)
            for side, team_id in ((0, m.home_id), (1, m.away_id)):
                for number in range(old[side] + 1, new[side] + 1):
                    running[side] = number
                    lines.append(_goal_line(m, team_id, number, (running[0], running[1])))
            if new[0] < old[0] or new[1] < old[1]:
                lines.append(f"❌ <b>إلغاء هدف</b> (مراجعة الحكم): {_line_score(m)}")
    else:
        t.pending, t.pending_count = None, 0
    if not t.half_time and (m.status == "STATUS_HALFTIME" or (m.state == "in" and m.period >= 2)):
        t.half_time = True
        if m.status == "STATUS_HALFTIME":
            lines.append(f"⏸ <b>نهاية الشوط الأول:</b> {_line_score(m, t.score)}")
    if not t.finished and m.state == "post":
        t.finished = True
        if m.completed:
            pens = ""
            if m.shootout:
                pens = f"\n   ركلات الترجيح: {m.shootout[0]} - {m.shootout[1]}"
            elif "AET" in m.status:
                pens = "\n   بعد الأشواط الإضافية"
            lines.append(f"🏁 <b>انتهت المباراة:</b> {_line_score(m)}{pens}{_scorers(m)}")
        elif "POSTPONED" in m.status:
            lines.append(f"🚫 <b>تأجلت المباراة:</b> {_e(m.home)} × {_e(m.away)}")
        elif "CANCEL" in m.status or "ABANDON" in m.status:
            lines.append(f"🚫 <b>انلغت/توقفت المباراة:</b> {_e(m.home)} × {_e(m.away)}")
    return lines


# ═══════════════════════════ الجلب من المصدر ═══════════════════════════
LATEST: dict[str, tuple[float, list[Match]]] = {}      # slug → (وقت الجلب، المباريات)
NEXT_CHECK: dict[str, float] = {}
_CLIENT: dict[str, httpx.AsyncClient] = {}
# ESPN صار يرفض (403 Access Denied) أي User-Agent فيه اسم بوت — نستخدم شكل متصفح عادي، ولو انرفض نجرب الثاني
USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "",                                                # "" = الافتراضي حق httpx
)
_UA = {"i": 0}
MAX_PARALLEL = 6                                       # «مباريات اليوم»: كم طلب مع بعض بالكثير (عشان ما ينحظر)
_LIMIT: dict[str, asyncio.Semaphore] = {}


def _client() -> httpx.AsyncClient:
    client = _CLIENT.get("c")
    if client is None or client.is_closed:
        agent = USER_AGENTS[_UA["i"] % len(USER_AGENTS)]
        headers = {"Accept": "application/json"}
        if agent:
            headers["User-Agent"] = agent
        client = _CLIENT["c"] = httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), headers=headers)
    return client


def _switch_agent(used: httpx.AsyncClient) -> None:
    """انرفضنا (403): المرة الجاية بـUser-Agent الثاني. لو أكثر من طلب انرفض بنفس الوقت، أول واحد بس يبدّل."""
    if _CLIENT.get("c") is not used:
        return
    _UA["i"] += 1
    old = _CLIENT.pop("c", None)
    if old is not None and not old.is_closed:
        try:
            asyncio.get_running_loop().create_task(old.aclose())
        except RuntimeError:
            pass


def _limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LIMIT.get("s")
    if sem is None or getattr(sem, "_naya_loop", None) is not loop:
        sem = asyncio.Semaphore(MAX_PARALLEL)
        sem._naya_loop = loop                          # كل حلقة لها واحد (الاختبارات تفتح حلقات جديدة)
        _LIMIT["s"] = sem
    return sem


async def _get(slug: str, day: date) -> httpx.Response | None:
    for attempt in range(2):
        try:
            client = _client()
            async with _limit():
                resp = await client.get(f"{BASE_URL}/{slug}/scoreboard", params={"dates": f"{day:%Y%m%d}"})
        except httpx.HTTPError as exc:
            log.warning("⚽ %s: المصدر ما رد (%s: %s)", slug, exc.__class__.__name__, exc)
            if attempt:
                return None
            continue
        if resp.status_code == 403 and not attempt:
            log.warning("⚽ ESPN رفض الطلب (403) — نجرب User-Agent ثاني")
            _switch_agent(client)
            continue
        return resp
    return None


try:                                                   # يوم ESPN يبدأ بتوقيت غرب أمريكا
    ESPN_TZ = ZoneInfo("America/Los_Angeles")
except ZoneInfoNotFoundError:                          # بدون tzdata
    ESPN_TZ = timezone(timedelta(hours=-8))


def espn_day(now: datetime) -> date:
    return now.astimezone(ESPN_TZ).date()


async def fetch_league(slug: str, now: datetime | None = None, day: date | None = None,
                       remember: bool = True) -> list[Match] | None:
    now = now or datetime.now(timezone.utc)
    day = day or espn_day(now)
    resp = await _get(slug, day)
    if resp is None:
        return None
    if resp.status_code != 200:
        log.warning("⚽ %s: HTTP %s", slug, resp.status_code)
        return None
    try:
        matches = parse_scoreboard(resp.json(), slug)
    except ValueError:
        matches = None
    if matches is not None and remember:
        LATEST[slug] = (time.monotonic(), matches)
    return matches


def next_interval(matches: list[Match], now: datetime) -> float:
    waits = []
    for m in matches:
        if m.state == "in":
            return LIVE_EVERY
        if m.state == "pre" and m.start:
            left = (m.start - now).total_seconds()
            if left <= SOON_WINDOW:
                return LIVE_EVERY                       # بتبدأ قريب (أو تأخرت عن موعدها)
            waits.append(left - SOON_WINDOW)
    return max(LIVE_EVERY, min([IDLE_EVERY, *waits]))


# ═══════════════════════════ إعدادات القروبات ═══════════════════════════
SETTINGS: dict[int, tuple[str, ...]] = {}          # القروبات المفعّلة ← دورياتها
_SETTINGS_AT = {"t": float("-inf")}


async def init_football_db() -> None:
    await execute("""CREATE TABLE IF NOT EXISTS football_settings(
        chat_id INTEGER PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 0,
        leagues TEXT,
        updated_by INTEGER,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


def _leagues_of(raw: str | None) -> tuple[str, ...]:
    if raw is None:
        return DEFAULT_LEAGUES
    return tuple(slug for slug in raw.split(",") if slug in LEAGUES)


async def get_settings(chat_id: int) -> tuple[bool, tuple[str, ...]]:
    row = await one("SELECT enabled, leagues FROM football_settings WHERE chat_id=?", (chat_id,))
    if not row:
        return False, DEFAULT_LEAGUES
    return bool(row[0]), _leagues_of(row[1])


async def save_settings(chat_id: int, enabled: bool, leagues: tuple[str, ...], user_id: int | None) -> None:
    await execute(
        "INSERT INTO football_settings(chat_id,enabled,leagues,updated_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled,leagues=excluded.leagues,"
        "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (chat_id, int(enabled), ",".join(leagues), user_id))
    if enabled:
        SETTINGS[chat_id] = leagues
        for slug in leagues:
            NEXT_CHECK.setdefault(slug, 0.0)            # دوري جديد: نبدأ نتابعه على طول
    else:
        SETTINGS.pop(chat_id, None)


async def reload_settings(force: bool = False) -> None:
    now = time.monotonic()
    if not force and now - _SETTINGS_AT["t"] < SETTINGS_RELOAD:
        return
    rows = await all_rows("SELECT chat_id, leagues FROM football_settings WHERE enabled=1")
    SETTINGS.clear()
    SETTINGS.update({int(chat_id): _leagues_of(leagues) for chat_id, leagues in rows})
    _SETTINGS_AT["t"] = now


def followed_leagues() -> set[str]:
    return {slug for leagues in SETTINGS.values() for slug in leagues}


# ═══════════════════════════ الإرسال ═══════════════════════════
def build_message(lines_by_league: dict[str, list[str]], leagues: tuple[str, ...]) -> list[str]:
    """سطور كل الدوريات اللي يتابعها القروب ← رسالة وحدة (أو أكثر لو طويلة)."""
    blocks = [f"🏆 <b>{LEAGUES[slug][0]}</b>\n" + "\n".join(lines_by_league[slug])
              for slug in leagues if lines_by_league.get(slug)]
    messages, current = [], ""
    for block in blocks:
        if current and len(current) + len(block) + 2 > MAX_MESSAGE:
            messages.append(current)
            current = ""
        current = f"{current}\n\n{block}" if current else block
    if current:
        messages.append(current)
    return messages


async def _send(bot, chat_id: int, text: str) -> None:
    for _attempt in range(2):
        try:
            await bot.send_message(chat_id, text, disable_web_page_preview=True)
            return
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(float(exc.retry_after), 30.0))
        except TelegramForbiddenError:
            log.info("⚽ البوت مو موجود بـ%s — نوقف نتائج الكرة فيه", chat_id)
            await save_settings(chat_id, False, SETTINGS.get(chat_id, DEFAULT_LEAGUES), None)
            return
        except Exception:  # noqa: BLE001
            log.exception("⚽ ما قدرت أرسل نتائج الكرة لـ%s", chat_id)
            return


async def run_once(bot, now_mono: float | None = None) -> None:
    """دورة وحدة: الدوريات اللي حان وقتها ← نجيبها ← اللي تغير يوصل للقروبات اللي تتابعها."""
    await reload_settings()
    leagues = followed_leagues()
    if not leagues:
        return
    now_mono = time.monotonic() if now_mono is None else now_mono
    due = sorted(slug for slug in leagues if NEXT_CHECK.get(slug, 0.0) <= now_mono)
    if not due:
        return
    now = datetime.now(timezone.utc)
    results = await asyncio.gather(*(fetch_league(slug, now) for slug in due))
    lines_by_league: dict[str, list[str]] = {}
    for slug, matches in zip(due, results):
        if matches is None:
            NEXT_CHECK[slug] = now_mono + FAIL_RETRY
            continue
        NEXT_CHECK[slug] = now_mono + next_interval(matches, now)
        lines = [line for m in matches for line in track(m)]
        if lines:
            lines_by_league[slug] = lines
    if not lines_by_league:
        return
    for chat_id, chat_leagues in list(SETTINGS.items()):
        for text in build_message(lines_by_league, chat_leagues):
            await _send(bot, chat_id, text)


async def football_worker(bot) -> None:
    while True:
        try:
            await run_once(bot)
        except Exception:  # noqa: BLE001
            log.exception("⚽ دورة نتائج الكرة فشلت")
        await asyncio.sleep(TICK)


# ═══════════════════════════ «مباريات اليوم» ═══════════════════════════
def _local_time(start: datetime) -> str:
    local = start.astimezone(YEMEN)
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'ص' if local.hour < 12 else 'م'}"


def today_text(matches_by_league: dict[str, list[Match]], leagues: tuple[str, ...], now: datetime) -> str:
    today = now.astimezone(YEMEN).date()
    blocks = []
    for slug in leagues:
        rows = []
        for m in sorted(matches_by_league.get(slug) or [], key=lambda x: x.start or now):
            local_day = m.start.astimezone(YEMEN).date() if m.start else today
            if m.state != "in" and local_day != today:
                continue
            if m.state == "in":
                clock = "استراحة" if m.status == "STATUS_HALFTIME" else (m.clock or "مباشر")
                rows.append(f"🔴 {_e(clock)} | {_line_score(m)}")
            elif m.state == "pre":
                when = _local_time(m.start) if m.start else "؟"
                rows.append(f"🕒 {when} | {_e(m.home)} × {_e(m.away)}")
            elif m.completed:
                rows.append(f"✅ {_line_score(m)}")
            else:
                rows.append(f"🚫 {_e(m.home)} × {_e(m.away)} (تأجلت/انلغت)")
        if rows:
            blocks.append(f"🏆 <b>{LEAGUES[slug][0]}</b>\n" + "\n".join(rows))
    if not blocks:
        return "⚽ ما فيه مباريات اليوم بدوريات هذي المجموعة."
    text = "⚽ <b>مباريات اليوم</b> (بتوقيت اليمن)\n\n" + "\n\n".join(blocks)
    return text if len(text) <= MAX_MESSAGE else text[:MAX_MESSAGE].rsplit("\n", 1)[0] + "\n…"


# ═══════════════════════════ الأوامر ═══════════════════════════
def _norm(text: str) -> str:
    text = re.sub("[أإآ]", "ا", text or "")
    text = text.replace("ة", "ه").replace("ى", "ي")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def find_league(name: str) -> str | None:
    wanted = _norm(name)
    if not wanted:
        return None
    for slug, (arabic, aliases) in LEAGUES.items():
        if wanted in {_norm(arabic), *(_norm(alias) for alias in aliases)}:
            return slug
    return None


def _command(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip(".").split())


def _arguments(text: str, prefixes: tuple[str, ...]) -> str | None:
    for prefix in sorted(prefixes, key=len, reverse=True):
        if text == prefix:
            return ""
        if text.startswith(prefix + " "):
            return text[len(prefix):].strip()
    return None


def _is_football(text: str | None) -> bool:
    command = _command(text)
    return (command in (*ENABLE_COMMANDS, *DISABLE_COMMANDS, *LEAGUES_COMMANDS, *TODAY_COMMANDS)
            or _arguments(command, (*ADD_PREFIXES, *REMOVE_PREFIXES)) is not None)


async def _allowed(message: Message) -> bool:
    if await power(message.bot, message.chat.id, message.from_user.id) >= CONTROL_POWER:
        return True
    await message.reply("⚽ التحكم بنتائج الكرة للمالك الأساسي وفوق.")
    return False


@router.message(F.text.func(_is_football))
async def football_command(message: Message):
    if not message.from_user or message.chat.type not in ("group", "supergroup"):
        await message.reply("⚽ نتائج الكرة تشتغل داخل المجموعات.")
        return
    command = _command(message.text)
    chat_id = message.chat.id
    enabled, leagues = await get_settings(chat_id)
    if command in TODAY_COMMANDS:
        await _today(message, leagues)
        return
    if command in LEAGUES_COMMANDS:
        rows = [f"{'✅' if slug in leagues else '▫️'} {arabic}" for slug, (arabic, _a) in LEAGUES.items()]
        await message.reply(
            "⚽ <b>دوريات الكرة</b> " + ("(النتائج مفعّلة)" if enabled else "(النتائج معطّلة)") + "\n\n"
            + "\n".join(rows)
            + "\n\nللإضافة: <code>اضف دوري الاسباني</code>\nللحذف: <code>حذف دوري الفرنسي</code>")
        return
    if not await _allowed(message):
        return
    if command in ENABLE_COMMANDS:
        await save_settings(chat_id, True, leagues, message.from_user.id)
        await message.reply("✅ تم تفعيل نتائج الكرة")
        return
    if command in DISABLE_COMMANDS:
        await save_settings(chat_id, False, leagues, message.from_user.id)
        await message.reply("⛔ تم تعطيل نتائج الكرة")
        return
    adding = _arguments(command, ADD_PREFIXES)
    name = adding if adding is not None else _arguments(command, REMOVE_PREFIXES)
    slug = find_league(name or "")
    if slug is None:
        names = "، ".join(arabic for arabic, _a in LEAGUES.values())
        await message.reply(f"⚽ ما عرفت الدوري. المتاح:\n{names}")
        return
    if adding is not None:
        if slug in leagues:
            await message.reply(f"⚽ {LEAGUES[slug][0]} موجود أصلاً.")
            return
        leagues = tuple(s for s in LEAGUES if s in leagues or s == slug)
        await save_settings(chat_id, enabled, leagues, message.from_user.id)
        await message.reply(f"✅ تمت إضافة {LEAGUES[slug][0]}.")
        return
    if slug not in leagues:
        await message.reply(f"⚽ {LEAGUES[slug][0]} مو مضاف أصلاً.")
        return
    leagues = tuple(s for s in leagues if s != slug)
    await save_settings(chat_id, enabled, leagues, message.from_user.id)
    await message.reply(f"🗑 تم حذف {LEAGUES[slug][0]}.")


_TODAY_LAST: dict[int, float] = {}
TODAY_GAP = 20.0


async def _today(message: Message, leagues: tuple[str, ...]) -> None:
    now_mono = time.monotonic()
    if now_mono - _TODAY_LAST.get(message.chat.id, float("-inf")) < TODAY_GAP:
        return                                          # ما نكرر نفس القائمة كل ثانية
    _TODAY_LAST[message.chat.id] = now_mono
    now = datetime.now(timezone.utc)
    # يوم اليمن يغطيه يومين من أيام ESPN: يوم أمس (بتوقيتهم) لصباحنا، واليوم لعصرنا وليلنا
    yemen_day = now.astimezone(YEMEN).date()
    days = (yemen_day - timedelta(days=1), yemen_day)
    jobs = [(slug, day) for slug in leagues for day in days]
    results = await asyncio.gather(*(fetch_league(slug, now, day, remember=False) for slug, day in jobs))
    by_league: dict[str, list[Match]] = {}
    failed = set()
    for (slug, _day), matches in zip(jobs, results):
        if matches is None:
            failed.add(slug)
            continue
        seen = {m.key for m in by_league.get(slug, [])}
        by_league.setdefault(slug, []).extend(m for m in matches if m.key not in seen)
    for slug in leagues:                                # الشغالة: أحدث حالة من متابعة البوت لو أحدث
        cached = LATEST.get(slug)
        if cached and now_mono - cached[0] <= CACHE_SECONDS:
            fresh = {m.key: m for m in cached[1]}
            by_league[slug] = [fresh.get(m.key, m) for m in by_league.get(slug, [])] or cached[1]
    text = today_text(by_league, leagues, now)
    if not by_league and failed:
        text = "⚽ المصدر ما رد الحين، جرب بعد دقيقة."
    await message.reply(text, disable_web_page_preview=True)
