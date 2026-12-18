from typing import Optional

from domain.ports import IMessageRepository


class DeleteMyDataUseCase:
    """Сценарий «/delete_me»: пользователь удаляет свою историю.

    Приватность как продуктовая функция, а не как обещание в политике:
    одна команда — и записей в `messages` больше нет.
    """

    def __init__(self, repo: Optional[IMessageRepository] = None):
        self.repo = repo

    async def execute(self, user_id: int) -> int:
        if self.repo is None:
            return 0
        return await self.repo.delete_user_messages(user_id)
