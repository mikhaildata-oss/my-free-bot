from typing import Optional, Tuple

from core.config import settings
from core.prompts import GRACEFUL_FALLBACK
from domain.entities import Message
from domain.ports import IAIAdapter, IMessageRepository, IQuestionCache


class ProcessMessageUseCase:
    """Сценарий «пользователь написал — бот ответил и всё записал».

    Шаги:
      1. Поднимаем историю диалога из хранилища (память диалога).
      2. Проверяем кэш повторяющихся вопросов — он не тратит квоту AI.
      3. Иначе генерируем ответ (с деградацией, если провайдер недоступен).
      4. Сохраняем пару «вопрос + ответ» одной идемпотентной записью.
    """

    def __init__(
        self,
        ai: IAIAdapter,
        repo: Optional[IMessageRepository] = None,
        cache: Optional[IQuestionCache] = None,
    ):
        self.ai = ai
        self.repo = repo
        self.cache = cache

    async def _history(self, message: Message) -> list[dict]:
        if self.repo is None:
            return []
        return await self.repo.get_recent(message.user_id, limit=settings.ai_history_depth)

    async def execute(self, message: Message) -> Tuple[str, Optional[int]]:
        cached = self.cache.get(message.text) if self.cache else None

        if cached is not None:
            response = cached
        else:
            response = await self.ai.generate_response(message, await self._history(message))
            # вежливый отказ не кэшируем: иначе временный сбой провайдера
            # будет отдаваться пользователям целый TTL
            if self.cache and response != GRACEFUL_FALLBACK:
                self.cache.set(message.text, response)

        message_id: Optional[int] = None
        if self.repo is not None:
            message_id = await self.repo.save(
                user_id=message.user_id,
                username=message.username,
                message_text=message.text,
                ai_response=response,
                telegram_message_id=message.telegram_message_id,
            )

        return response, message_id
