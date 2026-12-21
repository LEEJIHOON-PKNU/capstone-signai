from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


EXPECTED_BILATERAL_INDICES = [
    0, 1, 2, 3, 4, 5, 6, 7, 8,
    9, 10, 12, 13,
    15, 16, 17, 18, 19, 20, 21, 22, 23,
    24, 25, 26, 27, 28,
]
DEFAULT_BASE_URL = "http://127.0.0.1:9321"


def root_dir() -> Path:
    here = Path(__file__).resolve()
    return here.parents[1]


def request_json(base_url: str, path: str, timeout: float = 8.0) -> tuple[dict[str, Any] | None, str]:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + path, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
        return json.loads(raw), ""
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return None, str(exc)


def count_dataset_csv(root: Path) -> int:
    dataset_dir = root / "dataset"
    if not dataset_dir.exists():
        return 0
    return len(list(dataset_dir.glob("*.csv")))


def count_active_labels(root: Path) -> int:
    labels_path = root / "data" / "labels_priority.csv"
    if not labels_path.exists():
        return 0
    count = 0
    try:
        for line in labels_path.read_text(encoding="utf-8-sig").splitlines()[1:]:
            if line.strip():
                count += 1
    except OSError:
        return 0
    return count


def extract_default_indices(path: Path) -> list[int] | None:
    if not path.exists():
        return None
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "DEFAULT_USE_INDICES":
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, TypeError):
                        return None
                    return list(value) if isinstance(value, list) else None
    return None


