from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


SENSOR_HEADER = [
    "L_Ax", "L_Ay", "L_Az", "L_Gx", "L_Gy", "L_Gz", "L_Mx", "L_My", "L_Mz",
    "L_F1", "L_F2", "L_F3", "L_F4", "L_F5", "L_Bat",
    "R_Ax", "R_Ay", "R_Az", "R_Gx", "R_Gy", "R_Gz", "R_Mx", "R_My", "R_Mz",
    "R_F1", "R_F2", "R_F3", "R_F4", "R_F5", "R_Bat",
]
EXPECTED_HEADER = SENSOR_HEADER + ["label", "subject", "posture"]
BILATERAL_FEATURE_INDICES = [
    0, 1, 2, 3, 4, 5, 6, 7, 8,
    9, 10, 12, 13,
    15, 16, 17, 18, 19, 20, 21, 22, 23,
    24, 25, 26, 27, 28,
]
LEFT_ACTIVE_FLEX_INDICES = [9, 10, 12, 13]
RIGHT_ACTIVE_FLEX_INDICES = list(range(24, 29))
BILATERAL_FEATURE_NAMES = [SENSOR_HEADER[index] for index in BILATERAL_FEATURE_INDICES]
ACTIVE_FLEX_NAMES = [SENSOR_HEADER[index] for index in LEFT_ACTIVE_FLEX_INDICES + RIGHT_ACTIVE_FLEX_INDICES]
MIN_ROWS_PER_SESSION = 50
MIN_LABELS = 2
MIN_SESSIONS_PER_LABEL = 3
RECOMMENDED_SESSIONS_PER_LABEL = 5


def root_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def read_label_targets(root: Path) -> dict[str, int]:
    path = root / "data" / "labels_priority.csv"
    if not path.exists():
        return {}
    targets: dict[str, int] = {}
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            label = (row.get("label") or "").strip()
            if not label:
                continue
            try:
                target = int(row.get("target_session_count") or 0)
            except ValueError:
                target = 0
            targets[label] = max(0, target)
    return targets


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stddev(values: list[float]) -> float:
    if not values:
        return 0.0
    avg = mean(values)
    return math.sqrt(sum((value - avg) ** 2 for value in values) / len(values))


def describe(values: list[float]) -> dict[str, float]:
    if not values:
        return {"min": 0.0, "max": 0.0, "range": 0.0, "mean": 0.0, "std": 0.0}
    low = min(values)
    high = max(values)
    return {
        "min": round(low, 4),
        "max": round(high, 4),
        "range": round(high - low, 4),
        "mean": round(mean(values), 4),
        "std": round(stddev(values), 4),
    }


