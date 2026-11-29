"""
Application startup and dependency wiring.
"""

from __future__ import annotations

from app.alerts.alertService import (
    AlertRepository,
    AlertService,
)
from app.audio.ingestion import AudioIngestionService
from app.audio.preprocessing import AudioPreprocessingService
from app.config import AppConfig
from app.models.BirdNetClassifier import BirdNetClassifier
from app.storage.storeFactory import create_repository
from app.ui.rangerUI import RangerUI


def build_application(
    config: AppConfig | None = None,
) -> RangerUI:
    """Build the Ranger application and its services."""

    config = config or AppConfig.from_environment()
    config.ensure_runtime_directories()

    repository: AlertRepository = create_repository(config)

    alert_service = AlertService(
        repository=repository,
        confidence_threshold=(
            config.model.alert_confidence_threshold
        ),
    )

    ingestion_service = AudioIngestionService(
        storage_directory=(
            config.audio.ingestion_directory
        ),
        max_file_size_mb=(
            config.audio.max_file_size_mb
        ),
    )

    preprocessing_service = (
        AudioPreprocessingService(
            output_directory=(
                config.audio.preprocessing_directory
            ),
            target_sample_rate=(
                config.audio.target_sample_rate
            ),
            max_duration_seconds=(
                config.audio.max_duration_seconds
            ),
        )
    )

    classifier = BirdNetClassifier(
        model_path=config.model.model_path,
        birdnet_command=config.model.birdnet_command,
        minimum_model_confidence=(
            config.model.minimum_model_confidence
        ),
    )

    return RangerUI(
        alert_service=alert_service,
        ingestion_service=ingestion_service,
        preprocessing_service=preprocessing_service,
        classifier=classifier,
        park_name=config.park.name,
        station_latitude=config.park.station_latitude,
        station_longitude=config.park.station_longitude,
        confidence_threshold=config.model.alert_confidence_threshold,
    )


def run() -> None:
    """Load configuration and launch the Ranger UI."""

    config = AppConfig.from_environment()

    ranger_ui = build_application(config)

    ranger_ui.launch(
        server_name=config.ui.server_name,
        server_port=config.ui.server_port,
        share=config.ui.share,
    )


if __name__ == "__main__":
    run()