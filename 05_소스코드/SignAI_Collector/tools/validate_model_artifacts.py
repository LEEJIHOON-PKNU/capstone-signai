from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


EXPECTED_USE_INDICES = [
    0, 1, 2, 3, 4, 5, 6, 7, 8,
    9, 10, 12, 13,
    15, 16, 17, 18, 19, 20, 21, 22, 23,
    24, 25, 26, 27, 28,
]
EXPECTED_FEATURE_COUNT = len(EXPECTED_USE_INDICES)


def load_json(path: Path) -> tuple[Any | None, str]:
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f), ""
    except OSError as exc:
        return None, f"read_error:{exc}"
    except json.JSONDecodeError as exc:
        return None, f"json_error:{exc}"


def contiguous_label_keys(label_map: dict[str, Any]) -> bool:
    try:
        keys = sorted(int(key) for key in label_map)
    except (TypeError, ValueError):
        return False
    return keys == list(range(len(keys)))


def read_active_labels(path: Path) -> list[str]:
    if not path.exists():
        return []
    labels: list[str] = []
    try:
        import csv

        with path.open("r", newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                label = (row.get("label") or "").strip()
                if label:
                    labels.append(label)
    except OSError:
        return []
    return labels


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    model_dir = Path(args.model_dir).resolve()
    labels_path = Path(args.labels).resolve() if args.labels else Path("D:/SignAI_Collector/data/labels_priority.csv")
    active_labels = read_active_labels(labels_path)
    paths = {
        "model": model_dir / "lstm_sign_model.keras",
        "scaler": model_dir / "scaler.json",
        "label_map": model_dir / "label_map.json",
        "meta": model_dir / "model_meta.json",
        "prototype": model_dir / "class_prototypes.npy",
    }
    failures: list[str] = []
    warnings: list[str] = []

    for name in ("model", "scaler", "label_map", "meta"):
        path = paths[name]
        if not path.exists():
            failures.append(f"missing_{name}:{path}")
        elif path.is_file() and path.stat().st_size <= 0:
            failures.append(f"empty_{name}:{path}")

    meta: dict[str, Any] = {}
    scaler: dict[str, Any] = {}
    label_map: dict[str, Any] = {}

    if paths["meta"].exists():
        loaded, error = load_json(paths["meta"])
        if error:
            failures.append(f"meta_{error}")
        elif isinstance(loaded, dict):
            meta = loaded
        else:
            failures.append("meta_not_object")

    if paths["scaler"].exists():
        loaded, error = load_json(paths["scaler"])
        if error:
            failures.append(f"scaler_{error}")
        elif isinstance(loaded, dict):
            scaler = loaded
        else:
            failures.append("scaler_not_object")

    if paths["label_map"].exists():
        loaded, error = load_json(paths["label_map"])
        if error:
            failures.append(f"label_map_{error}")
        elif isinstance(loaded, dict):
            label_map = loaded
        else:
            failures.append("label_map_not_object")

    use_indices = meta.get("use_indices")
    feature_count = meta.get("feature_count")
    if meta:
        if use_indices != EXPECTED_USE_INDICES:
            failures.append(f"use_indices_mismatch:{use_indices}")
        if feature_count != EXPECTED_FEATURE_COUNT:
            failures.append(f"feature_count_mismatch:{feature_count}")
        classes = meta.get("classes") or []
        if not isinstance(classes, list) or len(classes) < 2:
            failures.append("meta_classes_too_few")
        if label_map and isinstance(classes, list):
            labels = [str(label_map[str(index)]) for index in range(len(label_map)) if str(index) in label_map]
            if classes and labels and [str(item) for item in classes] != labels:
                warnings.append("meta_classes_label_map_order_differs")

    if scaler:
        mean = scaler.get("mean")
        scale = scaler.get("scale")
        if not isinstance(mean, list) or len(mean) != EXPECTED_FEATURE_COUNT:
            failures.append(f"scaler_mean_length_mismatch:{len(mean) if isinstance(mean, list) else 'not_list'}")
        if not isinstance(scale, list) or len(scale) != EXPECTED_FEATURE_COUNT:
            failures.append(f"scaler_scale_length_mismatch:{len(scale) if isinstance(scale, list) else 'not_list'}")

    if label_map:
        if not contiguous_label_keys(label_map):
            failures.append("label_map_keys_not_contiguous")
        if len(label_map) < 2:
            failures.append("label_map_too_few_classes")
        artifact_labels = [str(label_map[str(index)]) for index in range(len(label_map)) if str(index) in label_map]
        if active_labels and not args.allow_label_subset:
            missing = sorted(set(active_labels) - set(artifact_labels))
            extra = sorted(set(artifact_labels) - set(active_labels))
            if missing:
                failures.append("model_missing_active_labels:" + ",".join(missing))
            if extra:
                failures.append("model_has_inactive_labels:" + ",".join(extra))

    mode = str(meta.get("mode") or "classification").lower()
    if mode == "embedding" and not paths["prototype"].exists():
        failures.append(f"missing_prototype:{paths['prototype']}")

    return {
        "ok": len(failures) == 0,
        "model_dir": str(model_dir),
        "failures": failures,
        "warnings": warnings,
        "paths": {name: str(path) for name, path in paths.items()},
        "contract": {
            "expected_use_indices": EXPECTED_USE_INDICES,
            "expected_feature_count": EXPECTED_FEATURE_COUNT,
            "meta_use_indices": use_indices,
            "meta_feature_count": feature_count,
            "class_count": len(label_map) if label_map else 0,
            "mode": mode,
            "labels_path": str(labels_path),
            "active_label_count": len(active_labels),
        },
    }


def print_report(report: dict[str, Any]) -> None:
    print("SignAI model artifact validation")
    print("")
    print(f"Model dir: {report['model_dir']}")
    contract = report["contract"]
    print(f"Features: expected={contract['expected_use_indices']} meta={contract['meta_use_indices']}")
    print(f"Feature count: expected={contract['expected_feature_count']} meta={contract['meta_feature_count']}")
    print(f"Classes: {contract['class_count']}")
    print(f"Active labels: {contract['active_label_count']} ({contract['labels_path']})")
    print(f"Mode: {contract['mode']}")
    if report["warnings"]:
        print("")
        print("Warnings:")
        for item in report["warnings"]:
            print(f"  - {item}")
    if report["failures"]:
        print("")
        print("Failures:")
        for item in report["failures"]:
            print(f"  - {item}")
    print("")
    print("Overall:", "OK" if report["ok"] else "FAILED")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate trained SignAI model artifacts.")
    parser.add_argument("--model-dir", default="D:/Ver1/model")
    parser.add_argument("--labels", default="D:/SignAI_Collector/data/labels_priority.csv")
    parser.add_argument(
        "--allow-label-subset",
        action="store_true",
        help="Do not fail when model classes differ from the current active labels.",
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
