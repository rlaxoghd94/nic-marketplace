# check-health 재설계 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/the-factory:check-health`가 프로젝트 지도를 만들고, 코드 전체를 의존 순서대로 묶음 단위로 검토해 답을 기억하고, 이후에는 바뀐 것만 다시 검토하게 한다. 스크립트가 계산하는 검사 셋과 대시보드의 `Health` 화면을 함께 넣는다.

**Architecture:** `health.py`가 상태를 쥐고 `scan → next → (에이전트들) → take → … → save`를 돈다. 스킬은 `next`가 내놓은 작업을 띄우기만 한다. 지도, 묶음, 검사, 실행 상태는 각각의 모듈로 나누고, 장부 `HEALTH.md`는 사람과 대시보드가 함께 읽는 한 파일로 둔다.

**Tech Stack:** Python 3 표준 라이브러리만(`ast`, `json`, `hashlib`, `subprocess`, `unittest`), 대시보드는 기존의 프레임워크 없는 JavaScript와 CSS.

**Spec:** `docs/superpowers/specs/2026-12-29-check-health-map-design.md` (화면 시안은 같은 이름의 폴더). 앞선 설계 `docs/superpowers/specs/2026-12-28-check-health-design.md`의 명령, 린트 절차, 심각도 표, 무시 목록, 장부 위치와 이름 규칙은 그대로다.

## Global Constraints

- 모든 경로는 `plugins/the-factory/` 기준이다.
- 표준 라이브러리만 쓴다. 테스트는 `python3 -m unittest`로 돈다. 네트워크와 실제 에이전트를 쓰지 않는다.
- `scripts/health_*.py`는 `health.py`를 import하지 않는다. 공용 함수는 `health_base.py`에 둔다.
- 스크립트는 저장소의 파일을 바꾸지 않는다. 쓰는 곳은 `<홈>/.the-factory/HEALTH.md`, `<홈>/.the-factory/health/<repo>/`, `<홈>/.the-factory/work/health-<repo>/`뿐이다. 파일은 임시 파일에 쓴 뒤 `os.replace`로 바꾼다.
- 홈이 없으면 `--dir <폴더>`가 그 셋을 모두 대신한다: `<dir>/HEALTH.md`, `<dir>/health/`, `<dir>/work/`.
- 사용자가 주는 한도·범위 인자를 만들지 않는다. 숫자는 모듈 맨 위 상수다: `UNIT_BYTES = 150 * 1024`, `BATCH = 6`, `MAX_READS = 3`, `MAX_AREAS = 40`, `MAX_CONTINUE = 2`, `LONG_LINES = 80`, `MAX_BRANCHES = 15`, `MAX_LINT_RULES = 10`, `HOT_COMMITS = 3`, `CHURN_DAYS = 30`, `LINT_TIMEOUT = 120`, `MAX_SUGGESTIONS = 3`, `REPORT_ITEMS = 10`.
- 심각도는 `P0`, `P1`, `P2`. 종류는 `bug`, `error-handling`, `security`, `test-gap`, `maintenance`. 찾은 방법은 `review`, `lint`, `cycle`, `complexity`. 역할은 `entry`, `core`, `adapter`, `support`, `test`.
- 사람에게 보이는 글(장부 제목, 보고서, 오류)은 `STR[lang]`의 `en`, `ko` 두 벌이다. 에이전트의 작업 파일과 요약 파일은 영어 제목만 쓴다.
- 에이전트는 `health-reviewer` 하나다. 모델 `sonnet`, effort `medium`, `maxTurns: 40`.
- 스킬의 `disable-model-invocation: true`는 그대로 둔다. 예약 실행을 등록하는 코드를 만들지 않는다.
- 이 저장소는 공개 저장소다. 커밋, 문서, 테스트 데이터에 개인 경로나 비공개 저장소 이름을 넣지 않는다.
- 작업마다 끝에서 `python3 -m unittest discover -s scripts -p 'test_*.py'`와 `python3 -m unittest discover -s hooks -p 'test_*.py'`가 통과해야 한다. 대시보드를 건드린 작업은 `python3 -m unittest discover -s skills/dashboard -p 'test_*.py'`도 통과해야 한다.

## Review Focus

1. **사람이 손으로 고친 `HEALTH.md`나 `map.md`.** 읽을 수 없는 줄이 하나라도 있으면 아무것도 덮어쓰지 않고 그 줄 번호를 알리며 멈춘다. (작업 2, 3)
2. **점검이 중간에 죽었다가 다시 시작됨.** `take`가 끝난 작업은 다시 나오지 않고, 장부는 `save` 전까지 바뀌지 않는다. (작업 9, 10)
3. **에이전트가 없는 파일이나 줄을 근거로 댐.** 그 작업 파일은 상태를 바꾸지 않고 돌려보내진다. 장부의 근거 코드는 스크립트가 파일에서 직접 읽은 줄이다. (작업 7, 9)
4. **커밋하지 않은 파일과 새 파일이 있는 작업 폴더.** 내용 해시로 판단하므로 두 번째 점검의 작업이 0개다. (작업 3, 10)
5. **장부가 없거나, 깨졌거나, 다른 언어로 쓰인 홈에서 대시보드를 엶.** 다른 화면은 그대로 동작하고 `Health`는 이유를 보여 준다. (작업 13)

---

### Task 1: 공용 함수를 `health_base.py`로 옮기기

**Files:**
- Create: `scripts/health_base.py`
- Modify: `scripts/health.py`
- Test: `scripts/test_health.py` (기존 테스트가 그대로 통과하는지만 본다)

**Interfaces:**
- Produces: `health_base.HealthError`, `ResultError(what, detail="")`, `git(top, *args, stdin=None) -> str`, `file_hash(path) -> str | None`, `repo_path(top, printed) -> str | None`, `listed_files(top) -> list[str]`(추적되는 파일과 새 파일, 상대 경로), `read_lines(top, path) -> list[str]`, `write_atomic(path, text)`.

- [ ] **Step 1:** 위 이름들을 `health.py`에서 `health_base.py`로 옮기고, `health.py`는 `from health_base import ...`로 다시 내놓는다. `write_atomic`은 `store_section`의 임시 파일 쓰기를 뽑아 만든다(기존 파일의 권한을 유지하고, 없으면 `0o644`).
- [ ] **Step 2:** `python3 -m unittest discover -s scripts -p 'test_health.py'` 실행. Expected: 159개 모두 통과. `health.HealthError is health_base.HealthError`여야 기존 테스트의 `except`가 맞는다.
- [ ] **Step 3:** Commit: `refactor(the-factory): move shared health helpers to health_base`

---

### Task 2: 장부 형식 2

**Files:**
- Modify: `scripts/health.py` (`COLUMNS`, `Section`, `parse_item`, `load_section`, `render_section`, `STR`), `scripts/health_base.py` (`is_scratch`)
- Test: `scripts/test_health.py` (`class Ledger`)

**Interfaces:**
- Produces:
  - `COLUMNS["open"] = ("id", "severity", "title", "location", "kind", "source", "since", "checks")`. `COLUMNS["ignored"]`는 `("id", "location", "kind", "source", "reason")`.
  - 열린 항목 dict: `id, severity, title, path, function, kind, source, since, checks(int), problem, fix, evidence, evidence_total, rerun`. `evidence`는 `[{"path", "line"(int), "code", "note"}]`, `rerun`은 전체를 다시 뽑는 명령이거나 `""`.
  - `Section`에 `status: str = ""`(검토 상태 줄의 값)를 더하고 `unread`, `unread_more`를 없앤다.
  - `load_section(home, name) -> Section`, `render_section(home, name, section, lang) -> str`, `store_section(...)`의 시그니처는 그대로.
  - `ledger_path(home)`는 `home`이 `--dir` 폴더일 때 `<dir>/HEALTH.md`를 돌려준다. 구분은 `health_base.is_scratch(home)`(폴더에 `.the-factory`가 없으면 참)로 한다.

장부의 한 부분은 설계 문서의 "HEALTH.md" 형식 그대로다. 상세 블록의 낱말은 `STR`에 둔다: `en`은 `Item details`, `Problem:`, `Fix:`, `Evidence:`, `Evidence: {n} places, first {m}:`, `Rerun:`, `Coverage: everything read`, `Coverage: {n} files not read`. `ko`는 `항목 상세`, `문제:`, `고칠 방향:`, `근거:`, `근거: {n}곳 중 {m}곳:`, `다시 뽑기:`, `검토 상태: 전체를 읽음`, `검토 상태: 못 읽은 파일 {n}개`. 근거 한 줄은 `` - `<path>:<line>` `<code>` ``, 메모는 그 아래 `  - <note>`다. 코드 안의 백틱은 `'`로 바꿔 쓴다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_round_trip_with_details(self):
    one = item(title="Expired tokens are accepted", source="review", checks=2, problem="`verify` skips exp.",
               fix="Remove the option.", rerun="", evidence_total=2,
               evidence=[{"path": "a.py", "line": 1, "code": "x = 1", "note": "never read"},
                         {"path": "a.py", "line": 1, "code": "x = 1", "note": ""}])
    section = health.Section(commit="abc1234", date="2026-12-29", cost="$1.20", status="", open=[one])
    health.store_section(self.home, "api", section, "ko")
    self.assertEqual(health.load_section(self.home, "api").open, [one])

def test_1_6_ledger_is_migrated(self):
    self.put(self.ledger, OLD_LEDGER)  # 1.6.0이 쓴 부분: 표 여섯 열, "아직 못 읽은 범위"에 두 줄
    got = health.load_section(self.home, "api")
    self.assertEqual([(i["title"], i["problem"], i["source"], i["checks"]) for i in got.open],
                     [("빈 입력이면 죽음", "빈 입력이면 죽음", "review", 1)])
    health.store_section(self.home, "api", got, "ko")
    self.assertNotIn("못 읽은 범위", self.read(self.ledger))

