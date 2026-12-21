from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


def root_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def read_labels(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        for raw in csv.DictReader(f):
            label = (raw.get("label") or "").strip()
            if not label:
                continue
            try:
                priority = int(raw.get("priority") or 9)
            except ValueError:
                priority = 9
            try:
                target = int(raw.get("target_session_count") or 0)
            except ValueError:
                target = 0
            rows.append(
                {
                    "label": label,
                    "category": (raw.get("category") or "").strip(),
                    "priority": priority,
                    "target_session_count": target,
                    "description": (raw.get("description") or "").strip(),
                }
            )
    return rows


def label_from_csv(path: Path) -> str:
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            counts: Counter[str] = Counter()
            for row in reader:
                label = (row.get("label") or "").strip()
                if label:
                    counts[label] += 1
            if counts:
                return counts.most_common(1)[0][0]
    except OSError:
        return ""
    return ""


def dataset_counts(dataset_dir: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not dataset_dir.exists():
        return counts
    for path in sorted(dataset_dir.glob("*.csv")):
        label = label_from_csv(path)
        if label:
            counts[label] += 1
    return counts


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve() if args.root else root_dir()
    labels_path = Path(args.labels).resolve() if args.labels else root / "data" / "labels_priority.csv"
    dataset_dir = Path(args.dataset_dir).resolve() if args.dataset_dir else root / "dataset"
    report_path = Path(args.report_path).resolve() if args.report_path else root / "reports" / "collection_status.csv"

    labels = read_labels(labels_path)
    counts = dataset_counts(dataset_dir)
    active_labels = {item["label"] for item in labels}
    unexpected = {label: count for label, count in sorted(counts.items()) if label not in active_labels}

    rows: list[dict[str, Any]] = []
    for item in labels:
        saved = int(counts.get(item["label"], 0))
        target = int(item["target_session_count"])
        remaining = max(0, target - saved)
        rows.append(
            {
                **item,
                "saved_sessions": saved,
                "remaining_sessions": remaining,
                "complete": saved >= target if target > 0 else saved > 0,
            }
        )
    if args.write_report:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "label",
            "category",
            "priority",
            "target_session_count",
            "saved_sessions",
            "remaining_sessions",
            "complete",
            "description",
        ]
        with report_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    total_target = sum(int(row["target_session_count"]) for row in rows)
    total_saved = sum(int(row["saved_sessions"]) for row in rows)
    complete_count = sum(1 for row in rows if row["complete"])
    return {
        "ok": bool(rows),
        "root": str(root),
        "labels_path": str(labels_path),
        "dataset_dir": str(dataset_dir),
        "report_path": str(report_path) if args.write_report else "",
        "label_count": len(rows),
        "complete_label_count": complete_count,
        "total_target_sessions": total_target,
        "total_saved_sessions": total_saved,
        "total_remaining_sessions": max(0, total_target - total_saved),
        "unexpected_labels": unexpected,
        "rows": rows,
    }


def print_report(report: dict[str, Any], limit: int) -> None:
    print("SignAI collection plan")
    print("")
    print(f"Labels: {report['label_count']} complete={report['complete_label_count']}")
    print(
        "Sessions: "
        f"saved={report['total_saved_sessions']} "
        f"target={report['total_target_sessions']} "
        f"remaining={report['total_remaining_sessions']}"
    )
    print(f"Dataset: {report['dataset_dir']}")
    if report["report_path"]:
        print(f"CSV report: {report['report_path']}")
    if report["unexpected_labels"]:
        print(f"Unexpected labels: {report['unexpected_labels']}")
    print("")
    print("Next labels")
    for row in report["rows"][:limit]:
        print(
            f"- [{row['saved_sessions']}/{row['target_session_count']}] "
            f"p{row['priority']} {row['category']} / {row['label']} "
            f"(remaining {row['remaining_sessions']})"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Show SignAI collection progress for active labels.")
    parser.add_argument("--root", default="")
    parser.add_argument("--labels", default="")
    parser.add_argument("--dataset-dir", default="")
    parser.add_argument("--report-path", default="")
    parser.add_argument("--write-report", action="store_true")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = build_report(args)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report, max(1, args.limit))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
