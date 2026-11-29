"""
Abstract storage contract for local and Firebase alert repositories.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Mapping

from app.alerts.alertService import AlertRepository


class BaseStore(AlertRepository, ABC):
    """Storage contract compatible with AlertService plus ranger & report operations."""

    @abstractmethod
    def create_alert(self, alert: Mapping[str, Any]) -> Mapping[str, Any]:
        pass

    @abstractmethod
    def get_alert(self, alert_id: str) -> Mapping[str, Any] | None:
        pass

    @abstractmethod
    def update_alert(
        self, alert_id: str, updates: Mapping[str, Any]
    ) -> Mapping[str, Any] | None:
        pass

    @abstractmethod
    def list_alerts(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Mapping[str, Any]]:
        pass

    @abstractmethod
    def create_ranger(self, username: str, password_hash: str, role: str) -> None:
        pass

    @abstractmethod
    def verify_ranger(self, username: str, password_hash: str) -> bool:
        pass

    @abstractmethod
    def generate_firebase_report(
        self, start_time: str, end_time: str, report_type: str = "manual"
    ) -> dict[str, Any]:
        pass