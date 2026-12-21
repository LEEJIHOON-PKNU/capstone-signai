"""실시간 Flex 센서 채널 점검 스크립트.

손가락을 하나씩 굽혀가며 어느 채널이 살아있는지 실시간 표로 확인.

사용법:
    python 파이썬/flex_monitor.py
    python 파이썬/flex_monitor.py --port /dev/cu.usbmodem1101
    python 파이썬/flex_monitor.py --pass-delta 500   # 통과 기준 ADC 변화량 변경
    python 파이썬/flex_monitor.py --baseline 3.0     # baseline 측정 시간 변경

진행:
    1. 시작 후 2초간 baseline 측정 (모든 손가락 펴고 대기)
    2. 손가락을 한 개씩 천천히 굽혔다 폄
    3. |현재값 - baseline| 이 pass-delta 이상이면 ✅ PASS
    4. baseline이 거의 0이고 끝까지 안 변하면 ❌ DEAD
    5. baseline이 saturation 근처고 끝까지 안 변하면 ⚠️ SAT
    6. Ctrl+C로 종료 시 결과 요약 출력
"""
from __future__ import annotations

import argparse
import signal
import sys
import time

try:
    import serial
except ImportError:
    print("❌ pyserial 미설치 — 다음 명령으로 설치하세요:\n  pip install pyserial")
    sys.exit(1)

# raw 30열 인덱스 기준 flex 채널
# 펌웨어 실측 매핑 — 표준이 아님:
#   왼손: L_F2=검지, L_F3=엄지, L_F4=약지 (L_F1/L_F5는 미연결로 추정)
#   오른손: 표준(F1=엄지..F5=소지) 가정 — 사용자 확인 필요
FLEX_CHANNELS = [
    ("L_F1", 9, "?미연결"),
    ("L_F2", 10, "검지(좌)"),
    ("L_F3", 11, "엄지(좌)"),
    ("L_F4", 12, "약지(좌)"),
    ("L_F5", 13, "?미연결"),
    ("R_F1", 24, "엄지(우)"),
    ("R_F2", 25, "검지(우)"),
    ("R_F3", 26, "중지(우)"),
    ("R_F4", 27, "약지(우)"),
    ("R_F5", 28, "소지(우)"),
]

DEFAULT_PASS_DELTA = 300         # ADC 카운트 — 굽힘 감지 임계값
DEAD_VALUE_THRESHOLD = 50        # 이 미만이면 dead/floating 의심
SATURATED_THRESHOLD = 4080       # 이 초과면 saturation
BASELINE_DURATION = 2.0          # 초


def parse_args():
    p = argparse.ArgumentParser(description="SignAI Flex 채널 점검")
    p.add_argument("--port", default="/dev/cu.usbmodem101")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--pass-delta", type=int, default=DEFAULT_PASS_DELTA)
    p.add_argument("--baseline", type=float, default=BASELINE_DURATION)
    return p.parse_args()


def parse_line(line: str):
    parts = line.split(",")
    if len(parts) != 30:
        return None
    try:
        return [float(x) for x in parts]
    except ValueError:
        return None


# ANSI escape sequences
def clear_screen():
    sys.stdout.write("\033[2J\033[H")


def home_cursor():
    sys.stdout.write("\033[H")


def hide_cursor():
    sys.stdout.write("\033[?25l")


def show_cursor():
    sys.stdout.write("\033[?25h")


class ChannelState:
    def __init__(self, name, idx, label):
        self.name = name
        self.idx = idx
        self.label = label
        self.baseline = None
        self.current = None
        self.max_delta = 0.0
        self.signed_delta = 0.0  # 마지막 (현재 - baseline), 방향 표시용
        self.passed = False

    def update_baseline(self, samples):
        self.baseline = sum(samples) / len(samples) if samples else 0.0

    def update(self, value, pass_delta):
        self.current = value
        if self.baseline is not None:
            self.signed_delta = value - self.baseline
            delta = abs(self.signed_delta)
            if delta > self.max_delta:
                self.max_delta = delta
            if not self.passed and self.max_delta >= pass_delta:
                self.passed = True

    def status(self) -> str:
        if self.baseline is None:
            return "🔵 측정중"
        if self.passed:
            return "✅ PASS"
        # dead: baseline 거의 0 + 변동 거의 없음
        if self.baseline < DEAD_VALUE_THRESHOLD and self.max_delta < DEAD_VALUE_THRESHOLD:
            return "❌ DEAD (값 0)"
        # saturated: baseline 거의 max + 변동 거의 없음
        if self.baseline > SATURATED_THRESHOLD and self.max_delta < 50:
            return "⚠️ SAT (항상 max)"
        return "⏳ 굽혀주세요"


