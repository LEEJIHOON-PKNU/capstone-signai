# SignAI — 웨어러블 한국수어 통역 글러브

> 정보융합대학 전자공학전공 캡스톤디자인 (이지훈, 박정우, 박지석 / 지도교수 정완영)

웨어러블 글러브로 한국수어(KSL)를 인식하고, 한국어로 음성 번역해주는 의사소통 보조 시스템.

현재 Windows 수집/학습 profile은 오른손 USB 통합 스트림에서 양손 모듈의 유효 센서값을 사용한다. 모델 입력은 왼손 IMU 9개, 왼손 유효 flex 4개(`L_F1`, `L_F2`, `L_F4`, `L_F5`), 오른손 IMU 9개, 오른손 flex 5개(`R_F1..R_F5`)의 27개 feature이며, 현재 고정값으로 확인된 `L_F3`와 양손 배터리 값은 학습에서 제외한다. 초기 학습용 활성 수집 라벨은 15개, 총 목표 세션은 155개로 제한한다.

> 본 시스템은 **고빈도 단어 인식 + 한국어 문장 합성 보조 도구**이다. 비수지 신호(표정, 머리 기울임 등)와 공간 문법은 글러브로 측정 불가하므로 처리하지 않는다. "통역기"라는 명칭은 유지하되, 캡스톤 시연 환경에서의 의료/일상 도메인 한정 사용을 전제로 한다.

## 빠른 시작

### Windows 수집
```bat
D:\SignAI_Collector\SignAI_Tools.bat
```

권장 순서:
1. 메뉴 1번: 데이터 수집 웹 앱 시작
2. Chrome에서 `http://127.0.0.1:9321/` 열기
3. 수집자 선택, 양손 장갑 점검, 라벨별 CSV 저장
4. 메뉴 3번: 남은 수집 계획 확인
5. 메뉴 4번: 수집 CSV 검증

### 학습 / 실행
```bat
D:\SignAI_Collector\SignAI_Tools.bat
```

권장 순서:
1. 메뉴 7번: 학습 환경 준비
2. 메뉴 8번: 양손 모델 학습
3. 메뉴 9번: 모델 산출물 검증
4. 메뉴 A번: 학습 모델 서버 실행
5. 메뉴 B번: 시연 준비 점검(`--require-model`)

직접 실행할 때의 핵심 경로:
- CSV 데이터셋: `D:\SignAI_Collector\dataset`
- 모델 산출물: `D:\Ver1\model`
- 학습 리포트: `D:\Ver1\reports`
- 학습 스크립트: `D:\Ver1\python\train.py`
- 추론 서버: `D:\Ver1\python\server.py`

모델 서버 배치 파일은 초기 소규모 데이터셋에서 인식이 막히지 않도록 기본값을 `MOTION_THRESHOLD=0.0`, `CONFIDENCE_THRESHOLD=0.60`, `CONSISTENCY_FRAMES=2`로 둔다. 필요하면 실행 전 환경변수로 덮어쓸 수 있다.

`Train_Both_Hands_Model.bat`은 현재 활성 라벨 15개의 `target_session_count`가 모두 채워졌는지 먼저 검사한다. `Train_Right_Hand_Model.bat`은 호환용 wrapper로 남겨두었다. 부분 수집 데이터로 학습하면 모델 산출물은 만들어질 수 있어도 누락 라벨을 인식할 수 없으므로, 실제 시연용 학습은 수집 계획을 완료한 뒤 실행한다.

## 프로젝트 구조

```
.
├── 소스 코드/                    # 캡스톤I 제출 원본 (보존, 수정 금지)
│   ├── SignAI_데이터수집         # ipynb (확장자 없음)
│   ├── SignAI_머신러닝
│   ├── SignAI_서버
│   └── SignAI_앱
├── 파이썬/                          # 캡스톤II 작업 디렉터리
│   ├── data_collector.py         # 시리얼 데이터 수집 (배치 모드 + 품질 검사)
│   ├── train.py                  # LSTM 학습 (classification | embedding)
│   ├── server.py                 # Flask 추론 + Gemini 번역 + 지화 합성
│   ├── hangul_compose.py         # 자모 → 완성형 한글 합성
│   ├── requirements.txt
│   └── 테스트/
│       └── test_hangul_compose.py
├── 데이터/
│   └── labels_priority.csv       # 현재 활성 15개 라벨
├── 문서/
│   ├── 하드웨어_설계_가이드.md
│   ├── 수어사전_영상분석_파이프라인.md
│   └── LLM_최종_수어선정_기준.md
├── AGENTS.md                     # 작업자용 저장소 가이드
├── .env.example                  # 환경변수 템플릿
└── README.md
```

