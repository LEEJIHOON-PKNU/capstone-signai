# Ver1 수어사전 영상 분석 파이프라인

이 도구는 국립수어사전 isolated 영상을 **Ver2 Phase1 다운로드/검증 방식**과 **Ver2 Step4 손/포즈 검출 방식**으로 처리한 뒤, Ver1 장갑 모델로 구분 가능성이 높은 라벨을 고르는 파이프라인입니다. 로컬/외장하드에서 URL 추출과 다운로드부터 새로 시작할 수 있습니다. 영상 특징은 실제 Ver1 학습 데이터로 섞지 않고, **수집 우선순위 결정**에만 사용합니다.

## 입력

- Ver1 라벨 목록: `데이터/labels_priority.csv` (Ver1 부분 분석 모드에서 사용)
- Ver2 다운로드 결과:
  - `/content/drive/MyDrive/KSL_Dataset/metadata/isolated_clean.csv`
  - `/content/drive/MyDrive/KSL_Dataset/videos/*.mp4`
- 새 다운로드를 시작할 때:
  - `도구/ksl_dictionary_crawler.py`가 생성한 `metadata/ksl_isolated_raw.csv`
  - `도구/signai_ver2_phase1_local.py`가 생성한 `metadata/isolated_clean.csv`

`isolated_clean.csv`의 영문 필드명은 자동으로 한글 필드명으로 변환됩니다. 새로 생성되는 결과물은 모두 한글 필드명을 사용합니다.

## Ver2 기법 적용 범위

- URL 목록은 국립수어사전 `origin_no` 페이지를 순회해 isolated mp4 URL을 만든다.
- 다운로드/검증은 Ver2 Phase1처럼 `id`, `representative_label`, `aliases_raw`, `video_url` 표준 CSV를 만들고, `{id}_{label}.mp4`로 저장한 뒤 OpenCV로 열림/첫 프레임/크기/FPS를 검증한다.
- 특징 추출은 Ver2 Step4의 `HandLandmarker + PoseLandmarker + rescue ROI + 보간/스무딩` 절차를 사용한다.
- Ver1에는 필요 없는 gesture, QA GIF, 손가락별 BNO 상대 quaternion은 기본적으로 저장하지 않는다.
- 자동 파이프라인은 모델 관측값만 만든다. 청각 장애인의 실제 소통 필수성은 자동 규칙으로 확정하지 않고, 최종 CSV를 LLM/사람 판단 단계에서 별도로 평가한다.

## 로컬 + 외장하드에서 처음부터 실행

외장하드 경로 예시는 `/Volumes/외장하드이름/SignAI_KSL`입니다. 실제 볼륨 이름에 맞게 바꾸세요.

```bash
cd /Users/ijihun/Downloads/Ver1
export KSL_ROOT="/Volumes/외장하드이름/SignAI_KSL"
mkdir -p "$KSL_ROOT/metadata" "$KSL_ROOT/work"
```

가상환경도 외장하드에 만들면 내부 저장공간 사용을 줄일 수 있습니다.

```bash
python3 -m venv "$KSL_ROOT/.venv"
source "$KSL_ROOT/.venv/bin/activate"
python -m pip install --upgrade pip
```

1단계: 국립수어사전 URL CSV를 추출합니다.

```bash
python 도구/ksl_dictionary_crawler.py \
  --출력CSV "$KSL_ROOT/metadata/ksl_isolated_raw.csv" \
  --시작번호 1 \
  --연속실패제한 50 \
  --대기초 0.9
```

2단계: Ver2 Phase1 방식으로 영상을 다운로드하고 검증합니다.

```bash
python 도구/signai_ver2_phase1_local.py \
  --루트 "$KSL_ROOT" \
  --입력CSV "$KSL_ROOT/metadata/ksl_isolated_raw.csv" \
  --최대영상수 0 \
  --다운로드대기초 0.5 \
  --의존성설치
```

정상 영상 목록은 아래에 저장됩니다.

```text
$KSL_ROOT/metadata/isolated_clean.csv
$KSL_ROOT/videos/*.mp4
```

