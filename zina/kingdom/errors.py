"""خطأ اللعبة الموحّد: reason = مفتاح الرسالة بالواجهة (app.js REASONS) + بيانات إضافية للرسالة."""
from __future__ import annotations


class KingdomError(Exception):
    def __init__(self, reason: str, **extra):
        super().__init__(reason)
        self.reason = reason
        self.extra = extra