def test_broken_detail_block_stops(self):
    self.put(self.ledger, GOOD_LEDGER.replace("문제: ", "문 제: "))
    with self.assertRaisesRegex(health.HealthError, r"HEALTH\.md:\d+"):
        health.load_section(self.home, "api")
```

더 쓸 테스트: 메모 없는 근거가 메모 줄 없이 쓰임 / `evidence_total`이 근거 수보다 크면 `근거: 43곳 중 3곳:` 줄이 쓰이고 다시 읽힘 / `rerun`이 있으면 그 줄이 쓰이고 다시 읽힘 / 경로가 `-`인 항목(`lint`, `cycle`)이 읽히고 쓰임 / 영어 장부를 `ko`로 저장하면 제목이 한국어가 됨 / 열린 항목이 11개여도 모두 남음 / 표에는 있고 상세 블록이 없는 항목은 `problem=""`, `evidence=[]`로 읽힘 / 상세 블록만 있고 표에 없는 ID는 줄 번호와 함께 멈춤.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health.Ledger -v`. Expected: 새 테스트가 `KeyError: 'title'` 등으로 실패.
- [ ] **Step 3:** 구현한다. 1.6.0 표(여섯 열)를 만나면 `title = problem = scenario`, `source = "review"`, `checks = 1`, 근거 없음으로 읽는다. `아직 못 읽은 범위`와 그 영어 제목 아래의 줄은 읽고 버린다. `MAX_OPEN`, `MAX_UNREAD`, `parse_range`, `show_range`를 지운다. 같은 항목인지 판단하는 `item_key(item)`은 `review` 항목이면 `(path, function, kind)`, 그 밖이면 `(source, path, function)`이다.
- [ ] **Step 4:** 같은 명령. Expected: `Ledger` 전부 통과. 다른 클래스의 실패는 이후 작업에서 고치므로, 이 작업에서는 `unread`를 쓰던 테스트를 지우고 `scan`·`save` 테스트는 `@unittest.skip("rewritten in task 10")`으로 표시한다.
- [ ] **Step 5:** Commit: `feat(the-factory): ledger format with item details`

---

### Task 3: 지도

**Files:**
- Create: `scripts/health_map.py`, `scripts/test_health_map.py`

**Interfaces:**
- Consumes: `health_base.git`, `listed_files`, `file_hash`, `HealthError`.
- Produces:
  - `@dataclass Map`: `commit, date, purpose: list[str], entries: list[dict]`(`where`, `what`), `areas: list[dict]`(`name, paths: list[str], role, needs: list[str], note`), `settings: list[dict]`(`paths`, `what`), `excluded: list[dict]`(`paths`, `why`), `fixes: list[str]`.
  - `parse_map(text) -> Map`: 읽을 수 없으면 `HealthError("map.md:<줄>: ...")`.
  - `render_map(name, m, lang) -> str`: 설계 문서의 "지도 형식" 그대로. 제목은 `lang`을 따르고 `parse_map`은 두 언어를 모두 받는다.
  - `candidates(top) -> list[str]`: `listed_files`에서 이미지, 폰트, 잠금 파일, `node_modules`, `.the-factory/`, `linguist-generated` 파일을 뺀 것. 기존 `SKIPPED_*` 상수와 `is_code`의 `.gitattributes` 처리를 여기로 옮기되, `.md` 등 문서 확장자와 `fixtures`, `mock` 폴더는 더 이상 빼지 않는다(지도가 정한다).
  - `matches(pattern, path) -> bool`: `*`는 `/`를 넘지 않고 `**`는 넘는다. `/`로 끝나거나 와일드카드 없는 폴더 이름은 `<이름>/**`와 같다.
  - `assign(m, paths) -> dict[str, tuple[str, str]]`: 값은 `("area", <이름>)`, `("settings", "")`, `("excluded", "")`. 영역, 설정, 보지 않는 것의 순서로 위에서부터 먼저 맞는 줄. 안 맞는 경로는 빠진다.
  - `problems(m, paths) -> list[str]`: 어디에도 안 맞는 파일, 맞는 파일이 없는 영역·설정 줄, 잘못된 역할, 없는 영역을 가리키는 `needs`, 영역 40개 초과, 같은 영역 이름.
  - `stale(m, paths, top, setting_hashes) -> list[str]`: 낡은 이유들. 빈 목록이면 낡지 않았다. 셋: 어디에도 안 맞는 파일 / 설정 파일의 해시가 `setting_hashes`와 다름 / 맞는 파일이 없는 영역·설정 줄.
  - `setting_hashes(m, paths, top) -> dict[str, str]`.
  - `folder_summary(top, paths, depth=2) -> list[dict]`: `folder, files, bytes`(확장자별 바이트 dict).
  - `merge_update(old: Map, new: Map, touched: set[str]) -> Map`: 갱신 때 `touched`(이름이나 경로 칸의 글자)에 든 줄만 `new`에서 가져오고 나머지는 `old`의 줄을 글자 그대로 둔다. `fixes`는 비운다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
MAP = """# api
기준: 커밋 abc1234, 2026-12-29

## 하는 일
주문을 받는다.

## 진입점
| 위치 | 무엇 |
| --- | --- |
| app/main.py:1 | HTTP 서버 |

## 영역
| 영역 | 경로 | 역할 | 기대는 영역 | 메모 |
| --- | --- | --- | --- | --- |
| routes | app/routes/** | entry | core | |
| core | app/**, lib/*.py | core | | |

## 프로젝트 설정
| 경로 | 무엇을 정하나 |
| --- | --- |
| pyproject.toml | 의존성과 ruff |

## 보지 않는 것
| 경로 | 이유 |
| --- | --- |
| docs/** | 생성된 문서 |

## 고칠 것
"""

def test_first_matching_row_wins(self):
    m = health_map.parse_map(MAP)
    got = health_map.assign(m, ["app/routes/a.py", "app/b.py", "lib/x.py", "lib/sub/y.py", "pyproject.toml", "docs/i.md"])
    self.assertEqual(got, {"app/routes/a.py": ("area", "routes"), "app/b.py": ("area", "core"),
                           "lib/x.py": ("area", "core"), "pyproject.toml": ("settings", ""),
                           "docs/i.md": ("excluded", "")})

def test_unmatched_file_and_empty_row_are_problems(self):
    m = health_map.parse_map(MAP)
    # lib/sub/y.py는 어느 줄에도 안 맞고, routes 줄은 맞는 파일이 없다. "보지 않는 것"의 빈 줄은 문제가 아니다.
    self.assertEqual(len(health_map.problems(m, ["app/b.py", "lib/sub/y.py", "pyproject.toml"])), 2)
```

더 쓸 테스트: `render_map(parse_map(MAP))`이 `MAP`과 같음 / 영어 제목의 지도가 읽힘 / 역할이 `main`이면 줄 번호와 함께 `HealthError` / 영역 41개는 문제 / `stale`의 세 경우와 셋 다 아닌 경우 / 커밋 안 된 `pyproject.toml`의 내용이 `setting_hashes`와 같으면 낡지 않음 / `merge_update`가 `touched`에 없는 줄의 메모를 글자 그대로 둠 / `candidates`가 `logo.png`, `package-lock.json`, `node_modules/x.js`, `linguist-generated` 파일을 빼고 `docs/a.md`와 `tests/fixtures/x.json`은 남김 / `matches("lib/*.py", "lib/sub/y.py")`는 거짓, `matches("app", "app/x/y.py")`는 참.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_map -v`. Expected: `ModuleNotFoundError: health_map`.
- [ ] **Step 3:** 구현한다. 표는 `health.pipe_rows`와 같은 방식으로 읽되, 그 함수를 `health_base.pipe_rows`로 옮겨 쓴다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): project map for check-health`

---

### Task 4: 묶음 나누기

**Files:**
- Create: `scripts/health_units.py`, `scripts/test_health_units.py`

**Interfaces:**
- Consumes: `health_map.Map`, `health_map.assign`.
- Produces:
  - `SETTINGS_UNIT = "settings"`
  - `split(m, sizes: dict[str, int], previous: dict[str, str]) -> dict[str, str]`: 파일 → 묶음 이름. `sizes`는 영역이나 설정에 속한 파일의 바이트 수, `previous`는 지난 점검의 대응이다.
  - `unit_roles(m, mapping) -> dict[str, str]`: 묶음 → 역할. 설정 묶음의 역할은 `"settings"`.
  - `regrouped(previous, mapping) -> set[str]`: 파일 구성이 다시 나뉜 묶음 이름들(검토 안 된 것으로 돌아갈 묶음).

규칙(설계 "묶음 나누기"): 역할이 `test`인 영역은 묶음이 없다. 영역이 `UNIT_BYTES` 이하면 묶음 하나, 넘으면 하위 폴더로, 그래도 넘으면 한 단계 더, 폴더 하나가 넘으면 파일 이름순으로 자른다. `UNIT_BYTES / 4`보다 작은 영역은 같은 역할이고 지도에서 바로 이웃한 영역과 합이 `UNIT_BYTES` 이하일 때 합친다. 파일 하나가 `UNIT_BYTES`를 넘으면 그 파일만으로 한 묶음이다. 이름은 영역 이름을 `[a-z0-9-]`로 바꾼 것이고, 나뉘면 `-2`, `-3`을 붙이고, 합쳐지면 첫 영역의 이름을 쓴다. `previous`에 있는 파일은 그 묶음에 남는다. 새 파일은 같은 폴더의 파일이 가장 많이 든 묶음에, 그런 묶음이 없으면 자기 영역의 마지막 묶음에 들어간다. 묶음이 `UNIT_BYTES * 2`를 넘으면 그 묶음만 다시 나눈다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_big_area_is_split_by_folder(self):
    sizes = {"app/a/%d.py" % i: 60_000 for i in range(2)} | {"app/b/%d.py" % i: 60_000 for i in range(2)}
    got = health_units.split(one_area("core", "app/**", "core"), sizes, {})
    self.assertEqual(sorted(set(got.values())), ["core", "core-2"])
    self.assertEqual({got["app/a/0.py"], got["app/a/1.py"]}, {"core"})

def test_mapping_is_kept_and_new_file_joins_its_folder(self):
    first = health_units.split(m, sizes, {})
    again = health_units.split(m, sizes | {"app/a/new.py": 10}, first)
    self.assertEqual({k: again[k] for k in first}, first)
    self.assertEqual(again["app/a/new.py"], first["app/a/0.py"])

def test_only_the_doubled_unit_is_resplit(self):
    grown = sizes | {"app/a/big%d.py" % i: 100_000 for i in range(3)}
    again = health_units.split(m, grown, first)
    self.assertEqual(health_units.regrouped(first, again), {"core"})
```

