# SignAI 장갑 펌웨어 안내 (Glove Firmware)

데이터 수집기(`SignAI_Collector`)의 30채널 입력 규격과 동기화된 양손 센서 장갑 펌웨어입니다.

## 모듈 역할 및 구조

| 구분 | 역할 및 데이터 흐름 | 진입 파일 |
|---|---|---|
| **왼손 모듈** (`left_glove`) | 왼손 센서(IMU 9축 + Flex 5채널 + 배터리)를 읽어 **15개 값 패킷을 ESP-NOW로 무선 송신** | [`left_glove_main.cpp`](left_glove_main.cpp) / [`LeftGlove_ESPNow.ino`](LeftGlove_ESPNow/LeftGlove_ESPNow.ino) |
| **오른손 모듈** (`right_glove`) | 오른손 센서를 읽고 왼손 ESP-NOW 패킷과 결합해 **30개 값 CSV 프레임을 USB Serial로 출력** | [`right_glove_main.cpp`](right_glove_main.cpp) / [`RightGlove_Combiner.ino`](RightGlove_Combiner/RightGlove_Combiner.ino) |

- **공통 코드 공유**: 두 모듈 모두 [`SignAI_Glove_Firmware.h`](SignAI_Glove_Firmware.h), [`SignAI_Glove_Common.h`](SignAI_Glove_Common.h), [`generated_flex_calibration.h`](generated_flex_calibration.h)를 함께 사용하며, 좌·우 진입 파일은 장갑 역할(Role)만 지정합니다.
- **Flex 정규화**: 모든 Flex 채널 값은 송신 및 시리얼 출력 전에 공통 `0..4095` 범위로 정규화됩니다.

## 5단계 업로드 순서

1. **장갑 점검 실행**: 데이터 수집 마법사(웹 앱)를 켜고 모든 손가락을 굽혔다 펴며 장갑 점검을 수행합니다.
2. **보정 헤더 생성 확인**: 점검이 완료되면 [`../config/flex_calibration.json`](../config/flex_calibration.json)과 [`generated_flex_calibration.h`](generated_flex_calibration.h)가 자동 기록됩니다.
3. **왼손 펌웨어 업로드**: PlatformIO의 `left_glove` 환경을 왼손 모듈에 업로드(Flash)합니다.
4. **오른손 펌웨어 업로드**: PlatformIO의 `right_glove` 환경을 오른손 모듈에 업로드(Flash)합니다.
5. **수집 PC 연결**: 수집용 PC에는 **오른손 모듈만 USB로 연결**해 유지합니다 (30열 통합 CSV 스트림은 오른손 모듈에서만 출력됨).

## 업로드 전 확인사항

- 보드 배선에 맞춰 [`SignAI_Glove_Firmware.h`](SignAI_Glove_Firmware.h)의 `SIGN_AI_FLEX_PINS`, `SIGN_AI_BATTERY_PIN`, `SIGN_AI_PEER_MAC` 값을 확인·수정한 뒤 업로드하세요.
- Arduino IDE를 사용할 경우 각 하위 폴더의 `.ino` 호환 래퍼 파일을 열면 동일한 공통 펌웨어가 빌드됩니다.
