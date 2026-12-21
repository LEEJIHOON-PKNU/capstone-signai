from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any

import serial
from serial.tools import list_ports


EXPECTED_COLUMNS = 30
LEFT_FLEX_INDICES = [9, 10, 11, 12, 13]
LEFT_FLEX_NAMES = ["L_F1", "L_F2", "L_F3", "L_F4", "L_F5"]
RIGHT_FLEX_INDICES = [24, 25, 26, 27, 28]
RIGHT_FLEX_NAMES = ["R_F1", "R_F2", "R_F3", "R_F4", "R_F5"]
SIGN_AI_VIDS = {0x239A, 0x303A, 0x1A86}
BOOTLOADER_PIDS = {0x811C, 0x011B, 0x1001}
APP_PIDS = {0x811B}
DEFAULT_BASE_URL = "http://127.0.0.1:9321"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


@dataclass
class PortInfo:
    device: str
    description: str
    manufacturer: str
    hwid: str
    vid: str
    pid: str
    score: int
    role: str


@dataclass
class StreamResult:
    port: str
    opened: bool
    status: str
    error: str
    valid_rows: int
    invalid_lines: int
    empty_reads: int
    first_valid: str
    first_invalid: str
    left_flex_ranges: dict[str, float]
    right_flex_ranges: dict[str, float]
    seconds: float


def format_hex(value: int | None) -> str:
    return "" if value is None else f"{value:04X}"


def score_port(port: Any) -> tuple[int, str]:
    text = " ".join(
        [
            str(getattr(port, "device", "") or ""),
            str(getattr(port, "description", "") or ""),
            str(getattr(port, "manufacturer", "") or ""),
            str(getattr(port, "hwid", "") or ""),
        ]
    ).lower()
    vid = getattr(port, "vid", None)
    pid = getattr(port, "pid", None)
    if "bluetooth" in text:
        return -100, "ignore_bluetooth"
    score = 0
    role = "unknown"
    if vid == 0x239A:
        score += 80
        role = "adafruit_esp32"
    elif vid == 0x303A:
        score += 70
        role = "espressif_usb"
    elif vid == 0x1A86:
        score += 45
        role = "wch_usb_serial"
    if vid == 0x303A and pid == 0x1001:
        role = "esp32s3_usb_serial_jtag"
    elif pid in BOOTLOADER_PIDS:
        score += 30
        role = "bootloader"
    elif pid in APP_PIDS:
        score += 10
        role = "app_serial"
    if "usb" in text or "serial" in text:
        score += 10
    return score, role


def list_serial_ports() -> list[PortInfo]:
    ports: list[PortInfo] = []
    for port in list_ports.comports(include_links=True):
        score, role = score_port(port)
        ports.append(
            PortInfo(
                device=str(port.device),
                description=str(port.description or ""),
                manufacturer=str(port.manufacturer or ""),
                hwid=str(port.hwid or ""),
                vid=format_hex(port.vid),
                pid=format_hex(port.pid),
                score=score,
                role=role,
            )
        )
    return sorted(ports, key=lambda item: (item.score, item.device), reverse=True)


def choose_port(ports: list[PortInfo]) -> str:
    candidates = [port for port in ports if port.score > 0]
    return candidates[0].device if candidates else ""


def parse_numeric_row(line: str) -> list[float] | None:
    parts = line.split(",")
    if len(parts) != EXPECTED_COLUMNS:
        return None
    try:
        return [float(part.strip()) for part in parts]
    except ValueError:
        return None


def read_stream(port: str, baud: int, seconds: float) -> StreamResult:
    valid_rows: list[list[float]] = []
    invalid_lines: list[str] = []
    empty_reads = 0
    start = time.time()
    try:
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            timeout=0.2,
            write_timeout=0.2,
            rtscts=False,
            dsrdtr=False,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic boundary.
        return StreamResult(
            port=port,
            opened=False,
            status="open_failed",
            error=repr(exc),
            valid_rows=0,
            invalid_lines=0,
            empty_reads=0,
            first_valid="",
            first_invalid="",
            left_flex_ranges={},
            right_flex_ranges={},
            seconds=0.0,
        )

    try:
        time.sleep(1.0)
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        start = time.time()
        while time.time() - start < seconds:
            raw = ser.readline()
            if not raw:
                empty_reads += 1
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                empty_reads += 1
                continue
            row = parse_numeric_row(line)
            if row is None:
                if len(invalid_lines) < 5:
                    invalid_lines.append(line)
                continue
            valid_rows.append(row)
    except Exception as exc:  # noqa: BLE001 - diagnostic boundary.
        return StreamResult(
            port=port,
            opened=True,
            status="read_failed",
            error=repr(exc),
            valid_rows=len(valid_rows),
            invalid_lines=len(invalid_lines),
            empty_reads=empty_reads,
            first_valid=",".join(f"{value:.3f}" for value in valid_rows[0]) if valid_rows else "",
            first_invalid=invalid_lines[0] if invalid_lines else "",
            left_flex_ranges={},
            right_flex_ranges={},
            seconds=round(time.time() - start, 2),
        )
    finally:
        try:
            ser.close()
        except Exception:
            pass

    left_ranges: dict[str, float] = {}
    right_ranges: dict[str, float] = {}
    if valid_rows:
        for name, index in zip(LEFT_FLEX_NAMES, LEFT_FLEX_INDICES):
            values = [row[index] for row in valid_rows]
            left_ranges[name] = round(max(values) - min(values), 3)
        for name, index in zip(RIGHT_FLEX_NAMES, RIGHT_FLEX_INDICES):
            values = [row[index] for row in valid_rows]
            right_ranges[name] = round(max(values) - min(values), 3)

    status = "ok" if valid_rows else ("invalid_stream" if invalid_lines else "no_stream")
    return StreamResult(
        port=port,
        opened=True,
        status=status,
        error="",
        valid_rows=len(valid_rows),
        invalid_lines=len(invalid_lines),
        empty_reads=empty_reads,
        first_valid=",".join(f"{value:.3f}" for value in valid_rows[0]) if valid_rows else "",
        first_invalid=invalid_lines[0] if invalid_lines else "",
        left_flex_ranges=left_ranges,
        right_flex_ranges=right_ranges,
        seconds=round(time.time() - start, 2),
    )