def validate_file(path: Path, allowed_labels: set[str]) -> tuple[dict[str, Any] | None, list[str], list[str], list[dict[str, Any]]]:
    errors: list[str] = []
    warnings: list[str] = []
    report_rows: list[dict[str, Any]] = []
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames or []
            missing = [name for name in SENSOR_HEADER + ["label"] if name not in fieldnames]
            if missing:
                return None, [f"missing_columns:{','.join(missing)}"], warnings, report_rows
            if "subject" not in fieldnames:
                warnings.append("subject_missing")
            if "posture" not in fieldnames:
                warnings.append("posture_missing")

            rows: list[list[float]] = []
            labels: list[str] = []
            subjects: list[str] = []
            bad_numeric_rows = 0
            for row in reader:
                numeric: list[float] = []
                numeric_ok = True
                for name in SENSOR_HEADER:
                    try:
                        value = float(row.get(name, ""))
                    except ValueError:
                        numeric_ok = False
                        break
                    if value != value:
                        numeric_ok = False
                        break
                    numeric.append(value)
                if not numeric_ok:
                    bad_numeric_rows += 1
                    continue
                rows.append(numeric)
                label = (row.get("label") or "").strip()
                if label:
                    labels.append(label)
                subject = (row.get("subject") or "").strip()
                if subject:
                    subjects.append(subject)
    except OSError as exc:
        return None, [f"read_error:{exc}"], warnings, report_rows

    if bad_numeric_rows:
        warnings.append(f"non_numeric_rows_skipped:{bad_numeric_rows}")
    if len(rows) < MIN_ROWS_PER_SESSION:
        errors.append(f"row_count_low:{len(rows)}")
    if not labels:
        errors.append("label_missing")
        label = ""
    else:
        label_counts = Counter(labels)
        label = label_counts.most_common(1)[0][0]
        if len(label_counts) > 1:
            warnings.append("mixed_labels:" + ",".join(sorted(label_counts)))
        if allowed_labels and label not in allowed_labels:
            errors.append(f"label_not_in_priority:{label}")

    subject = Counter(subjects).most_common(1)[0][0] if subjects else ""
    if not subject:
        warnings.append("subject_empty")

    ranges: dict[str, dict[str, float]] = {}
    for index in BILATERAL_FEATURE_INDICES:
        name = SENSOR_HEADER[index]
        stats = describe([row[index] for row in rows])
        ranges[name] = stats
        report_rows.append(
            {
                "file": path.name,
                "label": label,
                "subject": subject,
                "row_count": len(rows),
                "channel": name,
                **stats,
            }
        )

    flex_ranges = [ranges[name]["range"] for name in ACTIVE_FLEX_NAMES]
    imu_names = [SENSOR_HEADER[index] for index in list(range(0, 9)) + list(range(15, 24))]
    imu_stds = [ranges[name]["std"] for name in imu_names]
    if rows and max(flex_ranges, default=0.0) < 2.0 and max(imu_stds, default=0.0) < 0.001:
        warnings.append("bilateral_features_almost_flat")

    return (
        {
            "file": path.name,
            "path": str(path),
            "label": label,
            "subject": subject,
            "row_count": len(rows),
            "warnings": warnings,
            "active_flex_ranges": {name: ranges[name]["range"] for name in ACTIVE_FLEX_NAMES},
            "feature_count": len(BILATERAL_FEATURE_INDICES),
        },
        errors,
        warnings,
        report_rows,
    )


