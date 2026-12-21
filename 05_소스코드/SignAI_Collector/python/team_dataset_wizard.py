"""SignAI team dataset collection wizard.

This script starts a local browser UI for non-developer teammates.  It keeps
the existing 30-feature serial frame contract and writes the same CSV format as
``data_collector.py`` while adding guided checks, Google Sheets progress sync,
and detailed Google Drive log upload through a lightweight Apps Script webhook.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import mimetypes
import os
import platform
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from glob import glob
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import serial
import serial.tools.list_ports

APP_VERSION = "2026.05.09"
APP_NAME = "SignAI Dataset Wizard"

FIXED_POSTURE = "stand"
FIXED_POSTURE_LABEL = "서서 수집"
FIXED_BAUD_RATE = 115200
FIXED_DURATION_SECONDS = 5
FIXED_MIN_ROWS = 50
FIXED_COUNTDOWN_SECONDS = 3
GLOVE_CHECK_SECONDS = 10
GLOVE_CHECK_MAX_SECONDS = 60.0
AUTO_SHUTDOWN_SECONDS = 20
SYNC_TICK_SECONDS = 15
DETAIL_LOG_UPLOAD_LIMIT = 80
SERIAL_CONNECT_SETTLE_SECONDS = 0.8
SERIAL_PROBE_SECONDS = 5.0
SERIAL_PROBE_MIN_ROWS = 2
SERIAL_NO_ROWS_TIMEOUT_SECONDS = 8.0
MODEL_MIN_LABELS = 2
MODEL_MIN_SESSIONS_PER_LABEL = 3
MODEL_RECOMMENDED_SESSIONS_PER_LABEL = 5
MODEL_LIVE_TEST_SECONDS = 3

# Paste the deployed Apps Script web app URL/token here for the team USB build,
# or set SIGNAI_SHEETS_WEBHOOK / SIGNAI_SHEETS_TOKEN before launching.
GOOGLE_SHEETS_WEBHOOK_URL = os.getenv("SIGNAI_SHEETS_WEBHOOK", "").strip()
GOOGLE_SHEETS_TOKEN = os.getenv("SIGNAI_SHEETS_TOKEN", "").strip()
MOCK_GLOVE_ENV = os.getenv("SIGNAI_MOCK_GLOVE", "").strip().lower() in {"1", "true", "yes", "on"}
ENABLE_DICTIONARY_MEDIA = os.getenv("SIGNAI_ENABLE_DICTIONARY_MEDIA", "").strip().lower() in {"1", "true", "yes", "on"}
ENABLE_MEDIA_SCAN = os.getenv("SIGNAI_ENABLE_MEDIA_SCAN", "").strip().lower() in {"1", "true", "yes", "on"}
ENABLE_FLEX_VALUE_NORMALIZATION = os.getenv("SIGNAI_ENABLE_FLEX_NORMALIZATION", "").strip().lower() in {"1", "true", "yes", "on"}
MEDIA_EXTENSIONS = {".mp4", ".mov", ".m4v"}

HEADER = [
    "L_Ax", "L_Ay", "L_Az", "L_Gx", "L_Gy", "L_Gz", "L_Mx", "L_My", "L_Mz",
    "L_F1", "L_F2", "L_F3", "L_F4", "L_F5", "L_Bat",
    "R_Ax", "R_Ay", "R_Az", "R_Gx", "R_Gy", "R_Gz", "R_Mx", "R_My", "R_Mz",
    "R_F1", "R_F2", "R_F3", "R_F4", "R_F5", "R_Bat",
    "label", "subject", "posture",
]

SUBJECTS = {
    "LeeJiHoon": "이지훈",
    "ParkJungWoo": "박정우",
    "ParkJiSeok": "박지석",
}
POSTURES = {FIXED_POSTURE: FIXED_POSTURE_LABEL}

SAFE_LABEL_RE = re.compile(r"[^0-9A-Za-z_-]+")
LEGACY_SAFE_LABEL_RE = re.compile(r"[^0-9A-Za-z가-힣_-]+")
SPACE_RE = re.compile(r"\s+")
QUALITY_FLEX_DEAD_STD = 5.0
QUALITY_FLEX_SATURATED_PCT = 0.95
QUALITY_IMU_FLAT_STD = 0.01
QUALITY_MIN_DIFFERENT_VALUES = 5
LEFT_FLEX_COLS = [9, 10, 11, 12, 13]
RIGHT_FLEX_COLS = [24, 25, 26, 27, 28]
ALL_FLEX_COLS = LEFT_FLEX_COLS + RIGHT_FLEX_COLS
# L_F3 currently reports a fixed 0 value on the connected left module, so it is
# kept in diagnostics but excluded from model/training feature inputs.
LEFT_ACTIVE_FLEX_COLS = [9, 10, 12, 13]
RIGHT_ACTIVE_FLEX_COLS = RIGHT_FLEX_COLS
FLEX_COLS = LEFT_ACTIVE_FLEX_COLS + RIGHT_ACTIVE_FLEX_COLS
GLOVE_CHECK_OPTIONAL_FLEX_COLS = [9, 12]  # L_F1/L_F4 are currently unreliable on the left glove.
GLOVE_CHECK_REQUIRED_FLEX_COLS = [col for col in FLEX_COLS if col not in GLOVE_CHECK_OPTIONAL_FLEX_COLS]
LEFT_IMU_COLS = list(range(0, 9))
RIGHT_IMU_COLS = list(range(15, 24))
ACTIVE_IMU_COLS = LEFT_IMU_COLS + RIGHT_IMU_COLS
MODEL_FEATURE_COLS = ACTIVE_IMU_COLS + FLEX_COLS
FLEX_PASS_RANGE = 30.0
SENSOR_VALUE_COLS = list(range(30))
FLEX_CANONICAL_MIN = 0.0
FLEX_CANONICAL_MAX = 4095.0
FLEX_CALIBRATION_MIN_SPAN = 30.0
FLEX_CALIBRATION_TRUSTED_MIN_SPAN = 200.0
FLEX_CALIBRATION_DEGRADE_RATIO = 0.35
FLEX_CALIBRATION_VERSION = 1
FLEX_DIAGNOSTIC_MOVING_RANGE = 30.0
FLEX_DIAGNOSTIC_WEAK_RANGE = 200.0


def bundled_resource_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[1]


def portable_root() -> Path:
    env_root = os.getenv("SIGNAI_USB_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    mac_usb = Path("/Volumes/Untitled")
    if mac_usb.exists():
        return mac_usb / "SignAI_Collector"
    return Path(__file__).resolve().parents[1]


def configured_save_dir() -> Path:
    env_save_dir = os.getenv("SIGNAI_SAVE_DIR", "").strip()
    if not env_save_dir:
        return PORTABLE_ROOT / "dataset"
    path = Path(env_save_dir).expanduser()
    if not path.is_absolute():
        path = PORTABLE_ROOT / path
    return path.resolve()


def first_existing(candidates: list[Path]) -> Path:
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def unique_existing_paths(candidates: list[Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        if not path.exists():
            continue
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


BUNDLE_ROOT = bundled_resource_root()
PORTABLE_ROOT = portable_root()
DEFAULT_LABELS_CSV = first_existing([
    PORTABLE_ROOT / "data" / "labels_priority.csv",
    BUNDLE_ROOT / "data" / "labels_priority.csv",
])
DEFAULT_PLAN_CSV = first_existing([
    PORTABLE_ROOT / "data" / "collection_plan.csv",
    BUNDLE_ROOT / "data" / "collection_plan.csv",
])
DEFAULT_MEDIA_MANIFEST_CSV = first_existing([
    PORTABLE_ROOT / "data" / "media_manifest.csv",
    BUNDLE_ROOT / "data" / "media_manifest.csv",
])
DEFAULT_DICTIONARY_METADATA_CSVS = [
    PORTABLE_ROOT.parent / "SignAI_KSL" / "metadata" / "isolated_clean.csv",
    PORTABLE_ROOT.parent / "SignAI_KSL" / "work" / "metadata" / "수어사전_매칭목록.csv",
    Path("/Volumes/Untitled/SignAI_KSL/metadata/isolated_clean.csv"),
    Path("/Volumes/Untitled/SignAI_KSL/work/metadata/수어사전_매칭목록.csv"),
]
DEFAULT_MEDIA_ROOTS = [
    PORTABLE_ROOT / "docs" / "media",
    PORTABLE_ROOT.parent / "SignAI_KSL" / "videos",
    BUNDLE_ROOT / "docs" / "media",
    Path("/Volumes/Untitled/SignAI_KSL/videos"),
]
DEFAULT_SAVE_DIR = configured_save_dir()
CONFIG_DIR = PORTABLE_ROOT / "config"
CONFIG_PATH = CONFIG_DIR / "settings.json"
FLEX_CALIBRATION_PATH = CONFIG_DIR / "flex_calibration.json"
FIRMWARE_DIR = PORTABLE_ROOT / "firmware"
FIRMWARE_FLEX_CALIBRATION_HEADER = FIRMWARE_DIR / "generated_flex_calibration.h"


@dataclass
class Target:
    label: str
    category: str
    priority: int
    target_count: int
    description: str = ""
    stage: str = ""
    decision: str = ""
    caution: str = ""
    action: str = ""
    reference_label: str = ""


@dataclass
class QualityReport:
    ok: bool
    issues: list[str]


@dataclass
class ModelSession:
    path: Path
    label: str
    subject: str
    rows: list[list[float]]


@dataclass
class QuickModel:
    labels: list[str]
    centroids: dict[str, list[float]]
    feature_mean: list[float]
    feature_std: list[float]
    trained_at: str
    session_count: int


class MockSerial:
    """Small serial-like generator for end-to-end UI testing without hardware."""

    def __init__(self) -> None:
        self.is_open = True
        self.index = 0

    def close(self) -> None:
        self.is_open = False

    def reset_input_buffer(self) -> None:
        self.index = 0

    def readline(self) -> bytes:
        time.sleep(1 / 30)
        self.index += 1
        t = self.index / 30
        row = [
            0.2 + math.sin(t) * 0.15,
            0.1 + math.cos(t * 1.2) * 0.12,
            9.6 + math.sin(t * 0.7) * 0.2,
            math.sin(t * 1.7) * 2.0,
            math.cos(t * 1.5) * 2.0,
            math.sin(t * 1.3) * 1.5,
            30.0 + math.sin(t * 0.8) * 4.0,
            42.0 + math.cos(t * 0.8) * 4.0,
            51.0 + math.sin(t * 0.9) * 3.0,
            1800 + math.sin(t * 2.0) * 220,
            1900 + math.cos(t * 2.1) * 210,
            2000 + math.sin(t * 2.2) * 230,
            2100 + math.cos(t * 2.3) * 240,
            2200 + math.sin(t * 2.4) * 250,
            3.9,
            -0.1 + math.cos(t) * 0.15,
            0.3 + math.sin(t * 1.1) * 0.12,
            9.5 + math.cos(t * 0.7) * 0.2,
            math.cos(t * 1.7) * 2.0,
            math.sin(t * 1.5) * 2.0,
            math.cos(t * 1.3) * 1.5,
            35.0 + math.cos(t * 0.8) * 4.0,
            40.0 + math.sin(t * 0.8) * 4.0,
            49.0 + math.cos(t * 0.9) * 3.0,
            1750 + math.cos(t * 2.0) * 230,
            1850 + math.sin(t * 2.1) * 220,
            1950 + math.cos(t * 2.2) * 240,
            2050 + math.sin(t * 2.3) * 250,
            2150 + math.cos(t * 2.4) * 260,
            3.9,
        ]
        return (",".join(f"{value:.3f}" for value in row) + "\n").encode("utf-8")


@dataclass
class RecordingJob:
    id: str
    label: str
    subject: str
    posture: str
    category: str
    duration_seconds: float
    min_rows: int
    countdown_seconds: int
    created_at: str
    state: str = "queued"
    rows: int = 0
    elapsed_seconds: float = 0.0
    error: str = ""
    quality_ok: bool | None = None
    quality_issues: list[str] = field(default_factory=list)
    file_name: str = ""
    file_path: str = ""
    session_index: int = 0
    data_buffer: list[list[float]] = field(default_factory=list, repr=False)
    raw_data_buffer: list[list[float]] = field(default_factory=list, repr=False)

    def to_status(self) -> dict[str, Any]:
        data_rows = list(self.data_buffer)
        raw_rows = list(self.raw_data_buffer)
        return {
            "id": self.id,
            "label": self.label,
            "subject": self.subject,
            "posture": self.posture,
            "category": self.category,
            "duration_seconds": self.duration_seconds,
            "min_rows": self.min_rows,
            "countdown_seconds": self.countdown_seconds,
            "created_at": self.created_at,
            "state": self.state,
            "rows": self.rows,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "error": self.error,
            "quality_ok": self.quality_ok,
            "quality_issues": self.quality_issues,
            "file_name": self.file_name,
            "file_path": self.file_path,
            "session_index": self.session_index,
            "sensor_snapshot": summarize_sensor_rows(data_rows),
            "raw_sensor_snapshot": summarize_sensor_rows(raw_rows),
            "flex_diagnostic": diagnose_flex_rows(raw_rows, data_rows),
        }


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def open_glove_serial(port: str, baud_rate: int = FIXED_BAUD_RATE, timeout: float = 0.1) -> serial.Serial:
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = baud_rate
    ser.timeout = timeout
    ser.write_timeout = timeout
    ser.rtscts = False
    ser.dsrdtr = False
    ser.dtr = True
    ser.rts = False
    ser.open()
    try:
        ser.dtr = True
        ser.rts = False
    except (OSError, serial.SerialException, AttributeError):
        pass
    return ser


def serial_recovery_hint(port: str) -> str:
    return (
        f"{port} 포트가 Windows에는 보이지만 장갑 데이터 통신에 실패했습니다. "
        "오른손 보드를 USB에서 뽑았다가 다시 꽂고, 업로드가 필요하면 Recover_Right_Glove.bat을 실행한 뒤 "
        "BOOT를 누른 상태에서 RESET을 눌러 부트로더 모드로 진입하세요."
    )


def close_glove_serial(ser: Any) -> None:
    if ser is None:
        return
    try:
        if getattr(ser, "is_open", False):
            try:
                ser.reset_input_buffer()
            except (OSError, serial.SerialException, AttributeError):
                pass
            try:
                ser.dtr = False
                ser.rts = False
                time.sleep(0.05)
            except (OSError, serial.SerialException, AttributeError):
                pass
            ser.close()
    except (OSError, serial.SerialException):
        pass


def api_success_payload(payload: dict[str, Any]) -> dict[str, Any]:
    data = dict(payload)
    if "ok" in data:
        data["status_ok"] = bool(data["ok"])
    data["ok"] = True
    return data


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def sanitize_label(label: str) -> str:
    ascii_label = label.strip().encode("ascii", errors="ignore").decode("ascii")
    cleaned = SAFE_LABEL_RE.sub("_", ascii_label).strip("_")
    if not cleaned:
        cleaned = f"label_{hashlib.sha1(label.encode('utf-8')).hexdigest()[:10]}"
    return cleaned[:60] or "unknown"


def legacy_sanitize_label(label: str) -> str:
    cleaned = LEGACY_SAFE_LABEL_RE.sub("_", label.strip())
    return cleaned[:60] or "unknown"


def parse_numeric_row(parts: list[str]) -> list[float] | None:
    if len(parts) != 30:
        return None
    numeric: list[float] = []
    for value in parts:
        try:
            num = float(value)
        except ValueError:
            return None
        if num != num:
            return None
        numeric.append(num)
    return numeric


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def default_flex_calibration() -> dict[str, Any]:
    return {
        "version": FLEX_CALIBRATION_VERSION,
        "enabled": False,
        "source": "identity",
        "updated_at": "",
        "target_min": FLEX_CANONICAL_MIN,
        "target_max": FLEX_CANONICAL_MAX,
        "min_span": FLEX_CALIBRATION_MIN_SPAN,
        "channels": {},
    }


def copy_flex_calibration(calibration: dict[str, Any]) -> dict[str, Any]:
    copied = default_flex_calibration()
    if isinstance(calibration, dict):
        copied.update({key: value for key, value in calibration.items() if key != "channels"})
        channels = calibration.get("channels") or {}
        copied["channels"] = {
            str(name): dict(values)
            for name, values in channels.items()
            if isinstance(values, dict)
        }
    return copied


def calibration_channel_summary(calibration: dict[str, Any]) -> dict[str, Any]:
    channels = calibration.get("channels") or {}
    ready = []
    missing = []
    spans: dict[str, float] = {}
    for col in FLEX_COLS:
        key = HEADER[col]
        item = channels.get(key) or {}
        span = float(item.get("span") or 0.0)
        if span >= FLEX_CALIBRATION_MIN_SPAN:
            ready.append(key)
            spans[key] = round(span, 1)
        else:
            missing.append(key)
    return {
        "enabled": bool(calibration.get("enabled", True)),
        "ready": len(missing) == 0,
        "ready_count": len(ready),
        "total_count": len(FLEX_COLS),
        "missing": missing,
        "spans": spans,
        "updated_at": str(calibration.get("updated_at") or ""),
        "source": str(calibration.get("source") or ""),
    }


def load_targets(labels_csv: Path, plan_csv: Path) -> list[Target]:
    plan_by_label: dict[str, dict[str, str]] = {}
    for row in read_csv_rows(plan_csv):
        label = (row.get("label") or "").strip()
        if label:
            plan_by_label[label] = row

    targets: list[Target] = []
    for row in read_csv_rows(labels_csv):
        label = (row.get("label") or "").strip()
        if not label:
            continue
        plan = plan_by_label.get(label, {})
        try:
            priority = int(row.get("priority") or 9)
        except ValueError:
            priority = 9
        try:
            target_count = int(row.get("target_session_count") or 15)
        except ValueError:
            target_count = 15
        targets.append(
            Target(
                label=label,
                category=(row.get("category") or "").strip(),
                priority=priority,
                target_count=target_count,
                description=(row.get("description") or "").strip(),
                stage=(plan.get("수집단계") or "").strip(),
                decision=(plan.get("최종판정") or "").strip(),
                caution=(plan.get("수집시주의") or "").strip(),
                action=(plan.get("권장조치") or "").strip(),
                reference_label=(plan.get("참고수어사전라벨") or "").strip(),
            )
        )
    return targets


def count_existing_sessions(save_dir: Path, label: str, subject: str = "") -> int:
    patterns = [sanitize_label(label), legacy_sanitize_label(label)]
    patterns = list(dict.fromkeys(patterns))
    total = 0
    seen: set[str] = set()
    for safe in patterns:
        glob_pattern = f"{safe}_{subject}_*.csv" if subject else f"{safe}_*.csv"
        for path in glob(str(save_dir / glob_pattern)):
            if path in seen:
                continue
            seen.add(path)
            total += 1
    return total


def save_session_csv(
    save_dir: Path,
    label: str,
    subject: str,
    posture: str,
    session_index: int,
    data_buffer: list[list[float]],
) -> Path:
    save_dir.mkdir(parents=True, exist_ok=True)
    safe = sanitize_label(label)
    file_name = (
        f"{safe}_{subject}_{posture}_{session_index:02d}_"
        f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    path = save_dir / file_name
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for row in data_buffer:
            writer.writerow(row + [label, subject, posture])
    return path


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stddev(values: list[float]) -> float:
    if not values:
        return 0.0
    avg = mean(values)
    return (sum((v - avg) ** 2 for v in values) / len(values)) ** 0.5


def check_quality(data_buffer: list[list[float]]) -> QualityReport:
    if not data_buffer or len(data_buffer) < 10:
        return QualityReport(False, ["row_count_too_low"])

    issues: list[str] = []
    imu_cols = ACTIVE_IMU_COLS

    active_flex_ranges = []
    for col in FLEX_COLS:
        values = [row[col] for row in data_buffer]
        channel_range = max(values) - min(values)
        active_flex_ranges.append(channel_range)

    if active_flex_ranges and max(active_flex_ranges) < QUALITY_FLEX_DEAD_STD:
        issues.append("bilateral_flex_group_flat")
    for group_name, cols in (("left", LEFT_ACTIVE_FLEX_COLS), ("right", RIGHT_ACTIVE_FLEX_COLS)):
        group_ranges = []
        for col in cols:
            values = [row[col] for row in data_buffer]
            group_ranges.append(max(values) - min(values))
        if group_ranges and max(group_ranges) < QUALITY_FLEX_DEAD_STD:
            issues.append(f"{group_name}_flex_group_flat")

    for col in imu_cols:
        values = [row[col] for row in data_buffer]
        if stddev(values) < QUALITY_IMU_FLAT_STD:
            issues.append(f"imu_flat_col{col}")

    for col in imu_cols:
        if len({row[col] for row in data_buffer}) < QUALITY_MIN_DIFFERENT_VALUES:
            issues.append(f"low_diversity_col{col}")
            break

    return QualityReport(ok=(len(issues) == 0), issues=issues)


def empty_sensor_snapshot() -> dict[str, Any]:
    return {
        "sample_count": 0,
        "latest": {},
        "min": {},
        "max": {},
        "ranges": {},
        "updated_at": "",
    }


def copy_sensor_snapshot(snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        return empty_sensor_snapshot()
    copied = empty_sensor_snapshot()
    copied["sample_count"] = int(snapshot.get("sample_count") or 0)
    copied["updated_at"] = str(snapshot.get("updated_at") or "")
    for key in ("latest", "min", "max", "ranges"):
        values = snapshot.get(key) or {}
        copied[key] = dict(values) if isinstance(values, dict) else {}
    return copied


def summarize_sensor_rows(rows: list[list[float]]) -> dict[str, Any]:
    valid_rows = [row for row in rows if len(row) >= 30]
    if not valid_rows:
        return empty_sensor_snapshot()

    latest_row = valid_rows[-1]
    latest: dict[str, float] = {}
    min_values: dict[str, float] = {}
    max_values: dict[str, float] = {}
    ranges: dict[str, float] = {}

    for col in SENSOR_VALUE_COLS:
        key = HEADER[col]
        values = [float(row[col]) for row in valid_rows]
        low = min(values)
        high = max(values)
        latest[key] = round(float(latest_row[col]), 3)
        min_values[key] = round(low, 3)
        max_values[key] = round(high, 3)
        ranges[key] = round(high - low, 3)

    return {
        "sample_count": len(valid_rows),
        "latest": latest,
        "min": min_values,
        "max": max_values,
        "ranges": ranges,
        "updated_at": now_text(),
    }


def summarize_channel_stats(rows: list[list[float]], col: int) -> dict[str, Any]:
    values = [float(row[col]) for row in rows if len(row) > col]
    if not values:
        return {
            "latest": None,
            "min": None,
            "max": None,
            "range": 0.0,
            "avg": None,
            "std": 0.0,
            "zero_pct": 0.0,
            "high_pct": 0.0,
            "distinct": 0,
        }
    low = min(values)
    high = max(values)
    return {
        "latest": round(values[-1], 3),
        "min": round(low, 3),
        "max": round(high, 3),
        "range": round(high - low, 3),
        "avg": round(mean(values), 3),
        "std": round(stddev(values), 3),
        "zero_pct": round(sum(1 for value in values if value <= 5.0) / len(values), 3),
        "high_pct": round(sum(1 for value in values if value >= 4090.0) / len(values), 3),
        "distinct": len({round(value, 3) for value in values}),
    }


def summarize_flex_stats(rows: list[list[float]], cols: list[int] | None = None) -> dict[str, dict[str, Any]]:
    valid_rows = [row for row in rows if len(row) >= 30]
    return {HEADER[col]: summarize_channel_stats(valid_rows, col) for col in (cols or ALL_FLEX_COLS)}


def frame_nonzero_ratio(rows: list[list[float]], cols: list[int]) -> float:
    valid_rows = [row for row in rows if len(row) >= 30]
    if not valid_rows:
        return 0.0
    nonzero = 0
    for row in valid_rows:
        if any(abs(float(row[col])) > 1e-6 for col in cols):
            nonzero += 1
    return nonzero / len(valid_rows)


def diagnose_flex_rows(
    raw_rows: list[list[float]],
    calibrated_rows: list[list[float]] | None = None,
    target: str = "general",
) -> dict[str, Any]:
    valid_raw = [row for row in raw_rows if len(row) >= 30]
    valid_calibrated = [row for row in (calibrated_rows or []) if len(row) >= 30]
    raw_flex = summarize_flex_stats(valid_raw)
    calibrated_flex = summarize_flex_stats(valid_calibrated)
    result: dict[str, Any] = {
        "target": target,
        "row_count": len(valid_raw),
        "status": "no_data",
        "issues": [],
        "recommendation": "collect_rows",
        "left_nonzero_frame_ratio": 0.0,
        "right_nonzero_frame_ratio": 0.0,
        "left_top_moving": [],
        "right_top_moving": [],
        "active_top_moving": [],
        "raw_flex": raw_flex,
        "calibrated_flex": calibrated_flex,
    }
    if not valid_raw:
        return result

    left_nonzero = frame_nonzero_ratio(valid_raw, list(range(0, 14)))
    right_nonzero = frame_nonzero_ratio(valid_raw, list(range(15, 29)))
    result["left_nonzero_frame_ratio"] = round(left_nonzero, 3)
    result["right_nonzero_frame_ratio"] = round(right_nonzero, 3)

    left_keys = [HEADER[col] for col in LEFT_ACTIVE_FLEX_COLS]
    right_keys = [HEADER[col] for col in RIGHT_ACTIVE_FLEX_COLS]
    active_keys = [HEADER[col] for col in FLEX_COLS]
    left_ranges = {key: float(raw_flex.get(key, {}).get("range") or 0.0) for key in left_keys}
    right_ranges = {key: float(raw_flex.get(key, {}).get("range") or 0.0) for key in right_keys}
    active_ranges = {key: float(raw_flex.get(key, {}).get("range") or 0.0) for key in active_keys}
    left_top = sorted(left_ranges.items(), key=lambda item: item[1], reverse=True)
    right_top = sorted(right_ranges.items(), key=lambda item: item[1], reverse=True)
    active_top = sorted(active_ranges.items(), key=lambda item: item[1], reverse=True)
    result["left_top_moving"] = [
        {"channel": key, "range": round(channel_range, 3)}
        for key, channel_range in left_top
    ]
    result["right_top_moving"] = [
        {"channel": key, "range": round(channel_range, 3)}
        for key, channel_range in right_top
    ]
    result["active_top_moving"] = [
        {"channel": key, "range": round(channel_range, 3)}
        for key, channel_range in active_top
    ]

    active_max = max(active_ranges.values(), default=0.0)
    l_f3_raw = raw_flex.get("L_F3", {})
    if left_nonzero < 0.2:
        result["status"] = "left_transmission_missing"
        result["issues"].append("left_frames_mostly_zero")
        result["recommendation"] = "check_left_power_or_esp_now_sender"
    elif right_nonzero < 0.2:
        result["status"] = "right_transmission_missing"
        result["issues"].append("right_frames_mostly_zero")
        result["recommendation"] = "check_right_usb_or_right_firmware"
    elif active_max < FLEX_DIAGNOSTIC_MOVING_RANGE:
        result["status"] = "bilateral_flex_flat"
        result["issues"].append("active_flex_ranges_too_small")
        result["recommendation"] = "move_valid_flex_sensors_or_check_glove_fit"
    else:
        result["status"] = "bilateral_signal_present"
        result["recommendation"] = "bilateral_signal_path_ok"

    if float(l_f3_raw.get("zero_pct") or 0.0) >= 0.95:
        result["issues"].append("l_f3_excluded_stuck_low")
    if float(l_f3_raw.get("high_pct") or 0.0) >= 0.95:
        result["issues"].append("l_f3_excluded_stuck_high")

    return result


def session_feature_vector(rows: list[list[float]]) -> list[float]:
    valid_rows = [row for row in rows if len(row) >= 30]
    if not valid_rows:
        return []
    feature_cols = MODEL_FEATURE_COLS
    features: list[float] = []
    for col in feature_cols:
        values = [float(row[col]) for row in valid_rows]
        avg = mean(values)
        low = min(values)
        high = max(values)
        features.extend([avg, stddev(values), low, high, high - low])
    return features


def read_model_session(path: Path) -> tuple[ModelSession | None, str]:
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                return None, "header_missing"
            rows: list[list[float]] = []
            label = ""
            subject = ""
            for row in reader:
                numeric: list[float] = []
                for key in HEADER[:30]:
                    value = row.get(key)
                    if value is None:
                        return None, f"missing_column:{key}"
                    try:
                        numeric.append(float(value))
                    except ValueError:
                        return None, f"non_numeric:{key}"
                if len(numeric) == 30:
                    rows.append(numeric)
                if not label:
                    label = str(row.get("label") or "").strip()
                if not subject:
                    subject = str(row.get("subject") or "").strip()
    except OSError as exc:
        return None, f"read_error:{exc}"

    if not label:
        return None, "label_missing"
    if len(rows) < FIXED_MIN_ROWS:
        return None, f"row_count_low:{len(rows)}"
    if not session_feature_vector(rows):
        return None, "feature_empty"
    return ModelSession(path=path, label=label, subject=subject, rows=rows), ""


def scan_model_sessions(save_dir: Path) -> tuple[list[ModelSession], list[dict[str, Any]]]:
    sessions: list[ModelSession] = []
    invalid: list[dict[str, Any]] = []
    for path in sorted(save_dir.glob("*.csv")):
        session, error = read_model_session(path)
        if session is None:
            invalid.append({"file": path.name, "error": error})
            continue
        sessions.append(session)
    return sessions, invalid


def label_counts_for_sessions(sessions: list[ModelSession]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for session in sessions:
        counts[session.label] = counts.get(session.label, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: item[0]))


def model_readiness_payload(
    sessions: list[ModelSession],
    invalid: list[dict[str, Any]],
    targets: list[Target] | None = None,
) -> dict[str, Any]:
    counts = label_counts_for_sessions(sessions)
    eligible_labels = [label for label, count in counts.items() if count >= MODEL_MIN_SESSIONS_PER_LABEL]
    under_minimum = {label: count for label, count in counts.items() if count < MODEL_MIN_SESSIONS_PER_LABEL}
    below_recommended = {
        label: count
        for label, count in counts.items()
        if MODEL_MIN_SESSIONS_PER_LABEL <= count < MODEL_RECOMMENDED_SESSIONS_PER_LABEL
    }
    active_targets = {target.label: int(target.target_count) for target in (targets or []) if int(target.target_count) > 0}
    under_target = {
        label: {
            "saved": int(counts.get(label, 0)),
            "target": target,
            "remaining": max(0, target - int(counts.get(label, 0))),
        }
        for label, target in active_targets.items()
        if int(counts.get(label, 0)) < target
    }
    active_target_total = sum(active_targets.values())
    active_target_saved = sum(min(int(counts.get(label, 0)), target) for label, target in active_targets.items())
    active_target_remaining = sum(item["remaining"] for item in under_target.values())
    blockers: list[str] = []
    warnings: list[str] = []
    if len(sessions) == 0:
        blockers.append("저장된 CSV 세션이 아직 없습니다.")
    if len(eligible_labels) < MODEL_MIN_LABELS:
        blockers.append(
            f"라벨별 {MODEL_MIN_SESSIONS_PER_LABEL}회 이상 모인 라벨이 "
            f"{MODEL_MIN_LABELS}개 이상 필요합니다."
        )
    if under_target:
        blockers.append(
            f"활성 라벨 목표 세션이 부족합니다. "
            f"{len(under_target)}개 라벨, {active_target_remaining}세션 남았습니다."
        )
    if under_minimum:
        warnings.append(
            "최소 개수 미달 라벨: "
            + ", ".join(f"{label} {count}/{MODEL_MIN_SESSIONS_PER_LABEL}" for label, count in under_minimum.items())
        )
    if below_recommended:
        warnings.append(
            "권장 개수 미달 라벨: "
            + ", ".join(
                f"{label} {count}/{MODEL_RECOMMENDED_SESSIONS_PER_LABEL}"
                for label, count in below_recommended.items()
            )
        )
    if invalid:
        warnings.append(f"읽을 수 없거나 행 수가 부족한 CSV {len(invalid)}개는 제외했습니다.")
    return {
        "ready": len(blockers) == 0,
        "minimal_ready": len(sessions) > 0 and len(eligible_labels) >= MODEL_MIN_LABELS and not invalid,
        "active_targets_ready": len(under_target) == 0,
        "requirements": {
            "min_labels": MODEL_MIN_LABELS,
            "min_sessions_per_label": MODEL_MIN_SESSIONS_PER_LABEL,
            "recommended_sessions_per_label": MODEL_RECOMMENDED_SESSIONS_PER_LABEL,
            "min_rows_per_session": FIXED_MIN_ROWS,
            "live_test_seconds": MODEL_LIVE_TEST_SECONDS,
            "active_label_count": len(active_targets),
            "active_target_total": active_target_total,
        },
        "valid_sessions": len(sessions),
        "invalid_sessions": invalid[:20],
        "invalid_session_count": len(invalid),
        "label_counts": counts,
        "eligible_labels": eligible_labels,
        "active_label_targets": active_targets,
        "active_target_saved": active_target_saved,
        "active_target_total": active_target_total,
        "active_target_remaining": active_target_remaining,
        "under_target": under_target,
        "under_minimum": under_minimum,
        "below_recommended": below_recommended,
        "blockers": blockers,
        "warnings": warnings,
    }


def normalize_feature_vector(vector: list[float], means: list[float], stds: list[float]) -> list[float]:
    return [(value - means[index]) / stds[index] for index, value in enumerate(vector)]


def train_quick_model_from_sessions(sessions: list[ModelSession]) -> QuickModel:
    vectors = [(session.label, session_feature_vector(session.rows)) for session in sessions]
    vectors = [(label, vector) for label, vector in vectors if vector]
    if not vectors:
        raise ValueError("학습에 사용할 수 있는 세션 특징이 없습니다.")
    feature_count = len(vectors[0][1])
    means: list[float] = []
    stds: list[float] = []
    for index in range(feature_count):
        values = [vector[index] for _, vector in vectors]
        avg = mean(values)
        sigma = stddev(values)
        means.append(avg)
        stds.append(sigma if sigma > 1e-9 else 1.0)

    grouped: dict[str, list[list[float]]] = {}
    for label, vector in vectors:
        grouped.setdefault(label, []).append(normalize_feature_vector(vector, means, stds))

    centroids: dict[str, list[float]] = {}
    for label, label_vectors in grouped.items():
        centroids[label] = [
            mean([vector[index] for vector in label_vectors])
            for index in range(feature_count)
        ]

    return QuickModel(
        labels=sorted(centroids),
        centroids=centroids,
        feature_mean=means,
        feature_std=stds,
        trained_at=now_text(),
        session_count=len(vectors),
    )


def predict_with_quick_model(model: QuickModel, rows: list[list[float]], top_k: int = 3) -> dict[str, Any]:
    vector = session_feature_vector(rows)
    if not vector:
        raise ValueError("예측할 수 있는 센서 데이터가 없습니다.")
    normalized = normalize_feature_vector(vector, model.feature_mean, model.feature_std)
    ranked: list[tuple[str, float]] = []
    for label in model.labels:
        centroid = model.centroids[label]
        distance = math.sqrt(sum((normalized[index] - centroid[index]) ** 2 for index in range(len(normalized))))
        ranked.append((label, distance))
    ranked.sort(key=lambda item: item[1])
    inverse_scores = [1.0 / (distance + 1e-6) for _, distance in ranked]
    total_inverse = sum(inverse_scores) or 1.0
    top = []
    for (label, distance), inverse in zip(ranked[:top_k], inverse_scores[:top_k]):
        top.append(
            {
                "label": label,
                "distance": round(distance, 4),
                "confidence": round((inverse / total_inverse) * 100, 1),
            }
        )
    return {
        "label": top[0]["label"] if top else "",
        "confidence": top[0]["confidence"] if top else 0.0,
        "top": top,
    }


def evaluate_quick_model(sessions: list[ModelSession]) -> dict[str, Any]:
    counts = label_counts_for_sessions(sessions)
    eligible_labels = [label for label, count in counts.items() if count >= MODEL_MIN_SESSIONS_PER_LABEL]
    eligible_sessions = [session for session in sessions if session.label in eligible_labels]
    by_label: dict[str, list[ModelSession]] = {}
    for session in eligible_sessions:
        by_label.setdefault(session.label, []).append(session)
    if len(by_label) < MODEL_MIN_LABELS:
        raise ValueError("학습/검증에 필요한 라벨 수가 부족합니다.")

    train_sessions: list[ModelSession] = []
    test_sessions: list[ModelSession] = []
    for label in sorted(by_label):
        label_sessions = sorted(by_label[label], key=lambda session: session.path.name)
        test_sessions.append(label_sessions[-1])
        train_sessions.extend(label_sessions[:-1])

    eval_model = train_quick_model_from_sessions(train_sessions)
    results: list[dict[str, Any]] = []
    correct = 0
    for session in test_sessions:
        prediction = predict_with_quick_model(eval_model, session.rows)
        is_correct = prediction["label"] == session.label
        if is_correct:
            correct += 1
        results.append(
            {
                "file": session.path.name,
                "actual": session.label,
                "predicted": prediction["label"],
                "confidence": prediction["confidence"],
                "correct": is_correct,
                "top": prediction["top"],
            }
        )

    accuracy = correct / len(test_sessions) if test_sessions else 0.0
    full_model = train_quick_model_from_sessions(eligible_sessions)
    return {
        "trained_at": full_model.trained_at,
        "accuracy": round(accuracy, 4),
        "accuracy_percent": round(accuracy * 100, 1),
        "correct": correct,
        "test_count": len(test_sessions),
        "train_count": len(train_sessions),
        "session_count": len(eligible_sessions),
        "labels": sorted(by_label),
        "results": results,
        "model": full_model,
    }


def summarize_glove_rows(rows: list[list[float]], duration_seconds: float) -> dict[str, Any]:
    battery_cols = [14, 29]
    row_count = len(rows)
    hz = row_count / duration_seconds if duration_seconds > 0 else 0.0

    flex_ranges: dict[str, float] = {}
    flex_pass_count = 0
    for col in ALL_FLEX_COLS:
        values = [row[col] for row in rows]
        channel_range = max(values) - min(values) if values else 0.0
        flex_ranges[HEADER[col]] = round(channel_range, 1)
        if col in GLOVE_CHECK_REQUIRED_FLEX_COLS and channel_range >= FLEX_PASS_RANGE:
            flex_pass_count += 1
    required_left_flex_cols = [col for col in LEFT_ACTIVE_FLEX_COLS if col in GLOVE_CHECK_REQUIRED_FLEX_COLS]
    required_right_flex_cols = [col for col in RIGHT_ACTIVE_FLEX_COLS if col in GLOVE_CHECK_REQUIRED_FLEX_COLS]
    left_range_avg = mean([flex_ranges.get(HEADER[col], 0.0) for col in required_left_flex_cols])
    right_range_avg = mean([flex_ranges.get(HEADER[col], 0.0) for col in required_right_flex_cols])
    avg_range = mean([flex_ranges.get(HEADER[col], 0.0) for col in GLOVE_CHECK_REQUIRED_FLEX_COLS])
    high = max(left_range_avg, right_range_avg)
    low = min(left_range_avg, right_range_avg)
    balance_ratio = low / high if high > 0 else 0.0

    battery = {}
    for col in battery_cols:
        values = [row[col] for row in rows]
        battery[HEADER[col]] = round(mean(values), 2) if values else 0.0

    ok = row_count >= 50 and hz >= 5.0
    return {
        "ok": ok,
        "row_count": row_count,
        "hz": round(hz, 1),
        "flex_pass_count": flex_pass_count,
        "required_flex_count": len(GLOVE_CHECK_REQUIRED_FLEX_COLS),
        "optional_flex_keys": [HEADER[col] for col in GLOVE_CHECK_OPTIONAL_FLEX_COLS],
        "flex_ranges": flex_ranges,
        "flex_balance": {
            "left_avg_range": round(left_range_avg, 1),
            "right_avg_range": round(right_range_avg, 1),
            "avg_range": round(avg_range, 1),
            "ratio": round(balance_ratio, 3),
            "ok": flex_pass_count >= len(GLOVE_CHECK_REQUIRED_FLEX_COLS),
        },
        "battery": battery,
        "sensor_snapshot": summarize_sensor_rows(rows),
        "message": "장갑 데이터 수신 정상" if ok else "행 수 또는 수신 속도가 낮습니다",
    }


def machine_id() -> str:
    raw = f"{platform.node()}|{uuid.getnode()}|{platform.platform()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class AppState:
    def __init__(self) -> None:
        self.targets = load_targets(DEFAULT_LABELS_CSV, DEFAULT_PLAN_CSV)
        self.target_by_label = {target.label: target for target in self.targets}
        self.media_roots = unique_existing_paths(DEFAULT_MEDIA_ROOTS)
        self.media_manifest = self.load_media_manifest(DEFAULT_MEDIA_MANIFEST_CSV)
        self.media_file_index: dict[str, list[Path]] | None = None
        self.dictionary_media: dict[str, list[Path]] | None = None
        self.media_index: dict[str, Path] = {}
        self.settings_lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.flex_calibration_lock = threading.Lock()
        self.serial_lock = threading.Lock()
        self.jobs_lock = threading.Lock()
        self.progress_lock = threading.Lock()
        self.detail_log_lock = threading.Lock()
        self.glove_check_lock = threading.Lock()
        self.ser: serial.Serial | MockSerial | None = None
        self.connected_port = ""
        self.mock_glove = MOCK_GLOVE_ENV
        self.flex_calibration = self.load_flex_calibration()
        self.last_glove_check: dict[str, Any] | None = None
        self.glove_check_cancel = threading.Event()
        self.glove_check_status = self.empty_glove_check_status("idle")
        self.glove_check_thread: threading.Thread | None = None
        self.remote_label_counts: dict[str, int] = {}
        self.remote_subject_label_counts: dict[str, int] = {}
        self.remote_updated_at = ""
        self.last_sync_tick = 0.0
        self.last_heartbeat = time.time()
        self.shutdown_requested = False
        self.jobs: dict[str, RecordingJob] = {}
        self.quick_model: QuickModel | None = None
        self.quick_model_report: dict[str, Any] | None = None
        self.machine_id = machine_id()
        self.settings = self.load_settings()

    def default_settings(self) -> dict[str, Any]:
        return {
            "baud_rate": FIXED_BAUD_RATE,
            "save_dir": str(DEFAULT_SAVE_DIR),
            "duration_seconds": FIXED_DURATION_SECONDS,
            "min_rows": FIXED_MIN_ROWS,
            "countdown_seconds": FIXED_COUNTDOWN_SECONDS,
            "auto_save_quality_warnings": False,
            "subject": "",
            "posture": FIXED_POSTURE,
            "webhook_url": GOOGLE_SHEETS_WEBHOOK_URL,
            "webhook_token": GOOGLE_SHEETS_TOKEN,
        }

    def load_settings(self) -> dict[str, Any]:
        settings = self.default_settings()
        if CONFIG_PATH.exists():
            try:
                with CONFIG_PATH.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    settings.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass
        settings["baud_rate"] = FIXED_BAUD_RATE
        settings["save_dir"] = str(DEFAULT_SAVE_DIR)
        settings["duration_seconds"] = FIXED_DURATION_SECONDS
        settings["min_rows"] = FIXED_MIN_ROWS
        settings["countdown_seconds"] = FIXED_COUNTDOWN_SECONDS
        settings["posture"] = FIXED_POSTURE
        if GOOGLE_SHEETS_WEBHOOK_URL:
            settings["webhook_url"] = GOOGLE_SHEETS_WEBHOOK_URL
        if GOOGLE_SHEETS_TOKEN:
            settings["webhook_token"] = GOOGLE_SHEETS_TOKEN
        settings["subject"] = ""
        return settings

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self.settings_lock:
            if "subject" in updates:
                subject = str(updates.get("subject") or "").strip()
                if subject and subject not in SUBJECTS:
                    raise ValueError("목록에 있는 수집자를 선택해야 합니다.")
                self.settings["subject"] = subject
            self.settings["baud_rate"] = FIXED_BAUD_RATE
            self.settings["save_dir"] = str(DEFAULT_SAVE_DIR)
            self.settings["duration_seconds"] = FIXED_DURATION_SECONDS
            self.settings["min_rows"] = FIXED_MIN_ROWS
            self.settings["countdown_seconds"] = FIXED_COUNTDOWN_SECONDS
            self.settings["auto_save_quality_warnings"] = False
            self.settings["posture"] = FIXED_POSTURE
            if GOOGLE_SHEETS_WEBHOOK_URL:
                self.settings["webhook_url"] = GOOGLE_SHEETS_WEBHOOK_URL
            if GOOGLE_SHEETS_TOKEN:
                self.settings["webhook_token"] = GOOGLE_SHEETS_TOKEN
            persisted_settings = dict(self.settings)
            persisted_settings.pop("subject", None)
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with CONFIG_PATH.open("w", encoding="utf-8") as f:
                json.dump(persisted_settings, f, ensure_ascii=False, indent=2)
        DEFAULT_SAVE_DIR.mkdir(parents=True, exist_ok=True)
        self.detail_log(
            "settings_saved",
            {
                "participant": self.settings.get("subject", ""),
                "status": "ok",
                "save_dir": str(DEFAULT_SAVE_DIR),
                "duration_seconds": FIXED_DURATION_SECONDS,
                "countdown_seconds": FIXED_COUNTDOWN_SECONDS,
                "baud_rate": FIXED_BAUD_RATE,
                "serial_port": self.connected_port,
            },
        )
        return self.public_settings()

    def refresh_connection_state(self) -> None:
        with self.serial_lock:
            if self.ser is not None and self.ser.is_open:
                return
            self.ser = None
            self.connected_port = ""

    def public_settings(self) -> dict[str, Any]:
        self.refresh_connection_state()
        with self.settings_lock:
            settings = dict(self.settings)
        settings.pop("webhook_url", None)
        settings.pop("webhook_token", None)
        settings["subjects"] = SUBJECTS
        settings["connected_port"] = self.connected_port
        settings["queue_count"] = self.queue_count()
        settings["remote_updated_at"] = self.remote_updated_at
        settings["app_version"] = APP_VERSION
        settings["fixed_posture_label"] = FIXED_POSTURE_LABEL
        settings["sheets_configured"] = bool(str(self.settings.get("webhook_url") or "").strip())
        settings["mock_glove"] = self.mock_glove
        settings["portable_root"] = str(PORTABLE_ROOT)
        settings["labels_csv"] = str(DEFAULT_LABELS_CSV)
        settings["plan_csv"] = str(DEFAULT_PLAN_CSV)
        settings["media_manifest_csv"] = str(DEFAULT_MEDIA_MANIFEST_CSV)
        settings["media_roots"] = [str(path) for path in self.media_roots]
        settings["flex_calibration"] = self.flex_calibration_status()
        return settings

    def load_flex_calibration(self) -> dict[str, Any]:
        calibration = default_flex_calibration()
        if FLEX_CALIBRATION_PATH.exists():
            try:
                with FLEX_CALIBRATION_PATH.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    calibration = copy_flex_calibration(loaded)
            except (OSError, json.JSONDecodeError):
                calibration = default_flex_calibration()
        return calibration

    def save_flex_calibration(self) -> None:
        with self.flex_calibration_lock:
            calibration = copy_flex_calibration(self.flex_calibration)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with FLEX_CALIBRATION_PATH.open("w", encoding="utf-8") as f:
            json.dump(calibration, f, ensure_ascii=False, indent=2)
        self.write_firmware_flex_calibration_header(calibration)

    def write_firmware_flex_calibration_header(self, calibration: dict[str, Any]) -> None:
        channels = calibration.get("channels") or {}
        if not ENABLE_FLEX_VALUE_NORMALIZATION:
            channels = {}

        def item_for(key: str) -> dict[str, Any]:
            item = channels.get(key) or {}
            raw_min = float(item.get("raw_min", FLEX_CANONICAL_MIN))
            raw_max = float(item.get("raw_max", FLEX_CANONICAL_MAX))
            if raw_max - raw_min < FLEX_CALIBRATION_MIN_SPAN:
                raw_min, raw_max = FLEX_CANONICAL_MIN, FLEX_CANONICAL_MAX
            return {
                "raw_min": raw_min,
                "raw_max": raw_max,
                "invert": bool(item.get("invert", False)),
            }

        def array_lines(prefix: str) -> list[str]:
            lines: list[str] = []
            for index in range(1, 6):
                item = item_for(f"{prefix}_F{index}")
                lines.append(
                    "  {"
                    f"{item['raw_min']:.3f}f, {item['raw_max']:.3f}f, "
                    f"{'true' if item['invert'] else 'false'}"
                    "},"
                )
            return lines

        FIRMWARE_DIR.mkdir(parents=True, exist_ok=True)
        content = "\n".join(
            [
                "#pragma once",
                "",
                "// Generated by SignAI Dataset Wizard from config/flex_calibration.json.",
                "// The same calibration table is used by both glove firmware sketches.",
                "// Default workflow keeps flex ADC values raw so training and inference use the same scale.",
                "struct FlexCalibration {",
                "  float rawMin;",
                "  float rawMax;",
                "  bool invert;",
                "};",
                "",
                "static const FlexCalibration LEFT_FLEX_CALIBRATION[5] = {",
                *array_lines("L"),
                "};",
                "",
                "static const FlexCalibration RIGHT_FLEX_CALIBRATION[5] = {",
                *array_lines("R"),
                "};",
                "",
            ]
        )
        with FIRMWARE_FLEX_CALIBRATION_HEADER.open("w", encoding="utf-8") as f:
            f.write(content)

    def flex_calibration_status(self) -> dict[str, Any]:
        with self.flex_calibration_lock:
            calibration = copy_flex_calibration(self.flex_calibration)
        return calibration_channel_summary(calibration)

    def apply_flex_calibration_to_row(self, row: list[float]) -> list[float]:
        if len(row) < 30:
            return row
        with self.flex_calibration_lock:
            calibration = copy_flex_calibration(self.flex_calibration)
        if not ENABLE_FLEX_VALUE_NORMALIZATION:
            return list(row)
        if not bool(calibration.get("enabled", True)):
            return list(row)
        channels = calibration.get("channels") or {}
        out = list(row)
        target_min = float(calibration.get("target_min", FLEX_CANONICAL_MIN))
        target_max = float(calibration.get("target_max", FLEX_CANONICAL_MAX))
        min_span = float(calibration.get("min_span", FLEX_CALIBRATION_MIN_SPAN))
        for col in FLEX_COLS:
            key = HEADER[col]
            item = channels.get(key) or {}
            raw_min = float(item.get("raw_min", 0.0))
            raw_max = float(item.get("raw_max", 0.0))
            span = float(item.get("span") or (raw_max - raw_min))
            if span < min_span:
                continue
            ratio = (float(row[col]) - raw_min) / span
            ratio = 1.0 - ratio if bool(item.get("invert", False)) else ratio
            out[col] = round(clamp(target_min + clamp(ratio, 0.0, 1.0) * (target_max - target_min), target_min, target_max), 3)
        return out

    def apply_flex_calibration_to_rows(self, rows: list[list[float]]) -> list[list[float]]:
        return [self.apply_flex_calibration_to_row(row) for row in rows]

    def update_flex_calibration_from_rows(self, rows: list[list[float]], source: str) -> dict[str, Any]:
        valid_rows = [row for row in rows if len(row) >= 30]
        if not valid_rows:
            return self.flex_calibration_status()

        with self.flex_calibration_lock:
            calibration = copy_flex_calibration(self.flex_calibration)
            channels = dict(calibration.get("channels") or {})
            for col in FLEX_COLS:
                key = HEADER[col]
                values = [float(row[col]) for row in valid_rows]
                raw_min = min(values)
                raw_max = max(values)
                span = raw_max - raw_min
                if span < FLEX_CALIBRATION_MIN_SPAN:
                    continue
                previous = dict(channels.get(key) or {})
                previous_span = float(previous.get("span") or 0.0)
                degraded_from_previous = (
                    previous_span >= FLEX_CALIBRATION_TRUSTED_MIN_SPAN
                    and span < FLEX_CALIBRATION_TRUSTED_MIN_SPAN
                    and span < previous_span * FLEX_CALIBRATION_DEGRADE_RATIO
                )
                if degraded_from_previous:
                    continue
                channels[key] = {
                    "raw_min": round(raw_min, 3),
                    "raw_max": round(raw_max, 3),
                    "span": round(span, 3),
                    "invert": bool(previous.get("invert", False)),
                }
            calibration.update(
                {
                    "version": FLEX_CALIBRATION_VERSION,
                    "enabled": bool(ENABLE_FLEX_VALUE_NORMALIZATION),
                    "source": source if ENABLE_FLEX_VALUE_NORMALIZATION else f"{source}_diagnostic_only",
                    "updated_at": now_text(),
                    "target_min": FLEX_CANONICAL_MIN,
                    "target_max": FLEX_CANONICAL_MAX,
                    "min_span": FLEX_CALIBRATION_MIN_SPAN,
                    "channels": channels,
                }
            )
            self.flex_calibration = calibration
        self.save_flex_calibration()
        status = self.flex_calibration_status()
        self.detail_log(
            "flex_calibration_updated",
            {
                "status": "ok" if status["ready"] else "warning",
                "quality_ok": status["ready"],
                "quality_issues": f"ready={status['ready_count']}/{status['total_count']}",
                "details_json": json.dumps(status, ensure_ascii=False),
                "note": f"source={source}",
            },
        )
        return status

    def save_dir(self) -> Path:
        return DEFAULT_SAVE_DIR

    def progress_queue_path(self) -> Path:
        return self.save_dir() / "progress_queue.ndjson"

    def detail_log_dir(self) -> Path:
        return self.save_dir() / "logs"

    def detail_log_path(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d")
        return self.detail_log_dir() / f"detail_log_{stamp}_{self.machine_id}.ndjson"

    def detail_log_queue_path(self) -> Path:
        return self.detail_log_dir() / "detail_log_upload_queue.ndjson"

    def line_count(self, path: Path) -> int:
        if not path.exists():
            return 0
        try:
            with path.open("r", encoding="utf-8") as f:
                return sum(1 for line in f if line.strip())
        except OSError:
            return 0

    def queue_count(self) -> int:
        return self.line_count(self.progress_queue_path()) + self.line_count(self.detail_log_queue_path())

    def queue_status(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        queue_paths = [
            ("progress", self.progress_queue_path(), self.progress_lock),
            ("log", self.detail_log_queue_path(), self.detail_log_lock),
        ]
        for kind, path, lock in queue_paths:
            if not path.exists():
                continue
            with lock:
                lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    items.append(
                        {
                            "index": f"{kind}-{index}",
                            "timestamp": "",
                            "event": "invalid_queue_line",
                            "label": "",
                            "status": "error",
                            "file_name": "",
                            "note": line[:160],
                        }
                    )
                    continue
                items.append(
                    {
                        "index": f"{kind}-{index}",
                        "timestamp": payload.get("timestamp", ""),
                        "event": payload.get("event", ""),
                        "participant": payload.get("participant", ""),
                        "label": payload.get("label", ""),
                        "status": payload.get("status", ""),
                        "file_name": payload.get("file_name", ""),
                        "rows": payload.get("rows", ""),
                        "note": payload.get("note") or payload.get("action", ""),
                    }
                )
        return {"ok": True, "queue_count": len(items), "items": items[-80:]}

    def serial_port_score(self, port: Any) -> int:
        text = " ".join([
            str(getattr(port, "device", "") or ""),
            str(getattr(port, "description", "") or ""),
            str(getattr(port, "manufacturer", "") or ""),
            str(getattr(port, "hwid", "") or ""),
        ]).lower()
        if "bluetooth" in text or "debug-console" in text:
            return -100
        score = 0
        for token in ["vid:pid=239a:811b", "vid_239a&pid_811b"]:
            if token in text:
                score += 60
        for token in ["vid:pid=303a:1001", "vid_303a&pid_1001"]:
            if token in text:
                score += 55
        for token in ["usbmodem", "usbserial", "cu.usb", "tty.usb", "com"]:
            if token in text:
                score += 20
        for token in ["adafruit", "feather esp32-s3", "esp32-s3", "esp32s3"]:
            if token in text:
                score += 20
        for token in ["arduino", "esp32", "cp210", "ch340", "wch", "silicon labs", "usb serial"]:
            if token in text:
                score += 10
        return score

    def read_numeric_rows_from_serial(self, ser: Any, duration_seconds: float, min_rows: int = 1) -> list[list[float]]:
        rows: list[list[float]] = []
        deadline = time.time() + max(0.1, duration_seconds)
        while time.time() < deadline and len(rows) < min_rows:
            line = ser.readline().decode(errors="ignore").strip()
            if not line:
                continue
            row = parse_numeric_row(line.split(","))
            if row is not None:
                rows.append(row)
        return rows

    def reset_serial_input_safely(self, ser: Any, context: str, port: str = "") -> bool:
        try:
            ser.reset_input_buffer()
            return True
        except (OSError, serial.SerialException, AttributeError) as exc:
            self.detail_log(
                "serial_reset_warning",
                {"status": "warning", "port": port or self.connected_port, "note": f"{context}: {exc}"},
                level="warning",
                upload=False,
            )
            return False

    def probe_serial_port(self, port: str) -> bool:
        try:
            ser = open_glove_serial(port, FIXED_BAUD_RATE, timeout=0.1)
        except (OSError, serial.SerialException) as exc:
            self.detail_log(
                "serial_probe",
                {"status": "error", "port": port, "rows": 0, "note": str(exc)},
                level="warning",
                upload=False,
            )
            return False
        try:
            time.sleep(SERIAL_CONNECT_SETTLE_SECONDS)
            self.reset_serial_input_safely(ser, "serial_probe_start", port)
            rows = self.read_numeric_rows_from_serial(ser, SERIAL_PROBE_SECONDS, SERIAL_PROBE_MIN_ROWS)
            ok = len(rows) >= SERIAL_PROBE_MIN_ROWS
            self.detail_log(
                "serial_probe",
                {
                    "status": "ok" if ok else "no_data",
                    "port": port,
                    "rows": len(rows),
                    "note": "30-column stream detected" if ok else "no valid 30-column frames",
                },
                level="info" if ok else "warning",
                upload=False,
            )
            return ok
        except (OSError, serial.SerialException) as exc:
            self.detail_log(
                "serial_probe",
                {"status": "error", "port": port, "rows": 0, "note": str(exc)},
                level="warning",
                upload=False,
            )
            return False
        finally:
            close_glove_serial(ser)

    def auto_select_port(self) -> str:
        if self.mock_glove:
            return "MOCK_GLOVE"
        ports = list(serial.tools.list_ports.comports())
        scored = sorted(
            ((self.serial_port_score(port), port.device) for port in ports),
            key=lambda item: (item[0], item[1]),
            reverse=True,
        )
        for score, device in scored:
            if score > 0 and self.probe_serial_port(device):
                return device
        return ""

    def ensure_connected(self) -> bool:
        with self.serial_lock:
            if self.ser is not None and self.ser.is_open:
                return True
            if self.mock_glove:
                self.ser = MockSerial()
                self.connected_port = "MOCK_GLOVE"
                self.detail_log("serial_connected", {"status": "ok", "port": "MOCK_GLOVE", "note": "mock glove connected"})
                return True
        port = self.auto_select_port()
        if not port:
            return False
        try:
            self.connect(port, FIXED_BAUD_RATE)
            return True
        except serial.SerialException:
            return False

    def ensure_streaming_connection(self) -> bool:
        if self.mock_glove:
            return self.ensure_connected()

        with self.serial_lock:
            if self.ser is not None and self.ser.is_open:
                try:
                    self.reset_serial_input_safely(self.ser, "serial_stream_probe_start")
                    rows = self.read_numeric_rows_from_serial(
                        self.ser,
                        SERIAL_PROBE_SECONDS,
                        SERIAL_PROBE_MIN_ROWS,
                    )
                    if len(rows) >= SERIAL_PROBE_MIN_ROWS:
                        self.reset_serial_input_safely(self.ser, "serial_stream_probe_end")
                        return True
                    stale_port = self.connected_port
                    close_glove_serial(self.ser)
                    self.ser = None
                    self.connected_port = ""
                    self.detail_log(
                        "serial_stream_missing",
                        {
                            "status": "warning",
                            "port": stale_port,
                            "rows": len(rows),
                            "note": "connected port did not emit valid 30-column frames",
                        },
                        level="warning",
                    )
                except (OSError, serial.SerialException) as exc:
                    stale_port = self.connected_port
                    close_glove_serial(self.ser)
                    self.ser = None
                    self.connected_port = ""
                    self.detail_log(
                        "serial_stream_error",
                        {"status": "error", "port": stale_port, "note": str(exc)},
                        level="warning",
                    )
        return self.ensure_connected()

    def list_ports(self) -> list[dict[str, str]]:
        ports = []
        for port in serial.tools.list_ports.comports():
            ports.append(
                {
                    "device": port.device,
                    "description": port.description or "",
                    "manufacturer": port.manufacturer or "",
                }
            )
        return ports

    def detailed_ports(self) -> list[dict[str, Any]]:
        ports = []
        for port in serial.tools.list_ports.comports():
            score = self.serial_port_score(port)
            pid = getattr(port, "pid", None)
            role = "unknown"
            if score < 0:
                role = "ignore_bluetooth"
            elif getattr(port, "vid", None) == 0x303A and pid == 0x1001:
                role = "esp32s3_usb_serial_jtag"
            elif pid in {0x811C, 0x011B, 0x1001}:
                role = "bootloader"
            elif pid == 0x811B:
                role = "app_serial"
            elif getattr(port, "vid", None) == 0x1A86 and pid == 0x55D4:
                role = "left_debug"
            elif score > 0:
                role = "usb_serial"
            ports.append(
                {
                    "device": str(getattr(port, "device", "") or ""),
                    "description": str(getattr(port, "description", "") or ""),
                    "manufacturer": str(getattr(port, "manufacturer", "") or ""),
                    "hwid": str(getattr(port, "hwid", "") or ""),
                    "vid": f"{getattr(port, 'vid', 0):04X}" if getattr(port, "vid", None) is not None else "",
                    "pid": f"{pid:04X}" if pid is not None else "",
                    "score": score,
                    "role": role,
                }
            )
        return sorted(ports, key=lambda item: (int(item["score"]), str(item["device"])), reverse=True)

    def diagnose_glove(self, port: str = "", seconds: float = SERIAL_PROBE_SECONDS) -> dict[str, Any]:
        ports = self.detailed_ports()
        selected = port or next((item["device"] for item in ports if int(item["score"]) > 0), "")
        result: dict[str, Any] = {
            "port": selected,
            "opened": False,
            "status": "no_port" if not selected else "not_started",
            "error": "" if selected else "장갑으로 보이는 USB 시리얼 포트가 없습니다.",
            "valid_rows": 0,
            "invalid_lines": 0,
            "empty_reads": 0,
            "first_valid": "",
            "first_invalid": "",
            "left_flex_ranges": {},
            "right_flex_ranges": {},
            "seconds": 0.0,
        }
        if not selected:
            return {"ok": True, "ports": ports, "selected_port": "", "stream": result, "hint": "오른손 장갑 USB를 다시 연결하세요."}
        if not self.serial_lock.acquire(blocking=False):
            result["status"] = "busy"
            result["error"] = "장갑 통신을 사용 중입니다."
            return {"ok": True, "ports": ports, "selected_port": selected, "stream": result, "hint": "녹화나 점검이 끝난 뒤 다시 진단하세요."}

        ser: Any = None
        close_after = True
        valid_rows: list[list[float]] = []
        invalid_lines: list[str] = []
        empty_reads = 0
        started = time.time()
        try:
            if self.ser is not None and self.ser.is_open and self.connected_port == selected:
                close_glove_serial(self.ser)
                self.ser = None
                self.connected_port = ""
                ser = open_glove_serial(selected, FIXED_BAUD_RATE, timeout=0.2)
                self.ser = ser
                self.connected_port = selected
                close_after = False
            else:
                ser = open_glove_serial(selected, FIXED_BAUD_RATE, timeout=0.2)
            result["opened"] = True
            time.sleep(SERIAL_CONNECT_SETTLE_SECONDS)
            self.reset_serial_input_safely(ser, "glove_diagnose_start", selected)
            started = time.time()
            while time.time() - started < max(0.5, seconds):
                raw = ser.readline()
                if not raw:
                    empty_reads += 1
                    continue
                line = raw.decode(errors="ignore").strip()
                if not line:
                    empty_reads += 1
                    continue
                row = parse_numeric_row(line.split(","))
                if row is None:
                    if len(invalid_lines) < 5:
                        invalid_lines.append(line)
                    continue
                valid_rows.append(row)
        except Exception as exc:  # noqa: BLE001 - diagnostic boundary.
            result.update(
                {
                    "status": "read_failed" if result["opened"] else "open_failed",
                    "error": str(exc),
                    "valid_rows": len(valid_rows),
                    "invalid_lines": len(invalid_lines),
                    "empty_reads": empty_reads,
                    "first_valid": ",".join(f"{value:.3f}" for value in valid_rows[0]) if valid_rows else "",
                    "first_invalid": invalid_lines[0] if invalid_lines else "",
                    "seconds": round(time.time() - started, 2),
                }
            )
        finally:
            if close_after:
                close_glove_serial(ser)
            self.serial_lock.release()

        if result["status"] not in {"open_failed", "read_failed"}:
            left_flex_ranges: dict[str, float] = {}
            for name, col in zip(["L_F1", "L_F2", "L_F3", "L_F4", "L_F5"], LEFT_FLEX_COLS):
                values = [row[col] for row in valid_rows]
                if values:
                    left_flex_ranges[name] = round(max(values) - min(values), 3)
            right_flex_ranges: dict[str, float] = {}
            for name, col in zip(["R_F1", "R_F2", "R_F3", "R_F4", "R_F5"], RIGHT_FLEX_COLS):
                values = [row[col] for row in valid_rows]
                if values:
                    right_flex_ranges[name] = round(max(values) - min(values), 3)
            result.update(
                {
                    "status": "ok" if valid_rows else ("invalid_stream" if invalid_lines else "no_stream"),
                    "valid_rows": len(valid_rows),
                    "invalid_lines": len(invalid_lines),
                    "empty_reads": empty_reads,
                    "first_valid": ",".join(f"{value:.3f}" for value in valid_rows[0]) if valid_rows else "",
                    "first_invalid": invalid_lines[0] if invalid_lines else "",
                    "left_flex_ranges": left_flex_ranges,
                    "right_flex_ranges": right_flex_ranges,
                    "seconds": round(time.time() - started, 2),
                }
            )
        selected_role = next((item.get("role", "") for item in ports if item.get("device") == selected), "")
        hints = {
            "ok": "30열 장갑 데이터가 들어옵니다. 장갑 점검을 진행하세요.",
            "open_failed": serial_recovery_hint(selected),
            "read_failed": serial_recovery_hint(selected),
            "no_stream": f"{selected}는 열렸지만 30열 데이터가 없습니다. Recover_Right_Glove.bat으로 right_glove 펌웨어를 다시 올리세요.",
            "invalid_stream": "포트에서 텍스트는 오지만 30개 숫자 CSV가 아닙니다. 오른손 펌웨어 출력 형식을 확인하세요.",
            "busy": "녹화나 점검이 끝난 뒤 다시 진단하세요.",
            "no_port": "오른손 장갑 USB를 다시 연결하세요.",
        }
        if selected_role == "left_debug" and result["status"] in {"no_stream", "invalid_stream"}:
            hints[str(result["status"])] = (
                f"{selected}는 왼손 디버그 포트입니다. 수집 앱에는 오른손 통합 스트림 포트"
                " (VID_239A PID_811B)가 필요합니다. 오른손 RESET을 누르거나 USB를 다시 연결하고,"
                " 필요하면 Quick_Glove_Recovery.bat을 실행하세요."
            )
        return {"ok": True, "ports": ports, "selected_port": selected, "stream": result, "hint": hints.get(str(result["status"]), "")}

    def connect(self, port: str, baud_rate: int) -> dict[str, Any]:
        port = str(port or "").strip()
        if not port and not self.mock_glove:
            port = self.auto_select_port()
        if not port:
            raise RuntimeError("장갑으로 보이는 USB 시리얼 포트를 찾지 못했습니다. 오른손 장갑 USB를 다시 연결하세요.")
        with self.serial_lock:
            if self.ser is not None and self.ser.is_open:
                close_glove_serial(self.ser)
            self.ser = None
            self.connected_port = ""
            if self.mock_glove or port == "MOCK_GLOVE":
                self.mock_glove = True
                self.ser = MockSerial()
                self.connected_port = "MOCK_GLOVE"
                self.detail_log("serial_connected", {"status": "ok", "port": "MOCK_GLOVE", "note": "mock glove connected"})
                return {"ok": True, "connected_port": "MOCK_GLOVE", "baud_rate": FIXED_BAUD_RATE}
            try:
                self.ser = open_glove_serial(port, FIXED_BAUD_RATE, timeout=0.1)
            except (OSError, serial.SerialException) as exc:
                self.ser = None
                self.connected_port = ""
                raise RuntimeError(f"{serial_recovery_hint(port)} 원인: {exc}") from exc
            time.sleep(SERIAL_CONNECT_SETTLE_SECONDS)
            self.reset_serial_input_safely(self.ser, "serial_connect_probe_start", port)
            rows = self.read_numeric_rows_from_serial(self.ser, SERIAL_PROBE_SECONDS, SERIAL_PROBE_MIN_ROWS)
            if len(rows) < SERIAL_PROBE_MIN_ROWS:
                close_glove_serial(self.ser)
                self.ser = None
                self.connected_port = ""
                raise RuntimeError(
                    f"{port}는 열렸지만 30열 장갑 데이터가 들어오지 않습니다. "
                    f"{serial_recovery_hint(port)}"
                )
            self.reset_serial_input_safely(self.ser, "serial_connect_probe_end", port)
            self.connected_port = port
            self.detail_log("serial_connected", {"status": "ok", "port": port, "baud_rate": FIXED_BAUD_RATE})
        return {"ok": True, "connected_port": port, "baud_rate": FIXED_BAUD_RATE}

    def disconnect(self) -> dict[str, Any]:
        with self.serial_lock:
            if self.ser is not None and self.ser.is_open:
                close_glove_serial(self.ser)
            self.ser = None
            self.connected_port = ""
        self.detail_log("serial_disconnected", {"status": "ok"})
        return {"ok": True}

    def empty_glove_check_status(self, state: str) -> dict[str, Any]:
        return {
            "id": "",
            "state": state,
            "ok": True,
            "check_ok": False,
            "done": state in {"passed", "cancelled", "failed", "error"},
            "cancelled": state == "cancelled",
            "row_count": 0,
            "hz": 0.0,
            "elapsed_seconds": 0.0,
            "flex_pass_count": 0,
            "required_flex_count": len(GLOVE_CHECK_REQUIRED_FLEX_COLS),
            "optional_flex_keys": [HEADER[col] for col in GLOVE_CHECK_OPTIONAL_FLEX_COLS],
            "flex_ranges": {HEADER[col]: 0.0 for col in ALL_FLEX_COLS},
            "battery": {},
            "sensor_snapshot": empty_sensor_snapshot(),
            "flex_calibration": self.flex_calibration_status(),
            "message": "장갑 점검 대기",
        }

    def live_glove_status(self) -> dict[str, Any]:
        with self.glove_check_lock:
            status = dict(self.glove_check_status)
            status["flex_ranges"] = dict(status.get("flex_ranges") or {})
            status["battery"] = dict(status.get("battery") or {})
            status["sensor_snapshot"] = copy_sensor_snapshot(status.get("sensor_snapshot"))
            status["flex_calibration"] = dict(status.get("flex_calibration") or self.flex_calibration_status())
        return status

    def update_live_glove_status(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self.glove_check_lock:
            status = dict(self.glove_check_status)
            status.update(updates)
            if "flex_ranges" in status:
                status["flex_ranges"] = dict(status["flex_ranges"])
            if "battery" in status:
                status["battery"] = dict(status["battery"])
            if "sensor_snapshot" in status:
                status["sensor_snapshot"] = copy_sensor_snapshot(status["sensor_snapshot"])
            status["flex_calibration"] = dict(status.get("flex_calibration") or self.flex_calibration_status())
            self.glove_check_status = status
            return dict(status)

    def start_live_glove_check(self, subject: str = "") -> dict[str, Any]:
        subject = str(subject or self.settings.get("subject") or "").strip()
        if not subject:
            raise ValueError("장갑 점검 전 수집자를 선택해야 합니다.")
        if subject not in SUBJECTS:
            raise ValueError("목록에 있는 수집자를 선택해야 합니다.")
        with self.settings_lock:
            self.settings["subject"] = subject

        with self.glove_check_lock:
            if self.glove_check_status.get("state") == "checking":
                status = dict(self.glove_check_status)
                status["flex_ranges"] = dict(status.get("flex_ranges") or {})
                status["battery"] = dict(status.get("battery") or {})
                status["sensor_snapshot"] = copy_sensor_snapshot(status.get("sensor_snapshot"))
                status["flex_calibration"] = dict(status.get("flex_calibration") or self.flex_calibration_status())
                return status

        previous_thread = self.glove_check_thread
        if previous_thread is not None and previous_thread.is_alive():
            self.glove_check_cancel.set()
            previous_thread.join(timeout=0.5)
            if previous_thread.is_alive():
                raise RuntimeError("이전 장갑 점검을 정리 중입니다. 1초 뒤 다시 점검하세요.")

        self.ensure_streaming_connection()
        if self.ser is None or not self.ser.is_open:
            raise RuntimeError("장갑 시리얼 포트를 자동으로 찾지 못했습니다. 장갑 USB를 연결한 뒤 잠시 기다려주세요.")
        self.detail_log(
            "glove_check_started",
            {"participant": subject, "status": "started", "port": self.connected_port},
        )

        with self.glove_check_lock:
            if self.glove_check_status.get("state") == "checking":
                status = dict(self.glove_check_status)
                status["flex_ranges"] = dict(status.get("flex_ranges") or {})
                status["battery"] = dict(status.get("battery") or {})
                status["sensor_snapshot"] = copy_sensor_snapshot(status.get("sensor_snapshot"))
                status["flex_calibration"] = dict(status.get("flex_calibration") or self.flex_calibration_status())
                return status
            job_id = uuid.uuid4().hex
            self.glove_check_cancel.clear()
            self.glove_check_status = {
                **self.empty_glove_check_status("checking"),
                "id": job_id,
                "message": "손가락을 하나씩 굽혔다 펴세요.",
            }
        thread = threading.Thread(target=self._live_glove_check_worker, args=(job_id,), daemon=True)
        self.glove_check_thread = thread
        thread.start()
        return self.live_glove_status()

    def cancel_live_glove_check(self) -> dict[str, Any]:
        self.glove_check_cancel.set()
        status = self.live_glove_status()
        if status.get("state") == "checking":
            return self.update_live_glove_status(
                {
                    "state": "cancelled",
                    "done": True,
                    "ok": True,
                    "check_ok": False,
                    "cancelled": True,
                    "message": "장갑 점검을 취소했습니다.",
                }
            )
        return status

    def _live_glove_check_worker(self, job_id: str) -> None:
        acquired = self.serial_lock.acquire(blocking=False)
        if not acquired:
            self.update_live_glove_status(
                {
                    "id": job_id,
                    "state": "error",
                    "done": True,
                    "ok": True,
                    "check_ok": False,
                    "message": "장갑 통신을 사용 중입니다.",
                }
            )
            return
        raw_rows: list[list[float]] = []
        rows: list[list[float]] = []
        start = time.time()
        invalid_lines = 0
        try:
            if self.ser is None or not self.ser.is_open:
                self.update_live_glove_status(
                    {
                        "id": job_id,
                        "state": "error",
                        "done": True,
                        "ok": True,
                        "check_ok": False,
                        "message": "시리얼 포트가 연결되지 않았습니다.",
                    }
                )
                return
            self.reset_serial_input_safely(self.ser, "live_glove_check_start")
            while not self.glove_check_cancel.is_set():
                line = self.ser.readline().decode(errors="ignore").strip()
                if line:
                    row = parse_numeric_row(line.split(","))
                    if row is not None:
                        raw_rows.append(row)
                        rows.append(self.apply_flex_calibration_to_row(row))
                    else:
                        invalid_lines += 1
                elapsed = max(0.1, time.time() - start)
                if not raw_rows and elapsed >= SERIAL_NO_ROWS_TIMEOUT_SECONDS:
                    message = (
                        f"{self.connected_port or 'serial'}에서 30열 장갑 데이터가 들어오지 않습니다. "
                        f"{serial_recovery_hint(self.connected_port or 'serial')}"
                    )
                    self.update_live_glove_status(
                        {
                            "id": job_id,
                            "state": "error",
                            "done": True,
                            "ok": True,
                            "check_ok": False,
                            "cancelled": False,
                            "elapsed_seconds": round(elapsed, 1),
                            "message": message,
                        }
                    )
                    self.detail_log(
                        "glove_check_no_serial_rows",
                        {
                            "participant": self.settings.get("subject", ""),
                            "status": "error",
                            "port": self.connected_port,
                            "rows": 0,
                            "quality_issues": f"invalid_lines={invalid_lines}",
                            "note": message,
                        },
                        level="error",
                    )
                    return
                summary = summarize_glove_rows(rows, elapsed)
                all_fingers_ok = summary["flex_pass_count"] >= len(GLOVE_CHECK_REQUIRED_FLEX_COLS)
                ready_to_pass = all_fingers_ok and elapsed >= GLOVE_CHECK_SECONDS
                status = {
                    **summary,
                    "id": job_id,
                    "state": "passed" if ready_to_pass else "checking",
                    "done": ready_to_pass,
                    "ok": True,
                    "check_ok": ready_to_pass,
                    "cancelled": False,
                    "elapsed_seconds": round(elapsed, 1),
                    "message": "양손 유효 손가락 움직임 확인" if ready_to_pass else "양손 유효 손가락을 하나씩 굽혔다 펴세요.",
                }
                self.update_live_glove_status(status)
                if ready_to_pass:
                    calibration_status = self.update_flex_calibration_from_rows(raw_rows, "glove_check")
                    rows = self.apply_flex_calibration_to_rows(raw_rows)
                    summary = summarize_glove_rows(rows, elapsed)
                    status.update(summary)
                    status["flex_calibration"] = calibration_status
                    self.update_live_glove_status(status)
                    self.last_glove_check = {**status, "checked_at": now_text()}
                    self.post_progress(
                        "glove_check",
                        {
                            "status": "ok",
                            "rows": status["row_count"],
                            "device_hz": status["hz"],
                            "quality_ok": True,
                            "quality_issues": f"flex_pass={status['flex_pass_count']}",
                            "note": status["message"],
                        },
                    )
                    self.detail_log(
                        "glove_check_passed",
                        {
                            "participant": self.settings.get("subject", ""),
                            "status": "ok",
                            "rows": status["row_count"],
                            "device_hz": status["hz"],
                            "quality_ok": True,
                            "quality_issues": f"flex_pass={status['flex_pass_count']}",
                            "flex_ranges": status.get("flex_ranges", {}),
                            "battery": status.get("battery", {}),
                            "flex_calibration": status.get("flex_calibration", {}),
                            "note": status["message"],
                        },
                    )
                    return
                if elapsed >= GLOVE_CHECK_MAX_SECONDS:
                    required_flex_keys = {HEADER[col] for col in GLOVE_CHECK_REQUIRED_FLEX_COLS}
                    missing = [
                        key
                        for key, channel_range in status.get("flex_ranges", {}).items()
                        if key in required_flex_keys and float(channel_range or 0.0) < FLEX_PASS_RANGE
                    ]
                    missing_text = ", ".join(missing) if missing else "일부 flex 센서"
                    message = (
                        f"{GLOVE_CHECK_MAX_SECONDS:.0f}초 동안 양손 유효 손가락 움직임이 확인되지 않았습니다. "
                        f"변화량 {FLEX_PASS_RANGE:.0f} 미만: {missing_text}. "
                        "센서선, 커넥터, 착용 상태를 확인한 뒤 다시 점검하세요."
                    )
                    status.update(
                        {
                            "state": "failed",
                            "done": True,
                            "check_ok": False,
                            "cancelled": False,
                            "message": message,
                        }
                    )
                    self.update_live_glove_status(status)
                    self.detail_log(
                        "glove_check_timeout",
                        {
                            "participant": self.settings.get("subject", ""),
                            "status": "failed",
                            "rows": status["row_count"],
                            "device_hz": status["hz"],
                            "quality_issues": f"missing_flex={','.join(missing)}",
                            "flex_ranges": status.get("flex_ranges", {}),
                            "battery": status.get("battery", {}),
                            "note": message,
                        },
                        level="warning",
                    )
                    return
            elapsed = max(0.1, time.time() - start)
            summary = summarize_glove_rows(rows, elapsed)
            self.update_live_glove_status(
                {
                    **summary,
                    "id": job_id,
                    "state": "cancelled",
                    "done": True,
                    "ok": True,
                    "check_ok": False,
                    "cancelled": True,
                    "elapsed_seconds": round(elapsed, 1),
                    "message": "장갑 점검을 취소했습니다.",
                }
            )
            self.detail_log(
                "glove_check_cancelled",
                {
                    "participant": self.settings.get("subject", ""),
                    "status": "cancelled",
                    "rows": summary["row_count"],
                    "device_hz": summary["hz"],
                    "quality_issues": f"flex_pass={summary['flex_pass_count']}",
                    "flex_ranges": summary.get("flex_ranges", {}),
                    "battery": summary.get("battery", {}),
                },
                level="warning",
            )
        except Exception as exc:  # noqa: BLE001 - background worker must keep UI alive.
            self.update_live_glove_status(
                {
                    "id": job_id,
                    "state": "error",
                    "done": True,
                    "ok": True,
                    "check_ok": False,
                    "cancelled": False,
                    "message": str(exc),
                }
            )
            self.detail_log(
                "glove_check_error",
                {"participant": self.settings.get("subject", ""), "status": "error", "note": str(exc)},
                level="error",
            )
        finally:
            self.serial_lock.release()

    def run_glove_check(self, duration_seconds: float, subject: str = "") -> dict[str, Any]:
        subject = str(subject or self.settings.get("subject") or "").strip()
        if not subject:
            raise ValueError("장갑 점검 전 수집자를 선택해야 합니다.")
        if subject not in SUBJECTS:
            raise ValueError("목록에 있는 수집자를 선택해야 합니다.")
        self.ensure_streaming_connection()
        if self.ser is None or not self.ser.is_open:
            raise RuntimeError("장갑 시리얼 포트를 자동으로 찾지 못했습니다. 장갑 USB를 연결한 뒤 잠시 기다려주세요.")
        if not self.serial_lock.acquire(blocking=False):
            raise RuntimeError("장갑 통신을 사용 중입니다.")
        raw_rows: list[list[float]] = []
        rows: list[list[float]] = []
        try:
            self.reset_serial_input_safely(self.ser, "manual_glove_check_start")
            start = time.time()
            while time.time() - start < duration_seconds:
                line = self.ser.readline().decode(errors="ignore").strip()
                if not line:
                    continue
                row = parse_numeric_row(line.split(","))
                if row is not None:
                    raw_rows.append(row)
                    rows.append(self.apply_flex_calibration_to_row(row))
        finally:
            self.serial_lock.release()

        if not raw_rows:
            raise RuntimeError(
                f"{self.connected_port or 'serial'}에서 30열 장갑 데이터가 들어오지 않습니다. "
                f"{serial_recovery_hint(self.connected_port or 'serial')}"
            )

        result = summarize_glove_rows(rows, duration_seconds)
        if result["flex_pass_count"] >= len(GLOVE_CHECK_REQUIRED_FLEX_COLS):
            calibration_status = self.update_flex_calibration_from_rows(raw_rows, "manual_glove_check")
            rows = self.apply_flex_calibration_to_rows(raw_rows)
            result = summarize_glove_rows(rows, duration_seconds)
            result["flex_calibration"] = calibration_status
        else:
            result["flex_calibration"] = self.flex_calibration_status()
        self.last_glove_check = {**result, "checked_at": now_text()}
        self.post_progress(
            "glove_check",
            {
                "status": "ok" if result["ok"] else "warning",
                "rows": result["row_count"],
                "device_hz": result["hz"],
                "quality_ok": result["ok"],
                "quality_issues": f"flex_pass={result['flex_pass_count']}",
                "note": result["message"],
            },
        )
        return self.last_glove_check

    def load_media_manifest(self, path: Path) -> dict[str, list[Path]]:
        manifest: dict[str, list[Path]] = {}
        for row in read_csv_rows(path):
            label = (row.get("label") or "").strip()
            rel_path = (row.get("path") or "").strip()
            file_name = (row.get("file_name") or row.get("filename") or "").strip()
            if not label or (not rel_path and not file_name):
                continue
            candidates: list[Path]
            if rel_path:
                candidates = [
                    (PORTABLE_ROOT / rel_path).resolve(),
                    (BUNDLE_ROOT / rel_path).resolve(),
                ]
            else:
                candidates = [(media_root / file_name).resolve() for media_root in self.media_roots]
            for media_path in candidates:
                if media_path.exists():
                    manifest.setdefault(label, []).append(media_path)
                    break
        return manifest

    def add_dictionary_media(
        self,
        index: dict[str, list[Path]],
        labels: list[str],
        media_path: Path,
    ) -> None:
        if not media_path.exists() or media_path.suffix.lower() not in MEDIA_EXTENSIONS:
            return
        for label in labels:
            for term in self.expand_media_terms(label):
                if term.isdecimal():
                    continue
                paths = index.setdefault(term, [])
                if media_path not in paths:
                    paths.append(media_path)

    def add_media_file_index_term(
        self,
        index: dict[str, list[Path]],
        term: str,
        media_path: Path,
    ) -> None:
        term = SPACE_RE.sub(" ", str(term or "")).strip()
        if not term or term.isdecimal():
            return
        paths = index.setdefault(term, [])
        if media_path not in paths:
            paths.append(media_path)

    def build_media_file_index(self) -> dict[str, list[Path]]:
        index: dict[str, list[Path]] = {}
        for root in self.media_roots:
            if not root.exists():
                continue
            try:
                candidates = root.rglob("*")
            except OSError:
                continue
            for media_path in candidates:
                if not media_path.is_file() or media_path.suffix.lower() not in MEDIA_EXTENSIONS:
                    continue
                stem = media_path.stem
                self.add_media_file_index_term(index, stem, media_path)
                if "_" in stem:
                    self.add_media_file_index_term(index, stem.rsplit("_", 1)[-1], media_path)
        return index

    def media_file_index_lookup(self, terms: list[str]) -> list[Path]:
        if self.media_file_index is None:
            self.media_file_index = self.build_media_file_index()
        matches: list[Path] = []
        seen: set[Path] = set()
        for term in terms:
            for path in self.media_file_index.get(term, []):
                if path in seen:
                    continue
                seen.add(path)
                matches.append(path)
                break
            if matches:
                break
        return matches

    def load_dictionary_media(self, paths: list[Path]) -> dict[str, list[Path]]:
        index: dict[str, list[Path]] = {}
        for path in unique_existing_paths(paths):
            for row in read_csv_rows(path):
                media_value = (
                    row.get("video_path")
                    or row.get("로컬영상경로")
                    or row.get("saved_file_name")
                    or row.get("파일명")
                    or ""
                ).strip()
                if not media_value:
                    continue
                media_path = self.resolve_dictionary_media_path(path, media_value)
                if media_path is None:
                    continue
                labels = [
                    row.get("representative_label", ""),
                    row.get("aliases_raw", ""),
                    row.get("대표라벨", ""),
                    row.get("별칭목록", ""),
                ]
                self.add_dictionary_media(index, labels, media_path)
        return index

    def resolve_dictionary_media_path(self, metadata_path: Path, media_value: str) -> Path | None:
        media_path = Path(media_value)
        candidates: list[Path] = []
        if media_path.is_absolute():
            candidates.append(media_path)
        else:
            candidates.append((metadata_path.parent / media_path).resolve())
        candidates.extend((media_root / media_path.name).resolve() for media_root in self.media_roots)
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    def dictionary_media_index(self) -> dict[str, list[Path]]:
        if self.dictionary_media is None:
            self.dictionary_media = self.load_dictionary_media(DEFAULT_DICTIONARY_METADATA_CSVS)
        return self.dictionary_media

    def expand_media_terms(self, value: str) -> list[str]:
        terms: list[str] = []

        def add(term: str) -> None:
            term = SPACE_RE.sub(" ", str(term or "")).strip()
            if term and term not in terms:
                terms.append(term)

        for raw in re.split(r"[,/·;|]", str(value or "")):
            raw = raw.strip()
            if not raw:
                continue
            add(raw)
            if " - " in raw:
                add(raw.rsplit(" - ", 1)[-1])
            no_paren = re.sub(r"\s*\([^)]*\)", "", raw).strip()
            add(no_paren)
            if no_paren.endswith("하다") and len(no_paren) > 2:
                add(no_paren[:-2])
        return terms

    def target_media_terms(self, target: Target) -> list[str]:
        raw_terms = [target.label, target.reference_label, target.description]
        if target.label == "일하다":
            raw_terms.extend(["일", "근무", "근로", "노동", "작업"])
        terms: list[str] = []
        for raw in raw_terms:
            for term in self.expand_media_terms(raw):
                if term and term not in terms:
                    terms.append(term)
        return terms

    def media_matches_term(self, stem: str, term: str) -> bool:
        if not term:
            return False
        if term.isdecimal():
            return False
        return stem == term or re.fullmatch(rf"\d+_{re.escape(term)}", stem) is not None

    def media_priority(self, path: Path) -> tuple[int, str]:
        parts = set(path.parts)
        if "SignAI_KSL" in parts and "videos" in parts:
            return (0, str(path))
        return (1, str(path))

    def discover_media(self, target: Target) -> list[dict[str, str]]:
        manifest_matches = [
            path
            for path in self.media_manifest.get(target.label, [])
            if path.suffix.lower() in MEDIA_EXTENSIONS
        ]
        matches = manifest_matches[:1]
        if not matches and target.priority != 0 and ENABLE_MEDIA_SCAN:
            matches = self.media_file_index_lookup(self.target_media_terms(target))[:1]

        # Loading the full dictionary metadata can be slow on USB drives. Keep it
        # opt-in and rely on the manifest plus filename index for normal use.
        if not matches and target.reference_label and ENABLE_DICTIONARY_MEDIA:
            dictionary_media = self.dictionary_media_index()
            seen: set[Path] = set()
            for term in self.target_media_terms(target):
                for path in dictionary_media.get(term, []):
                    if path in seen:
                        continue
                    seen.add(path)
                    matches.append(path)
                    break
                if matches:
                    break

        out: list[dict[str, str]] = []
        for path in matches:
            rel = path.relative_to(PORTABLE_ROOT) if path.is_relative_to(PORTABLE_ROOT) else path
            media_id = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:16]
            self.media_index[media_id] = path
            kind = "video" if path.suffix.lower() in {".mp4", ".mov", ".m4v"} else "image"
            out.append(
                {
                    "id": media_id,
                    "name": path.name,
                    "kind": kind,
                    "url": f"/media/{media_id}",
                    "path": str(rel),
                }
            )
        return out

    def targets_payload(self) -> list[dict[str, Any]]:
        save_dir = self.save_dir()
        save_dir.mkdir(parents=True, exist_ok=True)
        current_subject = str(self.settings.get("subject") or "").strip()
        out: list[dict[str, Any]] = []
        for target in self.targets:
            media = self.discover_media(target)
            local_count = count_existing_sessions(save_dir, target.label, current_subject) if current_subject else 0
            remote_key = f"{current_subject}|{target.label}" if current_subject else ""
            synced_count = int(self.remote_subject_label_counts.get(remote_key, 0)) if remote_key else 0
            # The collection UI must reflect the CSV files currently present on
            # this USB/workspace. Remote sheet counts can be stale after local
            # cleanup or retries, so keep them informational only.
            subject_count = local_count
            team_count = int(self.remote_label_counts.get(target.label, 0))
            missing = max(0, target.target_count - subject_count)
            out.append(
                {
                    "label": target.label,
                    "category": target.category,
                    "priority": target.priority,
                    "target_count": target.target_count,
                    "local_count": local_count,
                    "synced_count": synced_count,
                    "subject_count": subject_count,
                    "team_count": team_count,
                    "missing_count": missing,
                    "subject": current_subject,
                    "description": target.description,
                    "stage": target.stage,
                    "decision": target.decision,
                    "caution": target.caution,
                    "action": target.action,
                    "reference_label": target.reference_label,
                    "media": media,
                    "search_terms": [term for term in [target.label, target.reference_label] if term],
                }
            )
        return out

    def model_status(self) -> dict[str, Any]:
        sessions, invalid = scan_model_sessions(self.save_dir())
        status = model_readiness_payload(sessions, invalid, self.targets)
        with self.model_lock:
            report = dict(self.quick_model_report) if self.quick_model_report else None
        if report is not None:
            report.pop("model", None)
        return {"ok": True, **status, "last_report": report}

    def train_quick_model(self) -> dict[str, Any]:
        sessions, invalid = scan_model_sessions(self.save_dir())
        status = model_readiness_payload(sessions, invalid, self.targets)
        if not status["ready"]:
            return {"ok": True, "trained": False, **status, "error": "학습 조건이 아직 충족되지 않았습니다."}

        evaluation = evaluate_quick_model(sessions)
        model = evaluation.pop("model")
        report = {
            **status,
            **evaluation,
            "quality": "ok" if evaluation["accuracy"] >= 0.75 else ("warn" if evaluation["accuracy"] >= 0.5 else "bad"),
        }
        with self.model_lock:
            self.quick_model = model
            self.quick_model_report = dict(report)
        self.detail_log(
            "quick_model_trained",
            {
                "status": report["quality"],
                "rows": report["session_count"],
                "quality_ok": report["accuracy"] >= 0.75,
                "quality_issues": f"accuracy={report['accuracy_percent']}%;labels={len(report['labels'])}",
                "note": "quick dataset sanity model",
            },
        )
        return {"ok": True, "trained": True, **report}

    def live_model_test(self, payload: dict[str, Any]) -> dict[str, Any]:
        expected_label = str(payload.get("expected_label") or "").strip()
        duration_seconds = float(payload.get("duration_seconds") or MODEL_LIVE_TEST_SECONDS)
        duration_seconds = max(1.0, min(6.0, duration_seconds))
        with self.model_lock:
            model = self.quick_model
            report = dict(self.quick_model_report) if self.quick_model_report else None
        if model is None:
            train_result = self.train_quick_model()
            if not train_result.get("ok") or not train_result.get("trained"):
                return train_result
            with self.model_lock:
                model = self.quick_model
                report = dict(self.quick_model_report) if self.quick_model_report else None
        if model is None:
            raise RuntimeError("학습된 빠른 검증 모델이 없습니다.")

        self.ensure_streaming_connection()
        if self.ser is None or not self.ser.is_open:
            raise RuntimeError("장갑 시리얼 포트를 찾을 수 없습니다.")
        if not self.serial_lock.acquire(blocking=False):
            raise RuntimeError("장갑 통신이 사용 중입니다.")

        rows: list[list[float]] = []
        try:
            self.reset_serial_input_safely(self.ser, "model_live_test_start")
            start = time.time()
            while time.time() - start < duration_seconds:
                line = self.ser.readline().decode(errors="ignore").strip()
                if not line:
                    continue
                row = parse_numeric_row(line.split(","))
                if row is not None:
                    rows.append(self.apply_flex_calibration_to_row(row))
        finally:
            self.serial_lock.release()

        if len(rows) < FIXED_MIN_ROWS:
            raise RuntimeError(
                f"예측 테스트 데이터가 부족합니다. {len(rows)}개 수신, 최소 {FIXED_MIN_ROWS}개 필요. "
                f"{serial_recovery_hint(self.connected_port or 'serial')}"
            )

        prediction = predict_with_quick_model(model, rows)
        matched = bool(expected_label and prediction["label"] == expected_label)
        self.detail_log(
            "quick_model_live_test",
            {
                "status": "ok" if matched or not expected_label else "warning",
                "label": expected_label,
                "rows": len(rows),
                "device_hz": round(len(rows) / duration_seconds, 1),
                "quality_ok": matched if expected_label else "",
                "quality_issues": f"predicted={prediction['label']};confidence={prediction['confidence']}",
                "note": "quick model live prediction",
            },
        )
        return {
            "ok": True,
            "expected_label": expected_label,
            "matched": matched if expected_label else None,
            "rows": len(rows),
            "hz": round(len(rows) / duration_seconds, 1),
            "duration_seconds": duration_seconds,
            "prediction": prediction,
            "sensor_snapshot": summarize_sensor_rows(rows),
            "last_report": report,
        }

    def start_recording(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ensure_connected()
        if self.ser is None or not self.ser.is_open:
            raise RuntimeError("장갑 시리얼 포트를 자동으로 찾지 못했습니다. 장갑 USB를 연결한 뒤 잠시 기다려주세요.")
        if self.serial_lock.locked():
            raise RuntimeError("장갑 통신을 사용 중입니다.")

        label = str(payload.get("label") or "").strip()
        subject = str(payload.get("subject") or self.settings.get("subject") or "").strip()
        posture = FIXED_POSTURE
        if not label:
            raise ValueError("라벨이 비어 있습니다.")
        if not subject:
            raise ValueError("수집자를 선택해야 합니다.")

        target = self.target_by_label.get(label)
        category = target.category if target else "free"
        job = RecordingJob(
            id=uuid.uuid4().hex,
            label=label,
            subject=subject,
            posture=posture,
            category=category,
            duration_seconds=FIXED_DURATION_SECONDS,
            min_rows=FIXED_MIN_ROWS,
            countdown_seconds=FIXED_COUNTDOWN_SECONDS,
            created_at=now_text(),
        )
        with self.jobs_lock:
            self.jobs[job.id] = job

        self.detail_log(
            "record_start_requested",
            {
                "participant": subject,
                "label": label,
                "category": category,
                "posture": posture,
                "status": "queued",
                "duration_seconds": FIXED_DURATION_SECONDS,
                "countdown_seconds": FIXED_COUNTDOWN_SECONDS,
                "port": self.connected_port,
                "job_id": job.id,
            },
        )
        thread = threading.Thread(target=self._record_worker, args=(job.id,), daemon=True)
        thread.start()
        return job.to_status()

    def _record_worker(self, job_id: str) -> None:
        job = self.jobs[job_id]
        acquired = self.serial_lock.acquire(blocking=False)
        if not acquired:
            job.state = "error"
            job.error = "장갑 통신을 사용 중입니다."
            self.detail_log(
                "record_error",
                {"participant": job.subject, "label": job.label, "category": job.category, "status": "error", "note": job.error, "job_id": job.id},
                level="error",
            )
            return
        try:
            if self.ser is None or not self.ser.is_open:
                job.state = "error"
                job.error = "시리얼 포트가 연결되지 않았습니다."
                self.detail_log(
                    "record_error",
                    {"participant": job.subject, "label": job.label, "category": job.category, "status": "error", "note": job.error, "job_id": job.id},
                    level="error",
                )
                return
            self.reset_serial_input_safely(self.ser, "recording_start")
            job.elapsed_seconds = float(job.countdown_seconds)
            job.state = "countdown"
            self.detail_log(
                "record_countdown_started",
                {"participant": job.subject, "label": job.label, "category": job.category, "status": "countdown", "job_id": job.id},
            )
            for remaining in range(job.countdown_seconds, 0, -1):
                job.elapsed_seconds = float(remaining)
                time.sleep(1)

            job.state = "recording"
            self.detail_log(
                "recording_started",
                {"participant": job.subject, "label": job.label, "category": job.category, "status": "recording", "job_id": job.id},
            )
            start = time.time()
            while time.time() - start < job.duration_seconds:
                job.elapsed_seconds = time.time() - start
                line = self.ser.readline().decode(errors="ignore").strip()
                if not line:
                    continue
                row = parse_numeric_row(line.split(","))
                if row is None:
                    continue
                job.raw_data_buffer.append(row)
                job.data_buffer.append(self.apply_flex_calibration_to_row(row))
                job.rows = len(job.data_buffer)

            job.elapsed_seconds = job.duration_seconds
            if job.rows < job.min_rows:
                job.state = "dropped"
                job.error = f"데이터 부족: {job.rows}행 < {job.min_rows}행"
                self.post_progress_for_job("session_dropped", job, status="dropped", note=job.error)
                self.detail_log(
                    "record_dropped",
                    {"participant": job.subject, "label": job.label, "category": job.category, "status": "dropped", "rows": job.rows, "note": job.error, "job_id": job.id},
                    level="warning",
                )
                return

            report = check_quality(job.data_buffer)
            job.quality_ok = report.ok
            job.quality_issues = report.issues
            flex_diagnostic = diagnose_flex_rows(job.raw_data_buffer, job.data_buffer)
            if bool(self.settings.get("auto_save_quality_warnings")):
                self.save_job(job)
            else:
                job.state = "needs_review"
                self.detail_log(
                    "record_needs_review",
                    {
                        "participant": job.subject,
                        "label": job.label,
                        "category": job.category,
                        "status": "needs_review",
                        "rows": job.rows,
                        "duration_seconds": job.duration_seconds,
                        "quality_ok": job.quality_ok,
                        "quality_issues": ";".join(job.quality_issues[:20]),
                        "job_id": job.id,
                        "flex_diagnostic_status": flex_diagnostic.get("status", ""),
                        "flex_diagnostic_issues": ";".join(flex_diagnostic.get("issues") or []),
                        "details_json": json.dumps(flex_diagnostic, ensure_ascii=False),
                    },
                    level="info" if job.quality_ok else "warning",
                )
        except Exception as exc:  # noqa: BLE001 - background worker must keep UI alive.
            job.state = "error"
            job.error = str(exc)
            self.post_progress_for_job("session_error", job, status="error", note=job.error)
            self.detail_log(
                "record_error",
                {"participant": job.subject, "label": job.label, "category": job.category, "status": "error", "rows": job.rows, "note": job.error, "job_id": job.id},
                level="error",
            )
        finally:
            self.serial_lock.release()

    def save_job(self, job: RecordingJob) -> None:
        save_dir = self.save_dir()
        job.session_index = count_existing_sessions(save_dir, job.label, job.subject) + 1
        path = save_session_csv(save_dir, job.label, job.subject, job.posture, job.session_index, job.data_buffer)
        job.file_path = str(path)
        job.file_name = path.name
        job.state = "saved"
        flex_diagnostic = diagnose_flex_rows(job.raw_data_buffer, job.data_buffer)
        self.post_progress_for_job("session_saved", job, status="saved", note="saved")
        self.detail_log(
            "record_saved",
            {
                "participant": job.subject,
                "label": job.label,
                "category": job.category,
                "status": "saved",
                "rows": job.rows,
                "duration_seconds": job.duration_seconds,
                "quality_ok": job.quality_ok,
                "quality_issues": ";".join(job.quality_issues[:20]),
                "file_name": job.file_name,
                "file_path": job.file_path,
                "session_index": job.session_index,
                "job_id": job.id,
                "flex_diagnostic_status": flex_diagnostic.get("status", ""),
                "flex_diagnostic_issues": ";".join(flex_diagnostic.get("issues") or []),
                "details_json": json.dumps(flex_diagnostic, ensure_ascii=False),
            },
        )

    def finalize_recording(self, job_id: str, action: str) -> dict[str, Any]:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
        if job is None:
            raise KeyError("녹화 작업을 찾을 수 없습니다.")
        if job.state != "needs_review":
            return job.to_status()
        if action == "save":
            self.save_job(job)
        elif action == "discard":
            job.state = "discarded"
            flex_diagnostic = diagnose_flex_rows(job.raw_data_buffer, job.data_buffer)
            self.post_progress_for_job("session_discarded", job, status="discarded", note="quality warning discarded")
            self.detail_log(
                "record_discarded",
                {
                    "participant": job.subject,
                    "label": job.label,
                    "category": job.category,
                    "status": "discarded",
                    "rows": job.rows,
                    "quality_ok": job.quality_ok,
                    "quality_issues": ";".join(job.quality_issues[:20]),
                    "job_id": job.id,
                    "flex_diagnostic_status": flex_diagnostic.get("status", ""),
                    "flex_diagnostic_issues": ";".join(flex_diagnostic.get("issues") or []),
                    "details_json": json.dumps(flex_diagnostic, ensure_ascii=False),
                },
                level="warning",
            )
        else:
            raise ValueError("action은 save 또는 discard여야 합니다.")
        return job.to_status()

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
        if job is None:
            raise KeyError("녹화 작업을 찾을 수 없습니다.")
        return job.to_status()

    def base_progress_payload(self, event: str, extra: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "timestamp": now_text(),
            "event": event,
            "participant": extra.get("participant", self.settings.get("subject", "")),
            "posture": extra.get("posture", self.settings.get("posture", "")),
            "label": extra.get("label", ""),
            "category": extra.get("category", ""),
            "session_index": extra.get("session_index", ""),
            "status": extra.get("status", ""),
            "rows": extra.get("rows", ""),
            "duration_seconds": extra.get("duration_seconds", ""),
            "quality_ok": extra.get("quality_ok", ""),
            "quality_issues": extra.get("quality_issues", ""),
            "file_name": extra.get("file_name", ""),
            "port": extra.get("port", self.connected_port),
            "device_hz": extra.get("device_hz", ""),
            "local_count": extra.get("local_count", ""),
            "label_target_count": extra.get("label_target_count", ""),
            "app_version": APP_VERSION,
            "machine_id": self.machine_id,
            "note": extra.get("note", ""),
            "log_level": extra.get("log_level", ""),
            "detail_type": extra.get("detail_type", ""),
            "action": extra.get("action", ""),
            "client_time": extra.get("client_time", ""),
            "page_step": extra.get("page_step", ""),
            "browser": extra.get("browser", ""),
            "details_json": extra.get("details_json", ""),
        }
        return payload

    def post_progress_for_job(self, event: str, job: RecordingJob, status: str, note: str) -> None:
        target = self.target_by_label.get(job.label)
        local_count = count_existing_sessions(self.save_dir(), job.label, job.subject)
        payload = self.base_progress_payload(
            event,
            {
                "participant": job.subject,
                "posture": job.posture,
                "label": job.label,
                "category": job.category,
                "session_index": job.session_index,
                "status": status,
                "rows": job.rows,
                "duration_seconds": job.duration_seconds,
                "quality_ok": job.quality_ok,
                "quality_issues": ";".join(job.quality_issues[:12]),
                "file_name": job.file_name,
                "local_count": local_count,
                "label_target_count": target.target_count if target else "",
                "note": note,
            },
        )
        self.send_or_queue_progress(payload)

    def post_progress(self, event: str, extra: dict[str, Any]) -> None:
        self.send_or_queue_progress(self.base_progress_payload(event, extra))

    def detail_log(
        self,
        action: str,
        details: dict[str, Any] | None = None,
        *,
        level: str = "info",
        detail_type: str = "server",
        upload: bool = False,
    ) -> None:
        details = dict(details or {})
        details.setdefault("serial_port", self.connected_port)
        subject = str(details.get("participant") or details.get("subject") or self.settings.get("subject", ""))
        label = str(details.get("label") or "")
        details_json = json.dumps(details, ensure_ascii=False, sort_keys=True, default=str)
        if len(details_json) > 30000:
            details_json = details_json[:30000] + "...<truncated>"
        payload = self.base_progress_payload(
            "detail_log",
            {
                "participant": subject,
                "posture": details.get("posture", self.settings.get("posture", "")),
                "label": label,
                "category": details.get("category", ""),
                "status": details.get("status", ""),
                "rows": details.get("rows", ""),
                "duration_seconds": details.get("duration_seconds", ""),
                "quality_ok": details.get("quality_ok", ""),
                "quality_issues": details.get("quality_issues", ""),
                "file_name": details.get("file_name", ""),
                "device_hz": details.get("device_hz", ""),
                "note": details.get("note", ""),
                "log_level": level,
                "detail_type": detail_type,
                "action": action,
                "client_time": details.get("client_time", ""),
                "page_step": details.get("page_step", ""),
                "browser": details.get("browser", ""),
                "details_json": details_json,
            },
        )
        self.write_detail_log(payload)
        if upload:
            self.queue_detail_log(payload)

    def write_detail_log(self, payload: dict[str, Any]) -> None:
        path = self.detail_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.detail_log_lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def queue_detail_log(self, payload: dict[str, Any]) -> None:
        if self.mock_glove:
            return
        path = self.detail_log_queue_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.detail_log_lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def send_or_queue_progress(self, payload: dict[str, Any]) -> bool:
        if payload.get("event") != "detail_log":
            local_payload = dict(payload)
            local_payload["detail_type"] = local_payload.get("detail_type") or "progress"
            local_payload["action"] = local_payload.get("action") or str(local_payload.get("event") or "")
            self.write_detail_log(local_payload)
        if self.mock_glove:
            return False
        webhook_url = str(self.settings.get("webhook_url") or "").strip()
        if not webhook_url:
            self.queue_progress(payload)
            return False
        try:
            self.send_progress(webhook_url, payload)
            return True
        except (OSError, urllib.error.URLError, TimeoutError, ValueError):
            self.queue_progress(payload)
            return False

    def send_progress(self, webhook_url: str, payload: dict[str, Any]) -> None:
        outbound = dict(payload)
        token = str(self.settings.get("webhook_token") or "").strip()
        if token:
            outbound["token"] = token
        data = json.dumps(outbound, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        if body:
            result = json.loads(body)
            if not result.get("ok"):
                raise ValueError(str(result))

    def queue_progress(self, payload: dict[str, Any]) -> None:
        path = self.progress_queue_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.progress_lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def retry_progress_queue(self) -> dict[str, Any]:
        webhook_url = str(self.settings.get("webhook_url") or "").strip()
        if not webhook_url:
            return {"ok": False, "sent": 0, "remaining": self.line_count(self.progress_queue_path()), "error": "웹훅 URL이 비어 있습니다."}
        path = self.progress_queue_path()
        if not path.exists():
            return {"ok": True, "sent": 0, "remaining": 0}

        sent = 0
        remaining: list[str] = []
        with self.progress_lock:
            lines = path.read_text(encoding="utf-8").splitlines()
            for line in lines:
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                    self.send_progress(webhook_url, payload)
                    sent += 1
                except (OSError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError):
                    remaining.append(line)
            if remaining:
                path.write_text("\n".join(remaining) + "\n", encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
        return {"ok": len(remaining) == 0, "sent": sent, "remaining": len(remaining)}

    def retry_detail_log_queue(self, limit: int = DETAIL_LOG_UPLOAD_LIMIT) -> dict[str, Any]:
        webhook_url = str(self.settings.get("webhook_url") or "").strip()
        path = self.detail_log_queue_path()
        if not webhook_url:
            return {"ok": False, "sent": 0, "remaining": self.line_count(path), "error": "웹훅 URL이 비어 있습니다."}
        if not path.exists():
            return {"ok": True, "sent": 0, "remaining": 0}

        sent = 0
        remaining: list[str] = []
        temp_path = path.with_name(f"{path.stem}_{uuid.uuid4().hex}.sending")
        with self.detail_log_lock:
            if not path.exists():
                return {"ok": True, "sent": 0, "remaining": 0}
            path.replace(temp_path)
        lines = temp_path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            if not line.strip():
                continue
            if sent >= limit:
                remaining.append(line)
                continue
            try:
                payload = json.loads(line)
                self.send_progress(webhook_url, payload)
                sent += 1
            except (OSError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError):
                remaining.append(line)
        with self.detail_log_lock:
            current_lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            merged = remaining + [line for line in current_lines if line.strip()]
            if remaining:
                path.write_text("\n".join(merged) + "\n", encoding="utf-8")
            elif current_lines:
                path.write_text("\n".join(current_lines) + "\n", encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
            temp_path.unlink(missing_ok=True)
        return {"ok": len(remaining) == 0, "sent": sent, "remaining": len(remaining) + len(current_lines)}

    def fetch_remote_summary(self) -> dict[str, Any]:
        webhook_url = str(self.settings.get("webhook_url") or "").strip()
        token = str(self.settings.get("webhook_token") or "").strip()
        if not webhook_url:
            return {"ok": False, "error": "웹훅 URL이 비어 있습니다."}
        sep = "&" if "?" in webhook_url else "?"
        query = urllib.parse.urlencode({"action": "summary", "token": token})
        url = f"{webhook_url}{sep}{query}"
        with urllib.request.urlopen(url, timeout=8) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        result = json.loads(body)
        if not result.get("ok"):
            raise ValueError(str(result))
        counts = result.get("label_counts") or {}
        self.remote_label_counts = {str(k): int(v) for k, v in counts.items()}
        subject_counts = result.get("subject_label_counts") or {}
        self.remote_subject_label_counts = {str(k): int(v) for k, v in subject_counts.items()}
        self.remote_updated_at = now_text()
        return {
            "ok": True,
            "remote_updated_at": self.remote_updated_at,
            "label_counts": self.remote_label_counts,
            "total_saved": result.get("total_saved", 0),
        }

    def heartbeat(self) -> dict[str, Any]:
        self.last_heartbeat = time.time()
        if not self.serial_lock.locked():
            self.refresh_connection_state()
        result: dict[str, Any] = {
            "ok": True,
            "connected_port": self.connected_port,
            "queue_count": self.queue_count(),
            "sheets_configured": bool(str(self.settings.get("webhook_url") or "").strip()),
            "remote_updated_at": self.remote_updated_at,
        }
        now = time.time()
        if now - self.last_sync_tick >= SYNC_TICK_SECONDS:
            self.last_sync_tick = now
            sync_result = self.retry_progress_queue()
            result["retry"] = sync_result
            result["log_retry"] = self.retry_detail_log_queue()
            if str(self.settings.get("webhook_url") or "").strip():
                try:
                    result["summary"] = self.fetch_remote_summary()
                except (OSError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                    result["summary"] = {"ok": False, "error": str(exc)}
        return result

    def request_shutdown(self) -> dict[str, Any]:
        self.shutdown_requested = True
        return {"ok": True}


STATE = AppState()


INDEX_HTML = r"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SignAI Dataset Wizard</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f5f7fa;
      --surface: #ffffff;
      --line: #d9e0ea;
      --text: #18202b;
      --muted: #5c6877;
      --accent: #1f7a5f;
      --accent-strong: #155f4b;
      --danger: #b42318;
      --warning: #9a6700;
      --blue: #2558a8;
      --shadow: 0 10px 30px rgba(20, 31, 45, 0.08);
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    body {
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      font-size: 15px;
      letter-spacing: 0;
    }
    header {
      position: sticky;
      top: 0;
      z-index: 5;
      background: #ffffff;
      border-bottom: 1px solid var(--line);
    }
    .topbar {
      max-width: 1220px;
      margin: 0 auto;
      padding: 14px 18px;
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 14px;
      align-items: center;
    }
    h1 {
      margin: 0;
      font-size: 22px;
      line-height: 1.2;
      font-weight: 750;
    }
    .statusline {
      color: var(--muted);
      font-size: 13px;
      margin-top: 4px;
    }
    main {
      max-width: 1220px;
      margin: 0 auto;
      padding: 18px;
      display: grid;
      gap: 16px;
    }
    section {
      background: var(--surface);
      border: 1px solid var(--line);
      box-shadow: var(--shadow);
      border-radius: 8px;
      padding: 16px;
    }
    h2 {
      margin: 0 0 12px;
      font-size: 17px;
      line-height: 1.3;
    }
    label {
      display: grid;
      gap: 6px;
      color: var(--muted);
      font-size: 13px;
      min-width: 0;
    }
    input, select {
      width: 100%;
      min-height: 38px;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 7px 10px;
      color: var(--text);
      background: #fff;
      font: inherit;
      font-size: 14px;
    }
    input[type="checkbox"] {
      width: 18px;
      min-height: 18px;
      accent-color: var(--accent);
    }
    button {
      min-height: 38px;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 7px 12px;
      background: #fff;
      color: var(--text);
      font: inherit;
      font-weight: 650;
      cursor: pointer;
      white-space: nowrap;
    }
    button.primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }
    button.primary:hover { background: var(--accent-strong); }
    button:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .grid {
      display: grid;
      gap: 12px;
    }
    .setup-grid {
      grid-template-columns: 1.1fr 1fr 0.8fr 0.8fr 0.8fr;
      align-items: end;
    }
    .sync-grid {
      grid-template-columns: 1.4fr 0.8fr auto auto auto;
      align-items: end;
    }
    .two-col {
      grid-template-columns: minmax(360px, 0.9fr) minmax(420px, 1.1fr);
      align-items: start;
    }
    .actions {
      display: flex;
      gap: 8px;
      align-items: center;
      flex-wrap: wrap;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      min-height: 28px;
      padding: 4px 9px;
      border-radius: 999px;
      background: #eef3f8;
      color: #354153;
      font-size: 13px;
      font-weight: 650;
    }
    .pill.ok { background: #e7f6ef; color: #17634d; }
    .pill.warn { background: #fff4d6; color: var(--warning); }
    .pill.bad { background: #fee4e2; color: var(--danger); }
    #syncPill {
      cursor: pointer;
      border: 1px solid transparent;
    }
    #syncPill:hover {
      border-color: #91b8ee;
      background: #e8f1ff;
      color: var(--blue);
    }
    .muted { color: var(--muted); }
    .message {
      min-height: 38px;
      display: flex;
      align-items: center;
      padding: 8px 10px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: #f8fafc;
      color: var(--muted);
    }
    .message.bad { border-color: #f5b5ae; background: #fff4f2; color: var(--danger); }
    .message.ok { border-color: #b8e5d2; background: #f0fbf6; color: #17634d; }
    .message.warn {
      border-color: #e5a000;
      border-left: 5px solid #e5a000;
      background: #fff4d6;
      color: #7a5200;
      font-weight: 750;
    }
    button.back {
      border-color: #b8c4d4;
      background: #eef3f8;
      color: #354153;
    }
    button.back:hover {
      border-color: #7890ad;
      background: #dfe8f2;
    }
    button.next {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
      min-width: 130px;
    }
    button.next:hover {
      background: var(--accent-strong);
    }
    button.warning {
      background: #fff4d6;
      border-color: #e5a000;
      color: #7a5200;
    }
    button.danger {
      background: #fff4f2;
      border-color: #f5b5ae;
      color: var(--danger);
    }
    #gloveCheckBtn {
      background: var(--danger);
      border-color: var(--danger);
      color: #fff;
    }
    #gloveCheckBtn:hover {
      background: #8f1d15;
      border-color: #8f1d15;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      table-layout: fixed;
      font-size: 14px;
    }
    th, td {
      padding: 9px 8px;
      border-bottom: 1px solid var(--line);
      text-align: left;
      vertical-align: middle;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    th {
      font-size: 12px;
      color: var(--muted);
      font-weight: 750;
      background: #f8fafc;
    }
    tr.target-row { cursor: pointer; }
    tr.target-row:hover { background: #f4f8fb; }
    tr.selected { background: #eaf5f1; }
    tr.target-row.disabled {
      cursor: not-allowed;
      color: #8a96a8;
      background: #f5f7fa;
    }
    tr.target-row.disabled:hover { background: #f5f7fa; }
    .target-list {
      max-height: 520px;
      overflow: auto;
      border: 1px solid var(--line);
      border-radius: 8px;
    }
    .detail-title {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: start;
      margin-bottom: 10px;
    }
    .label-title {
      font-size: 28px;
      line-height: 1.15;
      font-weight: 800;
      word-break: keep-all;
    }
    .detail-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      margin: 12px 0;
    }
    .field {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 10px;
      min-height: 74px;
      background: #fff;
    }
    .field .k {
      color: var(--muted);
      font-size: 12px;
      margin-bottom: 4px;
      font-weight: 700;
    }
    .field .v {
      line-height: 1.45;
      word-break: keep-all;
    }
    .media {
      display: grid;
      gap: 10px;
      margin-top: 12px;
    }
    .media-preview {
      width: 100%;
      aspect-ratio: 16 / 9;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #111827;
      display: grid;
      place-items: center;
      overflow: hidden;
    }
    video, .media-preview img {
      width: 100%;
      height: 100%;
      object-fit: contain;
      background: #111827;
    }
    .checks {
      display: grid;
      gap: 8px;
      margin-top: 12px;
    }
    .check-row {
      display: grid;
      grid-template-columns: 24px 1fr;
      gap: 8px;
      align-items: start;
      color: var(--text);
      font-size: 14px;
      line-height: 1.35;
    }
    .progress-track {
      height: 12px;
      border-radius: 999px;
      background: #e7edf4;
      overflow: hidden;
      margin: 10px 0;
    }
    .progress-bar {
      height: 100%;
      width: 0%;
      background: var(--blue);
      transition: width 0.2s ease;
    }
    .record-panel {
      display: grid;
      gap: 10px;
    }
    .record-layout {
      display: grid;
      grid-template-columns: minmax(360px, 0.95fr) minmax(360px, 1.05fr);
      gap: 16px;
      align-items: start;
    }
    .record-action-col {
      display: grid;
      gap: 12px;
    }
    .record-action-col .selected-summary,
    .record-action-col .record-guide,
    .record-action-col .checks {
      margin-top: 0;
    }
    .record-next-panel {
      display: grid;
      gap: 8px;
      margin-top: 2px;
    }
    .record-next-panel button {
      width: fit-content;
      min-width: 160px;
    }
    .record-guide {
      margin-top: 12px;
      border: 1px solid #cde8dc;
      border-left: 5px solid var(--accent);
      background: #f0fbf6;
      border-radius: 8px;
      padding: 12px;
      line-height: 1.5;
      display: grid;
      gap: 6px;
    }
    .record-guide.warn {
      border-color: #f4d48a;
      border-left-color: #e5a000;
      background: #fff9e8;
      color: #7a5200;
    }
    .record-guide strong {
      color: var(--text);
    }
    .metrics {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px;
      margin-top: 10px;
    }
    .metric {
      background: #f8fafc;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 10px;
      min-height: 68px;
    }
    .metric .num {
      font-size: 22px;
      line-height: 1.1;
      font-weight: 800;
    }
    .metric .cap {
      color: var(--muted);
      font-size: 12px;
      margin-top: 3px;
      font-weight: 650;
    }
    .quality-panel {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      background: #f8fafc;
      line-height: 1.5;
    }
    .quality-panel.ok {
      border-color: #b8e5d2;
      background: #f0fbf6;
      color: #17634d;
    }
    .quality-panel.warn {
      border-color: #f4d48a;
      background: #fff9e8;
      color: #7a5200;
    }
    .quality-panel.bad {
      border-color: #f5b5ae;
      background: #fff4f2;
      color: var(--danger);
    }
    .quality-panel h3 {
      margin: 0 0 6px;
      font-size: 15px;
    }
    .quality-panel ul {
      margin: 8px 0 0;
      padding-left: 20px;
    }
    .countdown-display {
      min-height: 190px;
      border: 2px solid #91d1ba;
      border-radius: 8px;
      background: #eaf7f1;
      color: var(--accent-strong);
      display: grid;
      place-items: center;
      margin: 12px 0;
      text-align: center;
      animation: countdownPulse 850ms ease-in-out infinite;
    }
    .countdown-number {
      font-size: clamp(96px, 18vw, 180px);
      line-height: 0.9;
      font-weight: 900;
      font-variant-numeric: tabular-nums;
    }
    .countdown-caption {
      margin-top: 8px;
      color: #155f4b;
      font-size: 16px;
      font-weight: 800;
    }
    @keyframes countdownPulse {
      0%, 100% { transform: scale(1); box-shadow: 0 0 0 rgba(31, 122, 95, 0); }
      50% { transform: scale(1.015); box-shadow: 0 0 0 6px rgba(31, 122, 95, 0.08); }
    }
    .finger-panel {
      margin-top: 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      padding: 12px;
      grid-column: 1 / -1;
    }
    .finger-panel h3 {
      margin: 0 0 10px;
      font-size: 14px;
      line-height: 1.3;
    }
    .finger-grid {
      display: grid;
      grid-template-columns: repeat(5, minmax(120px, 1fr));
      gap: 8px;
    }
    .finger-card {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #f8fafc;
      padding: 9px;
      display: grid;
      gap: 7px;
    }
    .finger-card.ok {
      border-color: #b8e5d2;
      background: #f0fbf6;
    }
    .finger-card.warn {
      border-color: #f4d48a;
      background: #fff9e8;
    }
    .finger-card.monitor {
      border-color: #c9d7e8;
      background: #f5f8fc;
    }
    .finger-name {
      font-size: 12px;
      color: var(--muted);
      font-weight: 750;
    }
    .finger-value {
      display: flex;
      justify-content: space-between;
      gap: 6px;
      align-items: baseline;
      font-weight: 800;
    }
    .finger-value .state {
      font-size: 12px;
    }
    .finger-bar {
      height: 8px;
      border-radius: 999px;
      background: #e7edf4;
      overflow: hidden;
    }
    .finger-bar span {
      display: block;
      height: 100%;
      width: 0%;
      background: var(--accent);
    }
    .finger-card.warn .finger-bar span {
      background: #e5a000;
    }
    .finger-card.monitor .finger-bar span {
      background: #7b8da3;
    }
    .record-live-modal {
      width: min(1040px, 100%);
    }
    .sensor-panel {
      margin-top: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #ffffff;
      padding: 12px;
      grid-column: 1 / -1;
    }
    .sensor-panel-head {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: baseline;
      margin-bottom: 10px;
    }
    .sensor-panel-title {
      font-size: 14px;
      line-height: 1.3;
      font-weight: 800;
    }
    .sensor-panel-sub {
      color: var(--muted);
      font-size: 12px;
      font-weight: 650;
      text-align: right;
    }
    .sensor-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }
    .sensor-section {
      min-width: 0;
      border: 1px solid var(--line);
      border-radius: 8px;
      overflow: hidden;
      background: #f8fafc;
    }
    .sensor-section h3 {
      margin: 0;
      padding: 8px 9px;
      font-size: 12px;
      line-height: 1.3;
      background: #eef3f8;
      border-bottom: 1px solid var(--line);
    }
    .sensor-table {
      font-size: 12px;
      table-layout: fixed;
      background: #ffffff;
    }
    .sensor-table th,
    .sensor-table td {
      padding: 6px 8px;
    }
    .sensor-name {
      color: var(--muted);
      font-weight: 750;
    }
    .sensor-now {
      font-variant-numeric: tabular-nums;
      font-weight: 850;
    }
    .sensor-range {
      font-variant-numeric: tabular-nums;
      font-weight: 800;
    }
    .sensor-range.moving {
      color: #17634d;
    }
    .sensor-range.still {
      color: var(--warning);
    }
    .sensor-range.battery {
      color: var(--muted);
    }
    .stepper {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }
    .step-pill {
      min-height: 48px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #ffffff;
      padding: 10px 12px;
      color: var(--muted);
      font-weight: 750;
    }
    .step-pill.active {
      border-color: #91d1ba;
      background: #eaf7f1;
      color: #155f4b;
    }
    .step {
      display: none;
      animation: fadeIn 180ms ease-out;
    }
    .step.active { display: block; }
    .step-head {
      display: grid;
      gap: 10px;
      margin-bottom: 14px;
    }
    .nav-row {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      margin-top: 14px;
    }
    .selected-summary {
      border: 1px solid #cde8dc;
      background: #f0fbf6;
      border-radius: 8px;
      padding: 12px;
      display: grid;
      gap: 8px;
    }
    .selected-summary .name {
      font-size: 26px;
      line-height: 1.15;
      font-weight: 850;
      word-break: keep-all;
    }
    .media-missing {
      border: 1px solid #f4d48a;
      border-left: 5px solid #e5a000;
      background: #fff9e8;
      color: #7a5200;
      border-radius: 8px;
      padding: 12px;
      line-height: 1.5;
      display: grid;
      gap: 7px;
    }
    #stepRecord .media {
      width: 100%;
      max-width: none;
      margin-top: 0;
    }
    #stepRecord .media-preview {
      max-width: none;
      aspect-ratio: 16 / 9;
    }
    .click-hint {
      color: var(--muted);
      font-size: 13px;
      margin-bottom: 10px;
    }
    .mini-note {
      color: var(--muted);
      font-size: 12px;
      line-height: 1.45;
    }
    .summary-list {
      display: grid;
      gap: 10px;
      margin-top: 12px;
    }
    .summary-row {
      display: grid;
      grid-template-columns: 110px 1fr;
      gap: 10px;
      align-items: start;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      padding: 10px 12px;
    }
    .summary-row .k {
      color: var(--muted);
      font-size: 12px;
      font-weight: 800;
    }
    .summary-row .v {
      font-weight: 750;
      line-height: 1.45;
      word-break: keep-all;
    }
    .pulse-dot {
      display: inline-block;
      width: 8px;
      height: 8px;
      border-radius: 50%;
      margin-right: 6px;
      background: var(--accent);
      animation: dotPulse 1.4s ease-in-out infinite;
    }
    @keyframes dotPulse {
      0%, 100% { opacity: 0.35; transform: scale(0.9); }
      50% { opacity: 1; transform: scale(1.15); }
    }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      z-index: 30;
      background: rgba(15, 23, 42, 0.42);
      display: grid;
      place-items: center;
      padding: 18px;
    }
    .modal-backdrop[hidden] { display: none; }
    .modal {
      width: min(920px, 100%);
      max-height: min(720px, 90vh);
      overflow: auto;
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: 0 20px 70px rgba(15, 23, 42, 0.28);
      padding: 16px;
    }
    .modal-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 12px;
    }
    .record-review-modal {
      width: min(680px, 100%);
    }
    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      flex-wrap: wrap;
      margin-top: 14px;
    }
    .modal-actions button {
      min-width: 150px;
    }
    .decision-note {
      margin-top: 10px;
      padding: 10px;
      border-radius: 8px;
      background: #eef3f8;
      color: #354153;
      font-size: 13px;
      line-height: 1.45;
      font-weight: 650;
    }
    .guide-list {
      display: grid;
      gap: 9px;
      margin: 0;
      padding-left: 20px;
      line-height: 1.55;
    }
    .queue-list {
      border: 1px solid var(--line);
      border-radius: 8px;
      overflow: auto;
      max-height: 420px;
    }
    .queue-empty {
      padding: 18px;
      color: var(--muted);
      background: #f8fafc;
      border: 1px solid var(--line);
      border-radius: 8px;
    }
    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(8px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .big-settings {
      display: grid;
      grid-template-columns: minmax(220px, 1fr) minmax(220px, 1fr) repeat(2, minmax(140px, 0.65fr));
      gap: 12px;
      align-items: end;
    }
    .big-metric {
      min-height: 102px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #f8fafc;
      padding: 14px;
      display: grid;
      align-content: center;
      gap: 8px;
    }
    .big-metric .num {
      font-size: 34px;
      line-height: 1;
      font-weight: 850;
    }
    .big-metric .cap {
      color: var(--muted);
      font-size: 13px;
      font-weight: 750;
    }
    .big-metric.posture .num {
      font-size: 38px;
      color: var(--accent-strong);
      word-break: keep-all;
    }
    .subject-display {
      font-size: 28px;
      line-height: 1.1;
      font-weight: 850;
      word-break: keep-all;
    }
    .modal-select {
      display: grid;
      gap: 10px;
    }
    .small-facts {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 12px;
    }
    .fact {
      padding: 6px 9px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: #fff;
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
    }
    .model-panel {
      display: grid;
      gap: 12px;
    }
    .model-head {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: center;
      flex-wrap: wrap;
    }
    .model-summary {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px;
    }
    .model-detail {
      display: grid;
      grid-template-columns: minmax(280px, 0.8fr) minmax(360px, 1.2fr);
      gap: 12px;
      align-items: start;
    }
    .model-list {
      margin: 0;
      padding-left: 20px;
      line-height: 1.5;
      color: var(--muted);
    }
    .model-result {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #f8fafc;
      padding: 12px;
      min-height: 84px;
    }
    .model-result.ok {
      border-color: #b8e5d2;
      background: #f0fbf6;
      color: #17634d;
    }
    .model-result.warn {
      border-color: #f4d48a;
      background: #fff9e8;
      color: #7a5200;
    }
    .model-result.bad {
      border-color: #f5b5ae;
      background: #fff4f2;
      color: var(--danger);
    }
    .model-result h3 {
      margin: 0 0 6px;
      font-size: 15px;
    }
    .prediction-list {
      display: grid;
      gap: 6px;
      margin-top: 8px;
    }
    .prediction-row {
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 8px;
      padding: 7px 8px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: #fff;
      font-weight: 750;
    }
    .guide {
      border: 1px solid #cde8dc;
      background: #f0fbf6;
      color: #155f4b;
      border-radius: 8px;
      padding: 12px;
      line-height: 1.5;
      animation: guidePulse 1.8s ease-in-out infinite;
    }
    @keyframes guidePulse {
      0%, 100% { box-shadow: 0 0 0 rgba(31, 122, 95, 0); }
      50% { box-shadow: 0 0 0 4px rgba(31, 122, 95, 0.08); }
    }
    @media (max-width: 920px) {
      .setup-grid, .sync-grid, .two-col, .detail-grid, .metrics, .big-settings, .stepper, .finger-grid, .record-layout, .sensor-grid, .model-summary, .model-detail {
        grid-template-columns: 1fr;
      }
      .topbar {
        grid-template-columns: 1fr;
      }
      .label-title { font-size: 24px; }
      th:nth-child(2), td:nth-child(2) { display: none; }
      .sensor-table th:nth-child(2), .sensor-table td:nth-child(2) { display: table-cell; }
      .sensor-panel-head {
        display: grid;
      }
      .sensor-panel-sub {
        text-align: left;
      }
    }
  </style>
</head>
<body>
  <header>
    <div class="topbar">
      <div>
        <h1>SignAI 데이터셋 수집</h1>
        <div class="statusline" id="statusLine">초기화 중</div>
      </div>
      <div class="actions">
        <button id="resetWizardBtn" class="back" type="button">처음부터</button>
        <span class="pill" id="portPill">포트 미연결</span>
        <span class="pill" id="syncPill">Sheets 대기</span>
      </div>
    </div>
  </header>
  <main>
    <div class="stepper" aria-label="collection steps">
      <div class="step-pill active" data-step-pill="2">1. 수어 선택</div>
      <div class="step-pill" data-step-pill="3">2. 확인 후 녹화</div>
    </div>

    <section class="model-panel" id="modelCheckSection">
      <div class="model-head">
        <div>
          <h2>중간 모델 점검</h2>
          <div class="muted">현재 저장된 CSV로 빠른 검증 모델을 학습해서 데이터셋이 구분 가능한지 확인합니다.</div>
        </div>
        <div class="actions">
          <button id="modelRefreshBtn" class="back" type="button">상태 새로고침</button>
          <button id="modelTrainBtn" class="primary" type="button">빠른 학습/검증</button>
          <button id="modelLiveTestBtn" type="button">장갑으로 예측 테스트</button>
        </div>
      </div>
      <div class="model-summary" id="modelSummary"></div>
      <div class="model-detail">
        <div class="model-result" id="modelRequirements"></div>
        <div class="model-result" id="modelResult"></div>
      </div>
      <div class="sensor-panel" id="modelLiveSensorPanel" hidden></div>
    </section>

    <section class="step" id="stepSetup" hidden>
      <div class="big-settings">
        <div class="big-metric">
          <div class="cap">수집자</div>
          <div class="subject-display" id="subjectDisplay">선택 필요</div>
        </div>
        <div class="big-metric posture">
          <div class="num" id="fixedPosture">서서 수집</div>
          <div class="cap">수집 자세</div>
        </div>
        <div class="big-metric"><div class="num" id="fixedDuration">5</div><div class="cap">세션 초</div></div>
        <div class="big-metric"><div class="num" id="fixedCountdown">3</div><div class="cap">카운트다운 초</div></div>
      </div>
      <div class="small-facts">
        <span class="fact">시리얼 포트: <span id="fixedPort">자동</span></span>
      </div>
      <div class="actions" style="margin-top:12px;">
        <button id="gloveCheckBtn">장갑 점검</button>
        <button id="gloveDiagnoseBtn" class="back" type="button">장갑 진단</button>
        <button id="subjectChangeBtn" class="back" type="button">수집자 변경</button>
        <button id="chromeGuideBtn" class="back" type="button">연결 안내</button>
        <span class="message" id="setupMessage">수집자를 선택하고 장갑 점검을 실행하세요.</span>
      </div>
      <div class="nav-row">
        <button id="setupNextBtn" class="next" disabled>다음 단계 →</button>
      </div>
    </section>

    <section class="step active" id="stepSelect">
      <div class="step-head">
        <h2>목록에서 고르기</h2>
        <div class="guide"><span class="pulse-dot"></span>목록에서 수어를 클릭하면 참고 영상이 자동 재생되고 반복됩니다.</div>
      </div>
      <div class="grid two-col">
        <div>
          <div class="actions" style="margin-bottom:10px;">
            <button id="reloadTargetsBtn">목록 갱신</button>
            <span class="pill" id="targetCountPill">0개</span>
          </div>
          <div class="click-hint">내 진행 수가 목표에 도달할 때까지 각 수집자별로 따로 채웁니다.</div>
          <div class="target-list">
            <table>
              <thead>
                <tr>
                  <th style="width:34%;">라벨</th>
                  <th style="width:24%;">분류</th>
                  <th style="width:14%;">우선</th>
                  <th style="width:14%;">내 진행</th>
                  <th style="width:14%;">목표</th>
                </tr>
              </thead>
              <tbody id="targetsBody"></tbody>
            </table>
          </div>
        </div>
        <div>
          <div class="detail-title">
            <div>
              <div class="label-title" id="detailLabel">라벨 선택</div>
              <div class="muted" id="detailSub">목록에서 수어를 클릭하세요.</div>
            </div>
            <span class="pill" id="detailProgress">0/0</span>
          </div>
          <div class="detail-grid" id="detailGrid"></div>
          <div class="media" id="mediaBox"></div>
        </div>
      </div>
      <div class="nav-row">
        <button id="selectPrevBtn" class="back">수집자 변경</button>
        <button id="selectNextBtn" class="next" disabled>다음 →</button>
      </div>
    </section>

    <section class="step" id="stepRecord">
      <div class="step-head">
        <h2 id="recordModalTitle">영상 확인하고 녹화 준비</h2>
        <div class="guide"><span class="pulse-dot"></span>체크를 모두 마친 뒤 다음을 누르면 녹화를 시작할 수 있습니다.</div>
      </div>
      <div class="record-layout">
        <div class="record-media-col">
          <div class="media" id="recordMediaBox"></div>
        </div>
        <div class="record-action-col">
          <div class="selected-summary" hidden>
            <div class="name" id="recordLabel">라벨 선택</div>
            <div class="muted" id="recordSub">이전 단계에서 수어를 선택하세요.</div>
            <span class="pill" id="recordProgressPill">0/0</span>
          </div>
          <div class="record-guide" id="recordGuideBox" hidden></div>
          <div class="checks">
            <label class="check-row"><input type="checkbox" class="ready-check" id="checkMedia"><span id="checkMediaText">선택한 수어의 참고 파일을 확인했습니다.</span></label>
            <label class="check-row"><input type="checkbox" class="ready-check" id="checkLabel"><span id="checkLabelText">현재 라벨명과 내 목표 횟수를 확인했습니다.</span></label>
            <label class="check-row"><input type="checkbox" class="ready-check" id="checkPosture"><span id="checkPostureText">서서 시작 자세를 잡았고, 카운트다운 후 바로 동작할 준비가 됐습니다.</span></label>
          </div>
          <div class="record-next-panel">
            <button id="recordBtn" class="primary" disabled>다음</button>
            <span id="recordMessage" hidden>확인 체크가 끝나면 다음으로 진행할 수 있습니다.</span>
          </div>
        </div>
      </div>
      <div class="record-panel" hidden>
        <div class="progress-track"><div class="progress-bar" id="recordProgress"></div></div>
        <div class="metrics" id="recordMetrics"></div>
        <div class="sensor-panel" id="recordSensorPanel" hidden></div>
        <div id="recordQualityBox" class="quality-panel" hidden></div>
      </div>
      <div class="nav-row">
        <button id="recordPrevBtn" class="back">← 이전 단계</button>
      </div>
    </section>
  </main>

  <div class="modal-backdrop" id="gloveCheckModal" hidden>
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="gloveCheckTitle">
      <div class="modal-head">
        <div>
          <h2 id="gloveCheckTitle">장갑 점검</h2>
          <div class="mini-note">양손 유효 손가락을 하나씩 굽혔다 펴세요. 선택 카드로 표시된 센서는 OK가 아니어도 진행됩니다.</div>
        </div>
      </div>
      <div class="message warn" id="gloveModalMessage">점검 준비 중입니다.</div>
      <div class="metrics" id="gloveMetrics"></div>
      <div class="sensor-panel" id="gloveSensorPanel" hidden></div>
      <div class="modal-actions">
        <button id="gloveStartBtn" class="primary">점검 시작</button>
        <button id="gloveRetryBtn" class="back" hidden>다시 점검</button>
        <button id="gloveNextBtn" class="primary" hidden disabled>다음 단계</button>
        <button id="gloveCancelBtn" class="danger">점검 취소</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="subjectModal" hidden>
    <div class="modal record-review-modal" role="dialog" aria-modal="true" aria-labelledby="subjectModalTitle">
      <div class="modal-head">
        <div>
          <h2 id="subjectModalTitle">수집자 선택</h2>
          <div class="mini-note">본인 이름을 선택해야 장갑 점검을 시작할 수 있습니다.</div>
        </div>
      </div>
      <div class="modal-select">
        <label>
          수집자
          <select id="subjectSelect"></select>
        </label>
        <div class="message warn" id="subjectModalMessage">수집자를 선택하세요.</div>
      </div>
      <div class="modal-actions">
        <button id="subjectNextBtn" class="primary" disabled>다음</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="infoPopupModal" hidden>
    <div class="modal record-review-modal" role="alertdialog" aria-modal="true" aria-labelledby="infoPopupTitle">
      <div class="modal-head">
        <div>
          <h2 id="infoPopupTitle">확인</h2>
          <div class="mini-note">확인 후 계속 진행하세요.</div>
        </div>
      </div>
      <div id="infoPopupBody" class="message ok">확인했습니다.</div>
      <div class="modal-actions">
        <button id="infoPopupOkBtn" class="primary">확인</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="collectionSummaryModal" hidden>
    <div class="modal record-review-modal" role="dialog" aria-modal="true" aria-labelledby="collectionSummaryTitle">
      <div class="modal-head">
        <div>
          <h2 id="collectionSummaryTitle">수집 내용 확인</h2>
          <div class="mini-note">아래 내용으로 계속 진행합니다.</div>
        </div>
      </div>
      <div id="collectionSummaryBody" class="summary-list"></div>
      <div class="message warn" style="margin-top:12px;">수어 목록에서 목표 횟수를 채우지 않은 항목만 선택할 수 있습니다.</div>
      <div class="modal-actions">
        <button id="collectionSummaryOkBtn" class="primary">확인하고 수어 선택</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="recordStartModal" hidden>
    <div class="modal record-review-modal" role="dialog" aria-modal="true" aria-labelledby="recordStartTitle">
      <div class="modal-head">
        <div>
          <h2 id="recordStartTitle">녹화를 시작할까요?</h2>
          <div class="mini-note" id="recordStartSub">카운트다운 후 바로 동작을 시작합니다.</div>
        </div>
      </div>
      <div id="recordStartBody" class="quality-panel ok"></div>
      <div class="modal-actions">
        <button id="recordStartConfirmBtn" class="primary">시작</button>
        <button id="recordStartCancelBtn" class="back">아직 준비 안 됨</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="recordStatusModal" hidden>
    <div class="modal record-live-modal" role="dialog" aria-modal="true" aria-labelledby="recordStatusTitle">
      <div class="modal-head">
        <div>
          <h2 id="recordStatusTitle">녹화 중입니다</h2>
          <div class="mini-note" id="recordStatusSub">화면을 닫지 말고 끝날 때까지 기다려주세요.</div>
        </div>
      </div>
      <div id="recordStatusBody" class="quality-panel warn">준비 중입니다.</div>
      <div id="recordCountdownDisplay" class="countdown-display" hidden>
        <div>
          <div id="recordCountdownNumber" class="countdown-number">3</div>
          <div class="countdown-caption">초 뒤 시작</div>
        </div>
      </div>
      <div class="progress-track"><div class="progress-bar" id="recordStatusProgress"></div></div>
      <div class="metrics" id="recordStatusMetrics"></div>
      <div class="sensor-panel" id="recordStatusSensorPanel" hidden></div>
    </div>
  </div>

  <div class="modal-backdrop" id="recordReviewModal" hidden>
    <div class="modal record-review-modal" role="dialog" aria-modal="true" aria-labelledby="recordReviewTitle">
      <div class="modal-head">
        <div>
          <h2 id="recordReviewTitle">저장할까요?</h2>
          <div class="mini-note" id="recordReviewSub">이번 녹화 결과를 확인하세요.</div>
        </div>
      </div>
      <div id="recordReviewBody" class="quality-panel"></div>
      <div class="modal-actions" id="recordReviewPendingActions">
        <button id="recordReviewRepeatBtn" class="primary">저장하고 바로 다시</button>
        <button id="recordReviewDiscardBtn" class="danger">저장하지 않고 바로 다시</button>
        <button id="recordReviewSelectBtn" class="back">저장하고 다른 수어 선택</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="chromeGuideModal" hidden>
    <div class="modal record-review-modal" role="dialog" aria-modal="true" aria-labelledby="chromeGuideTitle">
      <div class="modal-head">
        <div>
          <h2 id="chromeGuideTitle">Chrome / USB 연결 안내</h2>
          <div class="mini-note">팀원은 Chrome으로 열고, 장갑 USB를 연결한 상태에서 진행합니다.</div>
        </div>
      </div>
      <ul class="guide-list">
        <li>이 수집기는 Python 실행 파일이 장갑 시리얼 포트를 자동으로 연결합니다. 보통 Chrome에서 별도의 시리얼 포트 권한을 켤 필요는 없습니다.</li>
        <li>만약 Chrome 또는 Windows 권한 창이 뜨면 허용을 누르고, 목록에서는 USB Serial, ESP32, CH340, CP210x처럼 보이는 장치를 선택하세요.</li>
        <li>화면에 포트 자동 탐색 중이 오래 보이면 장갑 진단을 눌러 COM 포트와 30열 데이터 수신 상태를 확인하세요.</li>
        <li>COM 포트는 보이지만 열리지 않거나 데이터가 없으면 Recover_Right_Glove.bat을 실행한 뒤 BOOT+RESET으로 오른손 펌웨어를 다시 올리세요.</li>
        <li>Windows에서 포트가 전혀 잡히지 않으면 장갑 모듈의 USB 드라이버가 빠진 경우일 수 있습니다. 이 경우 오류 화면을 캡처해서 공유하세요.</li>
      </ul>
      <div class="modal-actions">
        <button id="chromeGuideCloseBtn" class="primary">확인하고 시작</button>
      </div>
    </div>
  </div>

<script>
let settings = {};
let targets = [];
let selected = null;
let gloveOk = false;
let currentJobId = "";
let pollTimer = null;
let gloveCheckTimer = null;
let gloveCheckRunning = false;
let glovePollInFlight = false;
let heartbeatInFlight = false;
let currentStep = 2;
let activeMedia = [];
let currentReviewJob = null;
let infoPopupResolve = null;
let latestModelStatus = null;
const MODEL_LIVE_TEST_SECONDS = 3;

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const { timeoutMs = 10000, ...fetchOptions } = options;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(path, {
      ...fetchOptions,
      headers: { "Content-Type": "application/json", ...(fetchOptions.headers || {}) },
      signal: controller.signal,
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error("앱 응답 시간이 초과되었습니다. 잠시 후 다시 시도하세요.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

function setMessage(id, text, kind = "") {
  const el = $(id);
  el.textContent = text;
  el.className = `message ${kind}`.trim();
}

function subjectName(value = "") {
  return (settings.subjects && settings.subjects[value]) || value || "선택 필요";
}

function updateSubjectDisplay() {
  const value = $("subjectSelect") ? $("subjectSelect").value : (settings.subject || "");
  $("subjectDisplay").textContent = value ? subjectName(value) : "선택 필요";
  $("subjectNextBtn").disabled = !value;
  $("subjectModalMessage").textContent = value
    ? `${subjectName(value)} 수집자로 진행합니다.`
    : "수집자를 선택하세요.";
  $("subjectModalMessage").className = `message ${value ? "ok" : "warn"}`;
}

function showSubjectModal() {
  $("subjectModal").hidden = false;
  updateSubjectDisplay();
  setTimeout(() => $("subjectSelect").focus(), 0);
}

function closeSubjectModal() {
  if (!$("subjectSelect").value) {
    $("subjectModalMessage").textContent = "수집자를 선택해야 다음으로 진행할 수 있습니다.";
    $("subjectModalMessage").className = "message warn";
    return;
  }
  $("subjectModal").hidden = true;
}

function showInfoPopup(title, text, kind = "ok") {
  if (infoPopupResolve) {
    const resolve = infoPopupResolve;
    infoPopupResolve = null;
    resolve();
  }
  $("infoPopupTitle").textContent = title;
  $("infoPopupBody").textContent = text;
  $("infoPopupBody").className = `message ${kind}`.trim();
  $("infoPopupModal").hidden = false;
  setTimeout(() => $("infoPopupOkBtn").focus(), 0);
  return new Promise((resolve) => {
    infoPopupResolve = resolve;
  });
}

function closeInfoPopup() {
  $("infoPopupModal").hidden = true;
  if (infoPopupResolve) {
    const resolve = infoPopupResolve;
    infoPopupResolve = null;
    resolve();
  }
}

function summaryRowHtml(key, value) {
  return `
    <div class="summary-row">
      <div class="k">${escapeHtml(key)}</div>
      <div class="v">${escapeHtml(value)}</div>
    </div>
  `;
}

function showCollectionSummaryModal() {
  const subject = subjectName($("subjectSelect").value);
  const port = settings.connected_port || "자동 탐색";
  const duration = settings.duration_seconds || 5;
  const countdown = settings.countdown_seconds || 3;
  const remaining = targets.filter((target) => target.missing_count > 0).length;
  $("collectionSummaryBody").innerHTML = [
    summaryRowHtml("수집자", subject),
    summaryRowHtml("수집 자세", "서서 수집"),
    summaryRowHtml("녹화 시간", `${countdown}초 카운트다운 후 ${duration}초 녹화`),
    summaryRowHtml("장갑 연결", port),
    summaryRowHtml("진행 방식", "수어 선택 → 영상 확인 → 체크 완료 → 녹화 → 저장 여부 선택"),
    summaryRowHtml("남은 수어", `${remaining}개 항목을 선택할 수 있습니다.`),
  ].join("");
  $("collectionSummaryModal").hidden = false;
  logClientEvent("collection_summary_opened", { participant: $("subjectSelect").value, port });
  setTimeout(() => $("collectionSummaryOkBtn").focus(), 0);
}

function closeCollectionSummaryModal() {
  $("collectionSummaryModal").hidden = true;
  logClientEvent("collection_summary_confirmed", { participant: $("subjectSelect").value });
  showStep(2);
}

async function notifyMessage(id, text, kind = "", title = "") {
  setMessage(id, text, kind);
  logClientEvent("message_shown", { target: id, text, kind, title });
}

function logClientEvent(action, details = {}) {
  const payload = {
    action,
    detail_type: "client",
    client_time: new Date().toISOString(),
    page_step: currentStep,
    browser: navigator.userAgent,
    participant: $("subjectSelect") ? $("subjectSelect").value : "",
    label: selected ? selected.label : "",
    ...details,
  };
  fetch("/api/log", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    keepalive: true,
  }).catch(() => {});
}

function setPill(id, text, kind = "") {
  const el = $(id);
  el.textContent = text;
  el.className = `pill ${kind}`.trim();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function modelMetricHtml(value, caption, kind = "") {
  return `<div class="metric ${kind}"><div class="num">${escapeHtml(value)}</div><div class="cap">${escapeHtml(caption)}</div></div>`;
}

function modelListHtml(items) {
  if (!items || !items.length) return "<div class=\"muted\">없음</div>";
  return `<ul class="model-list">${items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`;
}

function labelCountText(labelCounts) {
  const entries = Object.entries(labelCounts || {});
  if (!entries.length) return "아직 저장된 CSV가 없습니다.";
  return entries.map(([label, count]) => `${label} ${count}회`).join(", ");
}

function renderModelStatus(data) {
  latestModelStatus = data;
  const requirements = data.requirements || {};
  const readyKind = data.ready ? "ok" : "warn";
  const activeSaved = data.active_target_saved || 0;
  const activeTotal = data.active_target_total || requirements.active_target_total || 0;
  const activeRemaining = data.active_target_remaining || 0;
  $("modelSummary").innerHTML = [
    modelMetricHtml(data.valid_sessions || 0, "유효 CSV 세션"),
    modelMetricHtml(Object.keys(data.label_counts || {}).length, "수집된 라벨"),
    modelMetricHtml(activeTotal ? `${activeSaved}/${activeTotal}` : "-", "목표 진행"),
    modelMetricHtml(data.ready ? "가능" : "대기", "학습 상태"),
  ].join("");
  $("modelRequirements").className = `model-result ${readyKind}`;
  $("modelRequirements").innerHTML = `
    <h3>필요 최소 조건</h3>
    <div>최소 ${requirements.min_labels || 2}개 라벨, 라벨별 ${requirements.min_sessions_per_label || 3}회 이상, 세션당 ${requirements.min_rows_per_session || 50}행 이상이 필요합니다. 실제 학습은 활성 라벨 ${requirements.active_label_count || 0}개 목표 ${activeTotal || 0}세션을 모두 채운 뒤 진행합니다.</div>
    <div class="small-facts">
      <span class="fact">현재: ${escapeHtml(labelCountText(data.label_counts))}</span>
      <span class="fact">목표: ${activeSaved}/${activeTotal || 0}, 남음 ${activeRemaining}</span>
    </div>
    ${data.blockers && data.blockers.length ? `<h3 style="margin-top:10px;">막힌 조건</h3>${modelListHtml(data.blockers)}` : ""}
    ${data.warnings && data.warnings.length ? `<h3 style="margin-top:10px;">주의</h3>${modelListHtml(data.warnings)}` : ""}
  `;
  const report = data.last_report || (data.trained ? data : null);
  if (report && report.trained_at) {
    const kind = report.quality || (report.accuracy >= 0.75 ? "ok" : "warn");
    const rows = (report.results || []).map((item) => `
      <div class="prediction-row">
        <span>${escapeHtml(item.actual)} → ${escapeHtml(item.predicted)}${item.correct ? " OK" : " 확인 필요"}</span>
        <span>${escapeHtml(item.confidence)}%</span>
      </div>
    `).join("");
    $("modelResult").className = `model-result ${kind}`;
    $("modelResult").innerHTML = `
      <h3>최근 빠른 학습/검증 결과</h3>
      <div>정확도 ${report.accuracy_percent}% (${report.correct}/${report.test_count}), 학습 ${report.train_count}개, 검증 ${report.test_count}개</div>
      <div class="muted">학습 시각: ${escapeHtml(report.trained_at)}</div>
      <div class="prediction-list">${rows}</div>
    `;
  } else {
    $("modelResult").className = "model-result";
    $("modelResult").innerHTML = `
      <h3>아직 학습 전</h3>
      <div>조건이 충족되면 빠른 학습/검증을 눌러 현재 데이터셋이 라벨을 구분하는지 확인할 수 있습니다.</div>
    `;
  }
  $("modelTrainBtn").disabled = !data.ready;
  $("modelLiveTestBtn").disabled = !data.ready || !settings.connected_port;
}

async function loadModelStatus() {
  const data = await api("/api/model/status");
  renderModelStatus(data);
  return data;
}

async function trainQuickModel() {
  $("modelTrainBtn").disabled = true;
  $("modelResult").className = "model-result warn";
  $("modelResult").innerHTML = "<h3>학습 중</h3><div>현재 CSV를 읽고 빠른 검증 모델을 학습/평가하고 있습니다.</div>";
  const data = await api("/api/model/train", { method: "POST", body: "{}" });
  renderModelStatus(data);
}

function predictionHtml(result) {
  const prediction = result.prediction || {};
  const top = prediction.top || [];
  const expected = result.expected_label ? `예상 라벨: ${escapeHtml(result.expected_label)}` : "예상 라벨 없음";
  const matchText = result.matched === null ? "" : (result.matched ? "일치" : "불일치");
  const rows = top.map((item, index) => `
    <div class="prediction-row">
      <span>${index + 1}. ${escapeHtml(item.label)}</span>
      <span>${escapeHtml(item.confidence)}%</span>
    </div>
  `).join("");
  return `
    <h3>장갑 예측 테스트 결과 ${matchText}</h3>
    <div>${expected} · 수신 ${result.rows}개 · ${result.hz}Hz</div>
    <div class="prediction-list">${rows}</div>
  `;
}

async function runModelLiveTest() {
  $("modelLiveTestBtn").disabled = true;
  $("modelResult").className = "model-result warn";
  $("modelResult").innerHTML = `<h3>예측 테스트 중</h3><div>${MODEL_LIVE_TEST_SECONDS || 3}초 동안 장갑 데이터를 읽고 있습니다.</div>`;
  clearSensorPanel("modelLiveSensorPanel");
  try {
    const result = await api("/api/model/live-test", {
      method: "POST",
      body: JSON.stringify({
        expected_label: selected ? selected.label : "",
        duration_seconds: MODEL_LIVE_TEST_SECONDS || 3,
      }),
    });
    const kind = result.matched === false ? "warn" : "ok";
    $("modelResult").className = `model-result ${kind}`;
    $("modelResult").innerHTML = predictionHtml(result);
    renderSensorPanel("modelLiveSensorPanel", result.sensor_snapshot, "예측 테스트 센서 수치");
  } finally {
    $("modelLiveTestBtn").disabled = !(latestModelStatus && latestModelStatus.ready && settings.connected_port);
  }
}

function showStep(step, options = {}) {
  const visibleStep = step === 3 ? 3 : 2;
  currentStep = visibleStep;
  document.querySelectorAll(".step").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".step-pill").forEach((el) => el.classList.remove("active"));
  const section = visibleStep === 2 ? $("stepSelect") : $("stepRecord");
  if (section) section.classList.add("active");
  const pill = document.querySelector(`[data-step-pill="${visibleStep}"]`);
  if (pill) pill.classList.add("active");
  if (options.scroll !== false) window.scrollTo({ top: 0, behavior: "smooth" });
  playMediaVideos();
  logClientEvent("step_changed", { step: visibleStep });
  updateReady();
}

function fillSelect(select, entries, selectedValue = "") {
  select.innerHTML = "";
  for (const [value, label] of Object.entries(entries)) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = label;
    if (value === selectedValue) opt.selected = true;
    select.appendChild(opt);
  }
}

async function loadSettings(options = {}) {
  const data = options.resetSubject
    ? await api("/api/settings", { method: "POST", body: JSON.stringify({ subject: "" }) })
    : await api("/api/settings");
  settings = data.settings;
  fillSelect($("subjectSelect"), { "": "선택", ...settings.subjects }, settings.subject || "");
  $("fixedPosture").textContent = settings.fixed_posture_label || "서서 수집";
  $("fixedDuration").textContent = settings.duration_seconds;
  $("fixedCountdown").textContent = settings.countdown_seconds;
  $("fixedPort").textContent = settings.connected_port || "자동";
  updateSubjectDisplay();
  setPill(
    "syncPill",
    settings.sheets_configured ? `Sheets 자동 · 대기 ${settings.queue_count}건` : `로컬 대기 ${settings.queue_count}건`,
    settings.queue_count > 0 ? "warn" : (settings.sheets_configured ? "ok" : "")
  );
  $("syncPill").title = "클릭하면 사이트 안에서 로컬 대기 상태를 확인합니다.";
  updatePortStatus();
  updateReady();
}

function collectSettingsPayload() {
  return {
    subject: $("subjectSelect").value,
  };
}

async function saveSettings(showMessage = true) {
  const data = await api("/api/settings", {
    method: "POST",
    body: JSON.stringify(collectSettingsPayload()),
  });
  settings = data.settings;
  if (showMessage) setMessage("setupMessage", "설정을 저장했습니다.", "ok");
  updateReady();
  return data;
}

async function loadPorts() {
  await loadSettings();
}

function updatePortStatus() {
  if (settings.connected_port) {
    setPill("portPill", settings.connected_port, "ok");
    $("statusLine").textContent = `연결됨 · ${settings.connected_port}`;
  } else {
    setPill("portPill", "포트 자동 탐색 중", "warn");
    $("statusLine").textContent = "장갑 USB를 연결하면 자동으로 포트를 선택합니다.";
  }
}

async function connectPort() {
  await loadSettings();
}

function gloveDiagnoseText(data) {
  const stream = data.stream || {};
  const ports = data.ports || [];
  const portLines = ports.slice(0, 4).map((port) =>
    `${port.device || "-"} ${port.vid || ""}:${port.pid || ""} ${port.role || ""} score=${port.score}`
  );
  const leftFlex = stream.left_flex_ranges
    ? Object.entries(stream.left_flex_ranges).map(([key, value]) => `${key} ${value}`).join(", ")
    : "";
  const rightFlex = stream.right_flex_ranges
    ? Object.entries(stream.right_flex_ranges).map(([key, value]) => `${key} ${value}`).join(", ")
    : "";
  return [
    `선택 포트: ${data.selected_port || "없음"}`,
    `상태: ${stream.status || "unknown"}`,
    `30열 행: ${stream.valid_rows || 0}개`,
    `잘못된 줄: ${stream.invalid_lines || 0}개`,
    `빈 읽기: ${stream.empty_reads || 0}회`,
    leftFlex ? `왼손 flex 변화: ${leftFlex}` : "",
    rightFlex ? `오른손 flex 변화: ${rightFlex}` : "",
    stream.error ? `오류: ${stream.error}` : "",
    data.hint ? `조치: ${data.hint}` : "",
    portLines.length ? `포트 후보:\n${portLines.join("\n")}` : "포트 후보: 없음",
  ].filter(Boolean).join("\n");
}

async function runGloveDiagnose() {
  const button = $("gloveDiagnoseBtn");
  button.disabled = true;
  setMessage("setupMessage", "장갑 포트와 30열 데이터 수신 상태를 진단 중입니다.", "warn");
  try {
    const data = await api("/api/glove-diagnose", { timeoutMs: 20000 });
    const status = data.stream && data.stream.status;
    const kind = status === "ok" ? "ok" : "warn";
    const message = data.hint || "진단이 끝났습니다.";
    setMessage("setupMessage", message, kind);
    await showInfoPopup("장갑 진단 결과", gloveDiagnoseText(data), kind);
    if (status === "ok") {
      await loadSettings();
    }
  } finally {
    button.disabled = false;
  }
}

function fingerLabel(key) {
  const side = key.startsWith("L_") ? "왼손" : "오른손";
  const names = {
    F1: "엄지",
    F2: "검지",
    F3: "중지",
    F4: "약지",
    F5: "소지",
  };
  const finger = key.split("_")[1] || "";
  return `${side} ${names[finger] || finger}`;
}

function fingerCardHtml(key, value) {
  const range = Number(value || 0);
  const optional = OPTIONAL_FLEX_KEYS.has(key);
  const monitorOnly = MONITOR_ONLY_FLEX_KEYS.has(key);
  const ok = !monitorOnly && range >= 30;
  const cardClass = monitorOnly ? "monitor" : (ok ? "ok" : "warn");
  const width = Math.max(4, Math.min(100, Math.round((range / 500) * 100)));
  return `
    <div class="finger-card ${cardClass}">
      <div class="finger-name">${escapeHtml(fingerLabel(key))}</div>
      <div class="finger-value">
        <span>${range.toFixed(1)}</span>
        <span class="state">${optional ? "선택" : (monitorOnly ? "확인" : (ok ? "OK" : "부족"))}</span>
      </div>
      <div class="finger-bar"><span style="width:${width}%"></span></div>
    </div>
  `;
}

const SENSOR_GROUPS = [
  { title: "왼손 IMU", keys: ["L_Ax", "L_Ay", "L_Az", "L_Gx", "L_Gy", "L_Gz", "L_Mx", "L_My", "L_Mz"] },
  { title: "왼손 손가락/배터리", keys: ["L_F1", "L_F2", "L_F3", "L_F4", "L_F5", "L_Bat"] },
  { title: "오른손 IMU", keys: ["R_Ax", "R_Ay", "R_Az", "R_Gx", "R_Gy", "R_Gz", "R_Mx", "R_My", "R_Mz"] },
  { title: "오른손 손가락/배터리", keys: ["R_F1", "R_F2", "R_F3", "R_F4", "R_F5", "R_Bat"] },
];
const ACTIVE_FLEX_ORDER = ["L_F1", "L_F2", "L_F4", "L_F5", "R_F1", "R_F2", "R_F3", "R_F4", "R_F5"];
const DISPLAY_FLEX_ORDER = ["L_F1", "L_F2", "L_F3", "L_F4", "L_F5", "R_F1", "R_F2", "R_F3", "R_F4", "R_F5"];
const OPTIONAL_FLEX_KEYS = new Set(["L_F1", "L_F4"]);
const MONITOR_ONLY_FLEX_KEYS = new Set(["L_F1", "L_F3", "L_F4"]);
const ACTIVE_FLEX_TARGET_COUNT = ACTIVE_FLEX_ORDER.filter((key) => !OPTIONAL_FLEX_KEYS.has(key)).length;

function formatSensorNumber(value, key) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "-";
  if (key.endsWith("_Bat")) return number.toFixed(2);
  if (key.includes("_F")) return number.toFixed(0);
  return number.toFixed(2);
}

function sensorRangeClass(key, value) {
  if (key.endsWith("_Bat")) return "battery";
  const range = Number(value || 0);
  const threshold = key.includes("_F") ? 30 : 0.05;
  return range >= threshold ? "moving" : "still";
}

function sensorRowHtml(snapshot, key) {
  const latest = snapshot.latest || {};
  const ranges = snapshot.ranges || {};
  const rangeClass = sensorRangeClass(key, ranges[key]);
  return `
    <tr>
      <td class="sensor-name">${escapeHtml(key)}</td>
      <td class="sensor-now">${escapeHtml(formatSensorNumber(latest[key], key))}</td>
      <td class="sensor-range ${rangeClass}">${escapeHtml(formatSensorNumber(ranges[key], key))}</td>
    </tr>
  `;
}

function clearSensorPanel(id) {
  const panel = $(id);
  if (!panel) return;
  panel.hidden = true;
  panel.innerHTML = "";
}

function renderSensorPanel(id, snapshot, title = "실시간 센서 수치") {
  const panel = $(id);
  const sampleCount = Number(snapshot && snapshot.sample_count ? snapshot.sample_count : 0);
  if (!panel) return;
  if (!snapshot || sampleCount <= 0) {
    clearSensorPanel(id);
    return;
  }
  const updatedAt = snapshot.updated_at ? new Date(snapshot.updated_at).toLocaleTimeString() : "-";
  const groupsHtml = SENSOR_GROUPS.map((group) => `
    <div class="sensor-section">
      <h3>${escapeHtml(group.title)}</h3>
      <table class="sensor-table">
        <thead><tr><th>센서</th><th>현재값</th><th>변화폭</th></tr></thead>
        <tbody>${group.keys.map((key) => sensorRowHtml(snapshot, key)).join("")}</tbody>
      </table>
    </div>
  `).join("");
  panel.hidden = false;
  panel.innerHTML = `
    <div class="sensor-panel-head">
      <div class="sensor-panel-title">${escapeHtml(title)}</div>
      <div class="sensor-panel-sub">샘플 ${sampleCount}개 · 최신 ${escapeHtml(updatedAt)} · 변화폭은 이번 체크/녹화 시작 이후 기준</div>
    </div>
    <div class="sensor-grid">${groupsHtml}</div>
  `;
}

function renderGloveMetrics(result) {
  const passed = Boolean(result.check_ok || result.state === "passed");
  const balance = result.flex_balance || {};
  const calibration = result.flex_calibration || settings.flex_calibration || {};
  const ranges = result.flex_ranges || {};
  const active = DISPLAY_FLEX_ORDER.map((key) => fingerCardHtml(key, ranges[key])).join("");
  const requiredFlexCount = Number(result.required_flex_count || ACTIVE_FLEX_TARGET_COUNT);
  const calibrationTotal = Number(calibration.total_count || ACTIVE_FLEX_TARGET_COUNT);
  $("gloveMetrics").innerHTML = `
    <div class="metric"><div class="num">${result.row_count}</div><div class="cap">수신 행</div></div>
    <div class="metric"><div class="num">${result.hz}</div><div class="cap">Hz</div></div>
    <div class="metric"><div class="num">${result.flex_pass_count}/${requiredFlexCount}</div><div class="cap">양손 Flex 변화</div></div>
    <div class="metric"><div class="num">${passed ? "OK" : "확인"}</div><div class="cap">${result.message}</div></div>
    <div class="metric"><div class="num">${Number(balance.avg_range || 0).toFixed(1)}</div><div class="cap">양손 평균 변화</div></div>
    <div class="metric"><div class="num">${calibration.ready_count || 0}/${calibrationTotal}</div><div class="cap">Flex 보정 채널</div></div>
    <div class="finger-panel">
      <h3>양손 손가락별 움직임 범위</h3>
      <div class="finger-grid">${active}</div>
      <div class="mini-note" style="margin-top:8px;">각 손가락의 flex 센서 변화량입니다. 선택 센서는 점검 통과 조건에서 제외됩니다.</div>
    </div>
  `;
  renderSensorPanel("gloveSensorPanel", result.sensor_snapshot, "실시간 센서 수치");
}

function setGloveModalMessage(text, kind = "warn") {
  $("gloveModalMessage").textContent = text;
  $("gloveModalMessage").className = `message ${kind}`.trim();
}

function showGloveCheckModal() {
  $("gloveCheckModal").hidden = false;
  $("gloveMetrics").innerHTML = "";
  clearSensorPanel("gloveSensorPanel");
  $("gloveStartBtn").hidden = false;
  $("gloveRetryBtn").hidden = true;
  $("gloveNextBtn").hidden = true;
  $("gloveNextBtn").disabled = true;
  $("gloveCancelBtn").textContent = "닫기";
  $("gloveCancelBtn").disabled = false;
  setGloveModalMessage("점검 준비 중입니다.", "warn");
  setTimeout(() => $("gloveStartBtn").focus(), 0);
}

function closeGloveCheckModal() {
  if (gloveCheckRunning) {
    cancelGloveCheck().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
    return;
  }
  $("gloveCheckModal").hidden = true;
}

function setGloveCheckRunning(running) {
  gloveCheckRunning = running;
  $("gloveCheckBtn").disabled = running || !$("subjectSelect").value;
  $("gloveStartBtn").hidden = running;
  $("gloveRetryBtn").hidden = true;
  $("gloveNextBtn").hidden = true;
  $("gloveNextBtn").disabled = true;
  $("gloveCancelBtn").textContent = running ? "점검 취소" : "닫기";
  $("gloveCancelBtn").disabled = false;
}

function showGloveRetry(message, kind = "bad") {
  gloveOk = false;
  setGloveCheckRunning(false);
  $("gloveStartBtn").hidden = true;
  $("gloveRetryBtn").hidden = false;
  $("gloveNextBtn").hidden = true;
  $("gloveNextBtn").disabled = true;
  $("gloveCancelBtn").textContent = "닫기";
  $("gloveCancelBtn").disabled = false;
  setGloveModalMessage(message, kind);
  setTimeout(() => $("gloveRetryBtn").focus(), 0);
}

function stopGlovePolling() {
  if (gloveCheckTimer) {
    clearInterval(gloveCheckTimer);
    gloveCheckTimer = null;
  }
}

async function pollGloveCheck() {
  if (glovePollInFlight) return;
  glovePollInFlight = true;
  try {
    const status = await api("/api/glove-check/status");
    renderGloveMetrics(status);
    if (status.state === "passed") {
      stopGlovePolling();
      gloveOk = true;
      setGloveCheckRunning(false);
      $("gloveStartBtn").hidden = true;
      $("gloveRetryBtn").hidden = false;
      $("gloveNextBtn").hidden = false;
      $("gloveNextBtn").disabled = false;
      $("gloveCancelBtn").disabled = true;
      setGloveModalMessage("양손 유효 손가락 움직임이 확인되었습니다.", "ok");
      setMessage("setupMessage", "장갑 점검이 완료되었습니다. 다음 단계로 진행할 수 있습니다.", "ok");
    } else if (status.state === "cancelled") {
      stopGlovePolling();
      showGloveRetry("장갑 점검을 취소했습니다. 다시 점검을 누르면 바로 재시도합니다.", "warn");
      setMessage("setupMessage", "장갑 점검을 취소했습니다. 다시 점검하세요.", "warn");
    } else if (status.state === "error" || status.state === "failed" || (status.done && !status.check_ok)) {
      stopGlovePolling();
      const message = status.message || "장갑 점검에 실패했습니다. 다시 점검을 눌러 재시도하세요.";
      showGloveRetry(message, "bad");
      setMessage("setupMessage", message, "bad");
    }
  } finally {
    glovePollInFlight = false;
  }
  updateReady();
}

async function runGloveCheck() {
  const subject = $("subjectSelect").value;
  if (!subject) {
    gloveOk = false;
    await notifyMessage("setupMessage", "수집자를 먼저 선택해야 장갑 점검을 시작할 수 있습니다.", "warn");
    updateReady();
    return;
  }
  await saveSettings(false);
  gloveOk = false;
  stopGlovePolling();
  showGloveCheckModal();
  setGloveCheckRunning(true);
  setGloveModalMessage("양손 유효 손가락 카드가 모두 OK가 될 때까지 하나씩 굽혔다 펴세요.", "warn");
  setMessage("setupMessage", "장갑 점검 창에서 손가락 움직임을 확인하세요.", "warn");
  try {
    const result = await api("/api/glove-check/start", {
      method: "POST",
      body: JSON.stringify({ subject }),
    });
    renderGloveMetrics(result);
    gloveCheckTimer = setInterval(() => {
      pollGloveCheck().catch((err) => {
        stopGlovePolling();
        showGloveRetry(`${err.message} 다시 점검을 눌러 재시도하세요.`, "bad");
        notifyMessage("setupMessage", err.message, "bad");
        updateReady();
      });
    }, 250);
    await pollGloveCheck();
  } catch (err) {
    showGloveRetry(`${err.message} 다시 점검을 눌러 재시도하세요.`, "bad");
    throw err;
  } finally {
    updateReady();
  }
}

async function cancelGloveCheck() {
  const wasRunning = gloveCheckRunning || Boolean(gloveCheckTimer);
  stopGlovePolling();
  if (!wasRunning) {
    $("gloveCheckModal").hidden = true;
    updateReady();
    return;
  }
  gloveOk = false;
  setGloveCheckRunning(false);
  $("gloveCancelBtn").disabled = true;
  $("gloveCheckModal").hidden = true;
  setMessage("setupMessage", "장갑 점검을 취소했습니다. 장갑 점검 버튼으로 다시 시작할 수 있습니다.", "warn");
  updateReady();
  try {
    await api("/api/glove-check/cancel", { method: "POST", body: "{}", timeoutMs: 3000 });
  } catch (err) {
    setMessage("setupMessage", `점검 창은 닫았지만 취소 응답 확인이 늦습니다: ${err.message}`, "warn");
  }
}

async function confirmSubjectSelection() {
  const value = $("subjectSelect").value;
  if (!value) {
    updateSubjectDisplay();
    return;
  }
  selected = null;
  gloveOk = false;
  if (gloveCheckTimer) {
    await api("/api/glove-check/cancel", { method: "POST", body: "{}" }).catch(() => {});
    stopGlovePolling();
    setGloveCheckRunning(false);
    closeGloveCheckModal();
  }
  await saveSettings(false);
  updateSubjectDisplay();
  await loadTargets();
  closeSubjectModal();
  const display = subjectName(value);
  setMessage("setupMessage", `${display} 수집자를 선택했습니다.`, "ok");
  logClientEvent("subject_confirmed", { participant: value, participant_name: display });
  showGloveCheckModal();
  setGloveModalMessage(`${display} 수집자가 선택되었습니다. 점검 시작을 누르세요.`, "ok");
  updateReady();
}

async function loadTargets(options = {}) {
  const previousLabel = selected ? selected.label : "";
  const data = await api("/api/targets");
  targets = data.targets;
  $("targetCountPill").textContent = `${targets.length}개`;
  renderTargets();
  const previousTarget = targets.find((target) => target.label === previousLabel);
  if (previousTarget && previousTarget.missing_count > 0) {
    selectTarget(previousLabel, { preserveChecks: Boolean(options.preserveChecks) });
  } else {
    clearSelection();
  }
}

function renderTargets() {
  const body = $("targetsBody");
  body.innerHTML = "";
  for (const target of targets) {
    const completed = target.missing_count <= 0;
    const tr = document.createElement("tr");
    tr.className = `target-row ${selected && selected.label === target.label ? "selected" : ""} ${completed ? "disabled" : ""}`;
    tr.setAttribute("aria-disabled", completed ? "true" : "false");
    tr.title = completed ? "목표 횟수를 채워 선택할 수 없습니다." : "";
    if (!completed) tr.onclick = () => selectTarget(target.label);
    const progressKind = completed ? "ok" : "";
    tr.innerHTML = `
      <td title="${escapeHtml(target.label)}">${escapeHtml(target.label)}</td>
      <td title="${escapeHtml(target.category)}">${escapeHtml(target.category)}</td>
      <td>${target.priority}</td>
      <td><span class="pill ${progressKind}">${target.subject_count}</span></td>
      <td>${target.target_count}</td>
    `;
    body.appendChild(tr);
  }
}

function fieldHtml(k, v) {
  return `<div class="field"><div class="k">${escapeHtml(k)}</div><div class="v">${escapeHtml(v || "없음")}</div></div>`;
}

function resetChecks(checked = false) {
  document.querySelectorAll(".ready-check").forEach((el) => { el.checked = checked; });
  updateReady();
}

function clearSelection() {
  selected = null;
  activeMedia = [];
  hideRecordReviewModal();
  $("detailLabel").textContent = "라벨 선택";
  $("detailSub").textContent = "목록에서 수어를 클릭하세요.";
  $("detailProgress").textContent = "0/0";
  $("detailProgress").className = "pill";
  $("detailGrid").innerHTML = "";
  $("mediaBox").innerHTML = `<div class="message">왼쪽 목록에서 수어를 선택하면 참고 자료가 표시됩니다.</div>`;
  $("recordLabel").textContent = "라벨 선택";
  $("recordSub").textContent = "이전 단계에서 수어를 선택하세요.";
  $("recordProgressPill").textContent = "0/0";
  $("recordProgressPill").className = "pill";
  $("recordMediaBox").innerHTML = "";
  $("recordGuideBox").innerHTML = "";
  $("recordGuideBox").className = "record-guide";
  $("recordGuideBox").hidden = true;
  $("recordQualityBox").hidden = true;
  $("recordQualityBox").innerHTML = "";
  clearSensorPanel("recordSensorPanel");
  clearSensorPanel("recordStatusSensorPanel");
  resetChecks();
}

function selectTarget(label, options = {}) {
  selected = targets.find((target) => target.label === label);
  if (!selected) return;
  if (selected.missing_count <= 0 && !options.allowCompleted) {
    setMessage("recordMessage", "목표 횟수를 채운 수어입니다. 다른 수어를 선택하세요.", "warn");
    return;
  }
  logClientEvent("target_selected", {
    label: selected.label,
    category: selected.category,
    subject_count: selected.subject_count,
    target_count: selected.target_count,
    media_count: (selected.media || []).length,
  });
  renderTargets();
  $("detailLabel").textContent = selected.label;
  $("detailSub").textContent = `${selected.category} · 우선순위 ${selected.priority}`;
  $("detailProgress").textContent = `${selected.subject_count}/${selected.target_count}`;
  $("detailProgress").className = `pill ${selected.missing_count <= 0 ? "ok" : ""}`;
  $("detailGrid").innerHTML = fieldHtml("설명", selected.description);
  $("recordLabel").textContent = selected.label;
  $("recordSub").textContent = `${selected.category} · 수집자 ${settings.subject || "미선택"} · 서서 수집`;
  $("recordProgressPill").textContent = `${selected.subject_count}/${selected.target_count}`;
  $("recordProgressPill").className = `pill ${selected.missing_count <= 0 ? "ok" : ""}`;
  renderMedia(selected.media || []);
  renderRecordGuide();
  if (!options.preserveChecks) {
    resetChecks();
    $("recordQualityBox").hidden = true;
    $("recordQualityBox").innerHTML = "";
    $("recordMetrics").innerHTML = "";
    clearSensorPanel("recordSensorPanel");
    clearSensorPanel("recordStatusSensorPanel");
    $("recordProgress").style.width = "0%";
    setMessage("recordMessage", "확인 체크가 끝나면 녹화할 수 있습니다.");
  } else {
    updateReady();
  }
}

function renderMedia(media) {
  activeMedia = media;
  if (!media.length) {
    const missingHtml = textReferenceHtml(selected ? selected.label : "");
    $("mediaBox").innerHTML = missingHtml;
    $("recordMediaBox").innerHTML = missingHtml;
    return;
  }
  const item = media[0];
  $("mediaBox").innerHTML = `
    <div class="media-preview">${mediaPreviewHtml(item, "activeMediaVideo")}</div>
    <div class="mini-note">참고 영상: ${escapeHtml(item.name)}</div>
  `;
  $("recordMediaBox").innerHTML = `
    <div class="media-preview">${mediaPreviewHtml(item, "recordMediaVideo")}</div>
    <div class="mini-note">녹화 전에도 같은 영상이 자동 반복 재생됩니다.</div>
  `;
  playMediaVideos();
}

function textReferenceHtml(label) {
  const extra = {
    idle: [
      "서서 양팔을 자연스럽게 내린 상태로 유지합니다.",
      "손가락 상태는 자연스럽게 둡니다. 주먹 쥐기 또는 손가락 펴기가 아니라, 힘을 뺀 평소 손 상태입니다.",
      "선택 기준: 주먹 쥠 X / 손가락 쫙 폄 X / 자연스러운 손 O",
      "숫자나 지화처럼 보이는 손모양도 만들지 않습니다.",
      "의도적인 수어 동작 없이 5초 동안 편안하게 유지합니다. 호흡이나 아주 작은 흔들림은 괜찮습니다.",
    ],
    transition: [
      "양손을 가슴 앞 준비 위치에 둔 뒤, 다음 수어를 시작하려는 것처럼 손 위치를 자연스럽게 한 번 바꿉니다.",
      "손가락 상태는 자연스럽게 둡니다. 주먹 쥐기 또는 손가락 펴기가 아니라, 힘을 뺀 평소 손 상태입니다.",
      "선택 기준: 주먹 쥠 X / 손가락 쫙 폄 X / 자연스러운 손 O",
      "특정 수어 단어처럼 보이는 손모양을 만들지 말고, 손을 재배치하는 짧은 연결 동작만 합니다.",
      "예시: 가슴 앞에 있던 양손을 살짝 아래나 바깥쪽으로 옮긴 뒤 다시 준비 위치로 둡니다.",
    ],
    end: [
      "수어 입력을 끝낸다는 신호입니다. 양손을 가슴 앞 준비 위치에 둔 상태에서 시작합니다.",
      "처음 손가락 상태는 자연스럽게 둡니다. 주먹 쥐기 또는 손가락 펴기가 아니라, 힘을 뺀 평소 손 상태입니다.",
      "선택 기준: 주먹 쥠 X / 손가락 쫙 폄 X / 자연스러운 손 O",
      "숫자나 지화 손모양으로 시작하지 않습니다.",
      "카운트다운이 끝나면 양손을 자연스럽게 아래로 내려 idle 자세로 돌아갑니다.",
      "손을 내리는 동안에도 손가락 상태는 자연스럽게 유지합니다.",
      "마지막에는 양팔을 내린 상태로 잠깐 멈춥니다. 즉, end는 손을 내리는 움직임이고 idle은 내린 뒤 가만히 있는 상태입니다.",
    ],
  };
  const lines = extra[label] || [
    "연결된 영상 자료가 없습니다.",
    "팀에서 확정한 동작을 알고 있을 때만 수집하고, 불확실하면 건너뜁니다.",
  ];
  return `
    <div class="media-missing">
      <strong>${escapeHtml(label || "참고 영상 없음")} · 텍스트 기준</strong>
      <div>${escapeHtml(directCollectionGuide(label))}</div>
      ${lines.map((line) => `<div>${escapeHtml(line)}</div>`).join("")}
    </div>
  `;
}

function directCollectionGuide(label) {
  const guides = {
    idle: "양손을 자연스럽게 내리고, 손가락은 주먹도 펴기도 아닌 자연스러운 손 상태로 유지합니다.",
    transition: "수어 단어가 아니라 손 위치를 바꾸는 연결 동작입니다. 손가락은 주먹도 펴기도 아닌 자연스러운 손 상태로 둡니다.",
    end: "수어 입력 종료 신호입니다. 자연스러운 손 상태로 준비 자세에서 양손을 아래로 내려 idle 자세로 돌아갑니다.",
    알레르기: "다운로드된 한국수어사전 원본에는 알레르기 정확 영상이 없습니다. 팀에서 확정한 알레르기 동작을 알고 있을 때만 수집하고, 불확실하면 건너뜁니다.",
  };
  return guides[label] || "연결된 영상 파일이 없으므로 팀에서 확정한 동작을 알고 있을 때만 수집합니다. 확실하지 않으면 이 라벨은 건너뜁니다.";
}

function renderRecordGuide() {
  if (!selected) return;
  const media = selected.media || [];
  $("recordGuideBox").hidden = true;
  $("recordGuideBox").className = "record-guide";
  $("recordGuideBox").innerHTML = "";
  $("checkMediaText").textContent = media.length
    ? "참고 영상의 시작과 끝을 확인했습니다."
    : `${selected.label} 텍스트 설명을 확인했고, 그 기준으로 진행합니다.`;
  $("checkLabelText").textContent = "선택한 수어로 녹화합니다.";
  $("checkPostureText").textContent = "서서 시작 자세를 잡았고 바로 동작할 준비가 됐습니다.";
}

function mediaPreviewHtml(item, videoId) {
  return `<video id="${videoId}" controls autoplay muted loop playsinline src="${item.url}"></video>`;
}

function playMediaVideos() {
  ["activeMediaVideo", "recordMediaVideo"].forEach((id) => {
    const video = $(id);
    if (video) video.play().catch(() => {});
  });
}

function readyChecksOk() {
  return Array.from(document.querySelectorAll(".ready-check")).every((el) => el.checked);
}

function canPrepareRecording() {
  const subjectOk = Boolean($("subjectSelect").value);
  const targetOk = Boolean(selected);
  const checksOk = readyChecksOk();
  const recordBusy = Boolean(currentJobId);
  return subjectOk && targetOk && checksOk && !recordBusy;
}

function updateReady() {
  const subjectOk = Boolean($("subjectSelect").value);
  const portOk = Boolean(settings.connected_port);
  const targetOk = Boolean(selected);
  $("gloveCheckBtn").disabled = gloveCheckRunning || !subjectOk;
  $("setupNextBtn").disabled = !(subjectOk && portOk && gloveOk);
  $("selectNextBtn").disabled = !(subjectOk && targetOk);
  $("recordBtn").disabled = !canPrepareRecording();
  if (latestModelStatus) {
    $("modelTrainBtn").disabled = !latestModelStatus.ready;
    $("modelLiveTestBtn").disabled = !latestModelStatus.ready || !portOk;
  }
}

function showRecordStartConfirm() {
  if (!selected) {
    notifyMessage("recordMessage", "녹화할 수어를 먼저 선택하세요.", "warn");
    return;
  }
  if (!$("subjectSelect").value) {
    notifyMessage("recordMessage", "수집자를 먼저 선택하세요.", "warn");
    return;
  }
  if (!readyChecksOk()) {
    notifyMessage("recordMessage", "확인 체크 3개를 모두 체크하세요.", "warn");
    return;
  }
  const subject = $("subjectSelect").value || "미선택";
  const countdown = settings.countdown_seconds || 3;
  const duration = settings.duration_seconds || 5;
  const mediaName = (selected.media || []).length ? selected.media[0].name : "참고 영상 없음";
  const portText = settings.connected_port || "녹화 시작 시 자동 탐색";
  const checkText = gloveOk ? "완료" : "미완료 - 녹화 시작 시 연결을 다시 확인합니다.";
  $("recordStartSub").textContent = `${countdown}초 뒤 ${duration}초 동안 녹화합니다.`;
  $("recordStartBody").className = "quality-panel ok";
  $("recordStartBody").innerHTML = `
    <h3>${escapeHtml(selected.label)}</h3>
    <div>수집자: ${escapeHtml(subject)}</div>
    <div>자세: 서서 수집</div>
    <div>참고 파일: ${escapeHtml(mediaName)}</div>
    <div>장갑 포트: ${escapeHtml(portText)}</div>
    <div>장갑 점검: ${escapeHtml(checkText)}</div>
    <div>준비가 끝났으면 시작을 누르세요.</div>
  `;
  $("recordStartModal").hidden = false;
  logClientEvent("record_start_confirm_opened", { label: selected.label, media_name: mediaName });
  setTimeout(() => $("recordStartConfirmBtn").focus(), 0);
}

function closeRecordStartConfirm() {
  $("recordStartModal").hidden = true;
}

function showRecordStatusModal(job) {
  $("recordStatusModal").hidden = false;
  $("recordStatusMetrics").innerHTML = "";
  $("recordStatusProgress").style.width = "0%";
  clearSensorPanel("recordStatusSensorPanel");
  $("recordCountdownDisplay").hidden = true;
  renderRecordStatusModal(job);
}

function hideRecordStatusModal() {
  $("recordStatusModal").hidden = true;
  $("recordCountdownDisplay").hidden = true;
  clearSensorPanel("recordStatusSensorPanel");
}

function renderRecordStatusModal(job) {
  let title = "녹화 중입니다";
  let body = `${escapeHtml(job.label)} 동작을 수행하세요.`;
  let kind = "warn";
  $("recordCountdownDisplay").hidden = true;
  if (job.state === "countdown") {
    const totalCountdown = Math.max(1, Number(job.countdown_seconds) || settings.countdown_seconds || 3);
    const rawRemaining = Number(job.elapsed_seconds) || 0;
    const remaining = Math.max(1, Math.min(totalCountdown, Math.ceil(rawRemaining > 0 ? rawRemaining : totalCountdown)));
    title = "곧 시작합니다";
    body = "시작 자세를 잡고 기다려주세요.";
    $("recordCountdownNumber").textContent = String(remaining);
    $("recordCountdownDisplay").hidden = false;
  } else if (job.state === "recording") {
    title = "지금 동작하세요";
    body = `${escapeHtml(job.label)} 녹화 중입니다.`;
  } else if (job.state === "needs_review") {
    title = "녹화가 끝났습니다";
    body = "결과를 확인한 뒤 저장 여부를 선택하세요.";
    kind = job.quality_ok ? "ok" : "warn";
  } else if (["saved", "discarded"].includes(job.state)) {
    title = job.state === "saved" ? "저장했습니다" : "저장하지 않았습니다";
    body = job.file_name || job.error || "";
    kind = job.state === "saved" ? "ok" : "warn";
  } else if (["dropped", "error"].includes(job.state)) {
    title = "다시 확인이 필요합니다";
    body = job.error || "녹화 중 문제가 발생했습니다.";
    kind = "bad";
  }
  $("recordStatusTitle").textContent = title;
  $("recordStatusBody").className = `quality-panel ${kind}`;
  $("recordStatusBody").innerHTML = `<h3>${escapeHtml(job.label)}</h3><div>${escapeHtml(body)}</div>`;
}

async function startRecording() {
  await saveSettings(false);
  if (!selected) {
    await notifyMessage("recordMessage", "녹화할 수어를 먼저 선택하세요.", "warn");
    return;
  }
  if (!$("subjectSelect").value) {
    await notifyMessage("recordMessage", "수집자를 먼저 선택하세요.", "warn");
    return;
  }
  if (!readyChecksOk()) {
    await notifyMessage("recordMessage", "확인 체크 3개를 모두 체크하세요.", "warn");
    return;
  }
  const payload = {
    label: selected.label,
    subject: $("subjectSelect").value,
  };
  const job = await api("/api/record/start", { method: "POST", body: JSON.stringify(payload) });
  currentJobId = job.id;
  closeRecordStartConfirm();
  showRecordStatusModal(job);
  $("recordBtn").disabled = true;
  $("recordQualityBox").hidden = true;
  $("recordQualityBox").innerHTML = "";
  $("recordMetrics").innerHTML = "";
  clearSensorPanel("recordSensorPanel");
  clearSensorPanel("recordStatusSensorPanel");
  hideRecordReviewModal();
  setMessage("recordMessage", "카운트다운 중입니다.", "warn");
  logClientEvent("record_started", { label: selected.label, job_id: currentJobId });
  pollTimer = setInterval(pollRecord, 350);
}

function qualityIssueText(issue) {
  if (issue === "row_count_too_low") return "수신 행 수가 너무 적습니다. 장갑 연결과 녹화 시간을 확인하세요.";
  if (issue === "bilateral_flex_group_flat") return "양손 유효 flex 값 전체 변화가 거의 없습니다. 장갑 착용 상태와 센서선을 확인하세요.";
  if (issue === "left_flex_group_flat") return "왼손 flex 값 전체 변화가 거의 없습니다. 왼손 전원, ESP-NOW 송신, 착용 상태를 확인하세요.";
  if (issue === "right_flex_group_flat") return "오른손 flex 값 전체 변화가 거의 없습니다. 오른손 USB 연결과 착용 상태를 확인하세요.";
  if (issue.startsWith("flex_dead_")) return "일부 손가락 센서 변화량이 너무 작습니다. 해당 동작에서 손가락을 충분히 움직였는지 확인하세요.";
  if (issue.startsWith("flex_saturated_high_") || issue.startsWith("flex_saturated_low_")) return "일부 손가락 센서가 한쪽 끝값에 붙어 있습니다. 장갑 착용 상태와 센서선을 확인하세요.";
  if (issue.startsWith("imu_flat_")) return "일부 IMU 값 변화가 거의 없습니다. 손목/손 움직임이 너무 정지되어 있거나 센서가 멈췄을 수 있습니다.";
  if (issue.startsWith("low_diversity_")) return "센서 값 종류가 너무 적습니다. 같은 값만 반복 수신되는지 확인하세요.";
  return issue;
}

function flexDiagnosticText(diagnostic) {
  if (!diagnostic || !diagnostic.status || diagnostic.status === "no_data") return "";
  const status = diagnostic.status;
  const top = Array.isArray(diagnostic.active_top_moving) ? diagnostic.active_top_moving : [];
  const best = top.length ? `${top[0].channel} ${Number(top[0].range || 0).toFixed(1)}` : "";
  if (status === "left_transmission_missing") {
    return "왼손 데이터 전체가 거의 들어오지 않습니다. 왼손 전원, ESP-NOW 송신 상태, 오른손 수신 상태를 확인하세요.";
  }
  if (status === "right_transmission_missing") {
    return "오른손 데이터 전체가 거의 들어오지 않습니다. 오른손 USB 연결과 right_glove 펌웨어를 확인하세요.";
  }
  if (status === "bilateral_flex_flat") {
    return `양손 유효 flex 변화가 아직 작습니다${best ? ` (최대 ${best})` : ""}. 이번 동작에서 손가락 움직임이 충분했는지 확인하세요.`;
  }
  return "";
}

function qualityPanelContent(job) {
  const issues = Array.isArray(job.quality_issues) ? job.quality_issues : [];
  const diagnosticText = flexDiagnosticText(job.flex_diagnostic);
  const diagnosticHtml = diagnosticText ? `<div class="mini-note" style="margin-top:10px;">${escapeHtml(diagnosticText)}</div>` : "";
  if (job.state === "dropped") {
    return {
      kind: "bad",
      html: `<h3>저장 불가</h3><div>${escapeHtml(job.error || "데이터가 부족해 자동으로 저장하지 않았습니다.")}</div>${diagnosticHtml}`,
    };
  }
  if (job.state === "discarded") {
    return {
      kind: "bad",
      html: `<h3>저장하지 않음</h3><div>이번 녹화 결과는 저장하지 않았습니다. 같은 수어를 다시 녹화할 수 있습니다.</div>${diagnosticHtml}`,
    };
  }
  if (job.state === "saved") {
    return {
      kind: diagnosticText ? "warn" : "ok",
      html: `<h3>저장 완료</h3><div>${escapeHtml(job.file_name || "파일 저장 완료")}</div>${diagnosticHtml}`,
    };
  }
  if (job.quality_ok === true) {
    return {
      kind: diagnosticText ? "warn" : "ok",
      html: `<h3>${diagnosticText ? "센서 확인 필요" : "정상입니다"}</h3><div>수신 행 ${job.rows}개를 확인했습니다. 영상을 기준으로 동작이 맞으면 저장하세요.</div>${diagnosticHtml}`,
    };
  }
  if (job.quality_ok === false) {
    const issueItems = issues.slice(0, 6).map((issue) => `<li>${escapeHtml(qualityIssueText(issue))}</li>`).join("");
    return {
      kind: "warn",
      html: `<h3>확인 필요</h3><div>센서 품질 경고가 있습니다. 동작이 정확하면 저장하고, 이상하면 저장하지 말고 다시 녹화하세요.</div>${issueItems ? `<ul>${issueItems}</ul>` : ""}${diagnosticHtml}`,
    };
  }
  return { kind: "", html: "" };
}

function renderQualityPanel(job) {
  const box = $("recordQualityBox");
  const content = qualityPanelContent(job);
  if (!content.html) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.className = `quality-panel ${content.kind}`;
  box.innerHTML = content.html;
}

function hideRecordReviewModal() {
  $("recordReviewModal").hidden = true;
  currentReviewJob = null;
}

function closeRecordReviewModal() {
  if ($("recordReviewModal").hidden) return;
  if (currentJobId) {
    notifyMessage("recordMessage", "이번 녹화 결과를 저장할지 먼저 선택해야 계속 진행할 수 있습니다.", "warn");
    return;
  }
  hideRecordReviewModal();
}

function showRecordReviewModal(job) {
  currentReviewJob = job;
  const pending = job.state === "needs_review" && Boolean(currentJobId);
  const content = qualityPanelContent(job);
  const subject = job.subject || settings.subject || $("subjectSelect").value || "미선택";
  const progressText = selected ? `현재 ${selected.subject_count}/${selected.target_count}` : "";
  $("recordReviewTitle").textContent = pending
    ? (job.quality_ok ? "저장할까요?" : "다시 확인하세요")
    : (job.state === "saved" ? "저장했습니다" : job.state === "discarded" ? "저장하지 않았습니다" : "녹화 결과");
  $("recordReviewSub").textContent = `${job.label} · ${subject} · ${job.rows}행${progressText ? " · " + progressText : ""}`;
  $("recordReviewBody").className = `quality-panel ${content.kind}`;
  $("recordReviewBody").innerHTML = `${content.html || "<h3>결과 없음</h3><div>녹화 결과를 확인할 수 없습니다.</div>"}${
    pending
      ? '<div class="decision-note">바로 다시를 누르면 다음 카운트다운이 즉시 시작됩니다. 다른 수어 선택을 누르면 저장 후 목록으로 돌아갑니다.</div>'
      : ""
  }`;
  $("recordReviewPendingActions").hidden = false;
  $("recordReviewRepeatBtn").textContent = pending ? "저장하고 바로 다시" : "같은 수어 다시 녹화";
  $("recordReviewSelectBtn").textContent = pending ? "저장하고 다른 수어 선택" : "다른 수어 선택";
  $("recordReviewDiscardBtn").textContent = "저장하지 않고 바로 다시";
  $("recordReviewDiscardBtn").hidden = !pending;
  $("recordReviewRepeatBtn").disabled = false;
  $("recordReviewSelectBtn").disabled = false;
  $("recordReviewDiscardBtn").disabled = false;
  $("recordReviewModal").hidden = false;
  setTimeout(() => {
    $("recordReviewRepeatBtn").focus();
  }, 0);
}

function renderRecordMetrics(job) {
  const metricsHtml = `
    <div class="metric"><div class="num">${job.state}</div><div class="cap">상태</div></div>
    <div class="metric"><div class="num">${job.rows}</div><div class="cap">수신 행</div></div>
    <div class="metric"><div class="num">${job.elapsed_seconds}</div><div class="cap">초</div></div>
    <div class="metric"><div class="num">${job.quality_ok === null ? "-" : (job.quality_ok ? "OK" : "경고")}</div><div class="cap">품질</div></div>
  `;
  $("recordMetrics").innerHTML = metricsHtml;
  renderSensorPanel("recordSensorPanel", job.sensor_snapshot, "실시간 센서 수치");
  const totalCountdown = Math.max(1, Number(job.countdown_seconds) || 1);
  const rawCountdown = Number(job.elapsed_seconds) || 0;
  const remainingCountdown = Math.max(0, rawCountdown > 0 ? rawCountdown : totalCountdown);
  const pct = job.state === "recording"
    ? Math.min(100, Math.round((job.elapsed_seconds / job.duration_seconds) * 100))
    : (job.state === "countdown"
      ? Math.min(100, Math.max(0, Math.round(((totalCountdown - remainingCountdown) / totalCountdown) * 100)))
      : (["saved", "needs_review", "dropped", "discarded"].includes(job.state) ? 100 : 0));
  $("recordProgress").style.width = `${pct}%`;
  if (!$("recordStatusModal").hidden) {
    $("recordStatusMetrics").innerHTML = metricsHtml;
    $("recordStatusProgress").style.width = `${pct}%`;
    renderSensorPanel("recordStatusSensorPanel", job.sensor_snapshot, "녹화 중 센서 수치");
    renderRecordStatusModal(job);
  }
}

async function pollRecord() {
  if (!currentJobId) return;
  const job = await api(`/api/record/status?id=${encodeURIComponent(currentJobId)}`);
  renderRecordMetrics(job);
  if (job.state === "countdown") {
    setMessage("recordMessage", `카운트다운 ${job.elapsed_seconds}초`, "warn");
  } else if (job.state === "recording") {
    setMessage("recordMessage", `${job.label} 녹화 중`, "warn");
  } else if (job.state === "needs_review") {
    clearInterval(pollTimer);
    pollTimer = null;
    renderQualityPanel(job);
    if (job.quality_ok) {
      setMessage("recordMessage", "품질은 정상입니다. 영상과 동작이 맞으면 저장하고, 아니면 다시 녹화하세요.", "ok");
    } else {
      setMessage("recordMessage", `품질 경고: ${job.quality_issues.slice(0, 4).map(qualityIssueText).join(", ")}`, "warn");
    }
    hideRecordStatusModal();
    showRecordReviewModal(job);
  } else if (job.state === "saved") {
    clearInterval(pollTimer);
    pollTimer = null;
    hideRecordStatusModal();
    setMessage("recordMessage", `저장됨: ${job.file_name}`, "ok");
    await afterRecordDone(job);
  } else if (job.state === "dropped" || job.state === "discarded") {
    clearInterval(pollTimer);
    pollTimer = null;
    hideRecordStatusModal();
    setMessage("recordMessage", job.error || job.state, "bad");
    await afterRecordDone(job);
  } else if (job.state === "error") {
    clearInterval(pollTimer);
    pollTimer = null;
    hideRecordStatusModal();
    setMessage("recordMessage", job.error, "bad");
    await afterRecordDone(job);
  }
}

async function finalizeRecord(action) {
  if (!currentJobId) return;
  const job = await api("/api/record/finalize", {
    method: "POST",
    body: JSON.stringify({ id: currentJobId, action }),
  });
  renderRecordMetrics(job);
  await afterRecordDone(job);
}

function clearRecordResultForNext(message, kind = "ok") {
  $("recordProgress").style.width = "0%";
  $("recordMetrics").innerHTML = "";
  clearSensorPanel("recordSensorPanel");
  clearSensorPanel("recordStatusSensorPanel");
  $("recordQualityBox").hidden = true;
  $("recordQualityBox").innerHTML = "";
  setMessage("recordMessage", message, kind);
  updateReady();
}

async function finishReview(action, nextStep) {
  logClientEvent("record_save_choice", {
    action_choice: action,
    next_step: nextStep,
    label: currentReviewJob ? currentReviewJob.label : (selected ? selected.label : ""),
    quality_ok: currentReviewJob ? currentReviewJob.quality_ok : null,
  });
  if (!currentJobId) {
    if (nextStep === "select") {
      closeRecordReviewModal();
      showStep(2);
    } else {
      closeRecordReviewModal();
      showStep(3, { scroll: nextStep !== "repeat" });
    }
    return;
  }
  $("recordReviewRepeatBtn").disabled = true;
  $("recordReviewDiscardBtn").disabled = true;
  $("recordReviewSelectBtn").disabled = true;
  const job = await api("/api/record/finalize", {
    method: "POST",
    body: JSON.stringify({ id: currentJobId, action }),
  });
  renderRecordMetrics(job);
  await afterRecordDone(job, { showModal: false, keepStep: nextStep === "repeat" });
  hideRecordReviewModal();
  if (nextStep === "select") {
    setMessage("recordMessage", `저장됨: ${job.file_name} · 다른 수화를 선택하세요.`, "ok");
    showStep(2);
    return;
  }
  if (nextStep === "repeat") {
    if (!selected || (action === "save" && selected.missing_count <= 0)) {
      setMessage("recordMessage", "목표 횟수를 채웠습니다. 다른 수어를 선택하세요.", "ok");
      showStep(2);
      return;
    }
    const message = action === "discard"
      ? "저장하지 않았습니다. 바로 다시 녹화를 시작합니다."
      : `저장됨: ${job.file_name} · 바로 다시 녹화를 시작합니다.`;
    clearRecordResultForNext(message, action === "discard" ? "warn" : "ok");
    await startRecording();
    return;
  }
  clearRecordResultForNext(`저장됨: ${job.file_name} · 같은 수어를 계속 녹화할 수 있습니다.`, "ok");
  showStep(3);
}

async function afterRecordDone(job = null, options = {}) {
  const showModal = options.showModal !== false;
  const keepStep = options.keepStep === true;
  currentJobId = "";
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  hideRecordStatusModal();
  await loadSettings();
  await loadTargets({ preserveChecks: true });
  await loadModelStatus().catch(() => {});
  if (job) {
    renderRecordMetrics(job);
    renderQualityPanel(job);
    if (job.state === "saved") {
      setMessage("recordMessage", `저장됨: ${job.file_name} · 같은 수어를 이어서 녹화할 수 있습니다.`, "ok");
    } else if (job.state === "discarded") {
      setMessage("recordMessage", "저장하지 않았습니다. 같은 수어를 바로 다시 녹화할 수 있습니다.", "warn");
    } else if (job.state === "dropped") {
      setMessage("recordMessage", job.error || "데이터 부족으로 저장하지 않았습니다. 다시 녹화하세요.", "bad");
    } else if (job.state === "error") {
      setMessage("recordMessage", job.error || "녹화 오류가 발생했습니다.", "bad");
    }
    if (showModal) showRecordReviewModal(job);
  }
  if (!keepStep) showStep(3);
  updateReady();
}

async function retrySync() {
  await api("/api/sync/retry", { method: "POST", body: "{}" });
  await loadSettings();
}

async function syncSummary() {
  await api("/api/sync/summary");
  await loadTargets({ preserveChecks: currentStep === 3 });
}

function queueRowHtml(item) {
  return `
    <tr>
      <td>${escapeHtml(item.index)}</td>
      <td title="${escapeHtml(item.timestamp)}">${escapeHtml(item.timestamp)}</td>
      <td>${escapeHtml(item.event)}</td>
      <td>${escapeHtml(item.status)}</td>
      <td title="${escapeHtml(item.label)}">${escapeHtml(item.label || "-")}</td>
      <td title="${escapeHtml(item.file_name)}">${escapeHtml(item.file_name || "-")}</td>
      <td title="${escapeHtml(item.note)}">${escapeHtml(item.note || "-")}</td>
    </tr>
  `;
}

async function showQueueStatus() {
  const data = await api("/api/sync/queue");
  if (!data.items.length) {
    $("statusLine").textContent = "전송 대기 중인 파일이 없습니다.";
    $("syncPill").title = "전송 대기 중인 파일이 없습니다.";
    return;
  }
  const preview = data.items
    .slice(-5)
    .map((item) => `${item.event || "log"} · ${item.label || item.file_name || item.note || "-"}`)
    .join("\n");
  $("statusLine").textContent = `전송 대기 ${data.queue_count}건 · 인터넷이 연결되면 자동으로 다시 보냅니다.`;
  $("syncPill").title = preview;
  logClientEvent("queue_status_checked", { queue_count: data.queue_count });
}

function showChromeGuideModal() {
  $("chromeGuideModal").hidden = false;
  logClientEvent("connection_guide_opened");
  setTimeout(() => $("chromeGuideCloseBtn").focus(), 0);
}

function closeChromeGuideModal() {
  $("chromeGuideModal").hidden = true;
  logClientEvent("connection_guide_closed");
  if (!$("subjectSelect").value) showSubjectModal();
}

async function resetWizardState() {
  logClientEvent("reset_clicked");
  if (gloveCheckTimer) {
    await api("/api/glove-check/cancel", { method: "POST", body: "{}" }).catch(() => {});
    stopGlovePolling();
    setGloveCheckRunning(false);
  }
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  currentJobId = "";
  selected = null;
  activeMedia = [];
  $("subjectSelect").value = "";
  await saveSettings(false);
  gloveOk = false;
  closeRecordStartConfirm();
  $("gloveCheckModal").hidden = true;
  $("subjectModal").hidden = true;
  $("infoPopupModal").hidden = true;
  $("collectionSummaryModal").hidden = true;
  hideRecordStatusModal();
  hideRecordReviewModal();
  $("recordProgress").style.width = "0%";
  $("recordMetrics").innerHTML = "";
  $("gloveMetrics").innerHTML = "";
  clearSensorPanel("recordSensorPanel");
  clearSensorPanel("recordStatusSensorPanel");
  clearSensorPanel("gloveSensorPanel");
  clearSelection();
  await loadTargets();
  setMessage("setupMessage", "처음부터 다시 진행합니다.");
  setMessage("recordMessage", "확인 체크가 끝나면 녹화할 수 있습니다.");
  showStep(2);
  showChromeGuideModal();
}

async function heartbeat() {
  if (heartbeatInFlight) return;
  heartbeatInFlight = true;
  try {
    const result = await api("/api/heartbeat", { method: "POST", body: "{}" });
    settings.connected_port = result.connected_port || "";
    settings.queue_count = result.queue_count || 0;
    settings.sheets_configured = Boolean(result.sheets_configured);
    updatePortStatus();
    if (result.summary && result.summary.ok) {
      await loadTargets({ preserveChecks: currentStep === 3 });
    } else {
      await loadSettings();
    }
  } catch (_err) {
    setPill("portPill", "앱 연결 확인", "bad");
  } finally {
    heartbeatInFlight = false;
  }
}

function startHeartbeat() {
  heartbeat();
  setInterval(heartbeat, 5000);
  window.addEventListener("pagehide", () => {
    navigator.sendBeacon("/api/client-closed", new Blob(["{}"], { type: "application/json" }));
  });
}

function bindEvents() {
  $("subjectSelect").onchange = () => {
    logClientEvent("subject_changed", { participant: $("subjectSelect").value });
    updateSubjectDisplay();
  };
  $("subjectNextBtn").onclick = () => confirmSubjectSelection().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  $("subjectChangeBtn").onclick = () => showSubjectModal();
  $("infoPopupOkBtn").onclick = closeInfoPopup;
  $("collectionSummaryOkBtn").onclick = closeCollectionSummaryModal;
  $("gloveCheckBtn").onclick = () => {
    logClientEvent("glove_check_clicked");
    if (!$("subjectSelect").value) {
      showSubjectModal();
      return;
    }
    showGloveCheckModal();
    setGloveModalMessage(`${subjectName($("subjectSelect").value)} 수집자가 선택되었습니다. 점검 시작을 누르세요.`, "ok");
  };
  $("gloveDiagnoseBtn").onclick = () => {
    logClientEvent("glove_diagnose_clicked");
    runGloveDiagnose().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  };
  $("gloveStartBtn").onclick = () => {
    logClientEvent("glove_check_start_clicked");
    runGloveCheck().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  };
  $("gloveRetryBtn").onclick = () => {
    logClientEvent("glove_check_retry_clicked");
    runGloveCheck().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  };
  $("gloveCancelBtn").onclick = () => {
    logClientEvent("glove_check_cancel_clicked");
    cancelGloveCheck().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  };
  $("gloveNextBtn").onclick = async () => {
    logClientEvent("glove_check_next_clicked", { glove_ok: gloveOk });
    if (!gloveOk) {
      setGloveModalMessage("장갑 점검을 먼저 완료해야 다음 단계로 갈 수 있습니다.", "warn");
      return;
    }
    await loadSettings();
    await loadTargets();
    closeGloveCheckModal();
    showCollectionSummaryModal();
  };
  $("setupNextBtn").onclick = async () => {
    if ($("setupNextBtn").disabled) {
      await notifyMessage("setupMessage", "수집자 선택과 장갑 점검을 먼저 완료하세요.", "warn");
      return;
    }
    logClientEvent("setup_next_clicked");
    showStep(2);
  };
  $("selectPrevBtn").onclick = () => {
    logClientEvent("subject_change_from_select_clicked");
    showSubjectModal();
  };
  $("selectNextBtn").onclick = async () => {
    if (!selected) {
      await notifyMessage("recordMessage", "녹화할 수어를 먼저 선택하세요.", "warn");
      return;
    }
    logClientEvent("select_next_clicked", { label: selected.label });
    showStep(3);
  };
  $("recordPrevBtn").onclick = async () => {
    if (currentJobId) {
      await notifyMessage("recordMessage", "이번 녹화 결과를 저장할지 먼저 선택한 뒤 이전 단계로 이동하세요.", "warn");
      return;
    }
    logClientEvent("record_prev_clicked");
    showStep(2);
  };
  $("reloadTargetsBtn").onclick = () => {
    logClientEvent("target_list_reloaded");
    loadTargets().catch((err) => notifyMessage("recordMessage", err.message, "bad"));
  };
  $("modelRefreshBtn").onclick = () => loadModelStatus().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  $("modelTrainBtn").onclick = () => trainQuickModel().catch((err) => {
    $("modelResult").className = "model-result bad";
    $("modelResult").innerHTML = `<h3>학습 실패</h3><div>${escapeHtml(err.message)}</div>`;
  });
  $("modelLiveTestBtn").onclick = () => runModelLiveTest().catch((err) => {
    $("modelResult").className = "model-result bad";
    $("modelResult").innerHTML = `<h3>예측 테스트 실패</h3><div>${escapeHtml(err.message)}</div>`;
  });
  $("recordBtn").onclick = () => showRecordStartConfirm();
  $("recordStartConfirmBtn").onclick = () => startRecording().catch((err) => {
    closeRecordStartConfirm();
    notifyMessage("recordMessage", err.message, "bad");
  });
  $("recordStartCancelBtn").onclick = () => {
    logClientEvent("record_start_cancelled", { label: selected ? selected.label : "" });
    closeRecordStartConfirm();
  };
  $("recordReviewRepeatBtn").onclick = () => finishReview("save", "repeat").catch((err) => notifyMessage("recordMessage", err.message, "bad"));
  $("recordReviewDiscardBtn").onclick = () => finishReview("discard", "repeat").catch((err) => notifyMessage("recordMessage", err.message, "bad"));
  $("recordReviewSelectBtn").onclick = () => finishReview("save", "select").catch((err) => notifyMessage("recordMessage", err.message, "bad"));
  $("chromeGuideBtn").onclick = () => showChromeGuideModal();
  $("chromeGuideCloseBtn").onclick = () => closeChromeGuideModal();
  $("resetWizardBtn").onclick = () => resetWizardState().catch((err) => notifyMessage("setupMessage", err.message, "bad"));
  $("syncPill").onclick = () => showQueueStatus().catch((err) => {
    $("statusLine").textContent = err.message;
    notifyMessage("setupMessage", err.message, "bad");
  });
  $("gloveCheckModal").onclick = (event) => {
    if (event.target === $("gloveCheckModal")) closeGloveCheckModal();
  };
  $("subjectModal").onclick = (event) => {
    if (event.target === $("subjectModal")) closeSubjectModal();
  };
  $("infoPopupModal").onclick = (event) => {
    if (event.target === $("infoPopupModal")) closeInfoPopup();
  };
  $("recordStartModal").onclick = (event) => {
    if (event.target === $("recordStartModal")) closeRecordStartConfirm();
  };
  $("recordReviewModal").onclick = (event) => {
    if (event.target === $("recordReviewModal")) closeRecordReviewModal();
  };
  $("chromeGuideModal").onclick = (event) => {
    if (event.target === $("chromeGuideModal")) closeChromeGuideModal();
  };
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeRecordStartConfirm();
      closeGloveCheckModal();
      closeSubjectModal();
      closeInfoPopup();
      closeRecordReviewModal();
      closeChromeGuideModal();
    }
  });
  document.querySelectorAll("input, select").forEach((el) => {
    el.addEventListener("change", updateReady);
    el.addEventListener("input", updateReady);
  });
  document.querySelectorAll(".ready-check").forEach((el) => el.addEventListener("change", updateReady));
}

async function boot() {
  bindEvents();
  await loadSettings({ resetSubject: true });
  await loadTargets();
  await loadModelStatus();
  startHeartbeat();
  setMessage("setupMessage", "수집자를 선택하고 장갑 점검을 실행하세요.");
  showStep(2, { scroll: false });
  showChromeGuideModal();
}

boot().catch((err) => {
  notifyMessage("setupMessage", err.message, "bad");
});
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{APP_VERSION}"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    @staticmethod
    def client_disconnected(exc: Exception) -> bool:
        if isinstance(exc, (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)):
            return True
        return isinstance(exc, OSError) and getattr(exc, "winerror", None) in {10053, 10054}

    def send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text: str, content_type: str = "text/html; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw else {}

    def handle_error(self, exc: Exception) -> None:
        if self.client_disconnected(exc):
            return
        try:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as send_exc:  # noqa: BLE001 - best effort API error.
            if not self.client_disconnected(send_exc):
                raise

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if path == "/":
                self.send_text(INDEX_HTML)
            elif path == "/api/settings":
                self.send_json({"ok": True, "settings": STATE.public_settings()})
            elif path == "/api/ports":
                self.send_json({"ok": True, "ports": STATE.list_ports()})
            elif path == "/api/glove-diagnose":
                port = (query.get("port") or [""])[0]
                self.send_json(STATE.diagnose_glove(port=port, seconds=SERIAL_PROBE_SECONDS))
            elif path == "/api/targets":
                self.send_json({"ok": True, "targets": STATE.targets_payload()})
            elif path == "/api/model/status":
                self.send_json(STATE.model_status())
            elif path == "/api/glove-check/status":
                self.send_json(api_success_payload(STATE.live_glove_status()))
            elif path == "/api/record/status":
                job_id = (query.get("id") or [""])[0]
                self.send_json({"ok": True, **STATE.get_job(job_id)})
            elif path == "/api/sync/summary":
                self.send_json(STATE.fetch_remote_summary())
            elif path == "/api/sync/queue":
                self.send_json(STATE.queue_status())
            elif path.startswith("/media/"):
                self.send_media(path.removeprefix("/media/"))
            else:
                self.send_json({"ok": False, "error": "not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:  # noqa: BLE001 - API boundary.
            if not self.client_disconnected(exc):
                self.handle_error(exc)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            payload = self.read_json()
            if path == "/api/settings":
                self.send_json({"ok": True, "settings": STATE.save_settings(payload)})
            elif path == "/api/connect":
                port = str(payload.get("port") or "").strip()
                baud_rate = int(payload.get("baud_rate") or STATE.settings["baud_rate"])
                self.send_json(STATE.connect(port, baud_rate))
            elif path == "/api/disconnect":
                self.send_json(STATE.disconnect())
            elif path == "/api/glove-check/start":
                self.send_json(api_success_payload(STATE.start_live_glove_check(str(payload.get("subject") or ""))))
            elif path == "/api/glove-check/cancel":
                self.send_json(api_success_payload(STATE.cancel_live_glove_check()))
            elif path == "/api/glove-check":
                self.send_json(api_success_payload(STATE.run_glove_check(GLOVE_CHECK_SECONDS, str(payload.get("subject") or ""))))
            elif path == "/api/record/start":
                self.send_json({"ok": True, **STATE.start_recording(payload)})
            elif path == "/api/record/finalize":
                job_id = str(payload.get("id") or "")
                action = str(payload.get("action") or "")
                self.send_json({"ok": True, **STATE.finalize_recording(job_id, action)})
            elif path == "/api/model/train":
                self.send_json(STATE.train_quick_model())
            elif path == "/api/model/live-test":
                self.send_json(STATE.live_model_test(payload))
            elif path == "/api/sync/retry":
                self.send_json(STATE.retry_progress_queue())
            elif path == "/api/heartbeat":
                self.send_json(STATE.heartbeat())
            elif path == "/api/log":
                action = str(payload.get("action") or payload.get("event") or "client_event")
                level = str(payload.get("log_level") or "info")
                STATE.detail_log(action, payload, level=level, detail_type="client")
                self.send_json({"ok": True})
            elif path == "/api/client-closed":
                STATE.detail_log("client_closed", payload, detail_type="client")
                self.send_json(STATE.request_shutdown())
            else:
                self.send_json({"ok": False, "error": "not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:  # noqa: BLE001 - API boundary.
            if not self.client_disconnected(exc):
                self.handle_error(exc)

    def send_media(self, media_id: str) -> None:
        path = STATE.media_index.get(media_id)
        if path is None or not path.exists() or not path.is_file():
            self.send_json({"ok": False, "error": "media not found"}, HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        file_size = path.stat().st_size
        range_header = self.headers.get("Range", "")
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK
        if range_header.startswith("bytes="):
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                if match.group(1):
                    start = int(match.group(1))
                if match.group(2):
                    end = int(match.group(2))
                start = max(0, min(start, file_size - 1))
                end = max(start, min(end, file_size - 1))
                status = HTTPStatus.PARTIAL_CONTENT
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Cache-Control", "no-store")
        try:
            self.end_headers()
            with path.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(1024 * 256, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer((host, port), Handler)
    except OSError:
        if port == 0:
            raise
        return ThreadingHTTPServer((host, 0), Handler)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SignAI team dataset collection wizard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9321)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-auto-shutdown", action="store_true")
    parser.add_argument("--mock-glove", action="store_true", help="simulate glove serial data for UI testing")
    return parser.parse_args()


def shutdown_watchdog(server: ThreadingHTTPServer, enabled: bool) -> None:
    if not enabled:
        return
    while True:
        time.sleep(1)
        if STATE.shutdown_requested:
            server.shutdown()
            return
        if time.time() - STATE.last_heartbeat > AUTO_SHUTDOWN_SECONDS:
            server.shutdown()
            return


def main() -> None:
    args = parse_args()
    if args.mock_glove:
        STATE.mock_glove = True
    STATE.save_dir().mkdir(parents=True, exist_ok=True)
    server = make_server(args.host, args.port)
    host, port = server.server_address
    url = f"http://{host}:{port}/"
    print(f"{APP_NAME} {APP_VERSION}")
    print(f"URL: {url}")
    print("Press Ctrl+C to stop.")
    STATE.detail_log(
        "app_started",
        {
            "status": "ok",
            "host": host,
            "port": port,
            "url": url,
            "portable_root": str(PORTABLE_ROOT),
            "save_dir": str(STATE.save_dir()),
            "mock_glove": STATE.mock_glove,
            "platform": platform.platform(),
        },
    )
    if not args.no_browser:
        webbrowser.open(url)
    watchdog = threading.Thread(
        target=shutdown_watchdog,
        args=(server, not args.no_auto_shutdown),
        daemon=True,
    )
    watchdog.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STATE.detail_log("app_stopped", {"status": "ok"})
        STATE.disconnect()
        server.server_close()


if __name__ == "__main__":
    main()
