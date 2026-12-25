# SignAI 장갑 펌웨어 아키텍처 — 양손 ESP-NOW 무선 동기화 및 센서 정규화 설계

> 국립부경대학교 정보융합대학 전자공학전공 캡스톤디자인 (팀 SignAI: 이지훈, 박정우, 박지석 / 지도교수 정완영)  
> [⬅️ 데이터 파이프라인(`SignAI_Collector/README.md`)으로 돌아가기](../README.md) &nbsp;|&nbsp; [🏠 프로젝트 메인 포트폴리오(`README.md`) 보기](../../../README.md)

---

## 1. 왜 '왼손 무선 송신 → 오른손 통합 출력' 구조로 설계했는가?

한국수어(KSL)는 한 손 모양만으로 뜻이 정해지지 않고, **왼손과 오른손이 동시에 움직이거나 서로 맞닿고 회전하는 시간적 상호작용**에서 의미가 결정됩니다. 만약 왼손 장갑과 오른손 장갑이 각자 별도의 블루투스나 USB 포트로 호스트(PC·스마트폰)에 데이터를 전송하면 두 가지 치명적인 문제가 발생합니다.

1. **양손 타임스탬프 어긋남(Timestamp Skew)**: 무선 스택의 재전송과 운영체제 버퍼 스케줄링 차이로 인해 왼손 프레임과 오른손 프레임의 도착 시점이 어긋나 시계열 딥러닝 윈도우(30프레임)의 양손 정합성이 무너집니다.
2. **연결 및 현장 운용 복잡도 증가**: 시연 현장에서 두 개의 무선 세션이나 두 개의 시리얼 포트를 동시에 매칭·복구해야 하므로 통신 끊김 위험이 두 배로 커집니다.

이를 근본적으로 해결하기 위해 SignAI 펌웨어는 공유기 없이 MCU 간 직접 고속 패킷을 주고받는 **ESP-NOW 프로토콜(채널 1 고정, Wi-Fi 절전 비활성화 `WiFi.setSleep(false)`)** 을 채택하여, **왼손 장갑이 측정 즉시 오른손 장갑으로 무선 송신하고 오른손 장갑이 양손 30채널 프레임을 하나로 묶어 출력하는 마스터-슬레이브(Master-Slave) 결합 구조**를 구현했습니다. 이를 통해 양손 데이터 동기화 오차를 **10ms 이내**(샘플링 주기 33ms ≒ 약 30Hz)로 묶어 냈습니다.

```mermaid
flowchart LR
    subgraph Left["왼손 모듈 (left_glove)"]
        LS["9축 IMU + 5ch Flex + 배터리<br/>15채널 측정 · 0..4095 정규화"]
    end
    subgraph Right["오른손 모듈 (right_glove)"]
        RX["ESP-NOW 수신 버퍼<br/>(ISR 스핀락 보호 + 500ms 타임아웃)"]
        RS["9축 IMU + 5ch Flex + 배터리<br/>15채널 측정 · 0..4095 정규화"]
        CMB["양손 30채널 프레임 결합기<br/>(L 15ch + R 15ch CSV)"]
        RX --> CMB
        RS --> CMB
    end
    LS -- "ESP-NOW 68B 이진 패킷<br/>(채널 1, 저지연 무선 송신)" --> RX
    CMB -- "단일 USB Serial (115200 bps)<br/>33ms 주기(≈30Hz) 출력" --> PC["SignAI 수집기 / 추론 서버<br/>(유효 27채널 특징 추출)"]
```

---

## 2. 핵심 펌웨어 설계 포인트

