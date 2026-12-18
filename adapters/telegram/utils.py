from typing import List

from core.config import settings


def split_text(text: str, limit: int | None = None) -> List[str]:
    """Режет длинный ответ AI на части: Telegram не принимает сообщения > 4096 символов."""
    limit = limit or settings.telegram_message_limit
    text = (text or "").strip()
    if not text:
        return ["⚠️ Пустой ответ модели. Попробуй переформулировать вопрос."]
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    current = ""
    for paragraph in text.split("\n"):
        candidate = f"{current}\n{paragraph}" if current else paragraph
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        while len(paragraph) > limit:
            chunks.append(paragraph[:limit])
            paragraph = paragraph[limit:]
        current = paragraph
    if current:
        chunks.append(current)
    return chunks
