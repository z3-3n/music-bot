"""الموسيقى داخل زينا: تشغيل الأغاني بالمكالمات الصوتية عن طريق حساب مساعد."""
from zina.music.engine import start_music, stop_music
from zina.music.commands import MUSIC_BARE_COMMANDS, router

__all__ = ["router", "start_music", "stop_music", "MUSIC_BARE_COMMANDS"]
