# 프로젝트 프로필

language: ko
mode: <single | workspace>
tracked-in-git: no
branch-prefix: factory/

## 저장소

factory가 변경할 수 있는 저장소마다 한 행을 둡니다. `path`는 이 폴더의 상위(factory 홈) 기준 상대 경로이며 심볼릭 링크여도 됩니다. `UNKNOWN`은 아직 확인되지 않은 명령입니다. 에이전트는 이 항목을 건너뛰고 그 사실을 보고합니다.

| repo | path | default-branch | format | lint | test | build | test-paths |
| --- | --- | --- | --- | --- | --- | --- | --- |
| <이름> | <.> | <main> | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | <glob> |

## 관례

저장소별로 `git log`에서 확인한 커밋 메시지 관례(또는 규칙 파일 경로)와 `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md` 같은 지침 파일을 적습니다.

- <repo>: <커밋 관례>; <지침 파일>

## UI

화면이 있는 저장소마다 한 행을 둡니다. 화면이 있는 저장소가 없으면 표를 비워 둡니다. `ui-paths`(glob, 쉼표로 구분) 아래가 바뀌면 ui-reviewer가 투입됩니다. `serve`는 앱을 로컬에서 띄우는 명령이고 `url`은 그때 응답하는 주소입니다. `pages`는 열어 볼 경로, `widths`는 화면 폭이며 둘 다 쉼표로 구분합니다. 저장소에 Playwright(`playwright` 또는 `@playwright/test`)가 설치되어 있어야 합니다. 없으면 화면 점검은 검증하지 못한 항목으로 보고됩니다.

| repo | ui-paths | serve | url | pages | widths |
| --- | --- | --- | --- | --- | --- |

## 연동

`skill`은 설치된 skill 이름(마지막 `:` 뒤)과 대조합니다. `off`로 두면 해당 단계를 끄고, 다른 skill 이름을 적으면 도구를 바꿉니다.

| slot | 용도 | skill | status |
| --- | --- | --- | --- |
| interview | spec에 대한 반문 인터뷰 | grilling | <resolved: 이름 / missing> |
| simplify | 병합된 diff 간결화 | ponytail-review | <resolved: 이름 / missing> |
| design | 시안 작성, 화면을 만드는 task | impeccable | <resolved: 이름 / missing> |
| prose | 보고서, 커밋 메시지, PR 본문 | humanizer | <resolved: 이름 / missing> |
| pr-body | PR 설명 작성 | pr | <resolved: 이름 / missing> |

## 기억

wiki: .the-factory/wiki
memory: on

`wiki`는 librarian이 관리하는 폴더입니다. 이 홈 기준 상대 경로이거나, 기존 Obsidian vault 같은 절대 경로를 적습니다. `memory: off`는 `spec`의 자동 조회와 `ship`의 자동 기록을 끕니다. `/the-factory:librarian`은 그대로 동작합니다.

## 한도

max-attempts: 5
max-fix-rounds: 2
ship-squash: yes
panes: auto
pane-timeout-minutes: 30
large-change-lines: 1000
topic-budget-usd: -

`large-change-lines`는 추가·삭제 줄 수의 합이 이 값을 넘으면 보고서가 한 번에 리뷰하기에 큰 변경이라고 알리는 기준입니다.

`topic-budget-usd`는 주제 하나에 쓸 수 있는 비용(달러)입니다. 예: `10`. 대시보드가 주제마다 이 예산 대비 비율을 보여 주고 80%와 초과를 표시합니다. 알리기만 하고 아무것도 멈추지 않습니다. `-`는 예산 없음입니다.

`panes: auto`는 세션이 rex 안에서 돌 때 에이전트마다 rex pane을 따로 띄웁니다. `off`는 항상 프로세스 내 서브에이전트를 씁니다.
