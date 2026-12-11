from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bidding.models import BidRequest, BidSubmissionResult

class BidManager(ABC):
    @abstractmethod
    async def submit_decision(self, request: BidRequest) -> BidSubmissionResult:
        raise NotImplementedError

    @abstractmethod
    async def reconcile_unresolved(
        self,
        agent_id: str,
        task_id: str,
    ) -> BidSubmissionResult:
        raise NotImplementedError