3단계: Ver2 Step4 방식으로 MediaPipe 특징을 추출하고 Ver1 기준 리포트를 생성합니다.

```bash
python 도구/ksl_scope_colab.py \
  --작업루트 "$KSL_ROOT/work" \
  --라벨CSV 데이터/labels_priority.csv \
  --기존CleanCSV "$KSL_ROOT/metadata/isolated_clean.csv" \
  --기존영상루트 "$KSL_ROOT/videos" \
  --단계 전체 \
  --분석범위 전체사전 \
  --최대영상수 0 \
  --청크영상수 20 \
  --의존성설치
```

Mac 로컬 실행에서는 `--T4필수`를 사용하지 않습니다. MediaPipe 추출은 대부분 CPU 작업이라 외장하드/로컬 SSD에서 직접 읽는 편이 Colab Drive보다 안정적일 수 있습니다.

처음에는 작은 범위로 검증하세요.

```bash
python 도구/ksl_scope_colab.py \
  --작업루트 "$KSL_ROOT/work_test" \
  --라벨CSV 데이터/labels_priority.csv \
  --기존CleanCSV "$KSL_ROOT/metadata/isolated_clean.csv" \
  --기존영상루트 "$KSL_ROOT/videos" \
  --단계 전체 \
  --분석범위 전체사전 \
  --최대영상수 100 \
  --청크영상수 10 \
  --의존성설치
```

## Colab 실행

1. Colab 런타임을 `T4 GPU`로 설정합니다.
2. `노트북/SignAI_Ver1_데이터셋_범위선별_Colab.ipynb`를 엽니다.
3. Ver1 보조 파일은 `/content/drive/MyDrive/SignAI_Ver1` 아래에 둡니다.
4. 전체 셀을 실행합니다.

현재 노트북은 아래 경로를 기본값으로 사용합니다.

```text
/content/drive/MyDrive/SignAI_Ver1/도구/ksl_scope_colab.py
/content/drive/MyDrive/SignAI_Ver1/데이터/labels_priority.csv
/content/drive/MyDrive/KSL_Dataset/metadata/isolated_clean.csv
/content/drive/MyDrive/KSL_Dataset/videos
/content/drive/MyDrive/SignAI_Ver1_Scope
```

직접 실행할 경우:

```bash
python /content/drive/MyDrive/SignAI_Ver1/도구/ksl_scope_colab.py \
  --단계 전체 \
  --분석범위 전체사전 \
  --최대영상수 0 \
  --청크영상수 10 \
  --T4필수 \
  --의존성설치
```

## 출력

기본 출력 위치는 `/content/drive/MyDrive/SignAI_Ver1_Scope`입니다.

- `metadata/수어사전_매칭목록.csv`: 전체 사전 영상 또는 Ver1 라벨 매칭 결과
- `metadata/ver2_step4_입력목록.csv`: Ver2 Step4 helper에 전달되는 입력 목록
- `features/ver2_step4/raw_chunks/*.parquet`: Ver2 Step4 기반 raw 프레임 피처. Ver1 최소 모드에서는 gesture, QA GIF, pose 좌표 저장, 손가락별 BNO 상대 쿼터니언을 제외합니다.
- `features/ver2_step4/repaired_chunks/*.parquet`: Ver2 Step4 보정 후 프레임 피처
- `features/ver2_step4/meta/processed_video_ids.json`: 처리 완료 영상 ID. 세션 중단 후 이어하기에 사용합니다.
- `features/summary_chunks/`: 영상 요약과 모델 입력 벡터의 chunk별 중간 저장본
- `features/영상특징_요약.csv`: 영상별 MediaPipe 기반 손 검출/움직임/손모양 점수
- `features/모델입력특징.csv`: 라벨 분리도 평가용 벡터
- `reports/데이터셋_범위_추천.csv`: 자동 기술 평가 결과. `구분가능성점수`, 손 검출률, 영상수 등을 저장하며 LLM 최종 판단의 입력으로 사용한다.
- `reports/LLM_최종_수어선정.csv`: 최종 CSV를 보고 LLM이 실제 소통 필요성과 Ver1 구현 가치를 함께 판단해 작성할 최종 선정표.
- `reports/데이터셋_범위_추천_요약.json`: 판정 분포와 검증 요약