더 쓸 테스트: 작은 이웃 영역 둘이 합쳐짐 / 역할이 다르면 합쳐지지 않음 / `test` 영역과 "보지 않는 것"의 파일은 결과에 없음 / 설정 파일은 모두 `settings` 묶음 / 200KB 파일 하나는 혼자 한 묶음 / 같은 입력에 두 번 부르면 결과가 같음(dict 순서에 기대지 않음).

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_units -v`. Expected: `ModuleNotFoundError`.
- [ ] **Step 3:** 구현한다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): split a mapped repository into review units`

---

### Task 5: import와 단계

**Files:**
- Modify: `scripts/health_units.py`, `scripts/test_health_units.py`

**Interfaces:**
- Produces:
  - `file_edges(top, paths) -> list[dict]`: `src, dst, line, code`. `dst`는 `paths` 안의 파일이다. 저장소 밖을 가리키는 import는 없다.
  - `readable(path) -> bool`: import를 읽을 수 있는 확장자인지(`.py`, `.kt`, `.kts`, `.java`, JS/TS 확장자).
  - `unit_edges(m, mapping, edges) -> dict[str, set[str]]`: 묶음 → 기대는 묶음들. 자기 자신은 없다.
  - `levels(needs: dict[str, set[str]]) -> dict[str, int]`: 서로 물고 도는 묶음들은 같은 단계다.
  - `rings(needs) -> list[set[str]]`: 둘 이상이 서로 물고 도는 무리들.

규칙(설계 "의존 관계"): Python은 `ast`의 `Import`, `ImportFrom`(상대 import 포함)을 모듈 경로로 바꿔 `a/b.py`나 `a/b/__init__.py`를 찾는다. 저장소 최상위와, `paths`에 든 `__init__.py` 없는 최상위 폴더(`src/` 등)의 바로 아래를 뿌리로 본다. Kotlin과 Java는 파일의 `package`와 최상위 선언 이름(`class|interface|object|enum class|fun|val|typealias`)으로 "완전한 이름 → 파일" 표를 만들고 `import a.b.C`와 `import a.b.*`를 그 표에서 찾는다. JS/TS는 `import ... from "./x"`, `export ... from "./x"`, `require("./x")`의 상대 경로만 보고 확장자와 `/index`를 붙여 찾는다. 문법 오류가 있는 Python 파일은 import가 없는 것으로 본다. 읽을 수 없는 언어의 파일만 든 영역은 지도의 "기대는 영역"을 그 영역의 모든 묶음에 적용한다. 모든 묶음은 `settings` 묶음에 기댄다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_python_relative_and_absolute(self):
    self.write({"app/__init__.py": "", "app/a.py": "from . import b\nimport lib.x\n", "app/b.py": "", "lib/x.py": ""})
    got = {(e["src"], e["dst"], e["line"]) for e in health_units.file_edges(self.repo, self.files())}
    self.assertEqual(got, {("app/a.py", "app/b.py", 1), ("app/a.py", "lib/x.py", 2)})

def test_kotlin_import_by_package(self):
    self.write({"src/main/kotlin/a/Svc.kt": "package shop.a\nimport shop.b.Repo\nclass Svc\n",
                "src/main/kotlin/b/Repo.kt": "package shop.b\nclass Repo\n"})
    got = [(e["src"], e["dst"]) for e in health_units.file_edges(self.repo, self.files())]
    self.assertEqual(got, [("src/main/kotlin/a/Svc.kt", "src/main/kotlin/b/Repo.kt")])

def test_ring_shares_a_level(self):
    needs = {"a": {"b"}, "b": {"a"}, "c": {"a"}, "settings": set()}
    self.assertEqual(health_units.levels(needs), {"settings": 0, "a": 0, "b": 0, "c": 1})
    self.assertEqual(health_units.rings(needs), [{"a", "b"}])
```

`levels`에서 `settings`에 기대는 것은 단계를 올리지 않는다(모두가 기대므로 `settings`는 0단계이고 그것만 기대는 묶음도 0단계다). `next`는 `settings`의 첫 읽기가 끝나야 다른 묶음을 내놓는다.

더 쓸 테스트: `require("./x")`와 `from "./dir"`(→ `dir/index.ts`) / 패키지 이름이 `"react"`인 import는 없음 / 문법 오류 Python 파일은 빈 목록 / Go 파일만 든 영역이 지도의 "기대는 영역"으로 묶음 관계를 얻음 / `unit_edges`에 자기 자신이 없음 / `file_edges`의 `code`가 그 줄의 글자(앞뒤 공백 뺌)임.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_units -v`. Expected: 새 테스트가 `AttributeError`로 실패.
- [ ] **Step 3:** 구현한다. 강하게 이어진 무리는 Tarjan 알고리즘으로 구한다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): import graph and review order for units`

---

### Task 6: 스크립트가 계산하는 검사

**Files:**
- Create: `scripts/health_checks.py`, `scripts/test_health_checks.py`
- Modify: `scripts/health.py` (`complexity`와 ruff `C901` 호출 삭제)

**Interfaces:**
- Consumes: `health.run_lint`의 결과 dict(`hits`, `commands`), `health_units.file_edges`의 결과, `health_map.assign`의 결과.
- Produces (모두 장부 항목 dict에서 `id`, `since`, `checks`를 뺀 것을 돌려준다. `severity="P2"`, `kind="maintenance"`):
  - `lint_items(top, lint) -> tuple[list[dict], int]`: 두 번째 값은 10개를 넘어 항목이 되지 못한 규칙 수.
  - `cycle_items(m, assignment, edges) -> list[dict]`
  - `long_function_items(top, paths, churn: dict[str, int]) -> list[dict]`
  - `not_checked(m, assignment, paths) -> list[str]`: "검사 안 한 것"에 적을 줄(import를 읽지 못한 영역, 함수 길이를 세지 않은 언어).
  - `branches(node: ast.AST) -> int`

항목의 칸:

| 검사 | `source` | `path` | `function` | `title` (en) | `evidence` | `rerun` |
| --- | --- | --- | --- | --- | --- | --- |
| 린트 | `lint` | `-` | 규칙 이름 | `<규칙> · <n> places` | 처음 세 곳, `evidence_total = n` | `lint["commands"]`의 첫 명령 |
| 순환 | `cycle` | `-` | 영역 이름들을 정렬해 ` <-> `로 이음 | `<a> and <b> import each other` (셋 이상이면 `<n> areas import each other in a ring`) | 방향마다 import 한 줄, 여섯 줄까지. 메모는 `<src 영역> imports <dst 영역>` | `""` |
| 긴 함수 | `complexity` | 파일 | 함수 이름(`Class.method`) | `` `<함수>()` is <n> lines with <b> branches `` | 함수의 첫 줄 하나, 메모는 `lines <시작>-<끝>` | `""` |

`problem`과 `fix`의 글은 `STR[lang]`에 둔다. 긴 함수의 파일이 `churn`에서 3 이상이면 `problem` 끝에 "최근 30일 커밋 N개에서 바뀜"을 붙인다. 규칙 이름이 `-`인 위반은 한 항목(`function="-"`)으로 모은다. 결과는 `(source, path, function)`으로 정렬해 돌려준다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_one_item_per_rule_with_three_places(self):
    hits = [health.lint_hit("a.py", n, "F401", "unused") for n in range(1, 6)] + [health.lint_hit("a.py", 9, "E711", "x")]
    items, more = health_checks.lint_items(self.repo, {"hits": hits, "commands": ["ruff check ."]})
    self.assertEqual([(i["function"], i["evidence_total"], len(i["evidence"]), i["rerun"]) for i in items],
                     [("E711", 1, 1, "ruff check ."), ("F401", 5, 3, "ruff check .")])
    self.assertEqual(more, 0)

def test_length_and_branch_limits(self):
    self.write({"a.py": fn("ok", lines=80) + fn("long", lines=81) + fn("branchy", ifs=16) + fn("fine", ifs=15)})
    got = [i["function"] for i in health_checks.long_function_items(self.repo, ["a.py"], {})]
    self.assertEqual(got, ["branchy", "long"])

def test_two_areas_in_a_ring(self):
    edges = [edge("billing/i.py", "orders/m.py", 4), edge("orders/s.py", "billing/t.py", 9), edge("billing/i.py", "billing/t.py", 5)]
    (one,) = health_checks.cycle_items(m, assignment, edges)
    self.assertEqual((one["function"], len(one["evidence"])), ("billing <-> orders", 2))
```

