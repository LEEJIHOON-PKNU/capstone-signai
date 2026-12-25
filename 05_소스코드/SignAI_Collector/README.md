# SignAI Collector — 한국수어 데이터 수집·학습·추론 도구

> 국립부경대학교 정보융합대학 전자공학전공 캡스톤디자인 (이지훈, 박정우, 박지석 / 지도교수 정완영)

## 한눈에 보기

- **역할**: 양손 센서 글러브로 한국수어(KSL) 고빈도 단어와 지화(손가락 자모 수어, fingerspelling)를 인식하고, 한국어 문장·음성으로 합성하는 의사소통 보조 시스템
- **운용 범위**: 의료·일상 시연 도메인 한정 (비수지 신호와 공간 문법은 글러브 측정 대상에서 제외하고 문맥 번역으로 보완)
- **데이터 스트림**: 오른손 장갑 USB Serial 통합 스트림으로 양손 30채널 수신 → 유효 **27개 피처** 학습·추론
- **초기 수집 목표**: 활성 라벨 **15개** ([`data/labels_priority.csv`](data/labels_priority.csv)), 총 **155세션**

## 빠른 실행 (Windows)

통합 런처 하나로 수집부터 시연 점검까지 실행합니다.

```bat
D:\SignAI_Collector\SignAI_Tools.bat
```

### 1) 데이터 수집
1. **메뉴 `1`**: 데이터 수집 웹 앱 시작 후 Chrome에서 `http://127.0.0.1:9321/` 접속
2. 수집자 선택 → 양손 장갑 손가락 점검 → 라벨별 CSV 녹화·저장
3. **메뉴 `3`**: 남은 수집 계획 확인 / **메뉴 `4`**: 수집된 CSV 품질 검증

### 2) 모델 학습 및 서버 실행
1. **메뉴 `7`**: 학습 가상환경 준비 (`Setup_Training_Env.bat`)
2. **메뉴 `8`**: 양손 모델 학습 (`Train_Both_Hands_Model.bat` — 15개 활성 라벨의 `target_session_count` 충족 여부 선검사, `Train_Right_Hand_Model.bat`은 호환용 래퍼)
3. **메뉴 `9`**: 모델 산출물 검증 (`Validate_Model_Artifacts.bat`)
4. **메뉴 `A`**: 추론 서버 실행 (`Run_Model_Server.bat`, 기본 주소 `http://127.0.0.1:9221`)
5. **메뉴 `B`**: 시연 직전 전체 점검 (`--require-model`)

### 핵심 경로 및 환경변수
- **주요 경로**: 데이터셋 `D:\SignAI_Collector\dataset` | 모델 `D:\Ver1\model` | 리포트 `D:\Ver1\reports` | 학습 `D:\Ver1\python\train.py` | 서버 `D:\Ver1\python\server.py`
- **서버 기본 임계값** (실행 전 환경변수로 덮어쓰기 가능): `MOTION_THRESHOLD=0.0`, `CONFIDENCE_THRESHOLD=0.60`, `CONSISTENCY_FRAMES=2`

## 센서 27개 입력 구조 및 추론 모드

### 프레임 포맷 (원본 30 floats → 학습·추론 27 features)
원본 시리얼 프레임은 `L_Ax..L_Mz, L_F1..L_F5, L_Bat, R_Ax..R_Mz, R_F1..R_F5, R_Bat` 고정 30열이며, `DEFAULT_USE_INDICES = [0..8, 9, 10, 12, 13, 15..28]`만 모델에 입력합니다.

| 구분 | 채널 (인덱스) | 피처 수 | 비고 |
|---|---|---|---|
| 왼손 IMU | `L_Ax..L_Mz` (`0..8`) | 9 | 3축 가속도·자이로·지자기 |
| 왼손 Flex | `L_F1, L_F2, L_F4, L_F5` (`9, 10, 12, 13`) | 4 | `L_F3`(`11`)는 고정 0 확인으로 학습 제외(진단만 표시) |
| 오른손 IMU | `R_Ax..R_Mz` (`15..23`) | 9 | 3축 가속도·자이로·지자기 |
| 오른손 Flex | `R_F1..R_F5` (`24..28`) | 5 | 기본 raw ADC 스케일 유지 |
| 제외 채널 | `L_F3`(`11`), `L_Bat`(`14`), `R_Bat`(`29`) | 제외 (3) | **총 27개 유효 피처 사용** |

### 추론 모드 (`INFERENCE_MODE` 환경변수)

| 모드 | 필수 산출물 | 추론 방식 | 신규 사용자 대응 |
|---|---|---|---|
| `softmax` (캡스톤 I) | `lstm_sign_model.keras` | `argmax(softmax)` | 재학습 필요 |
| `embedding` (캡스톤 II) | `lstm_sign_model.keras` + `class_prototypes.npy` | Nearest prototype (cosine) | 캘리브레이션 shift vector 적용 (재학습 불필요) |

### 지화(손가락 자모 수어, fingerspelling) 합성
- `fs_*` 접두사 라벨(`fs_ㄱ`, `fs_ㅏ`, `fs_END` 등)로 기본 24자모(자음 14 + 모음 10) 인식
- 입력된 자모를 누적하다가 `fs_END` 신호 시 완성형 한글(복합 모음·복합 받침 자동 결합)로 합성해 Gemini 번역 버퍼에 전달

## 폴더 구조

```text
SignAI_Collector/
├── SignAI_Tools.bat          # 수집·점검·학습·서버 통합 실행 메뉴 (및 개별 *.bat)
├── python/                   # 시리얼 수집기(data_collector.py), 웹 수집 마법사, Flex 모니터
├── firmware/                 # 양손 ESP-NOW + USB Serial 통합 장갑 펌웨어
├── tools/                    # CSV·모델 검증, 수집 현황 요약, 장갑 진단·복구 스크립트
├── data/                     # 활성 15개 라벨(labels_priority.csv) 및 수집 계획 CSV
├── config/                   # 수집 설정(settings.json) 및 Flex 보정 테이블
├── dataset/                  # 수집된 학습용 세션 CSV 및 실행 로그
├── reports/                  # 라벨별 수집 현황 및 센서 범위 리포트
└── docs/                     # 팀 데이터 수집 가이드, 부트로더 복구, 수어 분류 문서
```

> 학습·추론 본체 스크립트(`train.py`, `server.py`, `hangul_compose.py`)와 모델 산출물은 시연 PC의 `D:\Ver1\` 경로와 연동됩니다.

## 한계 및 보안 주의사항

### 알려진 한계
- **비수지 신호·공간 문법 미지원**: 표정·머리 기울임(의문문·존대·강조) 및 공간 문법은 글러브로 측정할 수 없어 Gemini 문맥 추론으로 보정합니다.
- **사용자 편차 및 어휘 범위**: 손 크기·착용 위치 차이는 캘리브레이션으로 보완하며, 의료·일상 약 150~200단어와 지화 24자모로 범위를 한정합니다.

### 보안 주의사항
- **API 키 분리**: `GOOGLE_API_KEY`는 `.env`로만 관리하며 코드·이미지·발표 자료에 절대 포함하지 않습니다.
- **접근 제어**: 서버-앱 간 `SIGNAI_API_TOKEN` Bearer 인증을 사용하고, 공개망 노출을 피하며 `SIGNAI_ALLOWED_IPS` 화이트리스트 적용을 권장합니다.
