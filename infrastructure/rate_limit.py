"""Сквозные (cross-cutting) утилиты: защита бесплатных квот и от повторной обработки.

Все классы держат состояние в памяти процесса. Для Render free tier
(один инстанс, один процесс) этого достаточно; при масштабировании
на несколько инстансов состояние нужно вынести в Redis — см. docs/FREE-TIER.md.
"""

import time
from collections import defaultdict, deque
from typing import Deque, Dict


class SlidingWindowRateLimiter:
    """Ограничитель частоты: не более N запросов в минуту и M в сутки на пользователя."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute = per_minute
        self.per_day = per_day
        self._minute: Dict[int, Deque[float]] = defaultdict(deque)
        self._day: Dict[int, Deque[float]] = defaultdict(deque)

    def _trim(self, queue: Deque[float], window: float, now: float) -> None:
        while queue and now - queue[0] > window:
            queue.popleft()

    def check(self, user_id: int) -> str:
        """Возвращает 'ok' | 'minute' | 'day' — причина отказа."""
        now = time.monotonic()
        minute = self._minute[user_id]
        day = self._day[user_id]
        self._trim(minute, 60.0, now)
        self._trim(day, 86_400.0, now)

        if len(day) >= self.per_day:
            return "day"
        if len(minute) >= self.per_minute:
            return "minute"

        minute.append(now)
        day.append(now)
        return "ok"


class UpdateDedupCache:
    """Помнит update_id, чтобы повторная доставка от Telegram не удваивала записи."""

    def __init__(self, ttl_seconds: float = 600.0):
        self.ttl = ttl_seconds
        self._seen: Dict[int, float] = {}

    def is_duplicate(self, update_id: int) -> bool:
        now = time.monotonic()
        if len(self._seen) > 2048:
            self._seen = {k: v for k, v in self._seen.items() if now - v <= self.ttl}
        if self._seen.get(update_id, 0.0) and now - self._seen[update_id] <= self.ttl:
            return True
        self._seen[update_id] = now
        return False


class GlobalBudgetLimiter:
    """Общий бюджет бота на вызовы AI.

    Квоты бесплатного тарифа Groq считаются на организацию, а не на пользователя,
    поэтому десяток активных юзеров мгновенно съедает дневной лимит. Этот
    ограничитель держит запас, чтобы вместо HTTP 429 пользователи получали
    понятное сообщение о паузе.

    Значения по умолчанию заведомо ниже лимита провайдера (см. docs/FREE-TIER.md).
    """

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute = per_minute
        self.per_day = per_day
        self._minute: Deque[float] = deque()
        self._day: Deque[float] = deque()

    def check(self) -> str:
        """'ok' | 'minute' | 'day' — можно ли потратить ещё один вызов AI."""
        now = time.monotonic()
        while self._minute and now - self._minute[0] > 60.0:
            self._minute.popleft()
        while self._day and now - self._day[0] > 86_400.0:
            self._day.popleft()

        if len(self._day) >= self.per_day:
            return "day"
        if len(self._minute) >= self.per_minute:
            return "minute"

        self._minute.append(now)
        self._day.append(now)
        return "ok"

    def remaining(self) -> dict:
        """Сколько вызовов осталось — для /health и мониторинга."""
        return {
            "minute": max(0, self.per_minute - len(self._minute)),
            "day": max(0, self.per_day - len(self._day)),
        }
