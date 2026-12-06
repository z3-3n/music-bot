"""«فريق ضد فريق ⚔️»: زر «انضم» (دقيقة ونص، التوزيع تلقائي ومتوازن)، وبعدين 5 أسئلة بأزرار.

أول لاعب يجاوب صح ياخذ نقطة لفريقه. اللي يجاوب غلط يتقفل على ذاك السؤال. كل سؤال 25 ثانية.
الأسئلة من بنك أسئلة زينا الموجود (general_questions) — ما نعيد كتابته.
النقاط: كل لاعب بالفريق الفائز 3، وأكثر لاعب جاوب صح (نجم المباراة) +2.
"""
from __future__ import annotations

import random

from zina.social.events import core

KIND = "teams"
TITLE = "فريق ضد فريق ⚔️"
JOIN_SECONDS = 90
QUESTION_SECONDS = 25
GAP_SECONDS = 4
ROUNDS = 5
TEAMS = {"red": "🔴 الأحمر", "blue": "🔵 الأزرق"}


def _join_text(ev: core.Event) -> str:
    players = ev.data["players"]
    lines = ["⚔️ <b>فريق ضد فريق</b>", "اضغط «انضم» والتوزيع على الفريقين تلقائي 👇\n"]
    for team, label in TEAMS.items():
        members = [p["name"] for p in players.values() if p["team"] == team]
        lines.append(f"{label} ({len(members)}): {core.esc('، '.join(members)) or '—'}")
    lines.append(f"\n<i>الانضمام دقيقة ونص، وبعدها {ROUNDS} أسئلة</i>")
    return "\n".join(lines)


def render_join(ev: core.Event):
    return _join_text(ev), core.markup([[core.button("🙋 انضم", "nev:tm:join")]])


async def start(chat_id: int, started_by: int = 0) -> core.Event | None:
    ev = core.Event(KIND, chat_id, started_by, stage="join",
                    data={"players": {}, "score": {"red": 0, "blue": 0}, "q": None})
    text, keyboard = render_join(ev)
    ev.card_id = await core.send(chat_id, text, reply_markup=keyboard)
    if not ev.card_id:
        return None
    return core.begin(ev, timeline)


def join(ev: core.Event, user) -> str:
    players = ev.data["players"]
    if user.id in players:
        return f"أنت بفريق {TEAMS[players[user.id]['team']]}"
    red = sum(1 for p in players.values() if p["team"] == "red")
    team = "red" if red <= len(players) - red else "blue"
    players[user.id] = {"name": core.name_of(user), "team": team, "correct": 0}
    core.refresh_later(ev, render_join)
    return f"انضميت لفريق {TEAMS[team]} ⚔️"


def _questions(rng=random) -> list[tuple]:
    from zina.general_questions import GENERAL_QUESTIONS

    return rng.sample(GENERAL_QUESTIONS, min(ROUNDS, len(GENERAL_QUESTIONS)))


def _question_markup(number: int, options: list[str]):
    rows = [[core.button(option[:40], f"nev:tm:a:{number}:{i}")] for i, option in enumerate(options)]
    return core.markup(rows)