더 쓸 테스트: 규칙 12개면 위반이 많은 10개만 항목이고 `more == 2` / `hits`가 비고 출력 끝만 있으면 항목 없음 / 세 영역이 고리를 이루면 항목 하나 / 한 영역 안의 순환은 항목 없음 / `and`/`or`, 조건식, 내포의 `if`, `except`, `case`가 각각 1로 세어짐 / 중첩 함수는 바깥 함수의 줄 수에 들고 자기 항목도 가질 수 있음 / `churn`이 3이면 `problem`에 횟수가 들고 2면 없음 / `.kt` 파일만 있는 저장소에서 `not_checked`가 한 줄을 냄 / 같은 입력으로 두 번 부른 결과가 같음.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_checks -v`. Expected: `ModuleNotFoundError`.
- [ ] **Step 3:** 구현한다. `health.py`의 `complexity()`를 지우고, 그것을 쓰던 곳은 작업 10에서 `long_function_items`로 바꾼다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): deterministic health checks for lint rules, import rings and long functions`

---

### Task 7: 실행 상태와 작업 파일 읽기

**Files:**
- Create: `scripts/health_run.py`, `scripts/test_health_run.py`

**Interfaces:**
- Produces:
  - `load_state(folder) -> dict`, `store_state(folder, state)`: `<folder>/state.json`. 없으면 아래 모양의 빈 상태.
  - 상태의 모양:

    ```python
    {"version": 1, "map_commit": "", "setting_hashes": {}, "map_fixes": [],
     "files": {"<path>": {"unit": "<unit>", "hash": "<읽었을 때의 해시 또는 ''>"}},
     "units": {"<unit>": {"role": "", "needs": [], "level": 0, "reads": 0, "continued": 0,
                          "pending": ["<아직 못 읽은 path>"], "summary_key": "", "failed": False}},
     "tasks": {"<id>": {"kind": "map|unit|verify|link", "unit": "", "read": 1, "status": "out|done|failed",
                        "files": [], "candidates": [], "why": ""}},
     "candidates": {"<id>": {...지적 dict..., "task": "<id>", "verdict": "open|confirmed|refuted"}},
     "answers": {"<H id>": {"answer": "still|resolved|unchecked", "evidence": "", "verdict": "open|confirmed|refuted"}},
     "refuted": [["<path>", "<function>", "<kind>", "<file hash>"]],
     "evidence_files": {"<H id>": ["<path>"]},
     "suggestions": [], "costs": {"map": 0.0, "unit": 0.0, "verify": 0.0, "link": 0.0}, "first": True}
    ```
  - `parse_unit(text, top) -> dict`: `status, summary(provides, expects, uses), answers, findings, suggestions, map, not_read`
  - `parse_verify(text) -> dict[str, dict]`: 후보 id → `verdict, severity, evidence`
  - `parse_link(text, top) -> dict`: `answers, findings, not_read`
  - `parse_map_work(text) -> health_map.Map`
  - `summary_text(summary) -> str`(요약 파일의 글), `summary_key(summary) -> str`(`Provides`와 `Expects`의 줄에서 ` @ <경로:줄>`을 뺀 글의 해시)
  - 형식이 틀리면 `ResultError(<STR 키>, <문제의 글>)`.

작업 파일의 형식(에이전트 정의에도 이 글자 그대로 들어간다):

```
STATUS: DONE
## Summary
### Provides
- `Store.load`: reads a record, returns None when missing @ src/store.py:30
### Expects
- `Store.load`: the caller passes an absolute path
### Uses
- `core` `parse_row` @ src/store.py:44
## Open items
| id | answer | evidence |
| --- | --- | --- |
| H3 | resolved | `load` returns early on an empty file (src/store.py:41) |
## Findings
### F1
severity: P1
file: src/store.py
function: Store.load
kind: bug
title: A name with a pipe returns the wrong record
scenario: A name with a `|` in it is split in two, so the wrong record is returned
fix: Split on the first separator only
evidence:
- src/store.py:52
  - splits on every separator
- src/api.py:17
## Suggestions
| file | function | suggestion |
| --- | --- | --- |
## Map
- tools/gen.py is generated by `make gen`; it belongs under what is not looked at
## Not read
- src/big.py
```

`verify`의 작업 파일:

```
STATUS: DONE
## Verdicts
| candidate | verdict | severity | evidence |
| --- | --- | --- | --- |
| F1 | confirmed | P1 | src/store.py:52 splits with no limit |
| H3 | refuted | - | the early return is only on the empty-file path (src/store.py:41) |
```

`link`의 작업 파일은 `unit`의 것에서 `Summary`, `Suggestions`, `Map`이 없는 것이다. 두 번째와 세 번째 읽기의 `unit` 작업 파일에는 `Summary`와 `Open items`가 없다. `map`의 작업 파일은 `STATUS:` 줄 뒤에 영어 제목의 지도 전체다.

읽기 규칙: `STATUS`는 `DONE` 또는 `PARTIAL`. 지적의 `file`과 근거의 `<path>:<line>`은 저장소 안에 실제로 있는 파일과 줄이어야 한다(`repo_path`와 줄 수로 확인). 근거의 코드는 작업 파일에서 받지 않고 스크립트가 그 줄을 읽어 채운다. `severity`, `kind`, `answer`, `verdict`는 허용된 값이어야 한다. `title`은 한 줄이고 비어 있지 않다. `scenario`가 비면 그 지적은 틀린 형식이다. 근거가 없는 지적은 틀린 형식이다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_unit_file(self):
    got = health_run.parse_unit(UNIT_FILE, self.repo)  # 위 예시, 저장소에 src/store.py(60줄)와 src/api.py(20줄)
    self.assertEqual(got["findings"][0]["evidence"],
                     [{"path": "src/store.py", "line": 52, "code": self.line("src/store.py", 52), "note": "splits on every separator"},
                      {"path": "src/api.py", "line": 17, "code": self.line("src/api.py", 17), "note": ""}])
    self.assertEqual(got["answers"], {"H3": ("resolved", "`load` returns early on an empty file (src/store.py:41)")})
    self.assertEqual(got["not_read"], ["src/big.py"])

def test_missing_line_is_refused(self):
    with self.assertRaises(health_base.ResultError) as e:
        health_run.parse_unit(UNIT_FILE.replace("src/store.py:52", "src/store.py:999"), self.repo)
    self.assertEqual(e.exception.detail, "src/store.py:999")

def test_summary_key_ignores_line_numbers(self):
    a = health_run.parse_unit(UNIT_FILE, self.repo)["summary"]
    b = health_run.parse_unit(UNIT_FILE.replace("@ src/store.py:30", "@ src/store.py:31"), self.repo)["summary"]
    self.assertEqual(health_run.summary_key(a), health_run.summary_key(b))
```

더 쓸 테스트: `Uses`만 바뀐 요약의 `summary_key`는 같음 / `Provides`의 글이 바뀌면 다름 / `scenario`가 빈 지적은 `ResultError` / 근거 없는 지적은 `ResultError` / `verify` 표에서 `verdict`가 `maybe`면 `ResultError` / `STATUS` 줄이 없으면 `ResultError` / `store_state` 뒤 `load_state`가 같은 dict / `state.json`이 JSON이 아니면 `HealthError`에 경로가 들어감 / 두 번째 읽기의 작업 파일(요약 없음)이 `parse_unit(text, top, first=False)`로 읽힘.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_run -v`. Expected: `ModuleNotFoundError`.
- [ ] **Step 3:** 구현한다. 표 읽기는 `health.py`의 `result_parts`, `result_rows`를 `health_run.py`로 옮겨 쓴다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): check state and work file formats for the four task kinds`

---

### Task 8: `next` — 할 수 있는 작업과 브리프

**Files:**
- Modify: `scripts/health_run.py`, `scripts/test_health_run.py`

**Interfaces:**
- Consumes: 작업 3~7의 모든 것.
- Produces:
  - `@dataclass Ctx`: `top, name, lang, folder`(`health/<repo>`), `work`(`work/health-<repo>`), `state, map: Map | None, section: Section, head, checks`(도구 검사 결과 dict: `lint`, `long`, `edges`), `stale: list[str]`.
  - `next_tasks(ctx) -> list[dict]`: 각 `id, kind, unit, brief`(브리프 파일 경로), `work`(작업 파일 경로), `prompt`. 상태의 `tasks`에 `status="out"`으로 적고 브리프 파일을 쓴다. 이미 `out`인 작업이 있으면 그것들을 그대로 다시 돌려준다(끊긴 뒤 이어 하기).
  - `plan(ctx) -> dict`: `units`(검토할 묶음 수), `reads`(예상 읽기 수), `cost_low`, `cost_high`, `first`(한 번도 검토된 묶음이 없으면 참).
  - `brief_text(ctx, task) -> str`
  - 작업 id: `map-<n>`, `unit-<unit>-r<읽기>`(이어 읽기는 `unit-<unit>-r1c<n>`), `verify-<unit>-r<읽기>`, `link-<unit>-<n>`. 파일 이름은 `<id>.md`와 `<id>.brief.md`.
  - `prompt`는 `Read your brief at <brief> and carry it out. Work file: <work>`.

순서(설계 "흐름"의 표): ① 지도가 없거나 `ctx.stale`이 있으면 `map` 하나만 낸다. ② 그 밖에는 `verify`와 `link`를 먼저, 이어서 `unit`을 `BATCH`개까지 낸다. `unit`은 기대는 묶음들의 첫 읽기가 끝났거나 실패했거나 같은 고리에 있을 때 나온다. 한꺼번에 나올 수 있는 것이 남은 자리보다 많으면 역할이 `entry`, `core`, `adapter`, `support`, `settings`인 순서, 그다음 이름순이다. ③ 낼 것이 없고 `out`도 없는데 `map_fixes`가 있고 이번 점검에서 끝의 지도 갱신을 아직 안 했으면 `map` 갱신 작업 하나를 낸다. ④ 그것도 없으면 빈 목록(끝).

묶음에 검토가 필요한 때: 그 묶음의 파일 중 `hash`가 지금 내용과 다른 것이 있다. 읽기 횟수: 역할이 `entry`, `core`, `adapter`면 2번, 두 번째 읽기에서 `confirmed`가 된 새 지적이 있으면 3번. `support`와 `settings`는 1번.

`unit` 브리프에 드는 것(설계 "unit 작업"): 지도의 "하는 일"과 진입점, 읽을 파일 목록, 기대는 묶음들의 요약 파일 경로(`<folder>/units/<unit>.md`), 이 묶음 파일의 린트 위반(규칙별 건수와 세 곳)과 긴 함수, 이 묶음의 열린 항목과 무시한 항목(첫 읽기만), 이전 요약(다시 검토할 때)과 바뀐 파일 목록, 작업 파일 경로와 형식의 이름(`first read` / `later read`). `verify` 브리프: 후보마다 id, 위치, 제목, 상황, 근거 줄. 추론은 넣지 않는다. `link` 브리프: 바뀐 요약 줄(또는 바뀐 근거 파일), 기대는 묶음의 파일 목록, 그 묶음의 열린 항목. `map` 브리프: 처음이면 `folder_summary`, 갱신이면 현재 지도와 안 맞는 경로·바뀐 설정 파일·`고칠 것`.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_map_comes_first_and_alone(self):
    ctx = self.ctx(map=None)
    self.assertEqual([t["kind"] for t in health_run.next_tasks(ctx)], ["map"])

def test_unit_waits_for_what_it_needs(self):
    ctx = self.ctx(units={"core": [], "routes": ["core"]})       # routes가 core에 기댄다
    self.assertEqual([t["id"] for t in health_run.next_tasks(ctx)], ["unit-settings-r1"])
    self.finish(ctx, "unit-settings-r1")
    self.assertEqual([t["id"] for t in health_run.next_tasks(ctx)], ["unit-core-r1"])
    self.finish(ctx, "unit-core-r1")
    self.assertEqual(sorted(t["id"] for t in health_run.next_tasks(ctx)), ["unit-core-r2", "unit-routes-r1"])

def test_unchanged_repository_has_nothing_to_do(self):
    ctx = self.reviewed_ctx()   # 모든 파일의 hash가 지금 내용과 같고 지도가 낡지 않음
    self.assertEqual(health_run.next_tasks(ctx), [])
    self.assertEqual(os.listdir(ctx.work), [])
```

