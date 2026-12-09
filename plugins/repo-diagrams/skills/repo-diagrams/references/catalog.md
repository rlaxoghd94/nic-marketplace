# 프로젝트 인벤토리

다음은 형식 예시다. 실제 저장소의 매니페스트와 코드로 교체한다. 루트 워크스페이스 선언은 필요할 때 모듈의 evidence에도 넣는다. 프로젝트 루트 자체가 앱이면 path는 "."이다.

```yaml
modules:
  - id: billing
    path: apps/billing
    role: app
    manifest: apps/billing/package.json
    type: webapi
    reason: HTTP 요청에서 청구서를 생성하고 결과를 반환한다.
    evidence: [package.json, apps/billing/package.json, "apps/billing/server.js#createInvoice"]
  - id: money
    path: packages/money
    role: common
    manifest: packages/money/package.json
    reason: 금액 계산 함수만 내보내며 독립 실행되지 않는다.
    evidence: [package.json, packages/money/package.json]
external:
  - id: ledger-db
    evidence: apps/billing/deploy.yaml
dependencies:
  - from: billing
    to: money
    evidence: apps/billing/package.json
  - from: billing
    to: ledger-db
    evidence: apps/billing/deploy.yaml
```

module-dependency의 노드 ID 집합과 방향 있는 의존 관계는 이 인벤토리와 일치해야 한다. 분할할 때는 전체 그림의 합집합을 검사한다. 앱·공통·외부의 구분은 노드 라벨에 표시한다. 이 그림의 화살표는 일관되게 **사용하는 쪽 → 의존하는 쪽**이다. data-flow에서는 **데이터 생산자 → 소비자**로 읽는다. 호출·데이터 전달 방향을 섞지 않는다.

모듈의 패키지 이름이 ID나 디렉터리 이름과 다르면 `names: ["@shop/money"]`처럼 모듈에 적는다. 다른 모듈의 매니페스트에 이 이름이 있는데 의존 관계가 없으면 경고가 나온다.

## 의존 관계 추출 기록

STAGE/facts.yml에는 모듈 의존 관계를 어떻게 뽑았는지와 그 결과를 적는다. project.yml과 함께 게시되어 다음 실행에서 같은 방법을 다시 쓴다.

```yaml
extraction:
  - id: workspace-list
    method: builtin            # builtin | tool | script | manual
    command: "pnpm list -r --depth 0 --json"
    covers: [billing, money]   # 이 방법으로 나가는 의존을 조사한 모듈
    note: 출력의 dependencies 중 workspace 링크만 사용
edges:
  - from: billing
    to: money
    by: workspace-list
  - from: billing
    to: test-kit
    by: workspace-list
    omit: devDependencies에만 있는 테스트 전용 의존
```

- command에는 실제로 실행한 전체 명령을 적는다. script는 스크립트 실행 명령과 함께 note에 파싱한 파일과 규칙을 적는다. manual은 command 없이 note에 읽은 파일을 적는다.
- edges에는 추출 결과에서 저장소 안의 모듈 또는 external로 향하는 관계를 **빠짐없이** 옮긴다. omit이 없는 간선은 모두 project.yml의 dependencies에 있어야 하고, omit이 있는 간선은 dependencies에 없어야 한다.
- dependencies에는 있지만 edges에 없는 관계는 수동 확인으로 집계된다.

## 고정 세트

| 대상 | 종류 | 방향 | 포함 기준 |
|---|---|---|---|
| 저장소 | module-dependency | LR | 모듈, 공통모듈, 근거가 있는 외부 시스템 |
| app | route-map / component-tree | TD | 라우트·페이지 / 페이지별 주요 컴포넌트 |
| app | state-flow | LR | store에서 화면으로 전파되는 상태와 API 호출 |
| app / webapi / worker | component | TD | 실제 레이어, 팩터리·DI 선택 조건과 구체 구현체 |
| app / webapi / worker | sequence | 선언 순서 | 핵심 사용자 흐름 / 엔드포인트 / 이벤트 처리 중 최대 5개 |
| app / worker | state-machine | LR | 복잡한 UI 상태가 있을 때 / 이벤트 상태와 실패·재시도 전이 |
| app / webapi / worker | deployment | TD | IaC, Dockerfile, k8s, CI/CD에 명시된 배포 단위 |
| webapi / worker | class | TD | 도메인 모델, 계약·구현체 계보와 핵심 메서드 시그니처 |
| webapi / worker | erd | LR | 명시적으로 요청한 경우에만 근거가 있는 테이블과 키·참조 |
| webapi / worker | data-flow | LR | 외부 서비스·스트림·큐 경계. worker는 retry·DLQ·멱등성 처리 포함 |
| worker | timing | 시간축 | 타임아웃·재시도 간격·폴링 주기 중 근거 있는 값 |

sequence는 문서·통합 테스트와 실제 진입점을 대조해 핵심 업무 경로를 우선하고, 동률은 정규화한 대상 ID순으로 정한다. health/readiness처럼 부수적인 진입점은 제외한다. 후보가 다섯 미만이면 실제 개수만 그린다. worker에서 retry·DLQ·멱등성 또는 실패 전이의 구현 근거가 없으면 해당 그림의 .md에 항목별로 조사 범위를 적는다. 기준에 해당하는 상태나 시간이 전혀 없을 때는 종류 전체를 생략한다.

## 파일명과 재실행

- 저장소 수준은 `docs/diagrams/project.yml`, `facts.yml`과 `module-dependency.{d2,svg,png,md}`. 앱은 `docs/diagrams/<앱 ID>/` 아래에 둔다.
- 단일 그림은 `<종류>/<종류>`. 여러 대상이 있는 종류는 대상별 kebab-case ID를 쓴다. HTTP는 method + route, UI는 라우트/페이지 심볼, 이벤트는 실제 이벤트/핸들러 ID를 사용한다. 예를 들어 POST /orders는 `sequence/post-orders.d2`다. 한국어 표시명과 파일 ID는 독립적이다.
- 공백·슬래시·밑줄은 하이픈으로 정규화하고 영문 대문자는 소문자로 쓴다. 이름이 충돌하면 안정적인 모듈·경로 식별자를 포함한다. 탐색 순번, 한글 표시명의 임의 번역, 생성 시각을 ID로 쓰지 않는다. 처음 한 번 정한 이름은 기존 원본과 근거를 대조해 그대로 사용한다.
- 분할 시 `<기본 이름>-<하위 영역 slug>`를 사용한다. sequence를 분할한 경우 각 D2에 주석 한 줄 `# target: post-orders`처럼 원래 대상 ID를 넣는다. 분할한 여러 장은 상위 5개 중 한 대상으로 센다. 기존 단일 그림에 README 참조가 있으면 해당 이름에 근거가 있는 개요를 유지한다. 다른 페이지나 엔드포인트가 사라져도 남아 있는 파일명을 바꾸지 않는다.
- 모든 종류를 생성하거나 생략한 뒤 한 번에 게시한다. 재실행하면 기존 최상위 index.html이 추적하는 파일에서만 교체·삭제한다. 직접 수정한 원본과 새 원본이 다르면 차이를 확인하고 사용자 변경을 반영한다.
