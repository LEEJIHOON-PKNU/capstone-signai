"""SignAI 데이터 수집기 (캡스톤II 개선판).

원본: 소스 코드/SignAI_데이터수집 (캡스톤I).

캡스톤II 변경 사항:
- 라벨 우선순위 CSV(데이터/labels_priority.csv) 기반 자동 큐
- 부족 라벨을 자동으로 다음 타겟으로 제시 (수집 진행률 추적)
- 모든 라벨에 대해 적용 가능한 자동 카운트다운(continuous 옵션 확장)
- 자동 품질 검사: dead 채널, IMU saturation, 평탄(flat) 신호 감지
- print → logging
- BLE 디바이스 prefix(L:/R:) 처리는 펌웨어가 시리얼 한 줄로 합쳐 보낸다고 가정
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from glob import glob

import serial
import serial.tools.list_ports

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("signai.collector")

HEADER = [
    "L_Ax", "L_Ay", "L_Az", "L_Gx", "L_Gy", "L_Gz", "L_Mx", "L_My", "L_Mz",
    "L_F1", "L_F2", "L_F3", "L_F4", "L_F5", "L_Bat",
    "R_Ax", "R_Ay", "R_Az", "R_Gx", "R_Gy", "R_Gz", "R_Mx", "R_My", "R_Mz",
    "R_F1", "R_F2", "R_F3", "R_F4", "R_F5", "R_Bat",
    "label", "subject", "posture",
]

SUBJECTS = {1: "LeeJiHoon", 2: "ParkJungWoo", 3: "ParkJiSeok"}
POSTURES = {1: "stand", 2: "sit"}

SAFE_LABEL_RE = re.compile(r"[^0-9A-Za-z가-힣_-]+")

# 품질 검사 임계값
QUALITY_FLEX_DEAD_STD = 5.0       # flex 채널의 std가 이 값 미만이면 "dead/stuck"
QUALITY_FLEX_SATURATED_PCT = 0.95 # raw 값이 4095 또는 0에 95% 이상 머무르면 saturation
QUALITY_IMU_FLAT_STD = 0.01       # IMU 채널의 std가 이 값 미만이면 "flat"
QUALITY_MIN_DIFFERENT_VALUES = 5  # 한 채널에서 등장하는 고유 값이 이 미만이면 의심


@dataclass
class LabelTarget:
    label: str
    category: str
    priority: int
    target_count: int


# === 라벨 우선순위 CSV ===
def load_label_priority(csv_path: str) -> list[LabelTarget]:
    if not os.path.exists(csv_path):
        log.warning("라벨 우선순위 파일 없음: %s — 자유 입력 모드로 동작", csv_path)
        return []
    targets = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                targets.append(LabelTarget(
                    label=row["label"].strip(),
                    category=row.get("category", "").strip(),
                    priority=int(row.get("priority", "9") or 9),
                    target_count=int(row.get("target_session_count", "15") or 15),
                ))
            except (KeyError, ValueError) as exc:
                log.warning("라벨 CSV 행 파싱 실패: %s (%s)", row, exc)
    targets.sort(key=lambda t: (t.priority, t.category, t.label))
    return targets


def count_existing_sessions(save_dir: str, label: str) -> int:
    """이미 저장된 해당 라벨 CSV 개수 (subject/posture 무관)."""
    safe = sanitize_label(label)
    pattern = os.path.join(save_dir, f"{safe}_*.csv")
    return len(glob(pattern))


def remaining_targets(save_dir: str, all_targets: list[LabelTarget]) -> list[tuple[LabelTarget, int, int]]:
    """남은 타겟 (LabelTarget, 현재수, 부족수). 부족이 있는 것만 반환."""
    out = []
    for t in all_targets:
        existing = count_existing_sessions(save_dir, t.label)
        if existing < t.target_count:
            out.append((t, existing, t.target_count - existing))
    return out


# === 시리얼 / UI ===
def parse_args():
    parser = argparse.ArgumentParser(description="SignAI serial data collector (Capstone II)")
    parser.add_argument("--baud-rate", type=int, default=115200)
    parser.add_argument("--save-dir", default="데이터셋")
    parser.add_argument("--labels-csv", default="데이터/labels_priority.csv")
    parser.add_argument("--duration", type=int, default=60, help="seconds per session")
    parser.add_argument("--repeat-count", type=int, default=15, help="repetitions per label")
    parser.add_argument("--min-rows", type=int, default=50, help="minimum rows required to save")
    parser.add_argument("--countdown", type=int, default=3, help="countdown seconds in non-continuous mode")
    parser.add_argument("--status-width", type=int, default=20, help="progress bar width")
    parser.add_argument("--mode", choices=["interactive", "auto"], default="interactive",
                        help="interactive=각 라벨 수동 진행, auto=라벨 우선순위 CSV 따라 자동 큐")
    parser.add_argument("--auto-pause", type=float, default=2.0,
                        help="auto 모드에서 라벨 사이 대기 시간(초)")
    parser.add_argument("--quality-strict", action="store_true",
                        help="품질 검사 실패 시 자동 폐기")
    return parser.parse_args()


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def sanitize_label(label: str) -> str:
    cleaned = SAFE_LABEL_RE.sub("_", label.strip())
    return cleaned[:60] or "unknown"


def select_port():
    while True:
        clear_screen()
        print("\n=== 🔌 SignAI 데이터 수집기 (캡스톤II) ===")
        ports = list(serial.tools.list_ports.comports())
        candidates = [
            p.device for p in ports
            if "cu." in p.device or "COM" in p.device or "tty" in p.device
        ]
        if not candidates:
            input("❌ 장치 없음. Enter...")
            continue
        for i, p in enumerate(candidates):
            print(f" [{i + 1}] {p}")
        sel = input("\n👉 포트 번호: ").strip()
        try:
            index = int(sel) - 1
        except ValueError:
            print("⚠️ 숫자로 입력해주세요.")
            time.sleep(0.8)
            continue
        if 0 <= index < len(candidates):
            return candidates[index]
        print("⚠️ 유효하지 않은 번호입니다.")
        time.sleep(0.8)


def get_choice(options, prompt_msg):
    while True:
        print(f"\n{prompt_msg}")
        for k, v in options.items():
            print(f" [{k}] {v}")
        raw = input("👉 선택: ").strip()
        try:
            sel = int(raw)
        except ValueError:
            print("⚠️ 숫자로 입력해주세요.")
            continue
        if sel in options:
            return sel
        print("⚠️ 유효한 번호를 선택해주세요.")


def get_choice_with_default(options, prompt_msg, default_key):
    while True:
        print(f"\n{prompt_msg} (기존: {options[default_key]})")
        for k, v in options.items():
            print(f" [{k}] {v}")
        raw = input("👉 선택 (Enter=유지): ").strip()
        if raw == "":
            return default_key
        try:
            sel = int(raw)
        except ValueError:
            print("⚠️ 숫자로 입력해주세요.")
            continue
        if sel in options:
            return sel
        print("⚠️ 유효한 번호를 선택해주세요.")


def print_status(elapsed, duration, count, raw_parts, width=20):
    try:
        vals = [float(x) for x in raw_parts]
        l_acc = f"{vals[0]:5.2f}, {vals[1]:5.2f}, {vals[2]:5.2f}"
        l_flex = f"{int(vals[9])} {int(vals[10])} {int(vals[11])} {int(vals[12])} {int(vals[13])}"
        r_acc = f"{vals[15]:5.2f}, {vals[16]:5.2f}, {vals[17]:5.2f}"
        r_flex = f"{int(vals[24])} {int(vals[25])} {int(vals[26])} {int(vals[27])} {int(vals[28])}"
        percent = max(0, min(width, int((elapsed / duration) * width)))
        bar = "█" * percent + "░" * (width - percent)
        output = (
            f"\r⏳ [{bar}] {elapsed:4.1f}s | 데이터: {count}개 \033[K\n"
            f"   [L] Acc:[{l_acc}] Flex:[{l_flex}] \033[K\n"
            f"   [R] Acc:[{r_acc}] Flex:[{r_flex}] \033[K"
        )
        if sys.stdout.isatty():
            sys.stdout.write(output)
            sys.stdout.write("\033[2A")
            sys.stdout.flush()
    except (ValueError, IndexError):
        pass


def parse_numeric_row(parts):
    if len(parts) != 30:
        return None
    numeric = []
    for v in parts:
        try:
            num = float(v)
        except ValueError:
            return None
        if num != num:  # NaN 검사
            return None
        numeric.append(num)
    return numeric


def collect_session(ser, duration, status_width):
    """세션 1회 녹화. 메타 라벨은 caller가 추가."""
    data_buffer = []
    start_time = time.time()
    while True:
        elapsed = time.time() - start_time
        if elapsed >= duration:
            break
        line = ser.readline().decode(errors="ignore").strip()
        if not line:
            continue
        row = parse_numeric_row(line.split(","))
        if row is None:
            continue
        data_buffer.append(row)
        print_status(elapsed, duration, len(data_buffer), row, width=status_width)
    return data_buffer


# === 품질 검사 ===
@dataclass
class QualityReport:
    ok: bool
    issues: list[str]


def check_quality(data_buffer: list[list[float]]) -> QualityReport:
    """녹화된 raw 데이터(label/subject/posture 미포함, 30 floats × N) 품질 검사."""
    if not data_buffer or len(data_buffer) < 10:
        return QualityReport(False, ["row_count_too_low"])

    import numpy as np  # lazy import

    arr = np.asarray(data_buffer, dtype=np.float32)
    issues: list[str] = []

    # Flex 채널 검사 (인덱스 9~13: L_F1..F5, 24~28: R_F1..F5)
    flex_cols = [9, 10, 11, 12, 13, 24, 25, 26, 27, 28]
    for col in flex_cols:
        ch = arr[:, col]
        std = float(np.std(ch))
        if std < QUALITY_FLEX_DEAD_STD:
            issues.append(f"flex_dead_col{col}_std{std:.1f}")
        # saturation
        sat_high = float(np.mean(ch >= 4090))
        sat_low = float(np.mean(ch <= 5))
        if sat_high >= QUALITY_FLEX_SATURATED_PCT:
            issues.append(f"flex_saturated_high_col{col}")
        if sat_low >= QUALITY_FLEX_SATURATED_PCT:
            issues.append(f"flex_saturated_low_col{col}")

    # IMU 채널 검사 (가속도 0~2, 6~8, 자이로 3~5; 양손 동일 오프셋 +15)
    imu_cols = [0, 1, 2, 3, 4, 5, 6, 7, 8, 15, 16, 17, 18, 19, 20, 21, 22, 23]
    for col in imu_cols:
        ch = arr[:, col]
        if float(np.std(ch)) < QUALITY_IMU_FLAT_STD:
            issues.append(f"imu_flat_col{col}")

    # 고유값 검사 (모든 행이 동일하면 시리얼 freeze 의심)
    for col in flex_cols + imu_cols:
        if len(np.unique(arr[:, col])) < QUALITY_MIN_DIFFERENT_VALUES:
            issues.append(f"low_diversity_col{col}")
            break  # 한 번만 알림

    return QualityReport(ok=(len(issues) == 0), issues=issues)


def save_session_csv(save_dir, safe_label, subj, post, index, data_buffer, label_raw):
    file_name = f"{safe_label}_{subj}_{post}_{index:02d}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    path = os.path.join(save_dir, file_name)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for row in data_buffer:
            writer.writerow(row + [label_raw, subj, post])
    return path


# === 라벨 진행 (interactive 또는 auto 모드) ===
def run_one_label(ser, label, subj, post, args, repeat_count_override=None):
    """한 라벨에 대해 N회 반복 녹화."""
    safe_label = sanitize_label(label)
    repeat_count = repeat_count_override or args.repeat_count
    is_continuous = (args.mode == "auto")

    print(f"\n🎯 [{label}] - {repeat_count}회 (mode={args.mode}, duration={args.duration}s)")

    saved_files, dropped_sessions, quality_dropped = [], 0, 0

    ser.reset_input_buffer()

    for i in range(1, repeat_count + 1):
        print("\n\n" + "-" * 40)
        print(f" 🎬 [세션 {i} / {repeat_count}] [{label}]")

        if not is_continuous:
            print("👉 준비되면 [Enter] (skip=s)...")
            user_in = input().strip().lower()
            if user_in == "s":
                print("⏭️ 세션 스킵")
                continue
            for cd in range(args.countdown, 0, -1):
                print(f" {cd}..")
                time.sleep(1)
        else:
            time.sleep(0.5)

        print("🔴 REC")
        data_buffer = collect_session(ser, args.duration, args.status_width)
        sys.stdout.write("\n\n\n")

        if len(data_buffer) <= args.min_rows:
            dropped_sessions += 1
            print(f"⚠️ 데이터 부족 ({len(data_buffer)}행 < {args.min_rows})")
            continue

        # 품질 검사
        report = check_quality(data_buffer)
        if not report.ok:
            print(f"⚠️ 품질 이슈: {', '.join(report.issues[:3])}")
            if args.quality_strict:
                print("   --quality-strict → 자동 폐기")
                quality_dropped += 1
                continue
            else:
                ans = input("   저장? (y=저장 / n=폐기, 기본 y): ").strip().lower()
                if ans == "n":
                    quality_dropped += 1
                    continue

        path = save_session_csv(args.save_dir, safe_label, subj, post, i, data_buffer, label)
        saved_files.append(path)
        print(f"✅ 저장됨 ({len(data_buffer)}행) -> {os.path.basename(path)}")

    return saved_files, dropped_sessions, quality_dropped


# === 모드별 메인 루프 ===
def auto_mode_loop(ser, args, all_targets):
    """라벨 우선순위 CSV 기반 자동 큐."""
    last_subj_key = get_choice(SUBJECTS, "👤 이름을 선택하세요 (auto 모드 전체에 적용)")
    last_post_key = get_choice(POSTURES, "🪑 자세를 선택하세요 (auto 모드 전체에 적용)")
    subj = SUBJECTS[last_subj_key]
    post = POSTURES[last_post_key]

    while True:
        remaining = remaining_targets(args.save_dir, all_targets)
        if not remaining:
            print("\n🎉 모든 라벨 타겟 달성!")
            break

        # 다음 타겟 표시 (상위 5개)
        clear_screen()
        print(f"\n=== Auto 모드: {subj} / {post} ===")
        print(f"📋 남은 라벨: {len(remaining)}개")
        print("\n🎯 다음 5개:")
        for i, (t, current, missing) in enumerate(remaining[:5], 1):
            print(f"  [{i}] {t.label:20s} ({t.category:14s}) {current}/{t.target_count}  부족 {missing}")
        print("\n  [s] 라벨 직접 선택  [q] 종료")

        sel = input("\n👉 진행 (Enter=1번 라벨): ").strip().lower()
        if sel == "q":
            break
        if sel == "s":
            label_in = input("👉 라벨명 직접 입력: ").strip()
            if not label_in:
                continue
            target = next((t for t, _, _ in remaining if t.label == label_in), None)
            if target is None:
                print(f"⚠️ '{label_in}' 미등록 — 자유 라벨로 진행")
                target = LabelTarget(label_in, "free", 9, args.repeat_count)
                missing = args.repeat_count
            else:
                _, _, missing = next(x for x in remaining if x[0].label == label_in)
        else:
            try:
                idx = int(sel) - 1 if sel else 0
                target, _, missing = remaining[idx]
            except (ValueError, IndexError):
                print("⚠️ 잘못된 입력"); time.sleep(1)
                continue

        # 부족분만큼만 녹화 (target_count 채우면 자동 다음)
        repeat = min(missing, args.repeat_count)
        saved, dropped, qual_dropped = run_one_label(ser, target.label, subj, post, args, repeat)

        print(f"\n📌 [{target.label}] 결과: 저장 {len(saved)} / drop {dropped} / quality_drop {qual_dropped}")
        time.sleep(args.auto_pause)


def interactive_mode_loop(ser, args):
    """기존 방식: 사용자가 매 라벨 수동 입력."""
    last_subj_key = None
    last_post_key = None

    while True:
        print("=" * 60)
        if last_subj_key is None:
            last_subj_key = get_choice(SUBJECTS, "👤 이름을 선택하세요")
        else:
            last_subj_key = get_choice_with_default(SUBJECTS, "👤 이름", last_subj_key)
        subj = SUBJECTS[last_subj_key]

        if last_post_key is None:
            last_post_key = get_choice(POSTURES, "🪑 자세를 선택하세요")
        else:
            last_post_key = get_choice_with_default(POSTURES, "🪑 자세", last_post_key)
        post = POSTURES[last_post_key]

        while True:
            label = input("\n🏷️  라벨 입력 (예: idle): ").strip()
            if label:
                break

        print(f"\n🔄 {args.repeat_count}번 반복을 쉬지 않고 연속으로? (idle 수집 시 추천)")
        is_continuous_in = input("👉 (y/n, Enter=n): ").strip().lower() == "y"
        # interactive 모드에서 임시로 args.mode 흉내
        original_mode = args.mode
        if is_continuous_in:
            args.mode = "auto"
        try:
            saved, dropped, qual_dropped = run_one_label(ser, label, subj, post, args)
        finally:
            args.mode = original_mode

        print("\n" + "=" * 60)
        print(f"📌 결과: 저장 {len(saved)} / 부족 폐기 {dropped} / 품질 폐기 {qual_dropped}")
        print("=" * 60)

        if input("\n🔄 계속? (1:계속, 0:종료): ").strip() == "0":
            break


def main():
    args = parse_args()
    os.makedirs(args.save_dir, exist_ok=True)

    port = select_port()
    print(f"✅ {port} 연결됨.\n")

    all_targets = load_label_priority(args.labels_csv)
    if args.mode == "auto" and not all_targets:
        log.error("auto 모드인데 라벨 우선순위 CSV가 비어있음. interactive 모드로 폴백.")
        args.mode = "interactive"

    try:
        with serial.Serial(port, args.baud_rate, timeout=0.1) as ser:
            if args.mode == "auto":
                auto_mode_loop(ser, args, all_targets)
            else:
                interactive_mode_loop(ser, args)
    except serial.SerialException as exc:
        log.error("시리얼 통신 오류: %s", exc)
    except KeyboardInterrupt:
        print("\n🛑 사용자 중단")


if __name__ == "__main__":
    main()
