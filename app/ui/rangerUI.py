"""
Gradio user interface for the Mountain Lion Detection System (NotFlock Ranger Command Center).
"""

from __future__ import annotations

import math
import shutil
import struct
import tempfile
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import gradio as gr
import numpy as np
import pandas as pd
import plotly.graph_objects as go

from app.alerts.alarmManager import AlarmManager
from app.alerts.alertService import (
    AlertService,
    AlertServiceError,
)
from app.audio.ingestion import (
    AudioIngestionError,
    AudioIngestionService,
    AudioRecording,
)
from app.audio.levelMeter import AudioLevelError, AudioLevelMeter
from app.audio.preprocessing import (
    AudioPreprocessingError,
    AudioPreprocessingService,
    PreprocessedAudio,
)
from app.models.baseClassifier import (
    BaseClassifier,
    ClassifierError,
)
from app.reports.reportService import ReportService


CUSTOM_CSS = """
body, .gradio-container {
    background: #0b0f19 !important;
    color: white !important;
}

.sidebar {
    background: #24292f !important;
    padding: 25px;
    border-radius: 12px;
}

.main-content {
    background: #0b0f19 !important;
    color: #FFFFFF !important;
    padding: 25px;
}

.main-content h1,
.main-content h2,
.main-content h3,
.main-content p {
    color: #FFFFFF !important;
}

.sidebar button {
    background: #254150 !important;
    color: white !important;
}

.sidebar h1 {
    color: #11ba88 !important;
}
"""


