<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="skills/dashboard/ui/logo/lockup-dark.svg">
    <img src="skills/dashboard/ui/logo/lockup-light.svg" alt="the-factory" width="420">
  </picture>
</h1>

<p align="center">요청을 spec에서 검증된 변경까지 끌고 간 뒤,<br>원격에 올리기 전에 사람의 결정을 기다리는 Claude Code 플러그인입니다.</p>

<p align="center"><a href="README.md">English</a> · <b>한국어</b></p>

## 파이프라인

| # | 단계 | 담당 |
| --- | --- | --- |
| 1 | 검증 가능한 인수 기준을 갖춘 spec 초안 작성. 화면이 바뀌는 주제면 화면을 설명하고 사람이 고를 시안을 만듦 | spec 작성자(`/the-factory:spec`), explorer, designer |
| 2 | spec의 허점을 찾고 사람에게 반문 인터뷰 | spec-critic, spec 작성자 |
| 3 | 작업 분할과 에이전트·모델·추론 수준 배정 | planner |
| 4 | 구현. AC마다 인수 테스트를 먼저 쓰고, 그 테스트를 통과하는 코드를 작성. 계획이 허용하면 worktree에서 병렬 실행 | test-writer, implementer |
| 5 | 병합된 변경을 간결화한 뒤 spec 기준으로 검증 | simplifier, verifier, risk-reviewer, ui-reviewer |
| 6 | 근거와 함께 보고하고 승인 요청 | 오케스트레이터 |
| 7 | 지적 사항을 spec 변경과 구현 결함으로 분류 | 오케스트레이터 |
| 8 | 승인되거나 한도에 닿을 때까지 3~7 반복 | |
| 9 | 사람이 명령하면 커밋, push, PR | `/the-factory:ship` |

spec 작성자와 오케스트레이터는 메인 세션이며, 서로 다른 세션이어도 됩니다. 상태가 모두 디스크에 있으므로 한 터미널에서 가장 좋은 모델로 spec을 쓰고 다른 터미널에서 구현할 수 있습니다. 둘 다 제품 코드를 쓰지 않고, 사람과 대화하는 것은 이 둘뿐입니다. 오케스트레이터는 spec을 고치지 않으며, 요구사항을 바꾸는 지적은 `/the-factory:spec`으로 돌아갑니다.

### 인수 테스트 먼저

구현은 인수 테스트 주도 개발(ATDD)을 따릅니다. 제품 코드를 쓰기 전에 인수 기준마다 테스트를 하나씩 만듭니다. 이 테스트는 planner가 정한 바깥 입구(명령, 엔드포인트, 화면, 공개 함수)로 동작을 확인하고, 기능이 아직 없어서 실패해야 합니다. 그다음 그 테스트가 통과할 때까지 코드를 씁니다. 그래서 task의 완료 기준은 시작부터 실행 가능한 형태로 있고, spec을 잘못 읽은 부분은 검증 단계가 아니라 구현 중에 빨간불로 드러납니다.

- 계획에 그 AC의 test-writer가 있으면, test-writer가 spec만 보고 인수 테스트를 씁니다. 같은 AC의 implementer는 그 뒤에 시작하고, 그 테스트를 목표로 삼으며 고칠 수 없습니다. 둘이 동시에 돌거나 순서가 거꾸로인 계획은 plan gate가 거부합니다.
- test-writer가 없으면 implementer가 인수 테스트를 직접 쓰고, 실패를 확인해 커밋한 뒤에 구현합니다.
- 내부 함수의 단위 테스트는 구현 뒤에, 인수 테스트로 경우의 수를 하나하나 덮기 어려운 곳(경계값, 파싱, 계산)에만 씁니다. 동작을 먼저 테스트하므로 내부 구조는 자유롭게 바꿀 수 있고, simplifier도 이 점에 기댑니다.
- verifier는 지금처럼 구현 과정을 모르는 상태에서 AC마다 따로 판정합니다.

### 문제가 없을 때의 흐름

요청에서 PR까지 주제 하나가 지나가는 길입니다. 검사 실패도 피드백 회차도 없는 경우입니다. 원은 에이전트나 메인 세션, 체크 표시가 있는 육각형은 코드가 실행하는 검사(`scripts/check.py`, `hooks/gate.py`), 주황색 네모는 당신입니다. 구현은 wave 단위로 돌고, 상자 하나가 task 하나입니다. wave 1에서 T1(test-writer)이 R1의 인수 테스트를 쓰는 동안, T3(test-writer 없는 implementer)은 R2를 자기 인수 테스트부터 세부 테스트까지 구현합니다. 둘은 wave가 끝날 때 함께 병합되고, 그다음에야 T2가 T1의 테스트를 목표로 R1을 구현합니다. 세부 테스트는 implementer task의 일부라서 코드와 함께 병합됩니다. 계획에 따라 task와 wave는 더 많거나 하나뿐일 수 있습니다. 검사가 실패하거나 보고서를 반려하면 위 표의 7, 8단계대로 되돌아갑니다.

<img src="docs/flow.ko.svg" alt="요청부터 PR까지의 the-factory 흐름: spec, run, ship 구간에 에이전트 단계, 코드 게이트, 사람의 결정을 왼쪽에서 오른쪽으로 그린 그래프" width="100%">

## 명령

모든 명령은 사람만 시작할 수 있습니다. 모델이 스스로 호출하지 못합니다. 명령을 입력하면 인자 형식이 옆에 표시되고, `help`를 주거나 필수 인자가 빠지면 추측하지 않고 사용법을 보여 줍니다. `/the-factory:help`는 전체 명령과 주제별 진행 상태를 보여 줍니다.