def render(channels, passed_count, status_msg, pass_delta):
    home_cursor()
    print("\033[K\033[1m=== SignAI Flex 채널 점검 ===\033[0m")
    print(f"\033[K{status_msg}")
    print(f"\033[K지시: 손가락을 한 개씩 천천히 끝까지 굽혔다 폄")
    print(f"\033[K통과 기준: |Δ| ≥ {pass_delta} ADC counts | 종료/요약: Ctrl+C")
    print("\033[K")
    print("\033[K{:<6} {:<11} {:>8} {:>8} {:>8} {:>8}  {}".format(
        "채널", "부위", "베이스", "현재", "Δcur", "Δmax", "상태"))
    print("\033[K" + "─" * 70)
    for ch in channels:
        bl = f"{ch.baseline:.0f}" if ch.baseline is not None else "----"
        cur = f"{ch.current:.0f}" if ch.current is not None else "----"
        dcur = f"{ch.signed_delta:+.0f}" if ch.baseline is not None and ch.current is not None else "----"
        dm = f"{ch.max_delta:.0f}" if ch.baseline is not None else "----"
        print("\033[K{:<6} {:<11} {:>8} {:>8} {:>8} {:>8}  {}".format(
            ch.name, f"({ch.label})", bl, cur, dcur, dm, ch.status()))
    print("\033[K")
    bar = "█" * passed_count + "░" * (len(channels) - passed_count)
    print(f"\033[K📊 진행 [{bar}] {passed_count}/{len(channels)}")
    sys.stdout.flush()


def print_summary(channels):
    show_cursor()
    sys.stdout.write("\n\n")
    passed = [c for c in channels if c.passed]
    dead = [c for c in channels if not c.passed and c.baseline is not None
            and c.baseline < DEAD_VALUE_THRESHOLD and c.max_delta < DEAD_VALUE_THRESHOLD]
    sat = [c for c in channels if not c.passed and c.baseline is not None
           and c.baseline > SATURATED_THRESHOLD and c.max_delta < 50]
    untested = [c for c in channels if not c.passed and c not in dead and c not in sat]

    print("=" * 60)
    print("📋 최종 결과")
    print("=" * 60)
    print(f"✅ PASS    ({len(passed)}/10): {', '.join(c.name for c in passed) or '없음'}")
    print(f"❌ DEAD    ({len(dead)}/10): {', '.join(c.name for c in dead) or '없음'}")
    print(f"⚠️  SAT     ({len(sat)}/10): {', '.join(c.name for c in sat) or '없음'}")
    print(f"⏳ 미시도  ({len(untested)}/10): {', '.join(c.name for c in untested) or '없음'}")
    print("=" * 60)
    if dead:
        print("\n🔧 DEAD 채널 점검 순서:")
        print("   1. 분압 회로 ADC 노드 ↔ Feather GPIO 점퍼 도통")
        print("   2. 33KΩ 저항 양 다리 cold solder")
        print("   3. 플렉스 센서 ↔ 만능 기판 와이어 단선")
        print("   4. 플렉스 센서 솔더탭 자체 (가장 흔함)")
    if sat:
        print("\n🔧 SAT 채널 점검 순서:")
        print("   1. 33KΩ 저항이 빠지거나 단락된 경우 (3.3V가 ADC에 직결)")
        print("   2. 분압 회로 결선 방향 역전 (3.3V↔GND 바뀜)")
        print("   3. 플렉스 센서가 항상 굽힘 상태로 고정됨")


def main():
    args = parse_args()
    print(f"🔌 {args.port} @ {args.baud} 연결 중...")
    try:
        ser = serial.Serial(args.port, args.baud, timeout=0.2)
    except Exception as e:
        print(f"❌ 포트 열기 실패: {e}")
        sys.exit(1)
    time.sleep(0.5)
    ser.reset_input_buffer()

    channels = [ChannelState(n, i, l) for n, i, l in FLEX_CHANNELS]

    clear_screen()
    hide_cursor()

    def cleanup(*_):
        ser.close()
        print_summary(channels)
        sys.exit(0)

    signal.signal(signal.SIGINT, cleanup)
    signal.signal(signal.SIGTERM, cleanup)

    # 1) baseline 측정
    baseline_samples = {ch.name: [] for ch in channels}
    start = time.time()
    last_render = 0.0
    while time.time() - start < args.baseline:
        line = ser.readline().decode(errors="ignore").strip()
        row = parse_line(line)
        if row:
            for ch in channels:
                v = row[ch.idx]
                baseline_samples[ch.name].append(v)
                ch.current = v
        if time.time() - last_render > 0.1:
            remaining = args.baseline - (time.time() - start)
            render(channels, 0,
                   f"📍 \033[33mBaseline 측정 중\033[0m... 손가락 모두 펴고 대기 ({remaining:.1f}s)",
                   args.pass_delta)
            last_render = time.time()

    for ch in channels:
        ch.update_baseline(baseline_samples[ch.name])

    # 2) 모니터링
    last_render = 0.0
    try:
        while True:
            line = ser.readline().decode(errors="ignore").strip()
            row = parse_line(line)
            if row:
                for ch in channels:
                    ch.update(row[ch.idx], args.pass_delta)
            if time.time() - last_render > 0.1:
                passed_count = sum(1 for c in channels if c.passed)
                render(channels, passed_count,
                       "📡 \033[32m모니터링 중\033[0m — 손가락 굽혀보세요",
                       args.pass_delta)
                last_render = time.time()
                if passed_count == len(channels):
                    render(channels, passed_count,
                           "🎉 \033[32m모든 채널 통과!\033[0m",
                           args.pass_delta)
                    time.sleep(1.0)
                    cleanup()
    except KeyboardInterrupt:
        cleanup()


if __name__ == "__main__":
    main()