class RangerUI:
    """Build and run the NotFlock Ranger Command Center Gradio application."""

    ALERT_COLUMNS = [
        "alert_id",
        "timestamp",
        "sensor_id",
        "latitude",
        "longitude",
        "noise_type",
        "confidence",
        "db_strength",
        "classification",
        "ranger_name",
    ]

    SUMMARY_COLUMNS = [
        "summary_date",
        "sensor_id",
        "total_detections",
        "definite_count",
        "suspected_count",
        "false_count",
        "avg_confidence",
    ]

    DETECTION_COLUMNS = [
        "label",
        "confidence",
        "start_seconds",
        "end_seconds",
    ]

    SENSOR_COLUMNS = [
        "sensor_id",
        "latitude",
        "longitude",
        "status",
        "last_seen",
    ]

    TARGET_LABELS = frozenset(
        {
            "mountainlion",
            "mountain lion",
            "mountain_lion",
            "cougar",
            "puma",
            "puma concolor",
            "lion",
        }
    )

    def __init__(
        self,
        alert_service: AlertService,
        ingestion_service: AudioIngestionService,
        preprocessing_service: AudioPreprocessingService,
        classifier: BaseClassifier,
        *,
        alarm_manager: AlarmManager | None = None,
        report_service: ReportService | None = None,
        park_name: str = "San Diego County Parks",
        station_latitude: float = 32.7157,
        station_longitude: float = -117.1611,
        confidence_threshold: float = 0.40,
    ) -> None:
        self.alert_service = alert_service
        self.ingestion_service = ingestion_service
        self.preprocessing_service = preprocessing_service
        self.classifier = classifier
        self.alarm_manager = alarm_manager or AlarmManager()
        self.report_service = report_service or ReportService(alert_service)
        self.level_meter = AudioLevelMeter(calibration_offset_db=100.0)

        self.park_name = park_name
        self.station_latitude = station_latitude
        self.station_longitude = station_longitude
        self.confidence_threshold = confidence_threshold

        self.alert_audio_dir = Path("runtime/alert_audio")
        self.alert_audio_dir.mkdir(parents=True, exist_ok=True)

        self._last_stream_chunks: dict[str, tuple[int, np.ndarray]] = {}
        self._node_slot_index = 0
        self.trail_presets = [
            ("MIC-01 (North Ridge)", self.station_latitude + 0.014, self.station_longitude + 0.002),
            ("MIC-02 (East Canyon)", self.station_latitude + 0.003, self.station_longitude + 0.016),
            ("MIC-03 (South Creek)", self.station_latitude - 0.014, self.station_longitude - 0.003),
            ("MIC-04 (West Trail)", self.station_latitude - 0.002, self.station_longitude - 0.016),
            ("MIC-05 (Central Valley)", self.station_latitude + 0.005, self.station_longitude - 0.006),
        ]

        self.alarm_wav_path = self._ensure_alarm_wav()
        self.app = self.build()

    @staticmethod
    def _ensure_alarm_wav() -> str:
        """Create a local 880Hz alarm tone for browser audio playback."""
        wav_path = Path("runtime/station_alarm.wav")
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        if not wav_path.exists():
            sample_rate, duration, freq = 44100, 1.5, 880.0
            with wave.open(str(wav_path), "w") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                for i in range(int(sample_rate * duration)):
                    val = int(
                        32767.0
                        * 0.5
                        * math.sin(2.0 * math.pi * freq * i / sample_rate)
                    )
                    wf.writeframes(struct.pack("<h", val))
        return str(wav_path)

    def build(self) -> gr.Blocks:
        """Build and return the Gradio application."""
        with gr.Blocks(
            title=f"NotFlock Ranger Dashboard - {self.park_name}",
        ) as demo:
            with gr.Row():
                # ================= SIDEBAR =================
                with gr.Column(scale=1, elem_classes="sidebar"):
                    gr.Markdown("# NOTFLOCK")
                    gr.Markdown(f"Ranger Command Center\n*{self.park_name}*")
                    gr.Markdown("### Navigation")

                    home_btn = gr.Button("Home")
                    alerts_btn = gr.Button("Live Alerts")
                    map_btn = gr.Button("Monitoring Map")
                    sensors_btn = gr.Button("Sensors")
                    history_btn = gr.Button("Alert History & Logs")
                    reports_btn = gr.Button("Reports")
                    field_node_btn = gr.Button("Field Trail Mic")

                # ================= MAIN CONTENT =================
                with gr.Column(scale=4, elem_classes="main-content"):

                    # ---------------- 1. HOME PAGE ----------------
                    with gr.Column(visible=True) as home_page:
                        gr.Markdown("# Dashboard Overview")
                        gr.Markdown("Welcome to the Ranger Command Center")

                        with gr.Row():
                            with gr.Column():
                                gr.Markdown("### Active Sensors")
                                home_sensor_count = gr.Markdown("## 00")

                            with gr.Column():
                                gr.Markdown("### Unclassified Alerts")
                                home_alert_count = gr.Markdown("## 00")

                        gr.Markdown("---")
                        gr.Markdown("### Recent Activity")
                        home_recent_table = gr.Dataframe(
                            headers=self.ALERT_COLUMNS,
                            interactive=False,
                            value=self._alerts_dataframe().head(5),
                        )

                    # ---------------- 2. LIVE ALERTS PAGE ----------------
                    with gr.Column(visible=False) as alerts_page:
                        gr.Markdown("# Live Alerts & Alarm Control")
                        gr.Markdown(
                            "Incoming acoustic detections, station alarm controls (Req 3), "
                            "and ranger classification triage (Req 4)."
                        )

                        with gr.Row():
                            alarm_banner = gr.Textbox(
                                label="Station Alarm Status",
                                value="System operational - monitoring active",
                                interactive=False,
                                scale=3,
                            )
                            alarm_audio = gr.Audio(
                                label="Station Alarm Siren",
                                autoplay=True,
                                loop=True,
                                interactive=False,
                                scale=2,
                            )
                            silence_alarm_btn = gr.Button(
                                "Turn Off Alarm",
                                variant="stop",
                                scale=1,
                            )

                        gr.Markdown("---")
                        with gr.Row():
                            with gr.Column(scale=1):
                                gr.Markdown("### Simulate / Process Sensor Audio")
                                audio_input = gr.Audio(
                                    sources=["upload", "microphone"],
                                    type="filepath",
                                    label="Audio Recording",
                                )
                                audio_source = gr.Radio(
                                    choices=["sensor", "upload", "microphone"],
                                    value="sensor",
                                    label="Source",
                                )
                                sensor_input = gr.Textbox(
                                    value="SENSOR-01",
                                    label="Sensor ID",
                                )
                                with gr.Row():
                                    latitude_input = gr.Number(
                                        value=32.7180,
                                        label="Latitude (±3m)",
                                    )
                                    longitude_input = gr.Number(
                                        value=-117.1630,
                                        label="Longitude (±3m)",
                                    )
                                db_strength_input = gr.Number(
                                    value=78.5,
                                    label="Sound Strength (dB)",
                                )
                                analyze_button = gr.Button(
                                    "Analyze Audio",
                                    variant="primary",
                                )

                            with gr.Column(scale=2):
                                gr.Markdown("### Model Detections")
                                detections_table = gr.Dataframe(
                                    headers=self.DETECTION_COLUMNS,
                                    interactive=False,
                                    value=self._empty_detections(),
                                )

                                gr.Markdown("### Active & Recent Alerts (Click Row to Review Audio)")
                                live_alerts_table = gr.Dataframe(
                                    headers=self.ALERT_COLUMNS,
                                    interactive=False,
                                    value=self._alerts_dataframe(),
                                )

                        gr.Markdown("### Ranger Classification Triage (Req 4)")
                        with gr.Row():
                            alert_id_input = gr.Textbox(
                                label="Alert ID (Click a table row above or paste ID)",
                                placeholder="Select or paste Alert ID",
                                scale=2,
                            )
                            load_audio_btn = gr.Button(
                                "Load Alert Audio",
                                variant="secondary",
                                scale=1,
                            )
                            triage_audio_player = gr.Audio(
                                label="Recorded Alert Audio (Listen Before Classifying)",
                                interactive=False,
                                scale=3,
                            )

                        with gr.Row():
                            ranger_name_input = gr.Textbox(
                                value="Ranger Smith",
                                label="Ranger Name",
                            )
                            classification_input = gr.Dropdown(
                                choices=["Definite", "Suspected", "False"],
                                value="Definite",
                                label="Classification",
                            )
                            classify_button = gr.Button(
                                "Save Classification",
                                variant="primary",
                            )

                        triage_status = gr.Textbox(
                            label="Triage Status",
                            interactive=False,
                        )

                    # ---------------- 3. MONITORING MAP PAGE (Req 5c) ----------------
                    with gr.Column(visible=False) as map_page:
                        gr.Markdown("# Monitoring Map (Park & 2-Mile Radius)")
                        gr.Markdown(
                            "Spatial distribution of sensor nodes, detections, and triangulated "
                            "location estimates within the 2-mile park buffer (Req 5c)."
                        )
                        refresh_map_btn = gr.Button("Refresh Map", variant="primary")
                        park_map_plot = gr.Plot(value=self._build_map_figure())

                    # ---------------- 4. SENSORS PAGE (Req 1a) ----------------
                    with gr.Column(visible=False) as sensors_page:
                        gr.Markdown("# Park Sensor Network")
                        gr.Markdown("Manage deployed acoustic sensor nodes across the 5 sq. mile zone.")

                        with gr.Row():
                            new_sensor_id = gr.Textbox(value="SENSOR-01", label="Sensor ID")
                            new_sensor_lat = gr.Number(value=32.7200, label="Latitude")
                            new_sensor_lon = gr.Number(value=-117.1650, label="Longitude")
                            new_sensor_status = gr.Dropdown(
                                choices=["active", "inactive"],
                                value="active",
                                label="Status",
                            )
                            add_sensor_btn = gr.Button("Register Sensor", variant="primary")

                        sensor_status_msg = gr.Textbox(label="Sensor Registry Status", interactive=False)
                        sensors_table = gr.Dataframe(
                            headers=self.SENSOR_COLUMNS,
                            interactive=False,
                            value=self._sensors_dataframe(),
                        )

                    # ---------------- 5. ALERT HISTORY & LOG FILTERS (UI-07/08/09, DAT-03/04) ----------------
                    with gr.Column(visible=False) as history_page:
                        gr.Markdown("# Alert History, Log Filters & Data Retention")
                        gr.Markdown(
                            "Filter 30-day detailed logs by date, classification, sensor, or ranger "
                            "(UI-07, UI-08, UI-09) and view 1-year archived summaries (DAT-03, DAT-04)."
                        )

                        with gr.Row():
                            hist_start_date = gr.Textbox(
                                label="Start Date (YYYY-MM-DD)",
                                placeholder="e.g. 2026-11-01",
                            )
                            hist_end_date = gr.Textbox(
                                label="End Date (YYYY-MM-DD)",
                                placeholder="e.g. 2026-12-31",
                            )
                            hist_class_filter = gr.Dropdown(
                                choices=["All", "Definite", "Suspected", "False", "Unclassified"],
                                value="All",
                                label="Classification (UI-07)",
                            )
                            hist_sensor_filter = gr.Textbox(
                                label="Sensor ID / Location (UI-08)",
                                placeholder="e.g. MIC-01 or SENSOR-01",
                            )
                            hist_ranger_filter = gr.Textbox(
                                label="Ranger Name (UI-09)",
                                placeholder="e.g. Ranger Smith",
                            )

                        with gr.Row():
                            apply_log_filters_btn = gr.Button(
                                "Apply Log Filters",
                                variant="primary",
                            )
                            reset_log_filters_btn = gr.Button(
                                "Reset Filters",
                                variant="secondary",
                            )

                        retention_status = gr.Textbox(
                            label="Data Retention & Filter Status (FR-07 / FR-08)",
                            value="Policy: 0–30 days detailed logs | 31–365 days summarized | >365 days expired.",
                            interactive=False,
                        )

                        gr.Markdown("### Detailed Alert Logs (Within 30-Day Retention Window — FR-07)")
                        history_table = gr.Dataframe(
                            headers=self.ALERT_COLUMNS,
                            interactive=False,
                            value=self._filtered_history_dataframe(),
                        )

                        gr.Markdown("### Archived Summary Records (31 Days to 1 Year — FR-08 / DAT-03 / DAT-04)")
                        archived_summary_table = gr.Dataframe(
                            headers=self.SUMMARY_COLUMNS,
                            interactive=False,
                            value=self._archived_summaries_dataframe(),
                        )

                    # ---------------- 6. REPORTS PAGE (FR-09, FR-10, FR-12 / UI-07, UI-08, UI-09) ----------------
                    with gr.Column(visible=False) as reports_page:
                        gr.Markdown("# System Reports")
                        gr.Markdown(
                            "Filter and generate operational reports by date/classification, sensor location, and ranger."
                        )

                        with gr.Row():
                            rep_start_date = gr.Textbox(
                                label="Start Date (YYYY-MM-DD)",
                                placeholder="Optional",
                            )
                            rep_end_date = gr.Textbox(
                                label="End Date (YYYY-MM-DD)",
                                placeholder="Optional",
                            )
                            rep_class_filter = gr.Dropdown(
                                choices=["All", "Definite", "Suspected", "False", "Unclassified"],
                                value="All",
                                label="Classification Filter",
                            )
                            rep_sensor_filter = gr.Textbox(
                                label="Sensor ID Filter",
                                placeholder="Optional",
                            )
                            rep_ranger_filter = gr.Textbox(
                                label="Ranger Name Filter",
                                placeholder="Optional",
                            )

                        with gr.Row():
                            date_report_button = gr.Button(
                                "Detections by Date & Classification (5a / UI-07)"
                            )
                            location_report_button = gr.Button(
                                "Detections by Sensor Location (5b / UI-08)"
                            )
                            ranger_report_button = gr.Button(
                                "Classifications by Ranger (5d / UI-09)"
                            )

                        report_output = gr.Textbox(
                            label="Generated Report",
                            lines=16,
                            interactive=False,
                        )

                    # ---------------- 7. FIELD SENSOR NODE PAGE (Phone Trail Mic) ----------------
                    with gr.Column(visible=False) as field_node_page:
                        gr.Markdown("# Field Trail Mic Node")
                        gr.Markdown(
                            "Open this page on up to 5 phones to operate as simultaneous trail microphones. "
                            "Audio is analyzed every 60 seconds or immediately when you tap Stop."
                        )

                        with gr.Row():
                            node_sensor_id = gr.Textbox(value="MIC-01", label="Trail Mic ID")
                            node_lat = gr.Number(value=32.7297, label="Node Latitude")
                            node_lon = gr.Number(value=-117.1591, label="Node Longitude")
                            register_node_btn = gr.Button("Update Position on Map", variant="secondary")

                        node_status = gr.Textbox(
                            label="Trail Mic Status",
                            value="Ready — tap Record below to stream 60-second audio intervals.",
                            interactive=False,
                        )

                        node_mic_stream = gr.Audio(
                            sources=["microphone"],
                            type="numpy",
                            streaming=True,
                            label="Trail Microphone (60s Continuous Capture)",
                        )

            # ================= NAVIGATION WIRING =================
            pages = [
                home_page,
                alerts_page,
                map_page,
                sensors_page,
                history_page,
                reports_page,
                field_node_page,
            ]

            def switch_page(target_idx: int):
                return [
                    gr.update(visible=(idx == target_idx))
                    for idx in range(len(pages))
                ]

            home_btn.click(
                fn=lambda: switch_page(0),
                outputs=pages,
            ).then(
                fn=self._refresh_home_metrics,
                outputs=[home_sensor_count, home_alert_count, home_recent_table],
            )
            alerts_btn.click(
                fn=lambda: switch_page(1),
                outputs=pages,
            ).then(
                fn=self._alerts_dataframe,
                outputs=live_alerts_table,
            )
            map_btn.click(
                fn=lambda: switch_page(2),
                outputs=pages,
            ).then(
                fn=self._build_map_figure,
                outputs=park_map_plot,
            )
            sensors_btn.click(
                fn=lambda: switch_page(3),
                outputs=pages,
            ).then(
                fn=self._sensors_dataframe,
                outputs=sensors_table,
            )
            history_btn.click(
                fn=lambda: switch_page(4),
                outputs=pages,
            ).then(
                fn=self._refresh_history_and_retention,
                inputs=[
                    hist_start_date,
                    hist_end_date,
                    hist_class_filter,
                    hist_sensor_filter,
                    hist_ranger_filter,
                ],
                outputs=[history_table, archived_summary_table, retention_status],
            )
            reports_btn.click(fn=lambda: switch_page(5), outputs=pages)
            field_node_btn.click(fn=lambda: switch_page(6), outputs=pages)

            # ================= FUNCTIONAL WIRING =================
            analyze_button.click(
                fn=self.process_audio,
                inputs=[
                    audio_input,
                    audio_source,
                    sensor_input,
                    latitude_input,
                    longitude_input,
                    db_strength_input,
                ],
                outputs=[
                    alarm_banner,
                    alarm_audio,
                    detections_table,
                    live_alerts_table,
                ],
            )

            silence_alarm_btn.click(
                fn=self.acknowledge_alarm,
                outputs=[alarm_banner, alarm_audio],
            )

            live_alerts_table.select(
                fn=self._on_select_alert_row,
                inputs=[live_alerts_table],
                outputs=[alert_id_input, triage_audio_player, triage_status],
            )

            load_audio_btn.click(
                fn=self._load_alert_for_triage,
                inputs=[alert_id_input],
                outputs=[alert_id_input, triage_audio_player, triage_status],
            )

            classify_button.click(
                fn=self.classify_alert,
                inputs=[
                    alert_id_input,
                    classification_input,
                    ranger_name_input,
                ],
                outputs=[
                    triage_status,
                    live_alerts_table,
                ],
            )

            refresh_map_btn.click(
                fn=self._build_map_figure,
                outputs=park_map_plot,
            )

            add_sensor_btn.click(
                fn=lambda lat, lon, st, sid: self.register_sensor(lat, lon, st, sensor_id=sid),
                inputs=[new_sensor_lat, new_sensor_lon, new_sensor_status, new_sensor_id],
                outputs=[sensor_status_msg, sensors_table],
            )

            apply_log_filters_btn.click(
                fn=self._refresh_history_and_retention,
                inputs=[
                    hist_start_date,
                    hist_end_date,
                    hist_class_filter,
                    hist_sensor_filter,
                    hist_ranger_filter,
                ],
                outputs=[history_table, archived_summary_table, retention_status],
            )

            reset_log_filters_btn.click(
                fn=self._reset_history_filters,
                outputs=[
                    hist_start_date,
                    hist_end_date,
                    hist_class_filter,
                    hist_sensor_filter,
                    hist_ranger_filter,
                    history_table,
                    archived_summary_table,
                    retention_status,
                ],
            )

            date_report_button.click(
                fn=lambda s, e, c, sid, r: self._generate_filtered_report(
                    "date", s, e, c, sid, r
                ),
                inputs=[
                    rep_start_date,
                    rep_end_date,
                    rep_class_filter,
                    rep_sensor_filter,
                    rep_ranger_filter,
                ],
                outputs=report_output,
            )
            location_report_button.click(
                fn=lambda s, e, c, sid, r: self._generate_filtered_report(
                    "location", s, e, c, sid, r
                ),
                inputs=[
                    rep_start_date,
                    rep_end_date,
                    rep_class_filter,
                    rep_sensor_filter,
                    rep_ranger_filter,
                ],
                outputs=report_output,
            )
            ranger_report_button.click(
                fn=lambda s, e, c, sid, r: self._generate_filtered_report(
                    "ranger", s, e, c, sid, r
                ),
                inputs=[
                    rep_start_date,
                    rep_end_date,
                    rep_class_filter,
                    rep_sensor_filter,
                    rep_ranger_filter,
                ],
                outputs=report_output,
            )

            demo.load(
                fn=self.init_field_node,
                outputs=[node_sensor_id, node_lat, node_lon, node_status],
            )

            register_node_btn.click(
                fn=lambda sid, lat, lon: self.register_sensor(lat, lon, "active", sensor_id=sid)[0],
                inputs=[node_sensor_id, node_lat, node_lon],
                outputs=node_status,
            )

            node_mic_stream.stream(
                fn=self.process_trail_mic_chunk,
                inputs=[node_mic_stream, node_sensor_id, node_lat, node_lon],
                outputs=node_status,
                stream_every=60.0,
                time_limit=7200,
                concurrency_limit=None,
            )

            node_mic_stream.stop_recording(
                fn=self.process_trail_mic_chunk,
                inputs=[node_mic_stream, node_sensor_id, node_lat, node_lon],
                outputs=node_status,
            )

        return demo

    def launch(
        self,
        *,
        server_name: str | None = None,
        server_port: int | None = None,
        share: bool = False,
    ) -> None:
        launch_kwargs: dict[str, Any] = {
            "share": share,
            "css": CUSTOM_CSS,
            "theme": gr.themes.Base(
                primary_hue="green",
                neutral_hue="slate",
            ),
        }
        if server_name is not None:
            launch_kwargs["server_name"] = server_name
        if server_port is not None:
            launch_kwargs["server_port"] = server_port
        self.app.launch(**launch_kwargs)

    # ================= ACTION HANDLERS =================

    def _load_alert_for_triage(
        self, alert_id: str
    ) -> tuple[str, str | None, str]:
        clean_id = (alert_id or "").strip()
        if not clean_id:
            return "", None, "Select a row in the table or enter an Alert ID."

        clip_path = self.alert_audio_dir / f"{clean_id}.wav"
        if clip_path.exists():
            return (
                clean_id,
                str(clip_path),
                f"Loaded audio clip for alert '{clean_id}'. Listen and submit classification below.",
            )
        return (
            clean_id,
            None,
            f"Selected alert '{clean_id}' (no local audio clip stored for this record).",
        )

    def _on_select_alert_row(
        self, evt: gr.SelectData, df: pd.DataFrame
    ) -> tuple[str, str | None, str]:
        if df is None or df.empty or evt is None:
            return "", None, ""
        row_idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else int(evt.index)
        if row_idx < 0 or row_idx >= len(df):
            return "", None, ""
        selected_id = str(df.iloc[row_idx]["alert_id"])
        return self._load_alert_for_triage(selected_id)

    def init_field_node(
        self, request: gr.Request
    ) -> tuple[str, float, float, str]:
        """Auto-assign incoming phone connections sequentially to MIC-01..MIC-05."""
        params = dict(request.query_params) if request else {}

        slot = self._node_slot_index % len(self.trail_presets)
        self._node_slot_index += 1
        default_id, default_lat, default_lon = self.trail_presets[slot]

        sensor_id = params.get("sensor_id") or default_id
        try:
            lat = float(params["lat"]) if "lat" in params else round(default_lat, 5)
            lon = float(params["lon"]) if "lon" in params else round(default_lon, 5)
        except ValueError:
            lat, lon = round(default_lat, 5), round(default_lon, 5)

        repo = self.alert_service.repository
        if hasattr(repo, "create_sensor"):
            repo.create_sensor(lat, lon, "active", sensor_id=sensor_id)

        return (
            sensor_id,
            lat,
            lon,
            f"Assigned {sensor_id} at ({lat:.4f}, {lon:.4f}). Tap Record to stream 60s chunks.",
        )

    def process_trail_mic_chunk(
        self,
        audio_chunk: tuple[int, np.ndarray] | None,
        sensor_id: str,
        latitude: float,
        longitude: float,
    ) -> str:
        """Process a 60-second audio chunk (or manual stop buffer) from a phone trail mic."""
        if (
            audio_chunk is not None
            and audio_chunk[1] is not None
            and len(audio_chunk[1]) > 0
        ):
            self._last_stream_chunks[sensor_id] = audio_chunk
        elif sensor_id in self._last_stream_chunks:
            audio_chunk = self._last_stream_chunks.pop(sensor_id)
        else:
            return f"[{sensor_id}] No audio captured yet — record audio before stopping."

        sample_rate, data = audio_chunk
        if data.ndim > 1:
            data = np.mean(data, axis=1)
        if np.issubdtype(data.dtype, np.floating):
            pcm16 = np.clip(data * 32767.0, -32768, 32767).astype(np.int16)
        else:
            pcm16 = data.astype(np.int16)

        duration_sec = len(pcm16) / max(sample_rate, 1)
        tmp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp_path = Path(tmp_wav.name)
        tmp_wav.close()

        try:
            with wave.open(str(tmp_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(int(sample_rate))
                wf.writeframes(pcm16.tobytes())

            banner, _, _, _ = self.process_audio(
                audio_path=str(tmp_path),
                audio_source="sensor",
                sensor_id=sensor_id,
                latitude=latitude,
                longitude=longitude,
                db_strength=None,
            )
            ts = datetime.now().strftime("%H:%M:%S")
            return f"[{ts}] {sensor_id} ({duration_sec:.1f}s clip) -> {banner}"
        finally:
            self._last_stream_chunks.pop(sensor_id, None)
            tmp_path.unlink(missing_ok=True)

    def process_audio(
        self,
        audio_path: str | None,
        audio_source: str,
        sensor_id: str,
        latitude: float,
        longitude: float,
        db_strength: float | None,
    ) -> tuple[str, str | None, pd.DataFrame, pd.DataFrame]:
        if not audio_path:
            return (
                "Please upload or record an audio file first.",
                None,
                self._empty_detections(),
                self._alerts_dataframe(),
            )

        recording: AudioRecording | None = None
        processed_audio: PreprocessedAudio | None = None

        try:
            recording = self.ingestion_service.ingest(
                audio_path,
                source=audio_source,
                sensor_id=sensor_id,
            )
            processed_audio = self.preprocessing_service.preprocess(recording)

            measured_db = db_strength
            if measured_db is None:
                try:
                    level = self.level_meter.measure(processed_audio)
                    measured_db = round(max(0.0, level.alert_strength_db), 1)
                except AudioLevelError:
                    measured_db = None

            result = self.classifier.analyze(processed_audio)
            raw_detections = result.detections_above(self.confidence_threshold)
            detections = tuple(
                d
                for d in raw_detections
                if d.label.strip().casefold() in self.TARGET_LABELS
            )
            detections_table = self._detections_dataframe(detections)

            if not detections:
                return (
                    f"System clear - no mountain lion detection met {self.confidence_threshold:.0%} threshold.",
                    None,
                    detections_table,
                    self._alerts_dataframe(),
                )

            best = max(detections, key=lambda d: d.confidence)
            alert = self.alert_service.create_alert(
                sensor_id=sensor_id,
                latitude=latitude,
                longitude=longitude,
                noise_type=best.label,
                confidence=best.confidence,
                db_strength=measured_db,
                source=audio_source,
                metadata={
                    "recording_id": recording.recording_id,
                    "original_filename": recording.original_filename,
                },
            )

            if alert is None:
                return (
                    "System clear - no alert created.",
                    None,
                    detections_table,
                    self._alerts_dataframe(),
                )

            # Persist normalized WAV clip so rangers can listen during triage
            saved_clip = self.alert_audio_dir / f"{alert.alert_id}.wav"
            shutil.copy2(processed_audio.processed_path, saved_clip)

            alarm_event = self.alarm_manager.trigger(alert)
            siren_file = self.alarm_wav_path if alarm_event.should_sound else None

            status = (
                f"{alarm_event.message} | {best.label} at {sensor_id} "
                f"({best.confidence:.2%} confidence)"
            )
            return (
                status,
                siren_file,
                detections_table,
                self._alerts_dataframe(),
            )

        except (
            AudioIngestionError,
            AudioPreprocessingError,
            ClassifierError,
            AlertServiceError,
            TypeError,
            ValueError,
        ) as error:
            return (
                f"Unable to process audio: {error}",
                None,
                self._empty_detections(),
                self._alerts_dataframe(),
            )
        finally:
            if processed_audio is not None:
                self.preprocessing_service.delete_processed_audio(processed_audio)
            if recording is not None:
                self.ingestion_service.delete_recording(recording)

    def acknowledge_alarm(self) -> tuple[str, None]:
        event = self.alarm_manager.acknowledge()
        return event.message, None

    def classify_alert(
        self,
        alert_id: str,
        classification: str,
        ranger_name: str,
    ) -> tuple[str, pd.DataFrame]:
        try:
            updated = self.alert_service.classify_alert(
                alert_id=alert_id,
                classification=classification,
                ranger_name=ranger_name,
            )
            return (
                f"Alert '{alert_id}' classified as '{updated['classification']}' "
                f"by {updated['ranger_name']}.",
                self._alerts_dataframe(),
            )
        except AlertServiceError as error:
            return f"Unable to classify alert: {error}", self._alerts_dataframe()

    def register_sensor(
        self,
        latitude: float,
        longitude: float,
        status: str,
        sensor_id: str | None = None,
    ) -> tuple[str, pd.DataFrame]:
        repo = self.alert_service.repository
        if hasattr(repo, "create_sensor"):
            sid = repo.create_sensor(float(latitude), float(longitude), status, sensor_id=sensor_id)
            return f"Registered sensor '{sid}'.", self._sensors_dataframe()
        return "Active repository does not support sensor registration.", self._sensors_dataframe()

    # ================= RETENTION, FILTERING & REPORT HELPERS =================

    @staticmethod
    def _parse_iso_dt(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            dt = value
        elif isinstance(value, str) and value.strip():
            try:
                dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError:
                return None
        else:
            return None
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    @staticmethod
    def _parse_filter_date(date_text: str | None, *, end_of_day: bool = False) -> datetime | None:
        if not date_text or not str(date_text).strip():
            return None
        clean = str(date_text).strip()
        try:
            dt = datetime.fromisoformat(clean)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if end_of_day and len(clean) <= 10:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        return dt

    def _partition_by_retention(
        self,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """
        Enforce FR-07 & FR-08 retention tiers:
        - 0..30 days: detailed alert logs
        - 31..365 days: summarized records
        - >365 days: expired / excluded from active views
        """
        now = datetime.now(timezone.utc)
        cutoff_30d = now - timedelta(days=30)
        cutoff_1yr = now - timedelta(days=365)

        detailed: list[dict[str, Any]] = []
        archived: list[dict[str, Any]] = []
        expired_count = 0

        for raw in self.alert_service.list_alerts():
            record = dict(raw)
            ts = self._parse_iso_dt(record.get("timestamp"))
            if ts is None or ts >= cutoff_30d:
                detailed.append(record)
            elif ts >= cutoff_1yr:
                archived.append(record)
            else:
                expired_count += 1

        return detailed, archived, expired_count

    def _apply_record_filters(
        self,
        records: list[dict[str, Any]],
        start_date: str | None = None,
        end_date: str | None = None,
        classification: str | None = "All",
        sensor_query: str | None = None,
        ranger_query: str | None = None,
    ) -> list[dict[str, Any]]:
        start_dt = self._parse_filter_date(start_date, end_of_day=False)
        end_dt = self._parse_filter_date(end_date, end_of_day=True)
        cls_filter = (classification or "All").strip().lower()
        sensor_q = (sensor_query or "").strip().lower()
        ranger_q = (ranger_query or "").strip().lower()

        filtered: list[dict[str, Any]] = []
        for rec in records:
            ts = self._parse_iso_dt(rec.get("timestamp"))
            if start_dt is not None and (ts is None or ts < start_dt):
                continue
            if end_dt is not None and (ts is None or ts > end_dt):
                continue

            rec_cls = str(rec.get("classification") or "Unclassified").strip().lower()
            if cls_filter != "all" and rec_cls != cls_filter:
                continue

            rec_sensor = str(rec.get("sensor_id") or "").strip().lower()
            if sensor_q and sensor_q not in rec_sensor:
                continue

            rec_ranger = str(rec.get("ranger_name") or "Unassigned").strip().lower()
            if ranger_q and ranger_q not in rec_ranger:
                continue

            filtered.append(rec)

        return filtered

    def _filtered_history_dataframe(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        classification: str | None = "All",
        sensor_query: str | None = None,
        ranger_query: str | None = None,
    ) -> pd.DataFrame:
        detailed, _, _ = self._partition_by_retention()
        matched = self._apply_record_filters(
            detailed, start_date, end_date, classification, sensor_query, ranger_query
        )
        if not matched:
            return pd.DataFrame(columns=self.ALERT_COLUMNS)
        df = pd.DataFrame(matched)
        for col in self.ALERT_COLUMNS:
            if col not in df.columns:
                df[col] = None
        return df[self.ALERT_COLUMNS]

    def _archived_summaries_dataframe(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        classification: str | None = "All",
        sensor_query: str | None = None,
        ranger_query: str | None = None,
    ) -> pd.DataFrame:
        _, archived, _ = self._partition_by_retention()
        matched = self._apply_record_filters(
            archived, start_date, end_date, classification, sensor_query, ranger_query
        )
        if not matched:
            return pd.DataFrame(columns=self.SUMMARY_COLUMNS)

        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for rec in matched:
            ts = self._parse_iso_dt(rec.get("timestamp"))
            day_key = ts.strftime("%Y-%m-%d") if ts else "Unknown"
            sensor_key = str(rec.get("sensor_id") or "UNKNOWN")
            key = (day_key, sensor_key)
            if key not in buckets:
                buckets[key] = {
                    "summary_date": day_key,
                    "sensor_id": sensor_key,
                    "total_detections": 0,
                    "definite_count": 0,
                    "suspected_count": 0,
                    "false_count": 0,
                    "_conf_sum": 0.0,
                }
            b = buckets[key]
            b["total_detections"] += 1
            b["_conf_sum"] += float(rec.get("confidence") or 0.0)
            cls_val = str(rec.get("classification") or "").strip().lower()
            if cls_val == "definite":
                b["definite_count"] += 1
            elif cls_val == "suspected":
                b["suspected_count"] += 1
            elif cls_val == "false":
                b["false_count"] += 1

        rows: list[dict[str, Any]] = []
        for b in sorted(buckets.values(), key=lambda x: (x["summary_date"], x["sensor_id"]), reverse=True):
            total = b["total_detections"]
            rows.append(
                {
                    "summary_date": b["summary_date"],
                    "sensor_id": b["sensor_id"],
                    "total_detections": total,
                    "definite_count": b["definite_count"],
                    "suspected_count": b["suspected_count"],
                    "false_count": b["false_count"],
                    "avg_confidence": round(b["_conf_sum"] / max(total, 1), 3),
                }
            )
        return pd.DataFrame(rows, columns=self.SUMMARY_COLUMNS)

    def _refresh_history_and_retention(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        classification: str | None = "All",
        sensor_query: str | None = None,
        ranger_query: str | None = None,
    ) -> tuple[pd.DataFrame, pd.DataFrame, str]:
        detailed, archived, expired_count = self._partition_by_retention()
        hist_df = self._filtered_history_dataframe(
            start_date, end_date, classification, sensor_query, ranger_query
        )
        arch_df = self._archived_summaries_dataframe(
            start_date, end_date, classification, sensor_query, ranger_query
        )
        status = (
            f"Showing {len(hist_df)} of {len(detailed)} detailed records (0–30d) | "
            f"{len(arch_df)} summarized group(s) from {len(archived)} archived records (31–365d) | "
            f"{expired_count} expired record(s) (>365d) excluded."
        )
        return hist_df, arch_df, status

    def _reset_history_filters(
        self,
    ) -> tuple[str, str, str, str, str, pd.DataFrame, pd.DataFrame, str]:
        hist_df, arch_df, status = self._refresh_history_and_retention()
        return "", "", "All", "", "", hist_df, arch_df, status

    def _generate_filtered_report(
        self,
        report_kind: str,
        start_date: str | None,
        end_date: str | None,
        classification: str | None,
        sensor_query: str | None,
        ranger_query: str | None,
    ) -> str:
        detailed, archived, _ = self._partition_by_retention()
        active_records = detailed + archived
        matched = self._apply_record_filters(
            active_records, start_date, end_date, classification, sensor_query, ranger_query
        )
        if not matched:
            return "No alert records matched the selected filter criteria."

        header = (
            f"Filter Criteria -> Start: {start_date or 'Any'} | End: {end_date or 'Any'} | "
            f"Classification: {classification or 'All'} | Sensor: {sensor_query or 'All'} | "
            f"Ranger: {ranger_query or 'All'}\n"
            f"Matched Records: {len(matched)}\n"
            + "=" * 68
        )

        lines = [header]
        if report_kind == "date":
            groups: dict[tuple[str, str], int] = {}
            for r in matched:
                ts = self._parse_iso_dt(r.get("timestamp"))
                day = ts.strftime("%Y-%m-%d") if ts else "Unknown"
                cls_name = str(r.get("classification") or "Unclassified")
                groups[(day, cls_name)] = groups.get((day, cls_name), 0) + 1
            lines.append("DETECTIONS BY DATE & CLASSIFICATION (Req 5a / UI-07)")
            for (day, cls_name), count in sorted(groups.items(), reverse=True):
                lines.append(f"  {day} | {cls_name:<14} | Count: {count}")

        elif report_kind == "location":
            loc_groups: dict[str, list[dict[str, Any]]] = {}
            for r in matched:
                sid = str(r.get("sensor_id") or "UNKNOWN")
                loc_groups.setdefault(sid, []).append(r)
            lines.append("DETECTIONS BY SENSOR LOCATION (Req 5b / UI-08)")
            for sid, items in sorted(loc_groups.items()):
                lat = items[0].get("latitude", "N/A")
                lon = items[0].get("longitude", "N/A")
                avg_conf = sum(float(i.get("confidence") or 0.0) for i in items) / len(items)
                lines.append(
                    f"  {sid} ({lat}, {lon}) | Total: {len(items)} | Avg Conf: {avg_conf:.2%}"
                )

        else:
            rng_groups: dict[str, dict[str, int]] = {}
            for r in matched:
                rng = str(r.get("ranger_name") or "Unassigned")
                cls_name = str(r.get("classification") or "Unclassified")
                rng_groups.setdefault(rng, {})
                rng_groups[rng][cls_name] = rng_groups[rng].get(cls_name, 0) + 1
            lines.append("CLASSIFICATIONS BY RANGER (Req 5d / UI-09)")
            for rng, counts in sorted(rng_groups.items()):
                breakdown = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
                lines.append(f"  {rng} -> {breakdown}")

        return "\n".join(lines)

    # ================= DATAFRAME & MAP BUILDERS =================

    def _refresh_home_metrics(self) -> tuple[str, str, pd.DataFrame]:
        sensors_df = self._sensors_dataframe()
        alerts_df = self._alerts_dataframe()
        unclassified = 0
        if not alerts_df.empty and "classification" in alerts_df.columns:
            unclassified = int(
                (alerts_df["classification"].fillna("Unclassified").str.lower() == "unclassified").sum()
            )
        return (
            f"## {len(sensors_df):02d}",
            f"## {unclassified:02d}",
            alerts_df.head(5),
        )

    def _sensors_dataframe(self) -> pd.DataFrame:
        repo = self.alert_service.repository
        if hasattr(repo, "get_all_sensors"):
            raw = repo.get_all_sensors() or {}
            rows = [v for v in raw.values() if isinstance(v, dict)]
            if rows:
                df = pd.DataFrame(rows)
                for col in self.SENSOR_COLUMNS:
                    if col not in df.columns:
                        df[col] = None
                return df[self.SENSOR_COLUMNS]
        return pd.DataFrame(columns=self.SENSOR_COLUMNS)

    def _alerts_dataframe(self) -> pd.DataFrame:
        detailed, _, _ = self._partition_by_retention()
        if not detailed:
            return pd.DataFrame(columns=self.ALERT_COLUMNS)
        df = pd.DataFrame(detailed)
        for col in self.ALERT_COLUMNS:
            if col not in df.columns:
                df[col] = None
        return df[self.ALERT_COLUMNS]

    def _build_map_figure(self) -> go.Figure:
        """Build interactive park & 2-mile radius map with detections, sensors, and triangulation (Req 5c)."""
        points = self.report_service.map_points()
        sensors_df = self._sensors_dataframe()

        fig = go.Figure()

        # 2-Mile Radius Perimeter Circle around Park Ranger Station (~1 deg lat = 69 miles)
        radius_deg = 2.0 / 69.0
        angles = [math.radians(a) for a in range(0, 365, 5)]
        circle_lats = [self.station_latitude + radius_deg * math.sin(a) for a in angles]
        circle_lons = [
            self.station_longitude
            + (radius_deg / max(math.cos(math.radians(self.station_latitude)), 0.1))
            * math.cos(a)
            for a in angles
        ]
        fig.add_trace(
            go.Scattermap(
                lat=circle_lats,
                lon=circle_lons,
                mode="lines",
                line=dict(width=2, color="#11ba88"),
                name="2-Mile Park Buffer Zone",
            )
        )

        # Ranger Station Pin
        fig.add_trace(
            go.Scattermap(
                lat=[self.station_latitude],
                lon=[self.station_longitude],
                mode="markers",
                marker=dict(size=14, color="#3b82f6"),
                text=["Ranger Station"],
                name="Ranger Station",
            )
        )

        # Registered Sensors
        if not sensors_df.empty:
            fig.add_trace(
                go.Scattermap(
                    lat=sensors_df["latitude"],
                    lon=sensors_df["longitude"],
                    mode="markers",
                    marker=dict(size=10, color="#eab308"),
                    text=sensors_df["sensor_id"],
                    name="Acoustic Sensors",
                )
            )

        # Alert Detections (color-coded by classification)
        if points:
            df_pts = pd.DataFrame(points)
            color_map = {
                "Definite": "#ef4444",
                "Suspected": "#f97316",
                "False": "#64748b",
                "Unclassified": "#ec4899",
            }
            for cls_name, group in df_pts.groupby(df_pts["classification"].fillna("Unclassified")):
                fig.add_trace(
                    go.Scattermap(
                        lat=group["latitude"],
                        lon=group["longitude"],
                        mode="markers",
                        marker=dict(size=13, color=color_map.get(str(cls_name), "#ef4444")),
                        text=[
                            f"{r['noise_type']} ({r['sensor_id']}) - {r['classification']}"
                            for _, r in group.iterrows()
                        ],
                        name=f"Detections: {cls_name}",
                    )
                )

        # Triangulated / Midpoint Estimate when >=2 distinct sensors detect within 90 seconds
        all_alerts = self.alert_service.list_alerts()
        if len(all_alerts) >= 2:
            recent_cluster = []
            newest_ts = None
            for a in all_alerts:
                try:
                    ts = datetime.fromisoformat(str(a.get("timestamp")))
                except ValueError:
                    continue
                if newest_ts is None:
                    newest_ts = ts
                if abs((newest_ts - ts).total_seconds()) <= 90:
                    recent_cluster.append(a)

            unique_sensors = {a.get("sensor_id"): a for a in recent_cluster}
            if len(unique_sensors) >= 2:
                nodes = list(unique_sensors.values())
                weights = [max(float(n.get("confidence", 0.5)), 0.01) for n in nodes]
                total_w = sum(weights)
                est_lat = sum(float(n["latitude"]) * w for n, w in zip(nodes, weights)) / total_w
                est_lon = sum(float(n["longitude"]) * w for n, w in zip(nodes, weights)) / total_w

                for n in nodes:
                    fig.add_trace(
                        go.Scattermap(
                            lat=[float(n["latitude"]), est_lat],
                            lon=[float(n["longitude"]), est_lon],
                            mode="lines",
                            line=dict(width=2, color="#a855f7"),
                            showlegend=False,
                        )
                    )

                fig.add_trace(
                    go.Scattermap(
                        lat=[est_lat],
                        lon=[est_lon],
                        mode="markers",
                        marker=dict(size=16, color="#a855f7"),
                        text=[f"Estimated Position (Heard by {len(nodes)} mics)"],
                        name="Triangulated Estimate",
                    )
                )

        fig.update_layout(
            map=dict(
                style="carto-darkmatter",
                center={"lat": self.station_latitude, "lon": self.station_longitude},
                zoom=12,
            ),
            margin=dict(l=0, r=0, t=30, b=0),
            paper_bgcolor="#0b0f19",
            font=dict(color="white"),
            title=f"{self.park_name} — Detections & 2-Mile Zone (Req 5c)",
        )
        return fig

    @classmethod
    def _detections_dataframe(cls, detections: tuple[Any, ...]) -> pd.DataFrame:
        if not detections:
            return cls._empty_detections()
        return pd.DataFrame(
            [
                {
                    "label": d.label,
                    "confidence": d.confidence,
                    "start_seconds": d.start_seconds,
                    "end_seconds": d.end_seconds,
                }
                for d in detections
            ],
            columns=cls.DETECTION_COLUMNS,
        )

    @classmethod
    def _empty_detections(cls) -> pd.DataFrame:
        return pd.DataFrame(columns=cls.DETECTION_COLUMNS)