### ① 68바이트 고정 이진 패킷(`GlovePacket`)과 인터럽트 안전 결합
- **파싱 오버헤드 없는 이진 무선 전송**: 무선 구간에서 문자열 변환·파싱 지연을 없애기 위해 `__attribute__((packed))` 구조체(`version`, `hand`, `sequence`, `timestampMs`, `float values[15]`, 고정 68바이트)로 이진 패킷을 송수신합니다.
- **원자적 패킷 교체**: 오른손 모듈의 수신 콜백(`onEspNowReceive`)은 패킷 길이·프로토콜 버전·손 식별자(`HAND_LEFT`)를 검증한 뒤, 스핀락 임계 구역(`portENTER_CRITICAL_ISR`) 안에서 최신 왼손 패킷을 갱신해 메인 루프 출력 중 데이터가 찢어지는 현상(Data Tearing)을 방지합니다.
- **500ms 통신 단절 안전장치(Stale Data 방지)**: 왼손 장갑 전원이 꺼지거나 무선 간섭으로 500ms 이상 새 패킷이 들어오지 않으면, 마지막으로 수신된 과거 잔류 값이 계속 복제되어 AI 오인식을 유발하지 않도록 왼손 15채널을 즉시 `0.0`으로 초기화(`clearHandValues`)합니다.

### ② 단일 공통 코드베이스 기반 좌·우 역할 분기
왼손과 오른손 펌웨어를 별도 소스 파일로 복사해 관리하면 패킷 구조체 버전이나 센서 단위 변환 공식이 한쪽만 수정되어 깨지기 쉽습니다.
- 두 장갑 모두 [`SignAI_Glove_Firmware.h`](SignAI_Glove_Firmware.h)와 [`SignAI_Glove_Common.h`](SignAI_Glove_Common.h) **단일 공통 코드베이스**를 공유하며, 진입 파일에서 `SIGN_AI_GLOVE_IS_RIGHT`(`0` 또는 `1`) 플래그만 지정해 핀 배열·보정 테이블·송수신 역할을 컴파일 타임에 분기합니다.
- PlatformIO 빌드 환경(`left_glove`, `right_glove`)과 Arduino IDE용 `.ino` 호환 래퍼를 동시에 지원해 현장 디버깅 편의성을 높였습니다.

### ③ 버스 멈춤(Bus Hang)을 막는 9축 IMU 직접 제어와 Flex 개인화 정규화
- **결함 허용(Fault-Tolerant) 9축 IMU 드라이버**: 무거운 외부 라이브러리에 의존하지 않고 400kHz 고속 I2C에 **50ms 하드웨어 타임아웃**을 걸어 배선 흔들림 시 MCU 전체가 멈추는 현상을 방지했습니다. `ICM-20948`의 가속도(`±4g` → `m/s²`)·자이로(`±500 dps` → `rad/s`)를 읽고 바이패스 모드로 `AK09916` 지자기(`μT`)를 함께 수집하되, 지자기 응답이 없는 환경에서도 가속도·자이로 6축 스트림은 중단 없이 동작합니다.
- **센서 편차를 흡수하는 `0..4095` Flex 정규화**: 수작업으로 장착한 Flex 센서는 손가락마다 최소·최대 저항 구간과 굽힘 방향(`invert`)이 다릅니다. 웹 수집 마법사 점검 단계에서 자동 생성되는 [`generated_flex_calibration.h`](generated_flex_calibration.h)의 `rawMin`~`rawMax` 보정값을 펌웨어에 내장하여, 시리얼 출력 전에 모든 손가락 채널을 일관된 `0.0 ~ 4095.0` 스케일로 정규화합니다.

---

## 3. 현실적 하드웨어 한계와 현장 수리 · 진단 대응

- **불량 채널 발생 시 출력 규격 불변성 유지**: 손가락을 수천 번 굽히는 시연·수집 과정에서 특정 배선이 피로 단선되거나 값이 고정될 수 있습니다(예: 실물 왼손 `L_F3` 채널 고정 `0` 현상). 이때 펌웨어가 임의로 열 개수를 줄이면 상위 CSV 파서와 검증 도구가 모두 깨지므로, **펌웨어는 항상 30열 고정 CSV 규격을 엄격히 보장**하고 상위 파이프라인([`SignAI_Collector`](../README.md))에서 유효 27채널만 마스킹하도록 계층 간 책임을 분리했습니다.
- **파서 충돌 없는 왼손 단독 디버그 출력**: 납땜 수리 직후 왼손 장갑만 단독으로 USB에 연결해 센서 상태를 바로 확인할 수 있도록, 왼손 모듈은 1초 주기로 `# left_debug imu=... flex=...` 형태의 주석(`#`) 진단 프레임을 시리얼로 출력합니다.

---

