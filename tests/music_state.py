"""R87: حالة الموسيقى المشتركة نظيفة قبل كل اختبار.

بدونها حظر يوتيوب (أو ذاكرة المصادر) من اختبار يوصل للي بعده: الأغاني تروح لساوندكلاود ويبدأ فحص يوتيوب بالخلفية،
والاختبار اللي يتوقع يوتيوب مفتوح يفشل. محلياً النت مقطوع فما يبان؛ بـGitHub يوتيوب يرد «Sign in to confirm
you're not a bot» فيبان (4 اختبارات بـround82 فشلت بسببه).
"""
from zina.music import engine as E


def fresh_music_state() -> None:
    E.YT_STATE.update(blocked_until=float("-inf"), good_clients=None, good_until=float("-inf"))
    with E._SOURCES_LOCK:
        E.SOURCES["songs"] = {}
        E.SOURCES["yt_block_until"] = 0.0
    E._PROBE.update(at=float("-inf"), running=False)
    E.DIRECT_STATE.update(fails=0, off_until=float("-inf"))
    E.YT_NET.update(via="", v6_at=float("-inf"), v6_result="")     # R88
    with E._SOURCES_LOCK:
        E.SOURCES["yt_via"], E.SOURCES["yt_via_at"] = "", 0.0
