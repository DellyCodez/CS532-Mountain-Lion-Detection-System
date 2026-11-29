"""
Firebase Realtime Database repository adapter.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import firebase_admin
from firebase_admin import credentials, db

from app.config import AppConfig, ConfigurationError
from app.storage.baseStore import BaseStore

DEFAULT_DB_URL = "https://mountain-lion-project-database-default-rtdb.firebaseio.com/"


class FirebaseStore(BaseStore):
    """Adapter bridging AlertService and Firebase Realtime Database."""

    def __init__(self, config: AppConfig) -> None:
        if not firebase_admin._apps:
            cred_path = self._resolve_credentials_path(config)

            db_url = (
                f"https://{config.database.firebase_project_id}-default-rtdb.firebaseio.com/"
                if config.database.firebase_project_id
                else DEFAULT_DB_URL
            )

            cred = credentials.Certificate(str(cred_path))
            firebase_admin.initialize_app(cred, {"databaseURL": db_url})

    @staticmethod
    def _resolve_credentials_path(config: AppConfig) -> Path:
        if config.database.firebase_credentials_path and config.database.firebase_credentials_path.exists():
            return config.database.firebase_credentials_path

        search_dirs = [
            config.project_root,
            Path.home() / "Desktop" / "WIP",
            Path.home() / "Desktop" / "WIP copy",
        ]

        for directory in search_dirs:
            if not directory.exists():
                continue
            direct_key = directory / "service_key.json"
            if direct_key.exists():
                return direct_key
            admin_keys = sorted(directory.glob("*firebase-adminsdk*.json"))
            if admin_keys:
                return admin_keys[0]

        raise ConfigurationError(
            "Firebase credentials JSON not found in project root or ~/Desktop/WIP"
        )

    # --- AlertRepository Interface ---

    def create_alert(self, alert: Mapping[str, Any]) -> Mapping[str, Any]:
        alert_copy = deepcopy(dict(alert))
        alert_id = str(alert_copy["alert_id"])
        metadata = alert_copy.get("metadata") or {}

        payload = {
            "alert_id": alert_id,
            "sensor_id": alert_copy.get("sensor_id", "UNKNOWN"),
            "timestamp": str(alert_copy.get("timestamp", "")),
            "longitude": float(alert_copy.get("longitude", 0.0)),
            "latitude": float(alert_copy.get("latitude", 0.0)),
            "noise_type": alert_copy.get("noise_type", "Mountain Lion"),
            "confidence": float(alert_copy.get("confidence", 0.0)),
            "db_strength": alert_copy.get("db_strength"),
            "sound_file_path": metadata.get("original_filename", ""),
            "classification": alert_copy.get("classification", "Unclassified"),
            "ranger_name": alert_copy.get("ranger_name"),
        }

        db.reference(f"alerts/{alert_id}").set(payload)
        return deepcopy(alert_copy)

    def get_alert(self, alert_id: str) -> Mapping[str, Any] | None:
        active = db.reference(f"alerts/{alert_id}").get()
        if active:
            return active
        return db.reference(f"acknowledged_events/{alert_id}").get()

    def update_alert(
        self, alert_id: str, updates: Mapping[str, Any]
    ) -> Mapping[str, Any] | None:
        existing = self.get_alert(alert_id)
        if not existing:
            return None

        merged = dict(existing)
        merged.update(dict(updates))

        classification = str(merged.get("classification", "")).strip()
        ranger_name = merged.get("ranger_name") or "Unknown Ranger"

        if classification and classification.lower() != "unclassified":
            norm_class = (
                "detected"
                if classification.lower() in {"definite", "detected", "confirmed"}
                else classification.lower()
            )
            merged["ranger_id"] = ranger_name
            merged["ranger_name"] = ranger_name

            db_record = dict(merged)
            db_record["classification"] = norm_class

            db.reference(f"acknowledged_events/{alert_id}").set(db_record)
            db.reference(f"alerts/{alert_id}").delete()
        else:
            db.reference(f"alerts/{alert_id}").update(merged)

        return merged

    def list_alerts(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Mapping[str, Any]]:
        active_raw = db.reference("alerts").get() or {}
        ack_raw = db.reference("acknowledged_events").get() or {}

        combined: dict[str, dict[str, Any]] = {}
        for key, val in active_raw.items():
            if isinstance(val, dict):
                val.setdefault("alert_id", key)
                combined[key] = val

        for key, val in ack_raw.items():
            if isinstance(val, dict):
                val.setdefault("alert_id", key)
                if val.get("classification") == "detected":
                    val["classification"] = "Definite"
                elif val.get("classification") in {"suspected", "false"}:
                    val["classification"] = val["classification"].capitalize()
                val.setdefault("ranger_name", val.get("ranger_id"))
                combined[key] = val

        results: list[Mapping[str, Any]] = []
        for alert in combined.values():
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

    # --- Sensor Methods ---

    def create_sensor(
        self,
        latitude: float,
        longitude: float,
        status: str,
        sensor_id: str | None = None,
    ) -> str:
        if sensor_id:
            ref = db.reference(f"sensor/{sensor_id}")
        else:
            ref = db.reference("sensor").push()
            sensor_id = ref.key

        ref.set({
            "sensor_id": sensor_id,
            "latitude": float(latitude),
            "longitude": float(longitude),
            "status": status,
            "last_seen": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        return str(sensor_id)

    def get_all_sensors(self) -> dict[str, Any]:
        return db.reference("sensor").get() or {}

    # --- Ranger & Report Methods ---

    def create_ranger(self, username: str, password_hash: str, role: str) -> None:
        ref = db.reference("ranger").push()
        ref.set({
            "name": username,
            "password_hash": password_hash,
            "role": role,
        })

    def verify_ranger(self, username: str, password_hash: str) -> bool:
        results = (
            db.reference("ranger")
            .order_by_child("name")
            .equal_to(username)
            .get()
        )
        if results:
            _, data = next(iter(results.items()))
            return data.get("password_hash") == password_hash
        return False

    def generate_firebase_report(
        self, start_time: str, end_time: str, report_type: str = "manual"
    ) -> dict[str, Any]:
        results = (
            db.reference("acknowledged_events")
            .order_by_child("timestamp")
            .start_at(start_time)
            .end_at(end_time)
            .get()
        )
        if not results:
            return {}

        alerts = list(results.values())
        alerts_summary: dict[str, Any] = {}
        ranger_summary: dict[str, Any] = {}

        for alert in alerts:
            sensor_id = alert["sensor_id"]
            classification = alert["classification"]
            confidence = float(alert.get("confidence", 0.0))
            ranger_id = alert.get("ranger_id", "Unknown")

            if ranger_id not in ranger_summary:
                ranger_summary[ranger_id] = {"detected": 0, "suspected": 0, "false": 0}

            if sensor_id not in alerts_summary:
                alerts_summary[sensor_id] = {
                    "longitude": alert["longitude"],
                    "latitude": alert["latitude"],
                    "total": 0,
                    "detected": 0,
                    "suspected": 0,
                    "false": 0,
                    "average_confidence": 0.0,
                }

            entry = alerts_summary[sensor_id]
            entry["total"] += 1
            if classification in entry:
                entry[classification] += 1
            entry["average_confidence"] += confidence

            if classification in ranger_summary[ranger_id]:
                ranger_summary[ranger_id][classification] += 1

        for entry in alerts_summary.values():
            if entry["total"] > 0:
                entry["average_confidence"] = round(
                    entry["average_confidence"] / entry["total"], 2
                )

        report_ref = db.reference("reports").push()
        report_ref.set(alerts_summary)
        report_ref.update(ranger_summary)

        if report_type == "periodic":
            delete_targets = {event_id: None for event_id in results.keys()}
            db.reference("acknowledged_events").update(delete_targets)

        return db.reference(f"reports/{report_ref.key}").get() or {}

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