## 4. 펌웨어 모듈 및 파일 구성

| 구분 | 역할 및 데이터 흐름 | 파일 경로 |
| :--- | :--- | :--- |
| **왼손 진입점** (`left_glove`) | 왼손 센서(9축 IMU + 5채널 Flex + 배터리) 측정 → **15채널 이진 패킷 ESP-NOW 무선 송신** (및 1초 주기 `# left_debug` 진단 출력) | [`left_glove_main.cpp`](left_glove_main.cpp) / [`LeftGlove_ESPNow.ino`](LeftGlove_ESPNow/LeftGlove_ESPNow.ino) |
| **오른손 진입점** (`right_glove`) | 오른손 15채널 측정 + 왼손 ESP-NOW 최신 패킷 수신 결합 → **양손 30열 통합 CSV 프레임을 단일 USB Serial로 송출** | [`right_glove_main.cpp`](right_glove_main.cpp) / [`RightGlove_Combiner.ino`](RightGlove_Combiner/RightGlove_Combiner.ino) |
| **공통 통신 · 루프** | 좌·우 핀 매핑, ESP-NOW 초기화·송수신 콜백, 스핀락 동기화 및 500ms 타임아웃 루프 | [`SignAI_Glove_Firmware.h`](SignAI_Glove_Firmware.h) |
| **공통 센서 · 패킷** | `GlovePacket` 패킷 정의, `ICM-20948`/`AK09916` 9축 IMU I2C 제어, Flex `0..4095` 정규화 및 30열 CSV 출력기 | [`SignAI_Glove_Common.h`](SignAI_Glove_Common.h) |
| **자동 보정 헤더** | 웹 수집 마법사 손가락 점검 완료 시 자동 기록되는 양손 Flex 센서별 최소·최대 ADC 보정 상수 | [`generated_flex_calibration.h`](generated_flex_calibration.h) |

---

<details>
<summary><b>데이터 수집·학습 실행 및 환경 설정 매뉴얼 보기 (클릭)</b></summary>

<br>

### 장갑 보정 및 펌웨어 5단계 업로드 순서

1. **장갑 손가락 점검 실행**: 상위 폴더의 데이터 수집 마법사(웹 앱, `SignAI_Tools.bat` 메뉴 `1`)를 켜고 모든 손가락을 끝까지 굽혔다 펴며 장갑 점검을 수행합니다.
2. **자동 보정 헤더 생성 확인**: 점검이 완료되면 [`../config/flex_calibration.json`](../config/flex_calibration.json)과 함께 이 폴더의 [`generated_flex_calibration.h`](generated_flex_calibration.h)가 최신 값으로 자동 갱신됩니다.
3. **왼손 펌웨어 업로드**: PlatformIO의 `left_glove` 환경을 왼손 보드에 업로드(Flash)합니다.
4. **오른손 펌웨어 업로드**: PlatformIO의 `right_glove` 환경을 오른손 보드에 업로드(Flash)합니다.
5. **수집 · 시연 PC 연결**: 데이터 수집 및 추론 서버 PC에는 **오른손 모듈만 USB로 연결**해 유지합니다 (양손 30열 통합 CSV 스트림은 오른손 모듈에서만 출력됩니다).

### 업로드 전 하드웨어 설정 확인사항

- 실제 보드 배선과 바뀐 핀이 있다면 업로드 전에 [`SignAI_Glove_Firmware.h`](SignAI_Glove_Firmware.h)의 `SIGN_AI_LEFT_FLEX_PIN_1..5`, `SIGN_AI_RIGHT_FLEX_PIN_1..5`, `SIGN_AI_BATTERY_PIN`, `SIGN_AI_PEER_MAC` 값을 먼저 확인·수정하세요.
- PlatformIO 대신 **Arduino IDE**를 사용할 경우 [`LeftGlove_ESPNow/LeftGlove_ESPNow.ino`](LeftGlove_ESPNow/LeftGlove_ESPNow.ino) 또는 [`RightGlove_Combiner/RightGlove_Combiner.ino`](RightGlove_Combiner/RightGlove_Combiner.ino) 래퍼 파일을 열면 동일한 공통 헤더 펌웨어가 그대로 빌드됩니다.

</details>
