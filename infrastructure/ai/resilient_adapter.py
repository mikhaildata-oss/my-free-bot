from typing import Dict, List, Optional

from loguru import logger

from core.prompts import GRACEFUL_FALLBACK
from domain.entities import Message
from domain.ports import IAIAdapter


class FallbackAIAdapter(IAIAdapter):
    """Обёртка «основной → резервный → вежливый отказ».

    Зачем: бесплатные тарифы имеют жёсткие квоты. Вместо ошибки 500
    пользователь получает либо ответ второго провайдера, либо понятное
    сообщение о паузе. Это ключевой элемент бесплатной эксплуатации —
    см. docs/FREE-TIER.md, раздел «Деградация вместо отказа».
    """

    def __init__(self, primary: IAIAdapter, fallback: Optional[IAIAdapter] = None) -> None:
        self.primary = primary
        self.fallback = fallback

    def get_model_name(self) -> str:
        chain = self.primary.get_model_name()
        if self.fallback:
            chain += f" → {self.fallback.get_model_name()}"
        return chain

    async def generate_response(
        self,
        user_message: Message,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        for adapter in (self.primary, self.fallback):
            if adapter is None:
                continue
            try:
                return await adapter.generate_response(user_message, history or [])
            except Exception as exc:
                logger.warning(
                    f"{adapter.get_model_name()} не ответил ({type(exc).__name__}), "
                    "пробуем следующий провайдер"
                )

        logger.error("Все AI-провайдеры недоступны — отдаём вежливый отказ")
        return GRACEFUL_FALLBACK

    async def aclose(self) -> None:
        for adapter in (self.primary, self.fallback):
            close = getattr(adapter, "aclose", None)
            if close:
                await close()