| 명령 | 하는 일 |
| --- | --- |
| `/the-factory:setup` | 기기마다 한 번. 필수·권장 도구와 skill을 확인하고 설치 명령 출력 |
| `/the-factory:init [single\|workspace] [경로]` | 홈마다 한 번. 영어/한국어 선택, 저장소별 명령 탐지, 게이트에 저장소 등록, 연동 확인 |
| `/the-factory:spec <주제> [요청]` | 사람과 대화하며 spec 작성·수정. 세션의 모델과 추론 수준을 그대로 사용 |
| `/the-factory:run <주제>` | 확정된 spec으로 계획·구현·검증, 또는 기록된 상태에서 재개 |
| `/the-factory:ship <주제> [pr]` | 승인 후 변경된 저장소마다 커밋과 push, 선택적으로 저장소별 PR 생성 |
| `/the-factory:drop <주제> [이유]` | 주제를 그만둡니다. `dropped`로 표시하고 pane을 닫습니다. 브랜치와 파일은 그대로 두며 `/the-factory:spec <주제>`로 다시 시작할 수 있습니다 |

### 에이전트 단독 실행

에이전트 넷은 파이프라인 밖에서도 쓸 수 있습니다. 아래 명령은 `init`이 필요 없고, 상태를 남기지 않으며, 결과를 대화로 돌려줍니다.

| 명령 | 하는 일 |
| --- | --- |
| `/the-factory:simplify [경로] [uncommitted\|staged\|branch\|a..b]` | 동작을 유지하며 변경을 줄이기 |
| `/the-factory:verify <spec 경로 \| 주제> [경로] [대상]` | spec 기준으로 변경을 항목별로 검증 |
| `/the-factory:risk [경로] [uncommitted\|staged\|branch\|a..b]` | diff의 보안·데이터·배포 위험 검토 |
| `/the-factory:critique <문서 경로 \| 주제> [경로]` | spec의 구멍과 검증 불가능한 기준 지적 |

`경로`는 저장소나 worktree 디렉터리이고, 생략하면 현재 위치의 저장소를 씁니다. 대상을 생략하면 커밋하지 않은 변경이 있을 때는 그것을, 없을 때는 기본 브랜치 대비 현재 브랜치를 봅니다. stage나 커밋을 해 둘 필요는 없습니다. 추적되지 않는 새 파일도 커밋하지 않은 변경에 포함됩니다. `simplify`만 스냅샷으로 보호할 수 없다는 이유로 추적되지 않는 파일을 `git add` 전까지 제외합니다.

커밋하지 않았거나 staged 상태인 작업에 `simplify`를 돌리면 먼저 `git stash create`로 스냅샷을 남기고 해시를 알려 줍니다. 그다음 커밋이나 staging 없이 작업 트리만 고치므로 `git diff`로 무엇을 했는지 그대로 볼 수 있고, `git restore --source=<해시> --worktree -- .`로 되돌릴 수 있습니다. 이 명령들의 결과는 factory의 승인 기록이 아닙니다.

### 건강 점검

`health-check`는 변경 하나가 아니라 코드베이스를 봅니다. 고칠 곳을 심각도별로 보고할 뿐 고치지는 않습니다. 저장소의 첫 검사는 코드 전체를 검토하므로 가장 비싸고, 그다음부터는 바뀐 것을 검토합니다. 코드가 그대로면 검토자를 띄우지 않습니다(지난번에 포기한 것은 예외입니다). factory 홈과 Python 3.11 이상이 필요합니다.

| 명령 | 하는 일 |
| --- | --- |
| `/the-factory:health-check [경로]` | 검사. 첫 검사에서는 크기와 예상 비용을 보여 주고 시작하기 전에 동의를 받음. 중단된 검사는 같은 명령으로 이어짐 |
| `/the-factory:health-check autopilot [경로]` | 같은 검사를 질문 없이 끝까지 진행. 답할 사람이 없을 때 씀 |
| `/the-factory:health-check ignore <HK-ID> "사유" [경로]` | 사유를 남기고 지적을 더는 보고하지 않음 |
| `/the-factory:health-check restore <HK-ID> [경로]` | 다시 보고 |
| `/the-factory:health-report [경로] [html\|cli\|pdf\|markdown] [--severity <level>] [--status new\|open\|resolved\|ignored\|all] [--area "영역"] [--summary]` | 검사하지 않고 마지막으로 끝난 검사를 다시 보여 줌 |

검사는 이렇게 진행됩니다. 무엇을 읽을지 정하고, 돌아온 결과를 검증하고, 기록을 남기는 일은 스크립트 `scripts/health.py`(`scripts/hk`로 실행)가 하고, 코드를 읽고 판단하는 일은 `health-reviewer` 에이전트가 합니다. 처음에는 한 번에 여섯이 돌고, 기기의 CPU와 메모리에 따라 0에서 9 사이로 바뀝니다.

1. **지도.** 스크립트가 빌드 파일로 프로젝트를 찾고, 코드를 36KB 안팎의 묶음으로 나눕니다. 다른 코드가 import하는 쪽이 먼저 옵니다. 저장소의 lint·test 명령 가운데 알아보는 것은 네트워크를 막은 복사본에서 실행합니다(macOS는 `sandbox-exec`, Linux는 `bwrap`. 없으면 건너뜁니다).
2. **검토**(`review`). 검토자가 묶음 하나를 읽고 지적 후보, 그 묶음이 무엇을 내놓고 부르는 쪽에 무엇을 기대하는지의 짧은 요약, import한 것의 요약대로 호출하는지를 냅니다.
3. **연결**(`connect`). 요약이나 import가 바뀌면 검토자가 바뀐 연결만 봅니다.
4. **반박**(`challenge`). 다른 에이전트가 지적마다 반박해 `confirm`, `reject`, `uncertain`으로 판정합니다. 확정된 지적만 보고합니다. 기각한 것과 판단하지 못한 것은 보고서에 그 수만 나옵니다.