def recovery_hint(status: str) -> str:
    if status == "open_failed":
        return (
            "Windows lists the port, but it cannot be opened. Unplug/replug the right glove USB receiver. "
            "If upload is needed, run Recover_Right_Glove.bat and use BOOT+RESET."
        )
    if status == "no_stream":
        return (
            "The port opened, but no 30-column CSV frames arrived. Reflash right_glove firmware "
            "or check that the board is running the right-hand combiner firmware."
        )
    if status == "invalid_stream":
        return "The port is sending text, but not 30 numeric CSV columns. Check firmware output."
    if status == "read_failed":
        return "The port opened but failed while reading. Reconnect USB and retry."
    return "Stream looks usable for collection."


def build_payload(args: argparse.Namespace) -> dict[str, Any]:
    ports = list_serial_ports()
    selected = args.port or choose_port(ports)
    result = read_stream(selected, args.baud, args.seconds) if selected else StreamResult(
        port="",
        opened=False,
        status="no_port",
        error="No SignAI/ESP USB serial port found.",
        valid_rows=0,
        invalid_lines=0,
        empty_reads=0,
        first_valid="",
        first_invalid="",
        left_flex_ranges={},
        right_flex_ranges={},
        seconds=0.0,
    )
    return {
        "source": "serial",
        "ports": [asdict(port) for port in ports],
        "selected_port": selected,
        "stream": asdict(result),
        "hint": recovery_hint(result.status),
    }


def web_payload(base_url: str) -> tuple[dict[str, Any] | None, str]:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/glove-diagnose", timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return None, str(exc)
    if isinstance(payload, dict) and "stream" in payload:
        payload = dict(payload)
        payload["source"] = "web_api"
        return payload, ""
    return None, "unexpected_web_payload"


def print_human(payload: dict[str, Any]) -> None:
    print("SignAI both-hand glove stream diagnostic")
    print("")
    print(f"Source: {payload.get('source', 'serial')}")
    print("")
    print("Ports:")
    for port in payload["ports"]:
        print(
            f"  {port['device']:>6}  VID={port['vid'] or '-':>4} PID={port['pid'] or '-':>4} "
            f"score={port['score']:>3} role={port['role']}  {port['description']}"
        )
    if not payload["ports"]:
        print("  (none)")
    print("")
    result = payload["stream"]
    print(f"Selected: {payload['selected_port'] or '(none)'}")
    print(f"Status:   {result['status']}")
    if result["error"]:
        print(f"Error:    {result['error']}")
    print(f"Rows:     valid={result['valid_rows']} invalid={result['invalid_lines']} empty_reads={result['empty_reads']}")
    if result.get("left_flex_ranges"):
        print(f"L flex:   {result['left_flex_ranges']}")
    if result.get("right_flex_ranges"):
        print(f"R flex:   {result['right_flex_ranges']}")
    if result["first_valid"]:
        print(f"Sample:   {result['first_valid'][:180]}")
    if result["first_invalid"]:
        print(f"Invalid:  {result['first_invalid'][:180]}")
    print(f"Hint:     {payload['hint']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose SignAI both-hand glove serial stream.")
    parser.add_argument("--port", default="", help="Serial port to test, e.g. COM13.")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--seconds", type=float, default=5.0)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--serial-only", action="store_true", help="Bypass the running web app and open the serial port directly.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    payload = None
    if not args.serial_only and not args.port:
        payload, _ = web_payload(args.base_url)
    if payload is None:
        payload = build_payload(args)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_human(payload)

    status = payload["stream"]["status"]
    if status == "ok":
        return 0
    if status in {"no_port", "open_failed"}:
        return 2
    if status in {"no_stream", "invalid_stream"}:
        return 3
    return 4


if __name__ == "__main__":
    sys.exit(main())
