# 소스 문법

D2 소스는 첫 줄의 방향 또는 시퀀스 선언, 노드 블록, 연결 블록으로 구성합니다. 빈 줄과 `#`으로 시작하는 주석 줄을 허용합니다. 한 줄에 선언 하나를 쓰고 닫는 중괄호를 별도 줄에 둡니다. D2 컴파일, 부분집합 문법, 근거 파일, 크기 제한을 차례로 검사합니다.

- 상세도는 D2 상단에 `# title: 계층별 실행기와 상속 관계`처럼 조사 범위를 적습니다. 카드·뷰어·SVG가 이 제목을 사용하고, 파일 경로는 유지합니다.
- component의 `# binding: src/Writer.ts#Writer -> src/JsonWriter.ts#JsonWriter`는 코드에서 확인한 타입 바인딩 하나입니다. 구현이 여럿이면 각 쌍을 적습니다. 검증기는 앱 전체의 분할 그림에서 구현 노드의 tooltip과 클래스 상속·구현 경로를 대조합니다. 프런트엔드는 component만 검사합니다. 분기 조건은 그림에 표시하고 조립 함수의 근거를 연결에 붙입니다. 함수 조합만 있는 코드에 타입 바인딩을 만들지 않습니다.
- component는 D2 상단에 `# layer: business "Business (Service)" = order_service, pricing`처럼 계층을 위에서 아래 순서로 선언합니다. 종류는 다섯 가지이고 종류마다 테두리 색과 아이콘이 정해져 있습니다. `application`은 앱을 띄우고 구성하는 코드(진입점, 앱 객체, 설정, 공통 의존성), `presentation`은 요청을 받는 곳(HTTP 라우터·컨트롤러·미들웨어, 화면), `business`는 업무 흐름을 수행하는 서비스, `domain`은 업무가 의존하는 계약과 그 구현(리포지토리, 그리고 알림 전송기·파일 업로더처럼 인프라를 쓰지만 영속성이 없어 business에 두기 어려운 도메인 서비스와 그 구현체), `infra`는 DB·큐·외부 API·클라우드 서비스와 그 클라이언트입니다. 이름은 그 코드베이스가 쓰는 말로 적고, 같은 종류를 여러 번 써도 됩니다. 계층을 선언하면 모든 노드가 정확히 한 계층에 속해야 하고 컨테이너 노드와 함께 쓸 수 없습니다. 계층 안의 좌우 순서는 렌더러가 선이 겹치지 않는 배치를 찾아 정합니다. 계층을 선언하지 않으면 연결 순서로 나눈 이름 없는 띠가 그려지므로, 계층 구조가 있는 코드는 선언합니다.
- 노드 ID는 영문자 또는 밑줄로 시작하고 영문자, 숫자, 밑줄, 하이픈을 사용합니다. D2 예약어는 피합니다. 동일 컨테이너 안에서 ID는 고유해야 합니다.
- 라벨과 tooltip은 큰따옴표로 감싸고 한 줄로 씁니다. 따옴표와 역슬래시는 각각 `\"`, `\\`로 이스케이프합니다. 라벨은 표시할 이름, tooltip은 `파일경로` 또는 `파일경로#심볼`입니다.
- 노드, 컨테이너, 클래스 멤버, 테이블 열, 연결마다 근거가 필요합니다. 파일은 대상 저장소 안에 실제로 있어야 합니다. 심볼을 적으면 해당 코드가 관계와 라벨을 뒷받침하는지 소스에서 직접 확인합니다. 검증기는 파일 존재 여부와 저장소 경계를 확인합니다.
- 기본 도형은 `rectangle`입니다. component와 deployment에서는 사각형 안에 노드를 선언해 컨테이너를 만듭니다. 모든 연결은 루트에서 완전한 ID로 선언합니다. 중첩 노드는 `group.child`, 멤버는 `table.column`처럼 지정합니다. 명시한 끝점만 연결할 수 있습니다.
- 클래스와 ERD의 말단 노드는 각각 `shape: class`, `shape: sql-table`을 선언합니다. 행 ID에는 필드명 또는 열 이름을 쓰고 라벨에는 타입·제약을 적습니다. 클래스 메서드는 ID에 빈 괄호를 붙이고 라벨에 실제 시그니처를 적습니다. 예를 들어 `process(): "(alert: Alert): None" {`는 그림에서 `process(alert: Alert): None`으로 표시됩니다. 비동기 메서드는 라벨 앞에 `async `를 붙입니다. self·cls는 생략하고 선언되지 않은 타입이나 가시성은 추측하지 않습니다. 속성과 메서드는 별도 구획입니다. 클래스 관계 라벨 `extends`는 자식 → 부모(실선 빈 삼각형), `implements`는 구현 → 인터페이스(점선 빈 삼각형), `depends on`은 사용 → 대상(점선 화살표)입니다. 클래스 라벨에는 소스에서 확인한 경우 `«abstract»`나 `«interface»`를 붙입니다.
- 시퀀스 참여자 선언 순서가 열 순서이고 연결 선언 순서가 메시지 순서입니다. 같은 방향의 반복 호출과 자기 호출도 각각 한 연결로 씁니다.
- 한도는 일반 다이어그램당 노드 15개(컨테이너 포함), 연결 25개입니다. 멤버 행은 소유 노드 안에 그립니다. 시퀀스는 참여자 8개, 메시지 25개입니다. 초과하면 기능·시나리오 단위로 나눕니다.
- 스타일, 아이콘, 링크, 가져오기, 변수, 글로브, 보드, 체인 연결, 암시적 노드는 지원하지 않습니다. 방향 선언은 아래 종류별 예시와 동일하게 사용합니다.

