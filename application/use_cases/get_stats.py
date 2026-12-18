from typing import Dict, Optional

from domain.ports import IMessageRepository


class GetStatsUseCase:
    """Сценарий «/stats»: сколько сообщений всего и сколько у пользователя.

    Данные берутся из Supabase через порт репозитория; если хранилище
    не сконфигурировано — возвращаются нули и статус degraded.
    """

    def __init__(self, repo: Optional[IMessageRepository] = None):
        self.repo = repo

    async def execute(self, user_id: int) -> Dict[str, int | str]:
        if self.repo is None:
            return {
                "total_messages": 0,
                "user_messages": 0,
                "status": "storage_disabled",
            }

        return {
            "total_messages": await self.repo.get_total_count(),
            "user_messages": await self.repo.get_user_message_count(user_id),
            "status": "ok",
        }
