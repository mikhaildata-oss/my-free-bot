from typing import Optional

from application.use_cases.delete_my_data import DeleteMyDataUseCase
from application.use_cases.get_stats import GetStatsUseCase
from application.use_cases.process_message import ProcessMessageUseCase
from domain.ports import IAIAdapter, IMessageRepository, IQuestionCache


class ApplicationServices:
    """Фасад use cases: единственное, что знает про слой приложения транспорт."""

    def __init__(
        self,
        ai: Optional[IAIAdapter],
        repo: Optional[IMessageRepository] = None,
        cache: Optional[IQuestionCache] = None,
    ):
        self.process_message = (
            ProcessMessageUseCase(ai, repo, cache) if ai else None
        )
        self.get_stats = GetStatsUseCase(repo)
        self.delete_my_data = DeleteMyDataUseCase(repo)