## 30-feature 데이터 포맷

각 프레임은 양손 30 floats 고정 순서:
```
L_Ax, L_Ay, L_Az, L_Gx, L_Gy, L_Gz, L_Mx, L_My, L_Mz,
L_F1..L_F5, L_Bat,
R_Ax, R_Ay, R_Az, R_Gx, R_Gy, R_Gz, R_Mx, R_My, R_Mz,
R_F1..R_F5, R_Bat
```

현재 학습/추론은 `DEFAULT_USE_INDICES = [0..8, 9, 10, 12, 13, 15..28]`을 사용한다. 즉 왼손 IMU 9개, 왼손 유효 flex 4개, 오른손 IMU 9개, 오른손 flex 5개, 총 **27 입력 features**이다. `L_F3`는 현재 왼손 모듈에서 고정 0으로 확인되어 학습에서는 제외하고 진단 화면에만 표시한다. flex 값은 기본적으로 raw ADC 스케일을 유지한다.

## 추론 모드

| 모드 | 산출물 | 추론 방식 | 새 사용자 대응 |
|---|---|---|---|
| `softmax` (캡스톤I) | `lstm_sign_model.keras` | argmax(softmax) | 재학습 필요 |
| `embedding` (캡스톤II) | `lstm_sign_model.keras` + `class_prototypes.npy` | nearest prototype (cosine) | 캘리브레이션으로 shift vector 적용 (재학습 X) |

서버는 `INFERENCE_MODE` 환경변수로 두 모드 모두 지원.

## 지화(指話, fingerspelling) 지원

라벨 prefix `fs_*` (예: `fs_ㄱ`, `fs_ㅏ`, `fs_END`)로 한글 자모 단위 인식.
- 사용자가 자모를 순차적으로 수어함
- 시스템이 자모 시퀀스를 누적
- `fs_END` 신호 시 자모를 완성형 한글로 합성하여 단어 buffer로 commit
- Gemini 번역 시 합성된 단어가 일반 단어와 함께 입력됨

지원 자모: 자음 14 + 모음 10 = 기본 24개. 복합 모음(ㅘ, ㅝ 등)과 복합 받침(ㄺ, ㅄ 등)은 자모 단위 입력 → 합성기가 자동 결합.

## 캡스톤II 로드맵 (2026-04 ~ 2026-06)

- **4월**: 하드웨어 재조립 (플렉스 센서 수리 + 고정 구조 개선), 라벨 우선순위 데이터 수집 시작
- **5월**: 임베딩 모델 학습 + 캘리브레이션 API + 앱 캘리브레이션 UI
- **6월**: 시연 도메인(의료/일상) 데이터 보강, 지화 모드 통합, 최종 시연

자세한 내용은 `AGENTS.md` 및 `문서/하드웨어_설계_가이드.md`.

## 알려진 한계

- **비수지 신호(표정·머리 기울임) 처리 불가**: 의문문/평서문 구분, 문법적 존대, 강조 등은 시스템이 인식하지 못함. Gemini가 문맥 추론으로 보정.
- **공간 문법 미지원**: KSL의 공간 대명사·방향성 동사를 단일 단어로만 인식.
- **사용자별 일반화**: 손 크기·장갑 위치·동작 습관 차이로 신규 사용자 인식률 저하 → 캘리브레이션으로 부분 보완 (캡스톤II).
- **어휘 범위**: 의료 + 일상 ~150-200 단어 + 지화 24자모로 한정.

## 보안

- API 키(`GOOGLE_API_KEY`)는 `.env`로만 관리. 코드/이미지/PDF에 포함 금지.
- 서버 ↔ 앱 간 `SIGNAI_API_TOKEN` Bearer 인증 권장.
- 시연 환경 외에서 서버를 공개망에 노출 금지 (`SIGNAI_ALLOWED_IPS`로 IP 화이트리스트 권장).