async def timeline(ev: core.Event, rng=random) -> None:
    await core.sleep(JOIN_SECONDS)
    players = ev.data["players"]
    teams_used = {p["team"] for p in players.values()}
    await core.edit(ev, _join_text(ev).replace(f"\n<i>الانضمام دقيقة ونص، وبعدها {ROUNDS} أسئلة</i>", ""))
    if len(players) < 2 or len(teams_used) < 2:
        ev.stage = "closed"
        await core.send(ev.chat_id, "⚔️ ما اكتمل العدد (لازم لاعبين على الأقل) — نلعبها مرة ثانية 🥱",
                        reply_to=ev.card_id)
        await core.record(ev, len(players))
        return
    core.comment(ev.chat_id, f"بدأت «فريق ضد فريق» بين {TEAMS['red']} و{TEAMS['blue']} ({len(players)} لاعبين). "
                 "حمسي الفريقين بمزح.", reply_to=ev.card_id)
    ev.stage = "play"
    for number, (question, correct, *wrong) in enumerate(_questions(rng), 1):
        options = [correct, *wrong]
        rng.shuffle(options)
        ev.data["q"] = {"number": number, "options": options, "correct": options.index(correct),
                        "locked": set(), "answered": False}
        text = f"⚔️ <b>سؤال {number}/{ROUNDS}</b>\n{core.esc(question)}\n\n<i>{QUESTION_SECONDS} ثانية</i>"
        message_id = await core.send(ev.chat_id, text, reply_markup=_question_markup(number, options))
        ev.data["q"]["message_id"] = message_id
        await core.sleep(QUESTION_SECONDS)
        q = ev.data["q"]
        if not q["answered"]:
            q["answered"] = True
            await _edit_question(ev, q, f"⚔️ <b>سؤال {number}/{ROUNDS}</b>\n{core.esc(question)}\n\n"
                                        f"⌛ محد جاوب — الإجابة: <b>{core.esc(correct)}</b>")
        await core.sleep(GAP_SECONDS)
    await close(ev)


async def _edit_question(ev: core.Event, q: dict, text: str) -> None:
    if core.service.BOT is None or not q.get("message_id"):
        return
    try:
        await core.service.BOT.edit_message_text(text, chat_id=ev.chat_id, message_id=q["message_id"])
    except Exception:  # noqa: BLE001
        pass


async def answer(ev: core.Event, user, number: int, choice: int) -> str:
    q = ev.data.get("q")
    player = ev.data["players"].get(user.id)
    if ev.stage != "play" or not q or q["number"] != number or q["answered"]:
        return "السؤال انتهى ⌛"
    if player is None:
        return "أنت مو لاعب هالمرة — انضم بالجولة الجاية ⚔️"
    if user.id in q["locked"]:
        return "جاوبت غلط على ذا السؤال 🤏"
    if choice != q["correct"]:
        q["locked"].add(user.id)
        return "غلط ❌"
    q["answered"] = True
    player["correct"] += 1
    ev.data["score"][player["team"]] += 1
    score = ev.data["score"]
    await _edit_question(ev, q, f"⚔️ <b>سؤال {number}/{ROUNDS}</b>\n✅ <b>{core.esc(player['name'])}</b> "
                                f"({TEAMS[player['team']]}) جاوب صح: {core.esc(q['options'][choice])}\n\n"
                                f"النتيجة: {TEAMS['red']} {score['red']} — {score['blue']} {TEAMS['blue']}")
    return "صح ✅ نقطة لفريقك"


async def close(ev: core.Event) -> None:
    ev.stage = "closed"
    players, score = ev.data["players"], ev.data["score"]
    if score["red"] == score["blue"]:
        winner, headline = None, "🤝 تعادل!"
    else:
        winner = "red" if score["red"] > score["blue"] else "blue"
        headline = f"🏆 فاز فريق {TEAMS[winner]}!"
    star = max(players.items(), key=lambda item: item[1]["correct"], default=(0, {"correct": 0}))
    points = {uid: 3 for uid, p in players.items() if winner and p["team"] == winner}
    lines = [f"⚔️ <b>انتهت المباراة</b> — {headline}",
             f"{TEAMS['red']} {score['red']} — {score['blue']} {TEAMS['blue']}"]
    if star[1]["correct"]:
        points[star[0]] = points.get(star[0], 0) + 2
        lines.append(f"⭐ نجم المباراة: {core.esc(star[1]['name'])} ({star[1]['correct']} إجابات صح)")
    await core.send(ev.chat_id, "\n".join(lines), reply_to=ev.card_id)
    winners = [p["name"] for p in players.values() if winner and p["team"] == winner]
    core.comment(ev.chat_id, f"انتهت «فريق ضد فريق»: {headline} {score['red']}-{score['blue']}."
                 + (f" الفائزين: {core.names_line(winners, 4)}." if winners else "")
                 + " باركي للفايز وتمسخري بلطف على الخسران.")
    await core.record(ev, len(players), points, detail=f"{score['red']}-{score['blue']}")