심각도는 `critical`(당장 조치: 데이터 손실, 보안 구멍, 주 기능 고장), `high`(중요한 기능 실패), `medium`(특정 조건에서 잘못 동작), `low`(영향이 제한적)입니다. 지적에는 파일, 심벌, 규칙으로 만든 `HK-`로 시작하는 ID가 붙어, 다음 검사가 같은 지적을 알아보고 신규, 지속, 해결, 무시로 표시합니다.

**비용.** 첫 검사 전에 보여 주는 금액은 추정치이며 청구액이 아닙니다. 묶음 크기를 `scripts/usage.py`의 Sonnet 모델 목록 가격으로 계산합니다. 하한은 묶음마다 검토 한 번이고, 상한은 검토자 세션의 초기 입력과 반박 한 번을 더합니다.

**예약.** 스킬은 예약을 등록하지 않습니다. `/the-factory:health-check autopilot`을 직접 예약할 수 있습니다. 예약 작업이 이 명령을 실제로 시작할 수 있는지는 아직 확인하지 않았습니다. 질문이 없으므로 첫 검사도 묻지 않고 비용을 모두 씁니다.

결과는 홈의 기록 폴더 `.the-factory/health/<저장소>/`에 있는 `report.html`입니다(`<저장소>`는 `PROJECT.md` 저장소 표의 이름이고, 행이 없으면 홈에서 본 경로에서 `/`를 `-`로 바꾼 이름입니다. worktree는 본 저장소의 폴더를 씁니다). `health-report`는 `report.pdf`(Chrome이나 Chromium 필요)와 `report.md`도 씁니다. 거른 결과는 `selection.*`에 쓰고 `report.*`는 그대로 둡니다. 이 폴더에는 다음 검사가 이어받는 기록과 무시 목록도 있어, 지우면 처음부터 다시 합니다. 이 기능의 이전 버전이 홈에 남긴 것(그 저장소의 기록과, 모든 저장소의 열린 항목·무시 항목이 담겨 있던 옛 장부)은 동의한 뒤 첫 검사가 시작될 때 지워집니다. 그 전에 무엇이 지워질지 보여 주며, 거절하면 남습니다.

검사하지 않는 것은 다음과 같습니다.

- 문서(Markdown, 텍스트 등)와 `docs/` 폴더, 이미지, 폰트, 압축 파일, 바이너리, 잠금 파일의 내용, 생성되거나 vendored된 파일, 의존성·빌드 산출물 폴더, factory의 `.the-factory/`, 비밀값이 흔히 담기는 파일. 이런 파일은 모델에 보내지 않습니다: 환경 변수 파일(`.env*`, `.envrc`), Terraform 변수와 상태(`*.tfvars`, `*.tfstate`), `.git-credentials`, `kubeconfig`, `service-account*.json`, 개인 키와 키 저장소 파일, credentials 파일 등. 따라서 Markdown으로 쓴 프롬프트는 검토하지 않습니다.
- git이 추적하지 않는 파일(미추적 파일)도 `.gitignore`에 걸리지 않고 위에서 빠지지 않으면 검토 대상입니다. 검사는 묻기 전에 그런 파일의 수와 이름(10개까지)을 보여 줍니다.
- 서브모듈과 심볼릭 링크.
- 앱을 띄우거나 의존성 취약점을 조회하지 않으며, 호출은 서로 import하는 묶음 사이에서만 따라갑니다.
- 건너뛴 것, 두 번 배정하고 포기한 것, 확인하지 못한 것은 보고서에 나열합니다.

### 대시보드

| 명령 | 하는 일 |
| --- | --- |
| `/the-factory:dashboard [stop] [port]` | 브라우저에서 실시간 대시보드를 열거나 멈춤 |

대시보드는 화면이 여섯 개이고, 화면마다 한 가지 단위만 셉니다. task가 나란히 돌아서 주제 하나에 여러 상태가 섞이기 때문입니다.

| 화면 | 한 줄의 단위 | 답하는 질문 |
| --- | --- | --- |
| 사이드바 | 주제. 그 안에서 가장 급한 상태를 따라 Waiting on you, Working, Shipped 중 하나에 들어갑니다. `/the-factory:drop`으로 그만둔 주제는 Dropped에 들어가고 대기나 작업 중으로 세지 않습니다. 주제 안에서는 이름 아래의 탭(Tasks, Review, Cost and history)이 아래 내용만 바꾸고 머리는 그대로 둡니다. 둘째 줄에 `1 waiting · 2 working · 2/6 done`처럼 섞여 있는 상태를 적습니다 | 어느 주제를 볼까 |
| 대기함 (첫 화면) | 당신의 답이 필요한 일. 모든 주제에서 모읍니다. pane에 보이는 내용이 달린 권한 요청, 결정할 보고서, 막힌 task, 열려 있는 spec 인터뷰, 승인됐지만 ship하지 않은 주제, 기록 변화가 없는 실행 | 지금 내가 할 일은 |
| 주제 | task. Waiting on you, Working, Next, Done 중 하나에 들어갑니다. 실행 중인 task에는 pane의 최근 한 줄이 나오고, 행을 누르면 오른쪽 영역에 그 task의 결과, 인수 기준별 보고, 소유 파일, brief가 나옵니다. 위에는 여섯 단계와 시도 막대와 예산, 아래에는 에이전트가 돈 시간과 당신을 기다린 시간을 한 시간축에 그린 띠, 옆에는 사건·spec·보고서·실행 상태 원본 | 이 주제에서 무엇이 돌고 있나 |
| 검토 (시도마다 하나) | 바뀐 파일. 소유한 task별로 묶습니다. 가운데에 그 파일의 diff가 나오고, 보고서가 어떤 줄에 대해 한 말(위험, 검토 메모, 먼저 볼 곳)은 그 줄 아래에 붙습니다. 오른쪽은 보고서입니다: 요약, 증거가 달린 기준, 위험, 사람만 할 수 있는 확인. 변경이 화면을 건드렸으면 Screens가 추가됩니다: ui-reviewer의 점검 9개, 발견 항목, 눈에 띈 점, 찍은 스크린샷. 파일을 읽음으로 표시하면 남은 줄 수가 줄고, 줄 번호를 누르면 메모를 남길 수 있으며 Give feedback이 메모를 모읍니다 | 승인해도 되나 |
| Health | 이전 건강 점검의 화면. 새 검사 결과는 아직 보여 주지 않는다. `/the-factory:health-report`로 봅니다 | 아직 없음 |
| 비용과 이력 | 주제. 시도, 비용, 예산 대비 비율, 시간, 가장 많이 쓴 역할 | 시간과 돈이 어디에 들었나 |

