# SignAI 팀원 데이터셋 수집 가이드

## 실행

USB의 `SignAI_Collector` 폴더에서 실행한다.

- Windows: `Start_SignAI_Windows.bat` 더블클릭
- macOS: `Start_SignAI_Mac.command` 더블클릭
- Windows 단일 exe가 필요하면 Windows PC에서 `Build_Windows_EXE.bat`를 한 번 실행한 뒤 생성된 `SignAI_Collector.exe`를 사용

수집 데이터, 설정, Google Sheets 전송 대기열, 상세 로그는 모두 USB의 `SignAI_Collector` 아래에 저장된다.

```text
SignAI_Collector/
  dataset/                  # 수집 CSV 저장 위치
  dataset/logs/             # 상세 로그와 Google Drive 업로드 대기열
  config/settings.json       # 앱 설정
  data/                      # 라벨 CSV
  docs/media/                # 핵심 참고 영상/GIF
  python/                    # 수집 앱 코드
  tools/                     # Google Sheets Apps Script
```

USB 루트에 `SignAI_KSL/videos`가 있으면 앱이 해당 전체 수어사전 영상도 자동으로 참고 영상 후보로 보여준다.

## 수집 순서

1. 장갑 USB와 데이터 USB를 연결한다.
2. 수집 앱을 실행한다.
3. 수집자를 선택한다. 자세는 `stand`, 저장 폴더, 세션 길이, Baud, 시리얼 포트는 앱이 자동으로 고정 적용한다.
4. `장갑 점검`을 눌러 데이터가 들어오는지 확인한다.
5. 수어 목록에서 다음 라벨을 선택한다.
6. 참고 영상 또는 주의문을 확인하고 체크박스 3개를 모두 체크한다.
7. `다음`을 누르고, 확인 창에서 `시작`을 누른 뒤 카운트다운 후 수어 동작을 수행한다.
8. 결과 확인 창에서 `저장하고 같은 수어 계속`, `저장하지 않고 다시`, `저장하고 다른 수어 선택` 중 하나를 누른다.

품질 경고가 뜨면 동작이 너무 작거나 센서값이 고정된 경우일 수 있다. 확실히 잘 수행했다면 `경고 무시하고 저장`, 아니면 `폐기`를 누른다.

## Google Sheets 진행 공유와 Google Drive 로그 설정

1. Google Sheets를 하나 만든다.
2. `확장 프로그램` → `Apps Script`를 연다.
3. USB의 `SignAI_Collector/tools/google_sheets_progress_webhook.gs` 내용을 붙여넣는다.
4. Apps Script의 `프로젝트 설정` → `스크립트 속성`에 `SIGNAI_TOKEN` 값을 추가한다.
5. `배포` → `새 배포` → 유형 `웹 앱`을 선택한다.
6. 실행 사용자: 본인, 액세스 권한: 링크가 있는 사용자로 배포한다.
7. 생성된 웹 앱 URL과 토큰을 수집 앱의 Google Sheets 설정에 입력한다.

인터넷이 끊겨도 수집 앱은 진행 이벤트를 `dataset/progress_queue.ndjson`에 보관하고, 상세 로그를 `dataset/logs/`에 보관한다. 웹 화면이 열려 있으면 앱이 주기적으로 재전송과 팀 진행 동기화를 자동으로 시도한다.

Apps Script는 같은 Google Drive 위치에 `SignAI_Dataset_Logs` 폴더를 만들고, 수집자/기기/날짜별 JSONL 로그 파일을 추가로 저장한다. 문제가 생기면 이 폴더의 로그 파일과 USB의 `dataset/logs/` 파일을 함께 확인한다.

## 주의

- CSV 파일은 USB에 계속 쌓이므로 수집 후 USB를 바로 빼지 말고 앱을 종료한 뒤 안전하게 제거한다.
- 장갑 펌웨어가 보내는 30개 특징 순서는 바꾸지 않는다.
- 같은 팀원이 같은 라벨을 반복해도 파일명에 시간 정보가 붙어 덮어쓰지 않는다.