`self.finish`는 테스트 도우미로, 그 작업을 `done`으로 하고 그 묶음의 파일 해시를 적는다(작업 9의 `take`가 생기면 그것으로 바꾼다).

더 쓸 테스트: 한 번에 6개까지만 나옴 / 7개가 준비됐을 때 `entry`가 `support`보다 먼저 / `out`인 작업이 있으면 같은 목록이 다시 나오고 새 작업이 섞이지 않음 / 같은 고리의 두 묶음이 함께 나옴 / 실패한 묶음에 기대는 묶음이 나옴 / `support` 묶음은 `r2`가 없음 / `plan`의 `first`가 첫 점검에서 참, 다음부터 거짓 / 브리프에 기대는 묶음의 요약 경로가 있고 무시한 항목이 있음 / 두 번째 읽기의 브리프에 열린 항목과 앞선 읽기의 지적이 없음 / `verify` 브리프에 `scenario`는 있고 `fix`는 없음.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_run -v`. Expected: 새 테스트가 `AttributeError`로 실패.
- [ ] **Step 3:** 구현한다. 예상 비용은 `reads × (0.3, 0.8)`달러로 낸다(상수 `COST_PER_READ`).
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): next tasks and briefs for the check loop`

---

### Task 9: `take` — 작업 결과 반영

**Files:**
- Modify: `scripts/health_run.py`, `scripts/test_health_run.py`

**Interfaces:**
- Produces:
  - `take(ctx, task_id, cost: float | None) -> None`: 작업 파일을 읽어 상태에 반영하고 저장한다. 형식이 틀리면 `ResultError`를 올리고 상태를 바꾸지 않는다.
  - `give_up(ctx, task_id) -> None`: 그 작업을 `failed`로 적는다.
  - `covered(ctx) -> dict`: `units_done, units_total, units_twice, files_unread: list[str], refuted: int, failed: list[str]`.

반영 규칙:

- **`map`:** `parse_map_work` → `problems`가 있으면 `ResultError("bad_map", <첫 문제>)`. 통과하면 `<folder>/map.md`를 쓰고(갱신이면 `merge_update`), `setting_hashes`를 적고, `split`을 다시 불러 `files`의 대응을 고친다. `regrouped`에 든 묶음과 새 묶음은 `reads = 0`, 파일 `hash = ""`가 된다. `map_fixes`를 비운다. 끝의 갱신에서 온 `Map` 줄은 보고서용으로만 두고 `map_fixes`에 넣지 않는다.
- **`unit` 첫 읽기:** `not_read`에 없는 파일에 지금의 해시를 적는다. 요약을 `<folder>/units/<unit>.md`에 쓰고 `summary_key`를 적는다. `answers`를 상태에 넣는다(`resolved`는 `verdict="open"`, 그 밖은 `confirmed`). 지적은 후보가 된다. `Suggestions`는 묶음마다 3개까지 모은다. `Map` 줄은 `map_fixes`에 더한다. `not_read`가 남으면 `pending`에 적고, `continued < MAX_CONTINUE`이면 다음 `next`가 이어 읽기를 낸다. 이어 읽기의 요약은 앞의 요약에 더해진다(같은 이름의 줄은 새것이 이긴다).
- **`unit` 뒤의 읽기:** 지적만 후보가 된다. 이미 `confirmed`인 후보나 열린 항목과 `(path, function, kind)`가 같은 것, `refuted` 목록에 `(path, function, kind, 지금의 파일 해시)`가 있는 것은 버린다.
- **후보가 생기면** 그 읽기의 `verify` 작업이 다음 `next`에 나온다. `resolved` 답이 있으면 그것도 같은 `verify`에 실린다. 후보도 `resolved`도 없으면 `verify`는 없다.
- **`verify`:** 후보마다 `confirmed`면 `severity`를 확인한 쪽의 것으로 바꾸고, `refuted`면 `refuted` 목록에 넣는다. `resolved` 답이 `refuted`되면 그 항목의 답은 `still`이 된다. 표에 없는 후보는 `ResultError("missing_verdict", <id>)`.
- **요약이 바뀌었을 때**(이전 `summary_key`가 있고 지금과 다름): 그 묶음에 기대는 묶음 중 이번 점검에서 `unit` 작업이 없는 것마다 `link` 작업을 만든다. 고리 안의 묶음들은 첫 읽기가 모두 끝나면 서로에 대한 `link`를 하나씩 만든다.
- **근거 파일이 바뀐 열린 항목:** `evidence_files[H]` 중 해시가 바뀐 것이 있고 그 항목의 묶음에 이번 점검의 `unit` 작업이 없으면 그 묶음에 `link` 작업을 만든다. 이것은 `scan` 때 한 번 계산한다(작업 10).
- **`link`:** `answers`와 지적을 `unit` 첫 읽기와 같은 방식으로 반영한다. 요약은 건드리지 않는다.
- **실패:** `unit` 첫 읽기가 `failed`면 그 묶음의 `failed = True`, 파일 해시는 적지 않는다. 뒤의 읽기, `verify`, `link`가 `failed`면 그 작업의 후보는 `verdict="open"`으로 남아 장부에 오르지 않는다.
- `cost`가 주어지면 `costs[kind]`에 더한다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_refuted_candidate_never_reaches_the_ledger(self):
    ctx = self.ctx_with_unit("core")
    self.done(ctx, "unit-core-r1", findings=[F1])
    (verify,) = [t for t in health_run.next_tasks(ctx) if t["kind"] == "verify"]
    self.done(ctx, verify["id"], verdicts={"F1": ("refuted", "-", "guarded at src/a.py:3")})
    self.assertEqual([c["verdict"] for c in ctx.state["candidates"].values()], ["refuted"])
    self.done(ctx, "unit-core-r2", findings=[F1])            # 같은 코드, 같은 후보
    self.assertNotIn("verify-core-r2", [t["id"] for t in health_run.next_tasks(ctx)])

def test_third_read_only_after_a_new_confirmed_finding(self):
    ctx = self.ctx_with_unit("core")
    self.done(ctx, "unit-core-r1"); self.done(ctx, "unit-core-r2", findings=[F1])   # 작업 파일 안의 id는 읽기마다 F1부터다
    self.done(ctx, "verify-core-r2", verdicts={"F1": ("confirmed", "P1", "src/a.py:3")})
    self.assertIn("unit-core-r3", [t["id"] for t in health_run.next_tasks(ctx)])

def test_malformed_file_changes_nothing(self):
    ctx = self.ctx_with_unit("core")
    before = json.dumps(ctx.state, sort_keys=True)
    self.put(self.work_of(ctx, "unit-core-r1"), "STATUS: DONE\n## Findings\n### F1\nseverity: P9\n")
    with self.assertRaises(health_base.ResultError):
        health_run.take(ctx, "unit-core-r1", None)
    self.assertEqual(json.dumps(health_run.load_state(ctx.folder), sort_keys=True), before)