끝난 task의 행에는 View changes가 있어, 보고서가 나오기 전에도 지금까지 병합된 변경을 그 task로 걸러서 검토 화면으로 엽니다. 탭 제목에 당신을 기다리는 일의 수가 붙고, 대기함에서 브라우저 알림을 켜면 탭이 뒤에 있을 때 새 항목을 알려 줍니다.

모두 실행이 이미 쓰는 파일(`spec.md`, `STATE.md`, `events.jsonl`, 옛 형식 주제의 `LOG.md`, planner의 work 파일, task별 work 파일, `attempts/`, `usage.jsonl`)과 `rex`에서 읽고, 변경 내용은 보고서가 적은 커밋 기준으로 git 읽기 전용 명령으로 읽습니다. 대시보드가 모델에게 요약을 시키는 일은 없습니다. 보여 주는 글은 이미 적혀 있던 것이고, 에이전트가 쓴 글도 있습니다. 파일에 없는 항목은 빈칸으로 둡니다. diff 사본은 저장하지 않습니다. 파일 목록은 `git diff --numstat`이고, 파일의 diff는 열 때 읽으며, 파일은 `owns`가 맞는 task에 속합니다. 읽음 표시와 메모는 브라우저에만 남습니다. 파일이 바뀌면 화면도 스스로 갱신됩니다. hook을 쓰지 않고 factory 파일도 쓰지 않습니다. Approve와 Give feedback은 답할 문장을 복사하고 orchestrator pane으로 포커스를 옮길 뿐입니다. 결정은 여전히 당신이 그 세션에 직접 입력해야 하기 때문입니다. 본체는 `skills/dashboard/server.py`이며 Python 표준 라이브러리만 쓰고 127.0.0.1에서만 열립니다. verifier가 도는 동안에는 지금까지 판정한 기준 수를 보여 줍니다. 결정을 기다리는 보고서는 오케스트레이터가 쓰는 것과 같은 `report` 게이트로 검사해, verifier 결과나 현재 코드와 어긋나면 검토 화면에 알립니다. 화면이 10분 동안 바뀌지 않은 pane과, 작업 단계인데 `pane-timeout-minutes` 동안 기록 변화가 없는 주제는 당신을 기다리는 일로 셉니다.

