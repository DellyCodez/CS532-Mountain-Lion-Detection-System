"""
Factory for selecting the configured alert repository backend.
"""

from __future__ import annotations

from app.config import AppConfig, StorageMode
from app.storage.baseStore import BaseStore
from app.storage.firebaseStore import FirebaseStore
from app.storage.localStore import LocalStore


def create_repository(config: AppConfig) -> BaseStore:
    if config.database.mode == StorageMode.FIREBASE:
        try:
            return FirebaseStore(config)
        except Exception as error:
            print(
                f"[StoreFactory] Firebase initialization failed ({error}). "
                "Falling back to Local SQLite store."
            )
    return LocalStore(config)