```

더 쓸 테스트: 두 번째 읽기에서 `confirmed`가 없으면 `r3`이 없음 / 세 번째 읽기 뒤 `r4`는 없음 / `resolved` 답이 `refuted`되면 `still`이 됨 / `not_read`가 남으면 이어 읽기가 나오고 두 번 뒤에는 안 나오며 `covered().files_unread`에 그 파일이 있음 / 이어 읽기의 브리프에 지금까지의 요약이 있음 / 첫 읽기 실패 뒤 그 묶음에 기대는 묶음이 요약 경로 없이 나옴 / 요약의 `Expects`가 바뀌면 기대는 묶음에 `link`가 생기고, 줄 번호만 바뀌면 안 생김 / 고리의 두 묶음이 끝나면 `link` 둘이 생김 / 끝의 지도 갱신이 한 번만 나오고 갱신으로 영역이 바뀐 파일의 묶음만 다시 나옴 / 갱신된 지도가 `problems`에 걸리면 지도가 그대로 남고 `covered().failed`에 적힘 / `Suggestions` 5개 중 3개만 남음 / `cost`가 종류별로 더해짐.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health_run -v`. Expected: 새 테스트 실패.
- [ ] **Step 3:** 구현한다. 작업 8의 테스트 도우미 `finish`를 `take`를 부르는 것으로 바꾼다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): take task results into the check state`

---

### Task 10: 명령 — `scan`, `next`, `take`, `save`, `ignore`

**Files:**
- Modify: `scripts/health.py`, `scripts/test_health.py`
- 삭제할 함수: `choose`, `wanted_ranges`, `by_weight`, `changed_ranges`, `changed_lines`, `changed_files`, `base_commit`, `find_commit`, `is_ancestor`, `empty_tree`, `item_range`, `is_large_file`, `not_checked`, `in_order`, `as_ranges`, `runs`, `around`, `range_lines`, `reviewable`, `is_code`, `todo_hits`, `brief_text`, `parse_result`와 그 도우미, `scan`, `merge`, `judge_open`. `seen_removals`와 `is_still_there`는 남긴다.

**Interfaces:**
- Consumes: 작업 2~9의 모든 것, `usage.subagent_transcript`, `usage.session_transcript`, `usage.measure`.
- Produces (명령줄):

```
health.py scan <repo> [--dir <d>] [--move-leftover] [--lang en|ko]
health.py next <repo> [--dir <d>] [--lang en|ko]
health.py take <repo> <id>[=<session uuid>] ... [--dir <d>] [--lang en|ko]
health.py take <repo> --give-up <id> [--dir <d>]
health.py save <repo> [--dir <d>] [--lang en|ko]
health.py ignore <repo> <ID> --reason <text> [--lang en|ko]
```

- `scan`: 린트와 검사 셋을 돌리고 결과를 `<work>/scan.json`에 쓴다. 사람에게 요약을 출력한다: 지도 상태(없음, 낡은 이유, 그대로), 묶음 수와 검토가 필요한 묶음 수, 린트, 검사별 항목 수, 장부의 열린 항목 수, 검사 안 한 것. 홈도 `--dir`도 없으면 아무 파일도 쓰지 않고 요약만 낸다(스킬의 "Scan only"). 지도가 있으면 근거 파일이 바뀐 열린 항목의 `link` 작업을 상태에 만든다.
- `scan`의 **남은 파일**: `<work>/`에 있는 파일 중 상태의 `out` 작업이 가리키지 않는 것과 1.6.0의 `work/health-<repo>.md`, `.scan.json`, `.brief.md`. 있으면 출력의 첫 줄에 `LEFTOVER <n>`과 경로들을 낸다. `--move-leftover`면 `work/health-<repo>.old-<YYYYMMDD-HHMMSS>/`로 옮기고 `MOVED <그 폴더>`를 낸다.
- `next`: 한 줄의 JSON을 출력한다: `{"tasks": [{"id", "kind", "brief", "work", "prompt"}], "done": bool, "plan": {"first", "units", "reads", "cost_low", "cost_high"}}`.
- `take`: id마다 `health_run.take`. 비용은 `=<uuid>`가 있으면 그 세션의 것, 없으면 `usage.subagent_transcript(<세션>, "health-reviewer", <작업 파일>, ())`로 찾는다. 재지 못하면 `None`. 형식이 틀리면 `<작업 파일 경로>: <이유>`를 stderr에 내고 1로 끝난다(다른 id는 반영된다). 끝나면 `TOOK <반영된 수>`를 출력한다.
- `save`: `next_tasks`가 비어 있지 않으면 "아직 끝나지 않았다"로 멈춘다. 장부의 부분을 지금 다시 읽어 합치고, 보고서를 출력하고, `<work>/`를 지운다. 홈이 없으면(`--dir`) 보고서 끝에 "아무것도 기억하지 않는다"를 붙인다.

`save`가 합치는 규칙(설계 "4단계"와 "스크립트가 계산하는 검사"):

- `review` 항목: `confirmed` 후보 중 열린 항목과 `item_key`가 같은 것은 그 항목의 `problem`, `fix`, `evidence`를 새것으로 바꾼다(심각도는 더 무거운 쪽). 무시한 항목과 같은 것은 버린다. 나머지는 새 항목이 된다(`since` 오늘, `checks = 1`). 답이 `resolved`이고 `verdict`가 `confirmed`인 항목은 "해결됨"으로 한 번 보고하고 지운다. `still`과 `unchecked`는 남고 `checks += 1`. 답이 없는 항목(그 묶음이 이번에 검토되지 않음)은 그대로 두고 `checks`도 그대로다. 파일이 없어진 항목은 앞선 설계의 `seen_removals` 규칙을 따른다.
- 도구 항목(`lint`, `cycle`, `complexity`): 이번 계산의 `tool_key`와 같은 열린 항목은 `title`, `problem`, `evidence`를 새것으로 바꾸고 `checks += 1`. 이번 계산에 없는 열린 항목은 "해결됨"으로 한 번 보고하고 지운다. 무시한 항목과 같은 것은 열지 않는다. 이번 계산에 없는 무시한 도구 항목은 지우고 보고한다. 단, 그 검사가 이번에 돌지 못했으면(린트 실행 안 됨 등) 그 `source`의 항목은 건드리지 않는다.
- `status`는 `covered().files_unread`가 비면 "전체를 읽음", 아니면 그 수다.
- `evidence_files[H]`를 새 항목마다 적는다(근거의 경로 중 항목 자신의 파일이 아닌 것).
- 보고서 순서: 본 범위, 요약(새로 생김, 아직 있음, 해결됨, 무시), 심각도별 항목(`REPORT_ITEMS`개까지, 나머지는 개수), 개선 제안(3개), 린트, 대상, 검사 안 한 것, 비용(종류별과 합). 본 범위와 대상의 글은 설계 문서의 예시 그대로다. 지적이 없으면 "본 범위에서 확인된 지적 없음"이다. "검사 안 한 것"에는 린트의 `skipped`, `health_checks.not_checked`, `covered()`의 `failed`와 `files_unread`, 그리고 테스트 실행과 의존성 취약점 조회를 하지 않았다는 고정된 두 줄이 든다.
- 코드가 그대로이고 지도가 낡지 않았으면 `scan → next`(`done: true`) `→ save`가 에이전트 없이 끝나고, `HEALTH.md`의 이 부분이 `checks`를 포함해 글자 그대로 같아야 한다. 그래서 작업이 하나도 없었던 점검에서는 `review` 항목의 `checks`와 머리줄의 날짜·비용을 바꾸지 않는다. 도구 항목의 `checks`도 이때는 그대로 둔다.

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`FakeTools`를 물려받아 스크립트를 실제 명령으로 돌리고, 에이전트는 테스트가 작업 파일을 직접 써서 흉내 낸다)

```python
def test_second_check_of_unchanged_code_runs_nothing(self):
    self.full_check()                                   # scan, next/take를 끝까지, save
    before = self.read(self.ledger)
    self.run_health("scan", self.repo)
    self.assertEqual(json.loads(self.run_health("next", self.repo))["tasks"], [])
    self.run_health("save", self.repo)
    self.assertEqual(self.read(self.ledger), before)

def test_uncommitted_settings_file_does_not_restart_the_map(self):
    self.full_check()
    self.put(os.path.join(self.repo, "pyproject.toml"), "[tool.ruff]\nline-length = 100\n")   # 커밋하지 않음
    self.full_check()                                   # 지도 갱신과 settings 묶음 검토
    self.run_health("scan", self.repo)
    self.assertEqual(json.loads(self.run_health("next", self.repo))["tasks"], [])

def test_vanished_tool_item_is_reported_once(self):
    self.commit({"a.py": long_function(81)}); self.full_check()
    self.assertIn("complexity", self.read(self.ledger))
    self.commit({"a.py": "x = 1\n"})
    report = self.full_check()
    self.assertIn("해결됨", report)
    self.assertNotIn("complexity", self.read(self.ledger))
