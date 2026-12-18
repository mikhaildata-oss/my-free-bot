"""Кэш повторяющихся вопросов — экономия бесплатной квоты AI.

Идея: «привет», «что ты умеешь», «кто ты» повторяются десятками раз.
Ответ на них не обязан каждый раз идти в модель: квота Groq считается
на организацию, поэтому кэш напрямую увеличивает число обслуживаемых людей.

Ограничения осознанные:
  * состояние в памяти процесса (Render free = один инстанс);
  * кэшируются только точные совпадения после нормализации;
  * у записи есть TTL, чтобы ответы не «застревали» навсегда.
"""

import time
from collections import OrderedDict
from typing import Optional

from core.config import settings
from domain.ports import IQuestionCache


def normalize_question(text: str) -> str:
    """Приводит вопрос к сравнимому виду: регистр, лишние пробелы, знаки в конце."""
    return " ".join((text or "").lower().split()).strip(" ?!.,;:—-")


class QuestionCache(IQuestionCache):
    """LRU-кэш с TTL: хранит ответы на повторяющиеся вопросы."""

    def __init__(
        self,
        ttl_seconds: int | None = None,
        max_items: int | None = None,
        min_length: int = 3,
    ) -> None:
        self.ttl = ttl_seconds if ttl_seconds is not None else settings.question_cache_ttl
        self.max_items = max_items or settings.question_cache_max_items
        self.min_length = min_length
        self._store: "OrderedDict[str, tuple[str, float]]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, question: str) -> Optional[str]:
        key = normalize_question(question)
        if len(key) < self.min_length:
            return None

        entry = self._store.get(key)
        if entry is None:
            self.misses += 1
            return None

        answer, expires_at = entry
        if expires_at < time.monotonic():
            del self._store[key]
            self.misses += 1
            return None

        self._store.move_to_end(key)
        self.hits += 1
        return answer

    def set(self, question: str, answer: str) -> None:
        key = normalize_question(question)
        if len(key) < self.min_length or not answer:
            return

        self._store[key] = (answer, time.monotonic() + self.ttl)
        self._store.move_to_end(key)
        while len(self._store) > self.max_items:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()
        self.hits = 0
        self.misses = 0

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "size": len(self._store),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }
