from typing import Optional, Tuple

from domain.entities import Message
from domain.ports import IAIAdapter, IMessageRepository


class ProcessMessageUseCase:
    """Сценарий «пользователь написал — бот ответил и всё записал».

    Шаги:
      1. AI генерирует ответ (с деградацией, если провайдер недоступен).
      2. Пара «вопрос + ответ» сохраняется в хранилище одним вызовом.
      3. Ответ возвращается транспорту (Telegram).
    """

    def __init__(self, ai: IAIAdapter, repo: Optional[IMessageRepository] = None):
        self.ai = ai
        self.repo = repo

    async def execute(self, message: Message) -> Tuple[str, Optional[int]]:
        response = await self.ai.generate_response(message, history=[])

        message_id: Optional[int] = None
        if self.repo is not None:
            message_id = await self.repo.save(
                user_id=message.user_id,
                username=message.username,
                message_text=message.text,
                ai_response=response,
            )

        return response, message_id
