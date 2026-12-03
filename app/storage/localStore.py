"""
Local SQLite alert repository implementation.
"""

from __future__ import annotations

import json
import sqlite3
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping

from app.config import AppConfig
from app.storage.baseStore import BaseStore


class LocalStore(BaseStore):
    """SQLite-backed AlertRepository for local execution and fallback."""

    def __init__(self, config: AppConfig) -> None:
        self.db_path = config.database.local_database_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    alert_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rangers (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL
                );
                """
            )

    def create_alert(self, alert: Mapping[str, Any]) -> Mapping[str, Any]:
        alert_copy = deepcopy(dict(alert))
        alert_id = str(alert_copy["alert_id"])
        serializable = dict(alert_copy)
        if isinstance(serializable.get("timestamp"), datetime):
            serializable["timestamp"] = serializable["timestamp"].isoformat()

        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO alerts (alert_id, payload_json) VALUES (?, ?)",
                (alert_id, json.dumps(serializable)),
            )
        return alert_copy

    def get_alert(self, alert_id: str) -> Mapping[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM alerts WHERE alert_id = ?",
                (alert_id,),
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def update_alert(
        self, alert_id: str, updates: Mapping[str, Any]
    ) -> Mapping[str, Any] | None:
        existing = self.get_alert(alert_id)
        if existing is None:
            return None
        merged = dict(existing)
        merged.update(dict(updates))
        return self.create_alert(merged)

    def list_alerts(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Mapping[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM alerts").fetchall()

        results: list[Mapping[str, Any]] = []
        for row in rows:
            alert = json.loads(row["payload_json"])
            ts = self._parse_timestamp(alert.get("timestamp"))
            if start_time is not None and (ts is None or ts < start_time):
                continue
            if end_time is not None and (ts is None or ts > end_time):
                continue
            results.append(alert)

        return sorted(
            results,
            key=lambda a: str(a.get("timestamp", "")),
            reverse=True,
        )

    def create_ranger(self, username: str, password_hash: str, role: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO rangers (username, password_hash, role) VALUES (?, ?, ?)",
                (username, password_hash, role),
            )

    def verify_ranger(self, username: str, password_hash: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT password_hash FROM rangers WHERE username = ?",
                (username,),
            ).fetchone()
            return bool(row and row["password_hash"] == password_hash)

    def generate_firebase_report(
        self, start_time: str, end_time: str, report_type: str = "manual"
    ) -> dict[str, Any]:
        return {}

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None