## 실제 처리 단계

`--단계 전체`는 다음 순서로 동작합니다.

1. 기존 `isolated_clean.csv`와 `videos/`에서 전체 사전 영상 목록 생성
2. 다운로드 단계는 기본적으로 건너뜀
3. 기존 mp4 영상을 Ver2 Step4 helper(`도구/signai_ver2_step4_scope.py`)로 분석
4. HandLandmarker, PoseLandmarker, rescue ROI, 보정/보간은 Ver2 Step4와 같은 절차로 수행
5. 최종 평가 벡터는 Ver1 실제 센서에 맞춰 양손 `hand_q`, `hand_w`, 5개 손가락 flex만 사용
6. 검증용 분류기를 학습해 라벨 간 분리도 평가
7. 자동 기술 평가 CSV 생성
8. 최종 CSV를 LLM이 검토해 `LLM_최종_수어선정.csv` 작성

기본 분석 범위는 `--분석범위 전체사전`입니다. 이 모드는 기존 `isolated_clean.csv` 전체 행을 대상으로 하며, `--최대영상수 0`이면 다운로드된 전체 사전 영상을 모두 분석합니다.

중간 저장과 이어하기는 기본 동작입니다. `--청크영상수 10`이면 10개 영상을 처리할 때마다 `raw_chunks`, `repaired_chunks`, `processed_video_ids.json`에 저장합니다. 세션이 종료되면 같은 명령을 다시 실행하세요. 저장된 chunk 이후부터 계속 진행합니다. 완전히 처음부터 다시 시작할 때만 `--초기화`를 추가합니다.

전체 사전 영상을 모두 분석하는 기본 명령입니다.

```bash
python /content/drive/MyDrive/SignAI_Ver1/도구/ksl_scope_colab.py \
  --단계 전체 \
  --분석범위 전체사전 \
  --최대영상수 0 \
  --청크영상수 10 \
  --T4필수 \
  --의존성설치
```

전체 분석은 오래 걸릴 수 있으므로 먼저 샘플로 확인하는 것을 권장합니다.

```bash
python /content/drive/MyDrive/SignAI_Ver1/도구/ksl_scope_colab.py \
  --단계 전체 \
  --분석범위 전체사전 \
  --최대영상수 500 \
  --청크영상수 10 \
  --T4필수 \
  --의존성설치
```

Ver1 라벨과 매칭되는 일부 영상만 분석하려면 다음처럼 명시합니다.

```bash
python /content/drive/MyDrive/SignAI_Ver1/도구/ksl_scope_colab.py \
  --단계 전체 \
  --분석범위 Ver1라벨 \
  --라벨당영상수 4 \
  --청크영상수 10 \
  --T4필수 \
  --의존성설치
```

## 판정 의미

- `기술우수`: Ver1 센서로 구분 가능성이 높고 영상 간 일관성이 비교적 좋음
- `기술검토`: 기술 지표는 중간 수준이라 LLM 최종 판단에서 맥락 확인 필요
- `기술보류`: 손 검출/움직임/손모양/분리도 기준에서 위험이 큼
- `영상없음`: 기존 사전 영상에서 매칭 실패
- `별도수집`: 지화처럼 직접 장갑 데이터 수집이 더 적합한 라벨

LLM 최종 판단에서는 `선정`, `직접수집`, `조건부`, `보류`, `후순위`처럼 실제 데이터셋 편성 결정을 따로 낸다.

## 주의

T4 GPU는 검증용 분류기 학습에 사용됩니다. Ver2 Step4 MediaPipe 영상 특징 추출은 대부분 CPU 작업이라 시간이 오래 걸릴 수 있습니다. 결과는 “데이터셋 범위 추천”이지 최종 성능 보장이 아니므로, `우선수집` 라벨부터 실제 장갑 데이터로 검증하세요.