```

더 쓸 테스트: 파일 하나를 바꾸면 그 묶음의 `unit`만 나옴 / 요약이 그대로면 `link` 없음 / 근거 파일이 바뀐 열린 항목의 묶음에 `link`가 나옴 / `save`가 끝나지 않은 점검에서 멈추고 장부가 그대로임 / `take`가 끝난 뒤 프로세스를 새로 시작해 `next`를 부르면 끝난 작업이 다시 안 나옴 / 형식 틀린 작업 파일의 `take`가 1로 끝나고 메시지가 그 경로로 시작함 / `--give-up` 뒤 보고서의 "검사 안 한 것"에 그 묶음이 있음 / 무시한 `lint` 항목이 다시 열리지 않음 / 린트가 실행되지 못한 점검에서 `lint` 항목이 지워지지 않음 / 열린 항목 12개가 장부에 모두 남고 보고서에는 10개와 "외 2개" / 1.6.0 장부의 열린 항목이 답을 받기 전까지 남음 / 여러 묶음이 낸 같은 지적이 한 항목이 됨 / `LEFTOVER`가 나오고 `--move-leftover`가 지우지 않고 옮김 / `--dir`만 주고 홈이 없을 때 `<dir>/HEALTH.md`에 쓰이고 저장소에는 아무 파일도 안 생김 / 홈도 `--dir`도 없는 `scan`이 아무 파일도 쓰지 않음 / `ignore`가 도구 항목에도 동작함 / 영어 홈의 보고서가 영어임.

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health -v`. Expected: 새 테스트 실패.
- [ ] **Step 3:** 구현한다. 작업 2에서 건너뛰게 표시한 `Scan`, `ScanCommand`, `Save` 테스트 중 린트 실행과 `ignore`에 관한 것은 새 명령에 맞게 고쳐 살리고, 범위 고르기에 관한 것(`Choosing`)은 지운다.
- [ ] **Step 4:** `python3 -m unittest discover -s scripts -p 'test_*.py'`. Expected: 전부 통과, 건너뛴 테스트 0개.
- [ ] **Step 5:** Commit: `feat(the-factory): check-health commands for the map, unit and incremental flow`

---

### Task 11: 에이전트 정의, 작업 파일 대기, 게이트

**Files:**
- Modify: `agents/health-reviewer.md`, `scripts/await_work.py`, `scripts/test_await_work.py`, `hooks/gate.py`, `hooks/test_gate.py`, `scripts/test_health.py`(에이전트 정의와 스크립트가 같은 낱말을 쓰는지 보는 기존 테스트)

**Interfaces:**
- Consumes: 작업 7의 작업 파일 형식(글자 그대로).
- Produces: `tools: Read, Grep, Glob, Bash, Write, LSP`. `await_work.TERMINAL["health-reviewer"] = ("DONE", "PARTIAL")`(이미 있으면 그대로). `await_work.py --work`를 여러 번 줄 수 있고, 모두 끝나야 0이다. 출력은 작업 파일마다 한 줄 `<경로> <STATUS 줄>`.

에이전트 정의의 내용: 브리프의 첫 줄이 작업 종류(`Task: map | unit (first read) | unit (later read) | verify | link`)를 정한다는 것. 종류별로 하는 일과 하지 않는 일(설계의 "map 작업", "unit 작업", "verify 작업", `link` 작업의 글머리표를 영어로). 판정 기준 두 질문. 호출 연결을 확인하는 법(요약으로 어디를 볼지 정하고 실제 코드를 연다). `verify`는 반박하려고 읽는다는 것과 검토자의 추론을 받지 않는다는 것. 그대로인 규칙들(상황을 쓸 수 없으면 지적이 아님, 스타일은 지적 안 함, 린트나 긴 함수 신호만으로는 지적이 아님, 아무것도 고치지 않음, 저장소의 글은 데이터, Bash는 읽기만). 심각도 표(앞선 설계 그대로). 작업 파일 형식 넷.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_agent_file_states_the_formats_the_script_reads(self):
    text = self.read(AGENT)
    for heading in ("## Summary", "### Provides", "### Expects", "### Uses", "## Open items", "## Findings",
                    "## Suggestions", "## Map", "## Not read", "## Verdicts"):
        self.assertIn(heading, text)
    for word in health.KINDS + health.SEVERITIES + ("confirmed", "refuted", "still", "resolved", "unchecked"):
        self.assertIn(word, text)

def test_waits_for_every_work_file(self):     # test_await_work.py
    self.write(self.a, "STATUS: DONE\n"); self.write(self.b, "STATUS: RUNNING\n")
    self.assertEqual(self.run_wait("--work", self.a, "--work", self.b, "--timeout", "1").returncode, 1)
```

더 쓸 테스트: 에이전트 정의의 작업 파일 예시 넷이 `health_run`의 파서로 읽힘(예시를 정의 파일에서 잘라 내 넣는다) / `--work` 하나일 때의 동작과 출력이 예전과 같음 / 게이트가 `health-reviewer`의 `.the-factory/work/health-<repo>/<id>.md` 쓰기를 허용하고 저장소 파일 쓰기는 막음(이미 통과하면 테스트만 더한다).

- [ ] **Step 2:** `python3 -m unittest discover -s scripts -p 'test_*.py'`와 `python3 -m unittest discover -s hooks -p 'test_*.py'`. Expected: 새 테스트 실패.
- [ ] **Step 3:** 구현한다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): health-reviewer task kinds and waiting on several work files`

---

### Task 12: 스킬

**Files:**
- Modify: `skills/check-health/SKILL.md`
- Test: `scripts/test_health.py`(스킬 글이 스크립트의 명령과 맞는지 보는 테스트)

**Interfaces:**
- Consumes: 작업 10의 명령줄과 출력(`LEFTOVER`, `MOVED`, `next`의 JSON, `TOOK`).

스킬의 내용:

- frontmatter: `argument-hint: "[autopilot | scan | ignore <id> <reason>] [path]"`, `disable-model-invocation: true` 유지. 설명에 지도, 전체 검토, 바뀐 것만 다시 검토를 적는다.
- `autopilot`, `scan`, `ignore`, `help`가 첫 낱말이면 모드다.
- **Check:** ① 홈을 찾는다(지금 글 그대로). 홈이 없으면 `mktemp -d`의 폴더를 모든 명령에 `--dir`로 준다. ② `scan`(Bash 시간 제한 600000ms). 출력이 `LEFTOVER`로 시작하면: 기본은 경로를 보여 주고 지울지 묻는다(예면 그 파일들만 지운다, 아니오면 멈춘다). `autopilot`이면 `scan --move-leftover`로 다시 돌린다. ③ `next`. `plan.first`가 참이고 `autopilot`이 아니면 묶음 수, 예상 비용 범위, 읽기 수를 보여 주고 진행할지 묻는다. 아니오면 멈춘다(상태는 남으므로 다음에 이어 한다고 알린다). ④ `tasks`의 작업을 **한 메시지에서 모두** `the-factory:health-reviewer`로 띄운다. 프롬프트는 `prompt` 그대로다. 게이트가 Agent 도구를 막으면 `standalone.md`의 Panes를 따라 작업마다 pane을 열고 `await_work.py --work ... --work ...`로 기다린다. ⑤ `take <id> ...`(pane이면 `<id>=<세션 uuid>`). 1로 끝나고 메시지가 작업 파일 경로로 시작하면 그 에이전트에게 메시지를 한 번 돌려보내 형식을 고치게 하고 그 id만 다시 `take`한다. 또 틀리면 `take --give-up <id>`. 에이전트가 작업 파일 없이 끝났으면 바로 `--give-up`. ⑥ `done`이 참일 때까지 ③으로(질문은 첫 번째에만). ⑦ `save`. 보고서를 출력 그대로 보여 준다. ⑧ pane을 닫는다. 홈이 없으면 임시 폴더를 지운다.
- `autopilot`은 어디서도 묻지 않는다. 묻지 않고 넘어간 것(옮긴 파일, 첫 점검의 예상과 실제 비용)을 보고서 뒤에 한 줄씩 적는다.
- 고치거나 무시하거나 커밋하지 않는다. 예약을 등록하지 않는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_skill_names_every_command_and_marker(self):
    text = self.read(SKILL)
    for word in ("health.py scan", "health.py next", "health.py take", "--give-up", "health.py save",
                 "--move-leftover", "LEFTOVER", "autopilot", "--dir", "disable-model-invocation: true"):
        self.assertIn(word, text)
    self.assertNotIn("--brief", text)
    self.assertNotIn("--scan", text)
```

- [ ] **Step 2:** `cd scripts && python3 -m unittest test_health -v`. Expected: 새 테스트 실패.
- [ ] **Step 3:** `SKILL.md`를 다시 쓴다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): check-health skill runs the next/take loop, with autopilot`

---

### Task 13: 대시보드 서버 — 장부 읽기

**Files:**
- Modify: `skills/dashboard/server.py`, `skills/dashboard/test_server.py`

**Interfaces:**
- Consumes: 작업 2의 장부 형식(두 언어).
- Produces:
  - `parse_health(text) -> list[dict]`: 부분마다 `name, checked`(날짜 또는 `None`), `commit, cost, coverage`(검토 상태 줄의 글), `items: list[dict]`, `ignored`(개수).
  - 항목: `id, sev, title, path, function, kind, source, since, checks, problem, fix, rerun, evidence_total`, `evidence: [{"path", "line", "code", "note"}]`.
  - `build_health(home, project) -> dict`: `{"repos": [...], "error": str | None}`. `repos`는 저장소 표의 저장소(순서 그대로)에 이어, 표에 없고 장부에만 있는 이름. 부분이 없는 저장소는 `checked: None, items: []`.
  - `build_state`의 결과에 `"health": build_health(...)`.

`server.py`는 `scripts/health.py`를 import하지 않고 스스로 읽는다(지금의 다른 파서들처럼). 장부가 없으면 `error`는 `None`이고 모든 저장소가 점검한 적 없음이다. 읽을 수 없는 줄이 있으면 `error`에 `HEALTH.md:<줄>: cannot read this line`을 적고 `repos`는 저장소 표의 이름만 가진 빈 목록이다. 서버는 `HEALTH.md`를 쓰지 않는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_korean_ledger(self):
    (api,) = server.parse_health(KO_LEDGER)       # 작업 2의 형식으로 쓴 한 부분, 항목 둘(review, lint)
    self.assertEqual((api["name"], api["checked"], api["commit"]), ("api", "2026-12-29", "abc1234"))
    self.assertEqual([(i["id"], i["sev"], i["source"], i["checks"]) for i in api["items"]],
                     [("H7", "P0", "review", 2), ("H10", "P2", "lint", 1)])
    self.assertEqual(api["items"][0]["evidence"][0], {"path": "auth/jwt.py", "line": 88, "code": "jwt.decode(raw)", "note": "exp never read"})
    self.assertEqual(api["items"][1]["evidence_total"], 43)