def write_range_report(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["file", "label", "subject", "row_count", "channel", "min", "max", "range", "mean", "std"]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve() if args.root else root_dir()
    dataset_dir = Path(args.dataset_dir).resolve() if args.dataset_dir else root / "dataset"
    report_path = Path(args.report_path).resolve() if args.report_path else root / "reports" / "dataset_range_report.csv"
    label_targets = read_label_targets(root)
    allowed = set(label_targets)
    csv_files = sorted(dataset_dir.glob("*.csv")) if dataset_dir.exists() else []

    valid_sessions: list[dict[str, Any]] = []
    invalid_sessions: list[dict[str, Any]] = []
    warnings: list[str] = []
    range_rows: list[dict[str, Any]] = []

    for path in csv_files:
        session, errors, session_warnings, session_report_rows = validate_file(path, allowed)
        if session is None or errors:
            invalid_sessions.append(
                {
                    "file": path.name,
                    "errors": errors,
                    "warnings": session_warnings,
                }
            )
        else:
            valid_sessions.append(session)
        range_rows.extend(session_report_rows)

    label_counts = Counter(session["label"] for session in valid_sessions if session.get("label"))
    eligible_labels = sorted(label for label, count in label_counts.items() if count >= MIN_SESSIONS_PER_LABEL)
    under_minimum = {label: count for label, count in sorted(label_counts.items()) if count < MIN_SESSIONS_PER_LABEL}
    below_recommended = {
        label: count
        for label, count in sorted(label_counts.items())
        if MIN_SESSIONS_PER_LABEL <= count < RECOMMENDED_SESSIONS_PER_LABEL
    }
    under_target = {
        label: {
            "saved": int(label_counts.get(label, 0)),
            "target": target,
            "remaining": max(0, target - int(label_counts.get(label, 0))),
        }
        for label, target in label_targets.items()
        if target > 0 and int(label_counts.get(label, 0)) < target
    }

    blockers: list[str] = []
    if not csv_files:
        blockers.append("no_dataset_csv")
    if len(eligible_labels) < MIN_LABELS:
        blockers.append(f"need_{MIN_LABELS}_labels_with_{MIN_SESSIONS_PER_LABEL}_sessions")
    if invalid_sessions:
        blockers.append("invalid_dataset_csv")
    enforce_targets = args.require_targets or not args.allow_partial
    if enforce_targets and under_target:
        blockers.append("active_label_targets_not_met")
    if under_minimum:
        warnings.append(
            "under_minimum:" + ",".join(f"{label}={count}/{MIN_SESSIONS_PER_LABEL}" for label, count in under_minimum.items())
        )
    if below_recommended:
        warnings.append(
            "below_recommended:" + ",".join(
                f"{label}={count}/{RECOMMENDED_SESSIONS_PER_LABEL}" for label, count in below_recommended.items()
            )
        )
    if under_target:
        warnings.append(
            "below_active_targets:"
            + ",".join(
                f"{label}={item['saved']}/{item['target']}"
                for label, item in under_target.items()
            )
        )

    if range_rows and args.write_report:
        write_range_report(report_path, range_rows)

    ready = not blockers
    empty_blockers = ["no_dataset_csv", f"need_{MIN_LABELS}_labels_with_{MIN_SESSIONS_PER_LABEL}_sessions"]
    if enforce_targets:
        empty_blockers.append("active_label_targets_not_met")
    return {
        "ok": ready or (args.allow_empty and blockers == empty_blockers),
        "ready_for_training": ready,
        "root": str(root),
        "dataset_dir": str(dataset_dir),
        "csv_count": len(csv_files),
        "valid_session_count": len(valid_sessions),
        "invalid_session_count": len(invalid_sessions),
        "label_counts": dict(sorted(label_counts.items())),
        "eligible_labels": eligible_labels,
        "active_label_targets": label_targets,
        "active_targets_required": enforce_targets,
        "under_target": under_target,
        "blockers": blockers,
        "warnings": warnings,
        "invalid_sessions": invalid_sessions[:50],
        "sessions": valid_sessions[:50],
        "feature_contract": {
            "use_indices": BILATERAL_FEATURE_INDICES,
            "feature_names": BILATERAL_FEATURE_NAMES,
            "excluded_indices": [11, 14, 29],
        },
        "range_report_path": str(report_path) if range_rows and args.write_report else "",
    }


def print_report(report: dict[str, Any]) -> None:
    print("SignAI dataset validation")
    print("")
    print(f"Dataset: {report['dataset_dir']}")
    print(f"CSV files: {report['csv_count']}")
    print(f"Valid sessions: {report['valid_session_count']}")
    print(f"Invalid sessions: {report['invalid_session_count']}")
    print(f"Labels: {report['label_counts'] or '-'}")
    print(f"Bilateral features: {report['feature_contract']['use_indices']}")
    if report["range_report_path"]:
        print(f"Range report: {report['range_report_path']}")
    if report["active_label_targets"]:
        total_target = sum(int(value) for value in report["active_label_targets"].values())
        total_saved = sum(int(report["label_counts"].get(label, 0)) for label in report["active_label_targets"])
        required_text = "required" if report["active_targets_required"] else "advisory"
        print(f"Active targets: {total_saved}/{total_target} ({required_text})")
    if report["under_target"]:
        print("")
        print("Labels below active target:")
        for label, item in report["under_target"].items():
            print(f"  - {label}: {item['saved']}/{item['target']} (remaining {item['remaining']})")
    if report["blockers"]:
        print("")
        print("Blockers:")
        for item in report["blockers"]:
            print(f"  - {item}")
    if report["warnings"]:
        print("")
        print("Warnings:")
        for item in report["warnings"]:
            print(f"  - {item}")
    if report["invalid_sessions"]:
        print("")
        print("Invalid files:")
        for item in report["invalid_sessions"]:
            print(f"  - {item['file']}: {', '.join(item['errors'])}")
    print("")
    print("Overall:", "OK" if report["ready_for_training"] else "NOT READY")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate SignAI dataset CSV files before training.")
    parser.add_argument("--root", default="")
    parser.add_argument("--dataset-dir", default="")
    parser.add_argument("--report-path", default="")
    parser.add_argument("--write-report", action="store_true")
    parser.add_argument("--allow-empty", action="store_true")
    parser.add_argument(
        "--require-targets",
        action="store_true",
        help="Fail until every active label in data/labels_priority.csv reaches target_session_count.",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Use only the minimal 2-label/3-session gate instead of requiring active label targets.",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = build_report(args)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