def local_glove_diagnose(root: Path, seconds: float) -> dict[str, Any] | None:
    script = root / "tools" / "diagnose_right_glove.py"
    python = root / ".venv" / "Scripts" / "python.exe"
    if not script.exists() or not python.exists():
        return None
    proc = subprocess.run(
        [str(python), str(script), "--seconds", str(seconds), "--json"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"stream": {"status": "diagnose_failed", "error": proc.stderr or proc.stdout}, "hint": "Local diagnose command failed."}


def validate_dataset(root: Path) -> tuple[dict[str, Any] | None, str]:
    script = root / "tools" / "validate_dataset.py"
    python = root / ".venv" / "Scripts" / "python.exe"
    if not script.exists() or not python.exists():
        return None, "validator_or_python_missing"
    proc = subprocess.run(
        [str(python), str(script), "--json", "--allow-empty"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout).strip()
    if proc.returncode != 0:
        return report, (proc.stderr or "").strip() or "dataset_validator_returned_nonzero"
    return report, ""


def validate_model_artifacts(root: Path) -> tuple[dict[str, Any] | None, str]:
    script = root / "tools" / "validate_model_artifacts.py"
    python = root / ".venv" / "Scripts" / "python.exe"
    if not script.exists() or not python.exists():
        return None, "model_validator_or_python_missing"
    proc = subprocess.run(
        [str(python), str(script), "--json", "--model-dir", "D:/Ver1/model"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout).strip()
    return report, (proc.stderr or "").strip()


def check_training_imports(python: Path) -> tuple[bool | None, str]:
    if not python.exists():
        return False, "training_python_missing"
    proc = subprocess.run(
        [
            str(python),
            "-c",
            "import tensorflow, sklearn, pandas, numpy, flask; print('ok')",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    output = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, output


def compile_files(root: Path) -> tuple[bool, str]:
    python = root / ".venv" / "Scripts" / "python.exe"
    files = [
        root / "python" / "team_dataset_wizard.py",
        root / "tools" / "diagnose_right_glove.py",
        root / "tools" / "validate_dataset.py",
        root / "tools" / "validate_model_artifacts.py",
        root / "tools" / "collection_plan_summary.py",
    ]
    ver1 = Path("D:/Ver1")
    for path in [
        ver1 / "python" / "team_dataset_wizard.py",
        ver1 / "python" / "train.py",
        ver1 / "python" / "server.py",
        ver1 / "python" / "hangul_compose.py",
        ver1 / "파이썬" / "team_dataset_wizard.py",
        ver1 / "파이썬" / "train.py",
        ver1 / "파이썬" / "server.py",
        ver1 / "파이썬" / "hangul_compose.py",
    ]:
        if path.exists():
            files.append(path)
    proc = subprocess.run(
        [str(python), "-m", "py_compile", *[str(path) for path in files]],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0, (proc.stderr or proc.stdout).strip()


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    root = root_dir()
    failures: list[str] = []
    warnings: list[str] = []

    settings, settings_error = request_json(args.base_url, "/api/settings")
    targets, targets_error = request_json(args.base_url, "/api/targets")
    model, model_error = request_json(args.base_url, "/api/model/status")
    diagnose, diagnose_error = request_json(args.base_url, "/api/glove-diagnose", timeout=max(8.0, args.diagnose_seconds + 4.0))

    if settings is None:
        failures.append(f"web_app_unreachable: {settings_error}")
    if targets is None:
        failures.append(f"targets_unreachable: {targets_error}")
    if model is None:
        warnings.append(f"model_status_unreachable: {model_error}")
    if diagnose is None:
        warnings.append(f"glove_diagnose_api_unreachable: {diagnose_error}")
        diagnose = local_glove_diagnose(root, args.diagnose_seconds)

    expected_label_count = count_active_labels(root)
    target_items = (targets or {}).get("targets") or []
    target_count = len(target_items)
    media_count = sum(len(item.get("media") or []) for item in target_items if isinstance(item, dict))
    if targets is not None and expected_label_count and target_count != expected_label_count:
        failures.append(f"target_count_expected_{expected_label_count}_got_{target_count}")

    dataset_csv_count = count_dataset_csv(root)
    dataset_validation, dataset_validation_error = validate_dataset(root)
    if dataset_validation is None:
        warnings.append(f"dataset_validation_unavailable:{dataset_validation_error}")
        dataset_validation = {}
    else:
        for item in dataset_validation.get("warnings") or []:
            if str(item).startswith("below_active_targets:"):
                under_target = dataset_validation.get("under_target") or {}
                remaining = 0
                if isinstance(under_target, dict):
                    for value in under_target.values():
                        if isinstance(value, dict):
                            try:
                                remaining += int(value.get("remaining") or 0)
                            except (TypeError, ValueError):
                                pass
                warnings.append(
                    "dataset_warning:active_targets_below:"
                    f"labels={len(under_target) if isinstance(under_target, dict) else 0} "
                    f"remaining_sessions={remaining}"
                )
            else:
                warnings.append(f"dataset_warning:{item}")
        blockers = dataset_validation.get("blockers") or []
        if "invalid_dataset_csv" in blockers:
            failures.append("dataset_validation_failed:invalid_dataset_csv")
        elif blockers and dataset_csv_count > 0:
            warnings.extend([f"dataset_blocker:{item}" for item in blockers])
    if dataset_csv_count == 0:
        warnings.append("dataset_empty_after_cleanup")

    model_artifact_validation, model_artifact_error = validate_model_artifacts(root)
    if model_artifact_validation is None:
        warnings.append(f"model_artifact_validation_unavailable:{model_artifact_error}")
        model_artifact_validation = {}
    else:
        model_artifacts_ok = bool(model_artifact_validation.get("ok"))
        model_failures = model_artifact_validation.get("failures") or []
        if model_artifacts_ok:
            pass
        elif any(str(item).startswith("missing_") for item in model_failures):
            if args.require_model:
                failures.extend([f"model_artifact_failure:{item}" for item in model_failures])
            else:
                warnings.append("model_artifacts_missing_until_training")
        else:
            failures.extend([f"model_artifact_failure:{item}" for item in model_failures])

    stream = (diagnose or {}).get("stream") or {}
    glove_status = stream.get("status", "unknown")
    if glove_status != "ok":
        warnings.append(f"glove_not_ready:{glove_status}")

    train_indices = extract_default_indices(Path("D:/Ver1/파이썬/train.py"))
    server_indices = extract_default_indices(Path("D:/Ver1/파이썬/server.py"))
    train_indices_ascii = extract_default_indices(Path("D:/Ver1/python/train.py"))
    server_indices_ascii = extract_default_indices(Path("D:/Ver1/python/server.py"))
    if train_indices != EXPECTED_BILATERAL_INDICES:
        failures.append(f"train_indices_mismatch:{train_indices}")
    if server_indices != EXPECTED_BILATERAL_INDICES:
        failures.append(f"server_indices_mismatch:{server_indices}")
    if train_indices_ascii != EXPECTED_BILATERAL_INDICES:
        failures.append(f"train_ascii_indices_mismatch:{train_indices_ascii}")
    if server_indices_ascii != EXPECTED_BILATERAL_INDICES:
        failures.append(f"server_ascii_indices_mismatch:{server_indices_ascii}")

    launchers = {
        "setup_training_env": Path("D:/Ver1/Setup_Training_Env.bat"),
        "validate_dataset": Path("D:/Ver1/Validate_Dataset.bat"),
        "validate_model_artifacts": Path("D:/Ver1/Validate_Model_Artifacts.bat"),
        "show_collection_plan": Path("D:/Ver1/Show_Collection_Plan.bat"),
        "train_model": Path("D:/Ver1/Train_Both_Hands_Model.bat"),
        "train_model_compat": Path("D:/Ver1/Train_Right_Hand_Model.bat"),
        "run_model_server": Path("D:/Ver1/Run_Model_Server.bat"),
        "demo_checkup": Path("D:/Ver1/Run_Demo_Checkup.bat"),
    }
    missing_launchers = [name for name, path in launchers.items() if not path.exists()]
    if missing_launchers:
        failures.append("missing_launchers:" + ",".join(missing_launchers))
    training_python = Path("D:/Ver1/.train-venv/Scripts/python.exe")
    training_env_ready = training_python.exists()
    training_import_ok = None
    training_import_output = ""
    if not training_env_ready:
        warnings.append("training_env_not_installed_run_Setup_Training_Env.bat")
    elif args.deep:
        training_import_ok, training_import_output = check_training_imports(training_python)
        if not training_import_ok:
            failures.append("training_env_import_failed")

    compile_ok = None
    compile_output = ""
    if args.deep:
        compile_ok, compile_output = compile_files(root)
        if not compile_ok:
            failures.append("py_compile_failed")

    model_ready = bool((model or {}).get("ready"))
    model_blockers = (model or {}).get("blockers") or []
    if not model_ready:
        if args.require_model:
            failures.extend([f"model_blocker:{item}" for item in model_blockers])
        else:
            warnings.extend([f"model_blocker:{item}" for item in model_blockers])

    settings_payload = (settings or {}).get("settings") or {}
    return {
        "ok": len(failures) == 0,
        "failures": failures,
        "warnings": warnings,
        "root": str(root),
        "web_app": {
            "base_url": args.base_url,
            "subject": settings_payload.get("subject", ""),
            "connected_port": settings_payload.get("connected_port", ""),
            "queue_count": settings_payload.get("queue_count", 0),
            "flex_ready_count": (settings_payload.get("flex_calibration") or {}).get("ready_count", 0),
            "flex_total_count": (settings_payload.get("flex_calibration") or {}).get("total_count", 0),
        },
        "dataset": {
            "csv_count": dataset_csv_count,
            "target_count": target_count,
            "media_count": media_count,
            "valid_session_count": dataset_validation.get("valid_session_count", 0),
            "invalid_session_count": dataset_validation.get("invalid_session_count", 0),
            "label_counts": dataset_validation.get("label_counts", {}),
            "ready_for_training": dataset_validation.get("ready_for_training", False),
        },
        "glove": {
            "selected_port": (diagnose or {}).get("selected_port", ""),
            "status": glove_status,
            "valid_rows": stream.get("valid_rows", 0),
            "error": stream.get("error", ""),
            "hint": (diagnose or {}).get("hint", ""),
        },
        "model": {
            "ready": model_ready,
            "required": bool(args.require_model),
            "blockers": model_blockers,
            "artifacts_ok": bool(model_artifact_validation.get("ok")),
            "artifact_failures": model_artifact_validation.get("failures", []),
        },
        "feature_contract": {
            "expected": EXPECTED_BILATERAL_INDICES,
            "train": train_indices,
            "server": server_indices,
            "train_ascii": train_indices_ascii,
            "server_ascii": server_indices_ascii,
        },
        "training": {
            "env_ready": training_env_ready,
            "python": str(training_python),
            "import_checked": bool(args.deep and training_env_ready),
            "import_ok": training_import_ok,
            "import_output": training_import_output,
            "setup_launcher": str(launchers["setup_training_env"]),
            "validate_launcher": str(launchers["validate_dataset"]),
            "train_launcher": str(launchers["train_model"]),
            "server_launcher": str(launchers["run_model_server"]),
        },
        "compile": {
            "checked": bool(args.deep),
            "ok": compile_ok,
            "output": compile_output,
        },
    }


def print_report(report: dict[str, Any]) -> None:
    print("SignAI checkup")
    print("")
    print(f"Root: {report['root']}")
    web = report["web_app"]
    print(f"Web:  {web['base_url']} subject={web['subject'] or '-'} connected_port={web['connected_port'] or '-'} queue={web['queue_count']}")
    print(f"Flex: {web['flex_ready_count']}/{web['flex_total_count']}")
    dataset = report["dataset"]
    print(f"Data: targets={dataset['target_count']} media={dataset['media_count']} csv={dataset['csv_count']}")
    print(
        "Dataset check: "
        f"valid={dataset['valid_session_count']} invalid={dataset['invalid_session_count']} "
        f"ready={dataset['ready_for_training']}"
    )
    if dataset["label_counts"]:
        print(f"Dataset labels: {dataset['label_counts']}")
    glove = report["glove"]
    print(f"Glove: port={glove['selected_port'] or '-'} status={glove['status']} rows={glove['valid_rows']}")
    if glove["error"]:
        print(f"Glove error: {glove['error']}")
    if glove["hint"]:
        print(f"Glove hint:  {glove['hint']}")
    model = report["model"]
    print(f"Model: ready={model['ready']} required={model['required']}")
    print(f"Model artifacts: ok={model['artifacts_ok']}")
    if model["blockers"]:
        for item in model["blockers"]:
            print(f"  blocker: {item}")
    if model["artifact_failures"]:
        for item in model["artifact_failures"]:
            print(f"  artifact: {item}")
    contract = report["feature_contract"]
    print(f"Features: train={contract['train']} server={contract['server']}")
    print(f"Features ASCII: train={contract['train_ascii']} server={contract['server_ascii']}")
    training = report["training"]
    print(f"Training env: ready={training['env_ready']} python={training['python']}")
    if training["import_checked"]:
        print(f"Training imports: ok={training['import_ok']}")
    if report["compile"]["checked"]:
        print(f"Compile: ok={report['compile']['ok']}")
        if report["compile"]["output"]:
            print(report["compile"]["output"])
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
    parser = argparse.ArgumentParser(description="Run SignAI collector health checks.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--diagnose-seconds", type=float, default=2.0)
    parser.add_argument("--deep", action="store_true", help="Also run py_compile on key Python files.")
    parser.add_argument("--require-model", action="store_true", help="Fail if a trained model is not ready.")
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