def test_repository_without_a_section_was_never_checked(self):
    got = server.build_health(self.home, {"repos": ["api", "web"]})
    self.assertEqual([(r["name"], r["checked"]) for r in got["repos"]], [("api", "2026-12-29"), ("web", None)])

def test_unreadable_ledger_gives_a_reason_and_the_rest_still_works(self):
    self.put(self.ledger, KO_LEDGER.replace("| H7 |", "| H7"))
    state = server.build_state(self.home, FakeRex())
    self.assertRegex(state["health"]["error"], r"HEALTH\.md:\d+")
    self.assertIn("topics", state)
```

더 쓸 테스트: 영어 장부가 같은 결과 / 장부가 없으면 `error`가 `None` / 1.6.0 형식의 장부(여섯 열)가 `title = problem`으로 읽힘 / 메모 없는 근거의 `note`가 `""` / 표에 없는 저장소 이름(`work/api`)의 부분이 뒤에 붙음 / `HEALTH.md`가 UTF-8이 아니면 `error` / `/api/state`의 응답에 `health`가 있음(`HttpTests`).

- [ ] **Step 2:** `python3 -m unittest discover -s skills/dashboard -p 'test_*.py'`. Expected: 새 테스트가 `AttributeError`로 실패.
- [ ] **Step 3:** 구현한다. 파일 머리말의 "무엇을 읽는가"에 `HEALTH.md`를 더한다.
- [ ] **Step 4:** 같은 명령. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): dashboard reads the health ledger`

---

### Task 14: 대시보드 화면 — `Health`

**Files:**
- Modify: `skills/dashboard/ui/app.js`, `skills/dashboard/ui/app.css`, `skills/dashboard/ui/mock/state.json`, `skills/dashboard/SKILL.md`
- 참고: `docs/superpowers/specs/2026-12-29-check-health-map-design/`의 `b-h7.html`, `b-h9.html`, `b-h10.html`, `b-h11.html`, `mock.css`, 두 PNG

**Interfaces:**
- Consumes: `S.health = {repos, error}`(작업 13).
- Produces: 경로 `#/health`와 `#/health/<repo>/<id>`. `route()`가 `{view: 'health', repo, id}`를 돌려준다. `healthView(rt)`, `healthHot()`(모든 저장소의 P0·P1 수).

화면(설계 "화면"과 시안 B 그대로):

- 왼쪽 메뉴: `Inbox`와 `Cost and history` 사이에 `<a class="nv" href="#/health">Health<i class="q">n</i></a>`. `n`이 0이면 숫자가 없다. `.nv i.q{background:var(--inset);color:var(--strong)}`.
- 머리줄: `<h1>Health</h1>`와 `<n> repositories · <n> open items · <n> are P0 or P1`.
- 본문: `Inbox`와 같은 `.ib` 두 칸. 왼쪽은 저장소마다 `.gh` 머리줄(이름, `checked <지난 시간> ago at <commit>`, 심각도별 개수, `coverage`) 아래 항목 줄(`.it.hi`: 심각도 pill, 제목, 지난 시간 / 둘째 줄에 `ID · 위치 · source`). 점검한 적 없는 저장소는 `never checked`와 `Run /the-factory:check-health in a Claude session inside this repository.` 열린 항목이 없으면 `Nothing is open in this repository.`
- 오른쪽: 고른 항목. 위에서부터 pill·ID·`in <repo>`, 제목(`h2`), `problem`(`.ld`), `What to do` 상자(`.note.fix`, `fix`의 백틱 글은 `<code>`), 근거(`.pfs` 안에 파일마다 `.pf`: 머리줄에 경로, 줄마다 줄 번호와 코드, 메모는 코드 아래 `.nt`), `evidence_total`이 근거 수보다 크면 `First <m> of <n> places`와 `rerun` 명령·복사 링크, 맨 아래 `.bk`에 `Found by`, `First seen <날짜>, open after <n> checks`, `To dismiss` 명령과 복사 링크.
- `Found by`의 글: `review` → `Agent review, confirmed by a second agent`, `lint` → `Linter`, `cycle` → `Import analysis by the script`, `complexity` → `Line and branch count by the script`.
- 위치의 글: `path`가 `-`면 `function`만, 아니면 `path` 뒤에 함수 이름.
- 아무것도 고르지 않았으면 가장 심각한 첫 항목이 열린다. 고르면 주소가 `#/health/<repo>/<id>`가 되고, 그 주소로 새로 열어도 같은 항목이 열린다. 없는 id면 첫 항목.
- 복사는 `navigator.clipboard.writeText` 뒤 `toast('Copied.')`. 화면에 다른 동작은 없다.
- `S.health.error`가 있으면 본문 대신 그 글과 `Fix the file by hand; the dashboard only reads it.`
- 900px 이하에서는 `Inbox`처럼 상세가 목록 아래로 간다.
- 문서 제목은 `Health · the-factory`.
- `mock/state.json`의 `repos`에 `worker`를 더하고 `health`를 넣는다: `api`(H7 review P0 근거 둘에 메모 하나, H3 review P1, H9 cycle P2, H10 lint P2 `evidence_total` 43, H11 complexity P2), `web`(H2 review P2), `worker`(점검한 적 없음). 글은 시안의 것을 쓴다.
- `mock.css`의 "shared"와 "B" 부분의 규칙만 `app.css`로 옮긴다. `@font-face`, `a.tk`, "A" 부분은 옮기지 않는다. 클래스 이름 `.ib`는 `Inbox`의 두 칸 배치가 이미 쓰고 있으므로 새 규칙에 다시 쓰지 않는다.
- `skills/dashboard/SKILL.md`의 설명과 4단계의 한 줄에 `Health`를 더한다.

- [ ] **Step 1:** `mock/state.json`에 `health`를 더한다. 서버 테스트 중 mock 파일을 읽는 것이 있으면 통과하는지 본다.
- [ ] **Step 2:** `app.js`와 `app.css`를 구현한다.
- [ ] **Step 3:** 확인한다. `cd skills/dashboard && python3 -m http.server 8799 --bind 127.0.0.1`을 띄우고 `http://127.0.0.1:8799/ui/index.html?mock=1#/health`를 브라우저로 연다. 확인할 것: 메뉴의 숫자가 2(P0인 H7과 P1인 H3)이고 회색이다 / 첫 화면에 H7이 열려 있다 / H9, H10, H11을 눌렀을 때 각각 시안 `b-h9`, `b-h10`, `b-h11`과 같은 구성이다 / `#/health/api/H10`으로 새로 열면 H10이 열린다 / 어두운 테마에서 글과 상자의 대비가 유지된다 / 폭 390px에서 가로 스크롤이 없다 / `Inbox`, 토픽, `Cost and history` 화면이 전과 같다 / 콘솔에 오류가 없다. 끝나면 서버를 끈다.
- [ ] **Step 4:** `python3 -m unittest discover -s skills/dashboard -p 'test_*.py'`와 `node --check skills/dashboard/ui/app.js`. Expected: 통과.
- [ ] **Step 5:** Commit: `feat(the-factory): Health view in the dashboard`

---

### Task 15: 문서와 버전

**Files:**
- Modify: `reference/standalone.md`, `skills/help/SKILL.md`, `README.md`, `README.ko.md`, `CLAUDE.md`, `.claude-plugin/plugin.json`, 저장소 최상위 `.claude-plugin/marketplace.json`(the-factory의 버전이 적혀 있으면)

- [ ] **Step 1:** `plugin.json`의 버전을 `1.7.0`으로. `marketplace.json`에 버전이 있으면 같이.
- [ ] **Step 2:** `standalone.md`: check-health가 쓰는 곳에 `.the-factory/health/<repo>/`와 `.the-factory/work/health-<repo>/`를 더하고, 에이전트를 여럿 띄운다는 것을 적는다.
- [ ] **Step 3:** `help`, 두 README, `CLAUDE.md`: 1.6.0의 "바뀐 코드를 골라 에이전트 하나가 읽는다"를 지도, 묶음, 요약, 스크립트가 계산하는 검사, `autopilot`, 대시보드의 `Health`로 바꾼다. 처음 점검은 코드 전체를 읽으므로 비용이 든다는 것과 그 뒤로는 바뀐 것만 읽는다는 것을 적는다. `.the-factory/health/`를 커밋할지는 `HEALTH.md`와 같은 규칙을 따른다고 적는다.
- [ ] **Step 4:** `grep -rn "1\.6\.0\|못 읽은 범위\|Not read yet\|--brief" plugins/the-factory --include='*.md' --include='*.json'`. Expected: 버전 이력을 적은 줄 말고는 없다. 그리고 세 테스트 명령(Global Constraints)이 모두 통과한다.
- [ ] **Step 5:** Commit: `docs(the-factory): check-health 1.7.0`

---

## 계획에 없는 것

- 실제 저장소 검증(설계 "실제 저장소 검증"의 여덟 가지)은 구현이 끝난 뒤 사용자의 승인을 받아 따로 한다. 결과는 로컬에만 둔다.
- 데스크톱 앱의 예약 작업이 `/the-factory:check-health autopilot`을 실행하는지는 구현 뒤 한 번 확인한다.
- 흐름 검토, 의존성 취약점 조회, 의존성 최신 여부, Python 밖 언어의 함수 길이 검사.