새 형식 주제([주제 이력](#주제-이력))에서 대시보드는 task의 시작 시각과 수정 task의 이름을 `events.jsonl`에서 읽고, `problem` 카드는 실행 중으로, `needs-human`과 `failed` 카드는 막힘으로 보여 줍니다. 사건 목록, 타임라인, 당신을 기다린 구간은 아직 `LOG.md`에서 만들기 때문에 새 형식 주제에서는 비어 있고, 변환한 주제에서는 변환 시점에서 멈춥니다.

#### 시간과 비용

에이전트가 한 번 실행될 때마다 `<주제>/usage.jsonl`에 한 줄이 남습니다. 어떤 작업과 역할이었는지, 얼마나 걸렸는지, 토큰(입력, cache write, cache read, 출력)과 비용입니다. `scripts/usage.py`가 매 반환 뒤 Claude Code의 세션 transcript에서 읽으므로 에이전트에게 따로 요구하는 것은 없습니다. pane 에이전트는 오케스트레이터가 정한 세션 id로 시작하고(`claude --session-id`), in-process 에이전트는 세션의 서브에이전트 중 역할과 brief의 work file 경로로 찾습니다. 오케스트레이터 자신의 세션도 단계가 바뀔 때마다 구간으로 기록하므로, 주제 합계에는 spec, 계획, 병합, 보고서 작성도 들어갑니다.

비용은 `usage.py`의 목록 가격(확인 날짜 포함)으로 응답마다 한 번씩 계산한 추정치입니다. 끝난 pane 세션은 Claude Code 자체 합계를 대신 씁니다. 이 값에는 제목 생성이나 웹 페이지 요약 같은 부가 호출도 들어가는데, 이런 호출은 transcript에 사용량이 남지 않아 추정치가 0~5% 낮게 나옵니다. 어느 쪽이든 청구액은 아니며, 구독 요금제라면 같은 토큰을 API로 썼을 때의 값입니다. `usage.py`에 아직 없는 Claude 모델은 실행을 기록할 때 공식 [가격 페이지](https://platform.claude.com/docs/en/about-claude/pricing)에서 찾습니다. 이 요청에는 사용자나 실행에 관한 정보가 들어가지 않으며, 가격은 `~/.cache/the-factory/prices.json`에 캐시됩니다. 조회에 실패하거나 그래도 가격을 모르는 모델은 토큰만 더하고 비용은 더하지 않으며, 화면에 그렇게 표시됩니다.

주제 화면에는 지금까지 쓴 비용이 항상 나옵니다. 비용과 이력 화면은 주제마다 추정 비용, 에이전트 시간, 첫 실행부터 마지막 실행까지의 시간을 보여 주고, 주제를 펼치면 역할별·모델별 분해가 나옵니다. 주제 화면의 task 행에는 그 task의 시간과 비용이 나옵니다(재시도한 작업은 실행을 합산). 에이전트 시간은 나란히 돈 실행을 더한 값이라 병렬 작업이 있으면 실제 경과 시간보다 깁니다. 그래서 둘을 함께 보여 줍니다. `PROJECT.md`에 `topic-budget-usd`를 정하면 주제마다 그 예산 대비 비율을 보여 주고 80%와 초과를 표시합니다. 예산은 알리기만 하고 아무것도 멈추지 않습니다. 보고서의 `시간과 비용` 절에 같은 합계가 들어갑니다. `usage.jsonl`은 `/the-factory:ship` 뒤에도 남습니다.

### 기억

librarian이 홈 안에 위키를 관리합니다. 덕분에 새 주제는 이전 주제에서 정해진 것을 이어받아 시작합니다. `spec`은 초안을 쓰기 전에 이미 알려진 것을 묻고, `ship`은 그 주제에서 배운 것을 기록하게 합니다. `PROJECT.md`에 `memory: off`를 두면 둘 다 건너뜁니다.

| 명령 | 하는 일 |
| --- | --- |
| `/the-factory:librarian <질문>` | 위키에 있는 내용을 묻기. 답에는 출처 페이지가 붙음 |
| `/the-factory:librarian ingest <주제 \| 파일>` | `ship`을 거치지 않은 작업을 위해 주제나 문서를 직접 기록 |
| `/the-factory:librarian note <내용>` | 지금 말한 내용을 결정으로 기록 |

위키의 페이지는 세 종류입니다. `decisions/`는 사람이 말한 것, `map/`은 코드의 위치와 연결(사실이었던 커밋 표시 포함), `gotchas/`는 잘못됐던 것과 실제 확인 방법입니다. 위키에서 나온 코드 사실은 explorer가 확인할 단서로만 씁니다. verifier와 test-writer에게는 위키를 보여 주지 않습니다.

위키 위치는 `PROJECT.md`의 `wiki:` 줄에 적습니다. 기본값은 `.the-factory/wiki`이고, 기존 Obsidian vault 같은 절대 경로도 됩니다. 위키링크를 쓴 일반 Markdown 폴더라서 Obsidian에서 그대로 열립니다.

planner, implementer, test-writer, explorer에는 단독 명령이 없습니다. 계획·작업·소유 파일 없이는 메인 세션이 하는 일과 다를 것이 없기 때문입니다.

## 단일 저장소와 워크스페이스

`init`을 실행한 위치로 모드가 정해집니다. 워크스페이스 폴더 자체가 git 저장소인 경우처럼 직접 고르고 싶을 때는 `single`이나 `workspace`를 인자로 줍니다.

| `init`을 실행한 곳 | 모드 | factory가 다루는 범위 |
| --- | --- | --- |
| git 저장소 | `single` | 그 저장소 |
| 하위에 git 저장소들이 있는 일반 폴더(심볼릭 링크 가능) | `workspace` | `PROJECT.md`에 남겨 둔 하위 저장소 전부 |

워크스페이스의 주제는 저장소 전체에 걸쳐 spec 하나, 작업 표 하나, 승인 하나를 가집니다. 작업은 저장소 하나에 속하고, 변경된 저장소마다 주제 브랜치·커밋·PR이 따로 생깁니다. 세션은 워크스페이스 폴더에서 시작해도 되고 등록된 저장소 안에서 시작해도 되며, 명령은 같은 홈을 찾아갑니다.

이 플러그인은 Claude Code CLI 사용을 전제로 작성했습니다. 상태가 모두 파일에 있으므로 한 터미널이나 앱에서 멈추고 다른 곳에서 `/the-factory:run <주제>`로 이어갈 수 있습니다.

## 에이전트

| 에이전트 | 목적 | 쓰기 범위 | 모델 / 추론 |
| --- | --- | --- | --- |
| explorer | 근거가 달린 저장소 사실 조사 | 작업 파일 | haiku / low |
| librarian | 위키 조회와 기록 | 작업 파일, 위키 | haiku / low |
| designer | 사람이 보는 화면이 바뀌는 주제에서, spec에 들어갈 화면별 요소·상태·흐름을 쓰고 저장소의 기존 화면, `DESIGN.md`, 토큰을 따르는 정적 HTML 시안 1~3개를 스크린샷과 함께 만듦. 저장소에 선례가 없으면 배치 기본값 여섯 개로 정함(주 동작 하나, 관련된 것끼리, 세부는 접기, 선택지 보여 주기, 너그러운 입력, 진행 위치 표시). 사람이 고른 안은 주제 폴더의 `mock/`에 남음 | 작업 파일, `work/mock/` | opus / high |
| spec-critic | spec의 구멍과 검증 불가능한 기준, 요구사항 때문에 낡게 되는 문서, 화면 설명이나 시안이 없는 화면 변경 지적 | 작업 파일 | fable / high |
| planner | 작업 단위, 파일 소유, 에이전트·모델 배정 | 작업 파일 | opus / medium, scale L은 fable / high |
| implementer | 저장소 하나에서 소유 파일 안의 작업 하나 구현. test-writer가 없으면 인수 테스트부터, 구현 뒤 세부 테스트 | 소유 파일 | sonnet / high |
| test-writer | 코드가 생기기 전에 spec에서 인수 테스트 작성 | 소유 테스트 경로 | sonnet / medium |
| simplifier | 동작은 그대로 두고 diff 축소 | 주제 diff | sonnet / medium |
| verifier | 인수 기준을 실행해 항목별 판정. 읽어서 본 것은 라벨을 붙인 검토 메모 최대 다섯 개로 남기며 판정을 바꾸지 않음 | 작업 파일 | opus / high |
| risk-reviewer | 보안·데이터·배포·의존성 위험 검토 | 작업 파일 | opus / high |
| ui-reviewer | 변경이 저장소의 UI 경로를 건드리면 실행 중인 앱을 headless 브라우저로 정해진 폭마다 열어 고정 목록을 점검: 오류, 가로 넘침, 상태(누르거나 입력한 뒤, 또는 요청이 실패한 뒤의 화면은 브라우저에서 직접 그 상태로 들어가서 확인), 키보드, 명암비, 터치 영역 크기, 글자 잘림, 이름, 토큰, 그리고 승인한 시안에 있는 것이 만들어진 화면의 같은 자리에 있는지. 새로 발견한 문제는 fix task가 되고, 눈에 띈 점은 되지 않음 | 작업 파일, `work/ui/`의 스크린샷 | sonnet / high |
| health-reviewer | `/the-factory:health-check` 전용. 한 번에 작업 하나를 맡음: 파일 묶음 검토(`review`), 쓰는 것이 바뀐 뒤 연결 확인(`connect`), 다른 검토자의 지적 반박(`challenge`). 도구는 `Bash` 하나 | 없음. JSON 객체 하나를 `hk submit`에 보냄 | sonnet / medium |

어느 에이전트도 다른 에이전트를 소환하거나, 사람과 대화하거나, 원격에 접근하지 못합니다.

## 무엇이 어떻게 강제되는가

| 규칙 | 수단 |
| --- | --- |
| `git push`와 상태를 바꾸는 `gh` 명령은 사람의 확인이 필요 | `hooks/gate.py`가 메인 세션에서 `ask` 반환 |
| 서브에이전트는 원격에 접근 불가 | 같은 hook이 서브에이전트에는 `deny` 반환 |
| `bypassPermissions` 모드에서 조용한 push 불가 | 프롬프트가 보장되지 않으므로 hook이 `deny` 반환 |
| 읽기 전용 에이전트는 작업 파일 외에 쓰지 못함 | hook이 그 밖의 `Edit`/`Write` 호출을 거부 |
| 서브에이전트는 spec·상태·보고서를 고치지 못함 | hook이 `.the-factory/`에서 `work/` 밖 쓰기를 거부 |
| rex 안에서는 에이전트가 pane으로 뜸 | 세션이 rex 안이고 `panes`가 `off`가 아니면 hook이 the-factory 에이전트의 Agent 도구 호출을 거부. rex 밖에서는 관여하지 않음 |
| 위키는 librarian만 쓰고, librarian은 위키 외에 쓰지 못함 | hook이 `wiki:` 폴더 아래 쓰기만 허용하고 나머지는 거부 |
| 새 형식 주제의 `STATE.md`와 `events.jsonl`은 `scripts/ledger.py`만 씀 | hook이 메인 세션과 모든 에이전트에게 그 두 파일의 `Edit`, `Write`, `MultiEdit`를 거부. 작업 폴더가 아니라 파일 경로로 판정함. `Bash`로 쓰는 것은 막지 않음. 옛 형식 주제의 `STATE.md`와 주제의 다른 파일은 해당 없음 |
| 승인된 내용만 반영 | 토픽이 `approved`이고 브랜치의 tree 해시가 승인 시 기록한 값과 같을 때만 hook이 토픽 브랜치의 push와 PR을 통과시킴. `ship`도 시작 전에 같은 검사를 함. 워크스페이스에서는 `git -C <repo>`나 명령 앞의 `cd <repo>`로 저장소를 찾고, push나 PR이 어느 저장소에서 실행되는지 알 수 없으면 거부함 |
| 작업 브랜치는 push 불가, 토픽 브랜치는 강제 push 불가 | hook이 `deny` 반환 |
| 빌드 전에 계획이 spec을 빠짐없이 덮음 | 계획과 재계획 뒤에 `scripts/check.py <home> <topic> plan`이 0으로 끝나야 함: 모든 AC를 task가 담당, 각 task에 등록된 저장소 하나와 소유 파일, 같은 저장소의 병렬 task끼리 소유 파일이 겹치지 않음, test-writer와 AC를 공유하는 implementer는 그 뒤에 실행되고 그 테스트 파일을 소유하지 않음. spec이 승인된 시안을 지정했으면 그 시안이 주제 폴더에 있어야 함 |
| task는 자기 소유 파일만 변경 | task를 완료로 보고 병합하기 전에 `scripts/check.py <home> <topic> task <id> --since <commit>`이 0으로 끝나야 함: 작업 파일이 `DONE`, 커밋이 있음, 소유 파일에 미커밋 변경 없음, 바뀐 파일이 모두 `owns`에 해당. 수정 task는 원인도 적어야 함 |
| 판정은 빠짐없고 현재 코드 기준일 때만 사용 | 오케스트레이터가 verifier 결과로 움직이기 전에 `scripts/check.py <home> <topic> verify`가 0으로 끝나야 함: spec의 모든 AC에 판정이 정확히 하나, 모든 `PASS`와 `FAIL`에 근거, `STATUS`가 표와 일치, 판정한 head가 각 저장소 토픽 브랜치의 현재 끝 커밋(브랜치 이름으로 읽으므로 다른 worktree에 체크아웃되어 있어도 따로 등록할 필요 없음) |
| 보고서는 verifier가 말한 그대로, 지금 코드 기준 | 보고서를 쓴 뒤와 승인을 기록하기 전에 `scripts/check.py <home> <topic> report`가 0으로 끝나야 함: AC 표가 verifier 표와 같고 `head`와 `tree`가 현재 값 |
| 화면 검토는 빠짐없고 현재 코드 기준일 때만 사용 | 오케스트레이터가 ui-reviewer 결과로 움직이기 전에 `scripts/check.py <home> <topic> ui`가 0으로 끝나야 함: 점검 10개에 판정이 정확히 하나씩, spec이 시안을 지정했으면 화면을 그 시안과 대조했을 것, 모든 `PASS`와 `FAIL`에 근거, 모든 `FAIL`에 무엇을 봤는지 적은 발견 항목, `STATUS`가 표와 일치, 판정한 head가 현재 끝 커밋. 이후 `report` 게이트는 보고서가 그 표를 그대로 싣고 있는지 확인 |
| pane의 에이전트는 작업 파일이 끝났다고 할 때만 완료 | `scripts/await_work.py`가 brief보다 새 작업 파일과 그 역할의 종료 `STATUS`를 기다림. 파일이 있기만 하거나, `RUNNING`이거나, 이전 회차에서 남은 파일은 완료로 보지 않음 |
| health-reviewer는 `Write`, `Edit`, `NotebookEdit`로 파일을 쓰지 못하고, 어떤 the-factory 에이전트도 이 도구로 `.the-factory/health/`의 기록을 쓰지 못함 | `hooks/gate.py`가 호출을 거부 |
| health-reviewer가 `Bash`로 부르는 명령은 `hk show`와 `hk submit`뿐 | 지시만 있음 |
| health-reviewer의 Bash를 통한 쓰기 금지 | 지시만 있음. 게이트는 Bash를 통한 쓰기를 막지 못함 |
| 잘못된 검토 결과는 기록에 들어가지 않음 | `hk submit`은 키가 틀리거나, 없는 심각도이거나, 읽은 범위 밖의 줄을 댄 결과를 거부하고, `hk accept`는 지적을 쓴 에이전트의 반박을 거부 |
| 테스트 독립성, 간결화 시 동작 유지 | 에이전트 지침만으로 유지 |

게이트는 factory 홈 아래와 `init`이 등록한 모든 저장소 안에서 동작합니다. 워크스페이스의 심볼릭 링크가 아니라 실제 경로로 들어가도 마찬가지입니다. 명령 문자열을 대조하는 방식이므로 실수를 막는 장치이지 샌드박스가 아닙니다. `Bash`를 가진 서브에이전트는 셸 리다이렉션으로 파일을 쓰거나 스크립트를 거쳐 원격에 접근할 수 있습니다. 두 번째 방어선으로 원격의 기본 브랜치에 보호 규칙을 걸어 두시길 권합니다.

## 홈에 생기는 파일

```
.the-factory/
  PROJECT.md            언어, 모드, 저장소와 저장소별 명령, 연동, 위키 위치, 한도
  wiki/                 librarian의 페이지: index.md, log.md, decisions/, map/, gotchas/
  health/<저장소>/      건강 점검 기록: report.html(.pdf, .md, selection.*), state.json, map.json, graph.json,
                        tools.json, bundles/, runs/, work/<run>/, ignored.json
  work/                 주제 밖 실행의 파일
  <주제>/
    spec.md             요구사항과 인수 기준
    STATE.md            단계, 시도 번호, 변경 대상 저장소, 작업 표, 다음 행동. events.jsonl에서 다시 만듦
    events.jsonl        덧붙이기만 하는 이력: 변화 하나가 한 줄
    runs/<카드>/<n>/    반환한 실행마다의 작업 파일과 brief 사본
    LOG.md              옛 형식 주제의 사건 기록. 새 주제에는 없음
    STATE.v1.md         변환한 주제가 전에 쓰던 STATE.md
    attempts/<N>.md     N번째 시도의 보고서와 사람의 결정
    usage.jsonl         에이전트 실행과 오케스트레이터 구간마다의 시간, 토큰, 추정 비용
    work/               현재 시도의 에이전트 산출물. 시도가 닫히면 비움
    wt/<작업>/          병렬 작업의 git worktree. 병합 후 제거
```

single 모드에서 `init`은 추적을 선택하지 않는 한 `.git/info/exclude`로 이 폴더를 git에서 제외합니다. 등록된 저장소마다 `.git/info/the-factory-home`도 기록하며, 게이트와 명령은 이 파일로 홈을 찾습니다. 반영이 끝난 주제에는 `spec.md`, 마지막 보고서, `usage.jsonl`, `events.jsonl`, `runs/`, `STATE.md`가 남습니다.

### 주제 이력

주제의 모든 변화(단계, task 카드의 생성과 이동, 게이트 결과, 재시도, 질문, 메모)는 `events.jsonl`의 한 줄이 되고, `STATE.md`는 그 줄들로 다시 만들어집니다. 기록은 오케스트레이터가 `scripts/ledger.py`로 합니다. 모든 역할의 일이 카드입니다. 구현 task는 `STATE.md`의 Tasks 표에 있고, 다른 역할의 카드는 이력에만 있습니다. 카드는 정해진 이동만 할 수 있고, 거절된 명령은 아무것도 바꾸지 않습니다. 구현 카드가 세 번째 실패하면 `failed`가 됩니다. 오케스트레이터는 스스로 다시 시도하지 않고 당신에게 알리며, 다시 돌릴지 재계획할지는 당신이 정합니다.

이력은 플러그인 폴더에서 읽습니다(`<home>`은 `.the-factory/`가 있는 폴더).

```bash
python3 scripts/ledger.py log <home> <topic>             # 사건을 순서대로. --card <id>는 카드 하나, --all은 항목 값 변경까지
python3 scripts/ledger.py cards <home> <topic>           # 카드와 상태. --json은 전체 항목
```

이 이력이 생기기 전에 만든 주제(`STATE.md`에 `format: 2` 줄이 없음)는 한 번 변환합니다. `run`, `spec`, `ship`, `drop`이 다음에 그 주제를 손댈 때 당신이 승인하면 변환하고, 거절하면 명령은 아무것도 하지 않습니다. 직접 실행하려면:

```bash
python3 scripts/ledger.py migrate <home> <topic>
```

변환은 각 task를 지금 상태로 기록하며, 그 전에 있었던 일은 지어내지 않습니다. 옛 `STATE.md`는 `STATE.v1.md`로 남고, `LOG.md`와 다른 파일은 그대로입니다. 이미 반영된 주제는 변환할 필요가 없습니다.

## 연동

`/the-factory:setup`이 아래 항목을 모두 확인하고 빠진 것의 설치 명령을 보여 줍니다. mattpocock-skills는 필수이고, 나머지는 권장이며 없으면 대체 방식으로 진행합니다. slot은 `PROJECT.md`의 연동 표에서 바꾸거나 끌 수 있습니다.

| slot | 기본 skill | 쓰이는 곳 | 없을 때 |
| --- | --- | --- | --- |
| interview | `grilling` (mattpocock-skills) | spec 인터뷰 | 권장 답을 붙인 번호 질문 |
| pr-body | `pr` (mattpocock-skills) | PR 설명 | 저장소 PR 템플릿 또는 고정 개요 |
| simplify | `ponytail-review` (ponytail) | simplifier | 내장 5단계 기준 |
| design | `impeccable` | designer의 시안, planner가 `UI: yes`로 표시한 implementer task | 저장소의 기존 화면, `DESIGN.md`, 토큰만 따름 |
| prose | `humanizer` (humanizer) | 보고서 서술부, 커밋 메시지, PR 본문 | 초안 그대로 사용 |

해당 프로젝트의 내용은 이 저장소에 복사하지 않았습니다.

## 설치

```bash
claude plugin marketplace add /path/to/nic-marketplace
```

```bash
claude plugin install the-factory@nic-marketplace --scope user
```

그다음 `/the-factory:setup`을 한 번 실행하고, 저장소나 워크스페이스 폴더에서 `/the-factory:init`을 실행합니다. 프로젝트 하나에서만 켜려면 `--scope local`을 씁니다. 게이트 실행에 `python3`가 필요합니다.

## rex에서 에이전트 지켜보기

명령을 rex 터미널 pane에서 실행하면(`REX_BLOCK` 설정됨), 그 명령이 부르는 에이전트마다 별도 pane에 Claude Code 세션이 하나씩 뜨고, 결과가 기록되면 그 pane은 닫힙니다. rex 밖이거나 `PROJECT.md`에 `panes: off`가 있으면 프로세스 내 서브에이전트로 돕니다. 브리프, 작업 파일, 게이트는 그대로입니다.

- pane 에이전트는 사용자의 Claude Code 설정으로 돕니다. 권한 프롬프트에서 멈추면 orchestrator가 어느 pane이 기다리는지 알려 주고, 답은 그 pane에서 합니다.
- pane 수에 상한은 없습니다. 작업 여섯 개짜리 wave는 pane 여섯 개를 엽니다. 오케스트레이터 오른쪽에 한 열에 세 개씩 쌓입니다. 열린 pane은 `STATE.md`에 적히므로 세션을 다시 시작해도 정리할 수 있습니다.
- `init`도 pane을 씁니다. 단독 실행 명령과 `/the-factory:librarian`은 factory 홈이 있으면 pane을, 없으면 프로세스 내 서브에이전트를 씁니다.

## 한도와 알려진 빈틈

- 모델과 추론 수준의 기본값은 각 에이전트의 frontmatter에 있습니다. planner가 작업별로 implementer를 opus로 올릴 수 있습니다.
- `max-attempts`, `max-fix-rounds`, `ship-squash`는 저장소별 `PROJECT.md`에서 정합니다. `large-change-lines`(기본 1000)를 넘으면 보고서 요약이 한 번에 리뷰하기에 큰 변경이라고 알립니다. `topic-budget-usd`(기본값 없음)는 대시보드가 주제마다 비용을 견주는 예산입니다.
- 범용 코드 리뷰 에이전트는 의도적으로 두지 않습니다. 판정은 실행 결과로만 내립니다. verifier가 읽어서 본 것은 `Consider:`, `Nit:`, `FYI:` 메모로 보고서에 실리고 fix round를 만들지 않습니다. health-reviewer는 주제 밖에서 코드를 읽으며, 그 지적은 판정이 아니라 사람이 고를 목록입니다. 라벨과 변경 크기 기준은 Google [eng-practices](https://github.com/google/eng-practices)를 따랐습니다.
- 1.8.0부터의 건강 점검은 아직 여기서 실제 검토자로 돌려 보지 않았습니다. 테스트는 미리 만든 답을 제출합니다. 비용이 얼마인지, 지적이 얼마나 맞는지는 아직 모릅니다.
- rex pane 모드와 librarian은 아직 처음부터 끝까지 돌려 보지 못했습니다. 권한 프롬프트에서 멈춘 pane 에이전트는 사람이 먼저 보지 않는 한 대기 시간(`pane-timeout-minutes`)이 끝나야 알아챕니다.
- 위키에는 아직 점검·통합 단계가 없습니다. librarian은 페이지를 제자리에서 고치고, 한 번 기록할 때 최대 다섯 페이지만 바꿉니다.
- hook의 `ask`가 모든 권한 모드에서 프롬프트를 띄우는지는 문서에 없습니다. 그래서 `bypassPermissions`에서는 거부하도록 했습니다.
