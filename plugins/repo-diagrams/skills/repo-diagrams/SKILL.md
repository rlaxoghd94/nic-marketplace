---
name: repo-diagrams
description: 로컬 Git 저장소에서 앱별 주 유형을 판별하고, 코드 근거가 있는 모듈 의존 관계와 구조·실행 흐름을 docs/diagrams에 생성하거나 갱신할 때 사용합니다.
---

# 저장소 다이어그램

이 스킬의 scripts 디렉터리에 있는 명령을 사용한다. 대상 저장소에는 코드 근거, D2, timing YAML과 문서만 작성한다. 프로젝트별 렌더러, 좌표, 테마를 만들거나 번들 스크립트를 고치지 않는다. 각 단계를 순서대로 수행한다.

## 0. 준비

아래 예시에서 SKILL_DIR은 **설치된 이 SKILL.md의 부모 디렉터리**다. Claude Code가 `${CLAUDE_SKILL_DIR}`에 넣어 주며, 값이 비어 있으면 이 SKILL.md의 실제 경로에서 직접 설정한다. 셸 변수는 명령 사이에 유지되지 않으므로 세 변수를 매 명령 앞에서 다시 설정한다. REPO는 대상 Git 저장소의 루트, STAGE는 저장소 밖의 빈 임시 디렉터리다. 모든 단계에서 같은 Python 환경을 사용한다.

모든 단계는 번들 실행기 `scripts/run-python.sh`를 사용한다. 실행기는 PATH에 uv가 있으면 uv를 사용한다. uv가 없을 때만 python3를 확인하며, 명령이 없거나 3.10 미만이면 종료한다. uv 실행 오류는 그대로 보고한다.

```sh
SKILL_DIR="${CLAUDE_SKILL_DIR}"
REPO="$(git rev-parse --show-toplevel)"
STAGE="$(mktemp -d)"
sh "$SKILL_DIR/scripts/run-python.sh" "$SKILL_DIR/scripts/preflight.py" "$REPO" "$STAGE"
```

STAGE는 처음 만든 경로를 기억해 이후 단계에서 같은 값을 쓴다. 실패하면 안내된 의존성을 알려주고 중단한다. dirty 경고가 있으면 보고하고 현재 작업 트리를 분석한다. 시작 전의 HEAD 7자리와 dirty 여부가 이번 실행의 version.txt에 쓰인다.

## 1. 모듈을 먼저 파악한다

루트와 하위의 빌드 매니페스트를 읽는다. Gradle include/project dependency, pnpm/npm workspace 멤버와 package dependency, go.work의 use와 go.mod의 require/replace, Cargo workspace와 path dependency, pyproject의 workspace 멤버·로컬 패키지 참조 등 **실제로 선언된 것**을 확인한다. 워크스페이스 멤버십만으로 모듈 사이의 의존 관계를 만들지 않는다. 단일 프로젝트는 자체 매니페스트를 근거로 모듈 하나를 기록한다. 동적 선언의 해석이나 매니페스트 부재로 모듈 경계를 확정할 수 없으면 질문한다.

각 모듈이 독립적으로 시작되는지 확인한다. 실행 스크립트/main, 브라우저 초기화, Docker CMD, 프로세스·배포 설정에서 실제 코드 진입점까지 추적한다. 같은 소스에서 별도 명령으로 배포·실행하는 앱이면 각각 분리한다. 테스트 main, 개발용 예제, 루트 Dockerfile의 존재만으로 공통 라이브러리를 앱으로 올리지 않는다. 외부 시스템은 IaC·배포 설정·실제 호출 근거가 있을 때 넣는다. SDK를 설치했다는 사실만으로 연결을 추정하지 않는다.

## 2. 앱마다 주 유형 하나를 결정한다

**모노리포는 앱별로, 단일 앱은 그 앱 전체로 판정한다.** 실행 진입점에서 업무를 시작시키는 트리거와 처리 결과를 추적한다. 화면·사용자 조작이 주 역할이면 app, HTTP 요청을 받아 업무 결과를 제공하면 webapi, 이벤트 소비·배치·주기 작업이 중심이면 worker다. 혼합 앱은 어떤 경로가 핵심 도메인 로직의 더 큰 부분을 소유하는지 비교하고 근거와 이유를 적는다. health/readiness, 관리용 HTTP, 프레임워크·생성 코드, 파일 수나 단순 LOC로 판정하지 않는다. 우열이 불분명하거나 세 유형 밖이면 분류표와 질문을 보여주고 그리기 전에 멈춘다.