## 종류별 예시

예시의 경로는 플러그인 테스트 저장소에서 가져왔습니다. 실제 다이어그램에는 분석 대상의 코드·매니페스트 경로를 씁니다.

### module-dependency

앱 매니페스트에 선언된 패키지 의존성을 연결합니다. 이름 뒤에 `(app type: app)`, `(app type: webapi)`, `(app type: worker)`, `(common)`, `(external)`을 쓰면 같은 정보를 카드의 역할과 이름으로 나누어 표시합니다.

```d2
direction: right
storefront: "storefront (app type: app)" {
  tooltip: "apps/storefront/package.json"
}
catalog: "catalog (common)" {
  tooltip: "packages/catalog/package.json"
}
storefront -> catalog: "imports" {
  tooltip: "apps/storefront/package.json"
}
```

### route-map

라우트 선택 조건과 렌더링되는 페이지를 연결합니다.

```d2
direction: down
router: "Hash route selection" {
  tooltip: "apps/storefront/shop.js#ShopApp"
}
about: "#/about · About" {
  tooltip: "apps/storefront/shop.js#AboutPage"
}
router -> about: "Matches #/about" {
  tooltip: "apps/storefront/shop.js#ShopApp"
}
```

### component-tree

부모 컴포넌트가 자식 컴포넌트를 렌더링하는 관계를 표시합니다.

```d2
direction: down
catalog: "CatalogPage" {
  tooltip: "apps/storefront/shop.js#CatalogPage"
}
list: "ProductList" {
  tooltip: "apps/storefront/shop.js#ProductList"
}
catalog -> list: "When ready" {
  tooltip: "apps/storefront/shop.js#CatalogPage"
}
```

### state-flow

상태를 갱신하는 함수와 그 상태의 소비자를 추적합니다.

```d2
direction: right
loader: "loadCatalog" {
  tooltip: "apps/storefront/shop.js#loadCatalog"
}
store: "state.products / status" {
  tooltip: "apps/storefront/shop.js#state"
}
page: "CatalogPage" {
  tooltip: "apps/storefront/shop.js#CatalogPage"
}
loader -> store: "Stores response and status" {
  tooltip: "apps/storefront/shop.js#loadCatalog"
}
store -> page: "Status selects content" {
  tooltip: "apps/storefront/shop.js#CatalogPage"
}
```

### state-machine

상태 사이의 전이와 조건을 연결 라벨에 적습니다.

```d2
direction: right
loading: "loading" {
  tooltip: "apps/storefront/shop.js#loadCatalog"
}
ready: "ready" {
  tooltip: "apps/storefront/shop.js#loadCatalog"
}
loading -> ready: "Response decoded" {
  tooltip: "apps/storefront/shop.js#loadCatalog"
}
```

### data-flow

입력 데이터가 어떤 변환을 거쳐 출력되는지 적습니다.

```d2
direction: right
records: "Joined invoice records" {
  tooltip: "api.py#list_invoices"
}
response: "JSON response" {
  tooltip: "api.py#do_GET"
}
records -> response: "Encode records" {
  tooltip: "api.py#do_GET"
}
```

### component

서버 구현의 구성 요소 사이 호출을 표시합니다.

```d2
direction: down
handler: "GET /invoices" {
  tooltip: "api.py#do_GET"
}
store: "Invoice store" {
  tooltip: "api.py#InvoiceStore"
}
handler -> store: "list_invoices()" {
  tooltip: "api.py#do_GET"
}
```