[project.yml 형식과 고정 세트](references/catalog.md)에 따라 STAGE/project.yml을 작성한다. 다음 출력에서 앱별 유형, 공통모듈, 근거 파일과 이유를 **사용자에게 먼저 보여준 뒤** 원본을 작성한다.

```sh
sh "$SKILL_DIR/scripts/run-python.sh" "$SKILL_DIR/scripts/publish.py" classify "$REPO" "$STAGE"
```

## 3. 원본을 작성한다

[허용 D2 문법과 timing 스키마](references/grammar.md)를 읽는다. 기존 docs/diagrams의 대상과 파일명을 먼저 대조한다. STAGE에 현재 대상의 전체 세트를 작성한다. 최상위에는 project.yml과 module-dependency.d2를 둔다. 앱별로는 `<앱 ID>/<종류>/<이름>.d2`에 작성한다. timing만 확장자가 .yaml이다. 그림 내용을 담는 두 번째 모델 파일을 만들지 않는다.

모든 노드·컨테이너·멤버·엣지·timing 레인과 이벤트에 실제 근거 파일을 넣고 가능한 경우 심볼을 붙인다. 각 호출·상태 전이·필드 관계는 해당 파일을 열어 확인한다. 설명이 필요한 그림에는 같은 이름의 .md에 업무 맥락과 조건을 적는다. 기존 .md 재사용 시 자동 생성된 '## 요소별 코드 근거' 절은 제외한다. 조건을 만족하지 않는 종류는 `<종류>/<종류>.md`에 `생략 사유: 조사한 파일과 원인`을 기록한다. 일부 필수 세부 사항만 확인되지 않으면 확인된 부분을 그리고 같은 이름의 .md에 조사 범위와 누락 사유를 적는다.

## 4. 검증과 렌더

```sh
sh "$SKILL_DIR/scripts/run-python.sh" "$SKILL_DIR/scripts/publish.py" preview "$REPO" "$STAGE"
```

D2는 컴파일 → 허용 문법 → 파일 근거 → 상한 순서로 검사한다. timing은 YAML 스키마를 검증한다. 공통 렌더러가 검증한 원본을 SVG로 그린 뒤 rsvg-convert로 PNG를 만든다. 오류가 있으면 해당 원본을 고쳐 다시 preview한다.

## 5. 실제 그림 확인

**STAGE/.preview 안의 모든 PNG를 직접 연다.** 전체 구성과 흐름 방향을 본 뒤 긴 라벨, 연결점, 조밀한 영역을 원본 크기 이상으로 확대해서 확인한다. PNG는 Read 도구로 열고, 확대는 Pillow crop으로 잘라 낸 조각을 다시 Read로 연다. 스크립트 성공이나 SVG 텍스트 검사만으로 시각 확인을 대신하지 않는다. 겹침·잘림 또는 구별하기 어려운 연결이 있으면 도메인 경계로 D2를 분할하고 preview와 이미지 확인을 반복한다. 이미지 확인이 불가능하면 게시 전에 중단하고 그 범위를 보고한다.

## 6. 게시하고 변경을 보고한다

```sh
sh "$SKILL_DIR/scripts/run-python.sh" "$SKILL_DIR/scripts/publish.py" publish "$REPO" "$STAGE"
```

preview 이후 원본이나 결과가 바뀌면 다시 검증한다. 게시 대상은 검토한 전체 세트다. 이전 생성 파일이 이번 세트에 없다면 **대상이 코드에서 사라졌는지 또는 명시적으로 생략되는지** 확인한 후 게시한다. docs/diagrams/index.html과 앱별 index.html을 file://로 열 수 있다. 최종 보고에 앱별 유형, 생성·교체·삭제한 경로, 생략 사유, 이미지에서 발견하고 수정한 문제와 검증 한계를 적는다.