### class

필드와 메서드를 소유 타입 안에 선언합니다.

```d2
direction: down
handler: "InvoiceHandler" {
  shape: class
  tooltip: "api.py#InvoiceHandler"
  do_GET(): "None" {
    tooltip: "api.py#do_GET"
  }
}
store: "InvoiceStore" {
  shape: class
  tooltip: "api.py#InvoiceStore"
  database: "SQLite path" {
    tooltip: "api.py#InvoiceStore"
  }
  list_invoices(): "list" {
    tooltip: "api.py#list_invoices"
  }
}
handler.do_GET() -> store.list_invoices(): "calls" {
  tooltip: "api.py#do_GET"
}
```

### erd

외래 키 열에서 참조 대상 열로 연결합니다.

```d2
direction: right
invoice: "invoice" {
  shape: sql-table
  tooltip: "schema.sql"
  customer_id: "INTEGER NOT NULL" {
    tooltip: "schema.sql"
  }
}
customer: "customer" {
  shape: sql-table
  tooltip: "schema.sql"
  id: "INTEGER PRIMARY KEY" {
    tooltip: "schema.sql"
  }
}
invoice.customer_id -> customer.id: "references" {
  tooltip: "schema.sql"
}
```

### sequence

한 요청 안에서 호출과 응답을 발생 순서대로 씁니다.

```d2
shape: sequence-diagram
client: "HTTP client" {
  tooltip: "api.py#do_GET"
}
handler: "InvoiceHandler" {
  tooltip: "api.py#InvoiceHandler"
}
client -> handler: "GET /invoices" {
  tooltip: "api.py#do_GET"
}
handler -> client: "200 JSON" {
  tooltip: "api.py#do_GET"
}
```

### deployment

프로세스를 실제 실행 컨테이너 안에 넣고 볼륨과의 연결을 표시합니다.

```d2
direction: down
container: "Python container" {
  tooltip: "Dockerfile"
  server: "HTTP server" {
    tooltip: "api.py"
  }
}
volume: "/data" {
  tooltip: "Dockerfile"
}
container.server -> volume: "Opens billing.sqlite" {
  tooltip: "Dockerfile"
}
```

### timing

YAML 루트에는 `lanes` 목록을 둡니다. 각 레인에는 `id`, `label`, `evidence`, `events`가 필요합니다. 이벤트 ID는 해당 레인 안에서 고유해야 합니다. 레인과 이벤트를 합쳐 최대 15개입니다. 시간은 음수가 아닌 정수 밀리초입니다.

예를 들어 protocol.py가 관측 시작과 종료를 기준 시점의 0ms와 1000ms로 명시했다면 `start_ms`와 `end_ms`를 그대로 기록합니다. 종료는 시작과 같거나 늦어야 합니다. 이벤트는 서로 겹칠 수 있습니다.

```yaml
lanes:
  - id: signal
    label: 관측 구간
    evidence: protocol.py#WINDOWS
    events:
      - id: watch
        label: 대기
        start_ms: 0
        end_ms: 1000
        evidence: protocol.py#WINDOWS
```

코드가 지속시간만 정한다면 `relative: true`인 레인에 `duration_ms`를 적습니다. 같은 레인 안에서는 소스가 연속 실행을 보장하는 구간만 순서대로 둡니다. 렌더러는 레인별 0부터 지속시간을 누적합니다. 실제 시작 시각 또는 다른 레인과의 동기화를 뜻하지 않습니다. 아래 예시는 ACK가 도착하지 않은 경우 첫 통지 후 최대 1000ms, 재통지 후 최대 2000ms를 대기하는 워커의 설정값입니다.

```yaml
lanes:
  - id: attempts
    label: Acknowledgement timeouts when no ACK arrives
    evidence: workers/signal-worker/alert_worker.py#ATTEMPTS
    relative: true
    events:
      - id: watch
        label: Wait after initial notification
        duration_ms: 1000
        evidence: workers/signal-worker/alert_worker.py#ATTEMPTS
      - id: urgent
        label: Wait after retry
        duration_ms: 2000
        evidence: workers/signal-worker/alert_worker.py#ATTEMPTS
```

실측 시간·지속시간·기준점이 모두 불명확하면 타이밍 다이어그램을 생략하고 해당 종류의 Markdown에 사유와 확인한 파일을 적습니다. YAML 앵커, 별칭, 태그, 중복 키, 상대·절대 필드 혼용은 허용하지 않습니다.
