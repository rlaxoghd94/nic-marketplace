# check-health 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 코드베이스를 정기 점검해 고칠 곳을 심각도별로 보고하고 결과를 `HEALTH.md`에 기억하는 `/the-factory:check-health`를 만든다.

**Architecture:** `scripts/health.py`가 신호 수집, 린트, 읽을 범위 선정, 장부 비교, 보고서 출력을 맡는다. `health-reviewer` 에이전트 하나는 브리프에 적힌 범위만 읽고 판단한다. 스킬은 `scan` → 에이전트 → `save` 순서로 부르기만 한다.

**Tech Stack:** Python 3 표준 라이브러리, git, unittest. ruff와 ESLint는 있으면 쓴다.

**Spec:** `docs/superpowers/specs/2026-12-28-check-health-design.md`

## Global Constraints

- 작업 폴더는 `plugins/the-factory`이고, 아래 경로는 모두 이 폴더 기준이다.
- 표준 라이브러리만 쓴다. 테스트는 네트워크, 실제 ruff, 실제 에이전트를 쓰지 않는다.
- 상수: `TOTAL_CAP = 150 * 1024`, `FILE_CAP = 50 * 1024`, `WHOLE_FILE = 40 * 1024`, `CONTEXT_LINES = 60`, `LINT_TIMEOUT = 120`, `MAX_OPEN = 10`, `MAX_UNREAD = 100`, `CHURN_DAYS = 30`, `MAX_SUGGESTIONS = 3`.
- 점검은 저장소와 `.git`에 아무것도 남기지 않는다. ruff는 항상 `--no-cache`로 부른다. `HEALTH.md`는 `save`와 `ignore`만 바꾼다.
- 검사하지 못한 것은 `skipped`에 이유와 함께 넣고 보고서에 "검사 안 함"으로 쓴다.
- 사람이 보는 문구와 장부 제목은 `en`, `ko` 두 벌을 `STR` 딕셔너리에 둔다. 장부를 읽을 때는 두 언어를 모두 받는다. 홈이 있으면 `PROJECT.md`의 `language`, 없으면 `--lang`(기본 `en`)을 쓴다.
- 커밋 메시지는 `[Factory][ENH] <요약>`, `[Detail]`, 변경 목록, `Refs #42` 형식이다. push하지 않는다.

## Review Focus

- 린트 명령이 띄운 자식 프로세스가 시간 초과 뒤에도 남는 경우: 함께 종료한다. (Task 2)
- 파일 이름에 공백이나 한글이 있는 경우: 선정되고, 장부에 썼다 읽어도 같다. (Task 1, 3)
- `scan`과 `save` 사이에 사람이 항목을 무시하거나 장부를 고친 경우: 그 수정이 유지된다. (Task 4)
- worktree에서 점검한 경우: 본 저장소와 같은 장부 부분을 쓴다. (Task 1)
- 상황 설명에 `|`나 줄바꿈이 든 경우: 표가 깨지지 않고 다시 읽힌다. (Task 1)

## 파일 구조

| 파일 | 책임 |
| --- | --- |
| `scripts/health.py` | `scan`, `save`, `ignore` 명령. 절 순서: 상수와 문구, git, 홈과 장부, 린트, 범위 선정, 결과 합치기, 보고서, 명령 |
| `scripts/test_health.py` | 위 전부의 테스트 |
| `agents/health-reviewer.md` | 판단 기준과 작업 파일 형식 |
| `skills/check-health/SKILL.md` | 실행 순서 |

---

### Task 1: 홈 찾기, 장부 읽고 쓰기, `ignore`

**Files:** Create `scripts/health.py`, `scripts/test_health.py`

**Interfaces (Produces):**

```python
class HealthError(Exception)                      # main이 메시지를 stderr에 쓰고 1로 끝낸다
def git(top, *args) -> str                        # 실패하면 HealthError
def find_home(top: str) -> str | None             # .the-factory/PROJECT.md가 있는 조상, 없으면 <common-dir>/info/the-factory-home
def profile(home: str | None, top: str) -> dict   # {"name": str, "lint": str | None, "lang": "en" | "ko"}
def pipe_rows(text: str) -> list[list[str]]       # 이스케이프한 \| 를 나누지 않고, 풀어서 돌려준다
def cell(value: str) -> str                       # 줄바꿈과 연속 공백을 한 칸으로, | 를 \| 로
class Section:  # commit, date, cost, next_id: int, open: list[dict], ignored: list[dict], unread: list[dict]
                # open: id, severity, path, function, kind, scenario, since / ignored: id, path, function, kind, reason
                # unread: path, start, end
def load_section(home: str, name: str) -> Section          # 파일이나 부분이 없으면 빈 Section(next_id=1)
def store_section(home: str, name: str, section: Section, lang: str) -> None
```

결정 사항:
- `profile`은 Repos 표의 `path`와 `top`의 `git rev-parse --path-format=absolute --git-common-dir`를 실제 경로로 비교해 행을 찾는다. 행이 없으면 이름은 common dir의 상위 폴더 이름이다. lint 칸이 `UNKNOWN`, `-`, 빈칸이면 `None`이고 앞뒤 백틱은 뗀다.
- 위치 칸은 `` `경로` 함수 `` 형식이다. 함수가 없으면 `-`를 쓴다.
- `store_section`은 `## <name>`부터 다음 `## ` 앞까지만 바꾸고 나머지는 바이트 그대로 둔다. 같은 폴더의 임시 파일에 쓴 뒤 `os.replace`한다.
- 제목 줄이나 표의 칸 수, ID, 심각도가 틀리면 `HealthError`로 줄 번호를 알린다.
- `next_id`는 적힌 값과 쓰는 중인 최대 번호 + 1 중 큰 값이다.

- [ ] **Step 1: 실패하는 테스트 쓰기.** 공통 `Home(unittest.TestCase)`은 임시 폴더에 `H/.the-factory/PROJECT.md`(ko)와 git 저장소 `H/api`를 만들고, `commit(files: dict, days_ago=0)`과 `run_it(*args) -> (code, stdout, stderr)`를 제공한다.

```python
def test_round_trip(self):
    s = health.Section(commit="6456ad3", date="2026-12-28", cost="$0.51", next_id=8,
        open=[dict(id="H3", severity="P1", path="src/한글 이름.py", function="load", kind="bug",
                   scenario="a | b\n이면 빈 값", since="2026-12-21")],
        ignored=[dict(id="H2", path="a.py", function="-", kind="maintenance", reason="그대로 둠")],
        unread=[dict(path="src/한글 이름.py", start=10, end=90)])
    health.store_section(self.home, "api", s, "ko")
    got = health.load_section(self.home, "api")
    self.assertEqual(got.open[0]["scenario"], "a | b 이면 빈 값")
    self.assertEqual((got.open[0]["path"], got.unread, got.ignored, got.next_id), (s.open[0]["path"], s.unread, s.ignored, 8))

def test_english_headings_are_read_too(self)       # "en"으로 쓰고 읽어 open이 같다
def test_other_repository_is_untouched(self)       # "web" 부분을 직접 적어 두고 "api"를 저장해도 그 글자가 그대로다
def test_broken_table_stops_and_keeps_the_file(self)  # 칸이 모자란 행: ignore가 1로 끝나고 파일 내용이 같다
def test_ignore_moves_the_item_with_its_reason(self)  # open에서 빠지고 ignored에 이유가 남으며 next_id는 그대로
def test_ignore_needs_a_reason_and_a_known_id(self)   # 이유가 공백이거나 H99면 1, 파일은 그대로
def test_worktree_uses_the_same_section(self)      # git worktree add 뒤 profile()["name"] == "api"
def test_home_found_through_the_marker(self)       # H 밖의 저장소에 info/the-factory-home을 쓰면 find_home == H
def test_no_home(self)                             # 표식이 없으면 None이고 ignore는 1로 끝나며 init을 안내
```

- [ ] **Step 2: 실패 확인.** `python3 -m unittest discover -s scripts -p test_health.py` → `No module named 'health'`
- [ ] **Step 3: 위 인터페이스와 `health.py ignore <repo> <ID> --reason <text>` 구현**
- [ ] **Step 4: 통과 확인.** 같은 명령 → `OK`
- [ ] **Step 5: 커밋** "check-health 장부 읽기와 쓰기, 무시"

### Task 2: 린트

**Files:** Modify `scripts/health.py`, `scripts/test_health.py`

**Interfaces:**
- Consumes: `git`, `profile`
- Produces:

```python
def run_lint(top: str, command: str | None, files: list[str]) -> dict
# files: 추적 중이거나 새로 만든 파일의 상대 경로
# {"source": "profile" | "repo" | "fallback" | "none", "commands": [str], "ok": bool | None,
#  "hits": [{"path", "line", "rule", "message"}], "tail": str, "skipped": [str], "changed_files": bool}
def complexity(top: str) -> list[dict] | None     # ruff C901의 hits. ruff가 없으면 None
def rule_counts(hits) -> list[dict]               # [{"rule", "count", "examples": 최대 3개 "경로:줄"}], 많은 순
```

결정 사항:
- 명령은 `cwd=top`, 새 프로세스 그룹으로 돌리고 시간이 넘으면 그룹 전체를 종료한다. 프로필 명령만 셸로 돌린다.
- 줄 형식은 `^(경로):(줄)(?::(열))?:\s*(메시지)$`이고, 그 경로가 저장소 안의 파일일 때만 위치로 인정한다. 규칙 이름은 메시지 맨 앞의 `[A-Z]+[0-9]+`, 없으면 `-`이다.
- 거부하는 옵션은 `(?:^|\s)--(?:fix|write)(?![\w-])`이다.
- 종료 코드 126과 127은 "실행하지 못함"이다.
- 저장소 설정: 추적 중인 `ruff.toml`, `.ruff.toml`, `[tool.ruff]`가 든 `pyproject.toml`(픽스처 폴더 제외)이면 `ruff check --no-cache --output-format concise .`를 돌린다. 루트의 `eslint.config.*`나 `.eslintrc*`이면 `node_modules/.bin/eslint --format json .`을 돌리고 JSON을 읽는다. 설정은 있는데 실행 파일이 없으면 `skipped`에 넣는다.
- 대체 실행은 `ruff check --isolated --no-cache --select E9,F,B --output-format concise .`이고 Python 파일이 있을 때만 한다.
- `source`가 `profile`이 아니고 JS나 TS 파일이 있는데 ESLint를 돌리지 못했으면 `skipped`에 넣는다.
- `changed_files`는 실행 전후의 `git status --porcelain`과 `git diff HEAD`를 함께 비교한다. 이미 수정 중이던 파일이 또 바뀌는 것도 잡기 위해서다.

- [ ] **Step 1: 실패하는 테스트 쓰기.** 가짜 `ruff`와 `node_modules/.bin/eslint`는 받은 인자를 파일에 남기고 정해진 출력을 내는 스크립트로 만들어 `PATH` 앞에 둔다.

```python
def test_profile_command_wins(self)            # source == "profile", 가짜 ruff는 불리지 않음
def test_repo_config_before_fallback(self)     # ruff.toml이 있으면 source == "repo", 인자에 --isolated 없음
def test_fallback_uses_bug_rules_only(self)    # 인자에 "--isolated", "--no-cache", "E9,F,B"
def test_nothing_available(self)               # source == "none", skipped가 비어 있지 않음
def test_both_position_formats(self)           # "a.py:3: 메시지", "a.py:3:7: F841 x" → 줄 3, 규칙 "-"와 "F841", 종료 코드 1이어도 hits 2개
def test_eslint_json(self)                     # ruleId "no-undef"가 rule이 됨
def test_unreadable_output(self)               # 25줄 출력 → hits == [], tail은 끝 20줄, ok False
def test_position_must_be_a_file_here(self)    # "12:30: 시작"과 "none.py:1: x"는 hits가 아님
def test_missing_command_is_skipped(self)      # "no-such-linter ." → ok None, skipped에 이유
def test_fix_is_refused(self)                  # "ruff check --fix ." 거부, "tool --fix-dry-run"은 실행
def test_linter_that_edits_is_reported(self)   # 이미 수정된 a.py에 한 줄 더 쓰는 명령 → changed_files True
def test_timeout_kills_children(self):
    with mock.patch.object(health, "LINT_TIMEOUT", 1):
        got = health.run_lint(self.repo, "(sleep 3; touch late) & sleep 30", ["a.py"])
    self.assertIsNone(got["ok"])
    time.sleep(3)
    self.assertFalse(os.path.exists(os.path.join(self.repo, "late")))
```

- [ ] **Step 2: 실패 확인.** `python3 -m unittest discover -s scripts -p test_health.py` → `run_lint` 없음
- [ ] **Step 3: 세 함수 구현**
- [ ] **Step 4: 통과 확인** → `OK`
- [ ] **Step 5: 커밋** "check-health 린트 단계"

### Task 3: 읽을 범위 고르기와 `scan`

**Files:** Modify `scripts/health.py`, `scripts/test_health.py`

**Interfaces:**
- Consumes: Task 1, 2의 함수 전부
- Produces:

```python
def base_commit(top, recorded: str | None) -> tuple[str, bool]  # (기준, 기록된 커밋을 썼는지)
def changed_files(top, base) -> list[str]                       # 커밋 안 한 변경과 새 파일 포함
def reviewable(top, paths) -> list[str]                         # 제외 대상을 뺀 것
def locate(top, path, function) -> tuple[int, int] | None       # 함수의 줄 범위. "-"면 파일 전체, 못 찾으면 None
def choose(top, wanted: list[dict]) -> tuple[list, list]        # 우선순위 순 [{"path","start","end"}] → (읽을 것, 못 읽을 것)
def scan(top, lang) -> dict
```

`scan` 결과의 키: `top, name, home, lang, head, base, base_recorded, lint, complexity, todos, churn, ranges, unread, open, ignored, skipped`. `head`는 전체 커밋 해시다.

명령: `health.py scan <repo> [--lang en|ko] [--out <json>] [--brief <md>] [--work <작업 파일 경로>]`. 사람이 읽을 요약을 stdout에 쓰고, `ranges`와 `open`이 모두 비면 "볼 것 없음"과 이유를 적은 뒤 브리프를 만들지 않는다.

결정 사항:
- 기록된 커밋 객체가 있으면 그것, 없으면 `git rev-list -1 --before=30.days HEAD`, 그것도 없으면 빈 트리를 기준으로 한다. 커밋이 하나도 없는 저장소는 `HealthError`다.
- git 출력은 `-z`로 읽고 diff에는 `--no-ext-diff --no-color --no-renames`를 준다.
- 제외: 확장자 `.md .txt .rst .svg .png .jpg .jpeg .gif .webp .ico .pdf .ttf .woff .woff2 .lock`, 이름 `package-lock.json pnpm-lock.yaml`, 경로에 `fixtures`, `mock`, `node_modules` 폴더, 앞 8,000바이트에 NUL이 있는 파일, 심볼릭 링크, `git check-attr`로 확인한 `linguist-generated`.
- 바뀐 코드의 순서는 `변경 횟수 × (1 + min(복잡도와 린트 지적 수, 5))`가 큰 순, 같으면 경로 순이다. 변경 횟수가 0이면 1로 본다.
- 큰 Python 파일에서 함수 밖의 바뀐 줄과, 구문 오류로 `ast`가 읽지 못하는 파일은 앞뒤 60줄 방식으로 처리한다. 메서드는 클래스가 아니라 메서드 단위로 자른다.
- `locate`는 Python이면 `ast`로, 아니면 함수 이름이 단어로 처음 나오는 줄의 앞뒤 60줄로 찾는다. `Class.method`는 마지막 이름을 쓴다.
- 상한에 걸리면 줄 경계에서 잘라 앞부분은 읽고 나머지는 못 읽은 범위로 돌린다. 같은 파일의 겹치는 범위는 합친다.
- 브리프는 `reference/standalone.md`의 Brief 형식에 `Read only`(범위 목록), `Open items`(ID, 위치, 종류, 상황), `Ignored`(위치, 종류), `Signals`(복잡도, TODO, `rule_counts`)를 더한 것이다. `--work`가 있으면 `Work file:` 줄을 넣고, 없으면 `No Work file: reply with the full result.`를 넣는다.

- [ ] **Step 1: 실패하는 테스트 쓰기**

```python
def test_first_check_uses_thirty_days(self)     # 40일 전 old.py, 5일 전 new.py → new.py만, base_recorded False
def test_later_check_uses_the_recorded_commit(self)
def test_unknown_recorded_commit_falls_back(self)       # commit="deadbee" → base_recorded False
def test_uncommitted_and_new_files_count(self)  # 수정한 a.py, 추적하지 않는 "새 파일.py"가 모두 ranges에 있음
def test_excluded_files(self)                   # README.md, fixtures/x.py, mock/x.json, 바이너리, gen.py(linguist-generated)
def test_total_and_file_caps(self):             # 39KB 파일 6개, 200KB JS 하나(전체가 바뀜)
    sizes = self.bytes_by_file(got["ranges"])
    self.assertLessEqual(sum(sizes.values()), health.TOTAL_CAP)
    self.assertLessEqual(max(sizes.values()), health.FILE_CAP)
    self.assertTrue(got["unread"])
def test_large_python_reads_the_changed_function(self)  # 60KB, 함수 하나만 수정 → 그 함수의 줄 범위와 일치
def test_large_js_reads_sixty_lines_around(self)        # 1000번째 줄 수정 → (940, 1060)
def test_python_with_a_syntax_error(self)               # 예외 없이 60줄 방식
def test_open_items_then_unread_then_changes(self)      # ranges의 경로 순서
def test_hot_and_flagged_code_comes_first(self)
def test_nothing_to_read(self)                  # 기록 커밋 == HEAD, 열린 항목 없음 → ranges == [], 브리프 파일 없음
def test_scan_leaves_no_trace(self)             # 저장소 전체 파일 목록과 HEALTH.md가 전후로 같음
def test_brief_names_ranges_items_and_work_file(self)
```

- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 위 함수와 `scan` 명령 구현**
- [ ] **Step 4: 통과 확인** → `OK`
- [ ] **Step 5: 실제 저장소에서 확인.** `python3 scripts/health.py scan .` → 읽을 범위 합계가 150KB 이하이고 `git status --short`가 비어 있다.
- [ ] **Step 6: 커밋** "check-health scan"

### Task 4: 결과 합치기, 보고서, 비용 (`save`)

**Files:** Modify `scripts/health.py`, `scripts/test_health.py`

**Interfaces:**
- Consumes: Task 1, 3. `usage.measure(path)`, `usage.session_transcript(session, root)`, `usage.subagent_transcript(session, role, work, taken, root)`, `usage.money(v)`
- Produces:

```python
def parse_result(text: str) -> dict   # {"answers": {id: (답, 근거)}, "findings": [...], "suggestions": [...], "not_read": [...]}
def merge(section: Section, scanned: dict, result: dict, today: str) -> tuple[Section, dict]
# 두 번째 값: {"new", "still", "resolved", "unchecked", "gone", "overflow", "dropped", "unread_lost"}
def render(scanned, outcome, suggestions, cost, lang) -> str
```

명령: `health.py save <repo> --scan <json> --work <작업 파일> [--session <uuid>]`. `--session`은 rex pane의 세션이다. 없으면 `$CLAUDE_CODE_SESSION_ID`의 서브에이전트에서 `health-reviewer`이고 작업 파일을 언급한 기록을 찾는다.

작업 파일 형식 (Task 5의 에이전트 문서와 같아야 한다):

```
STATUS: DONE
## Open items
| id | answer | evidence |
## Findings
| severity | file | function | kind | scenario | fix |
## Suggestions
| file | function | suggestion |
## Not read
- <path> L<start>-<end>
```

`answer`는 `still`, `resolved`, `unchecked`. `severity`는 `P0`, `P1`, `P2`. `kind`는 `bug`, `error-handling`, `security`, `test-gap`, `maintenance`.

결정 사항:
- `STATUS: DONE`이 없거나, 네 제목 중 하나가 없거나, 정해진 값이 아니거나, 근거 없는 `resolved`, 빈 `scenario`가 있으면 `HealthError`로 끝내고 장부와 작업 파일을 그대로 둔다.
- 장부는 `save` 때 다시 읽는다. `scan` 이후 사람이 무시하거나 지운 항목은 되살리지 않는다.
- 답이 없는 열린 항목은 `unchecked`다. 발견 항목의 파일, 함수, 종류가 열린 항목과 같으면 `still`이며 `resolved` 답보다 우선한다. 무시한 항목과 같으면 버린다.
- 저장소에 없는 파일을 가리키는 발견은 `dropped`로 세고 보고한다.
- 정렬은 심각도, 처음 발견한 날, ID 순이다. 10개를 넘은 항목의 `locate` 범위는 못 읽은 범위의 맨 앞에 넣는다.
- 못 읽은 범위는 `scan`의 `unread`와 에이전트의 `Not read`를 합친다. 100개를 넘은 수는 `unread_lost`이고, 보고서에 "다시 바뀌기 전에는 보지 않음"이라고 쓴다.
- 무시한 항목은 파일이 없거나 함수 이름이 파일에 나오지 않으면 지운다.
- 장부의 커밋은 `scan` 결과의 `head`다. `save` 시점의 HEAD를 쓰면 그 사이 커밋을 놓친다.
- 비용을 재다가 나는 오류는 저장을 막지 않고 "알 수 없음"이 된다.
- 보고서 순서는 spec의 "보고서" 절을 따른다. 프로필 린트 명령의 규칙별 건수는 항상 싣고, `fallback`이면 lint 칸 안내를, `changed_files`면 경고를 싣는다.

- [ ] **Step 1: 실패하는 테스트 쓰기**

```python
def test_new_still_resolved_unchecked(self)     # 네 상태가 outcome과 장부에 맞게 들어감, 해결된 항목은 장부에서 빠짐
def test_ids_are_not_reused(self)               # next_id 8, H7 해결 + 새 항목 하나 → H8
def test_finding_beats_a_resolved_answer(self)
def test_ignored_item_stays_silent(self)
def test_ignore_between_scan_and_save_is_kept(self)
def test_commit_between_scan_and_save_is_seen_next_time(self)  # 장부 커밋 == scan의 head
def test_eleventh_item_goes_back_to_unread(self)
def test_missing_file_is_gone(self)             # 열린 항목은 "gone", 무시한 항목은 조용히 지워짐
def test_finding_in_an_unknown_file_is_dropped(self)
def test_unread_is_carried_and_capped(self)     # 105개 → 100개, unread_lost == 5, 보고서에 5가 나옴
def test_malformed_results_change_nothing(self) # STATUS 없음, 제목 없음, 심각도 P9, 근거 없는 resolved: 코드 1, HEALTH.md 바이트 동일
def test_suggestions_are_three_at_most_and_not_stored(self)
def test_cost_from_a_pane_session(self)         # 가짜 transcript의 비용이 장부와 보고서에 있음
def test_unknown_cost_does_not_stop_the_save(self)
def test_report_names_what_was_not_checked(self)       # lint skipped 이유가 보고서에 있음
```

- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 위 함수와 `save` 명령 구현**
- [ ] **Step 4: 통과 확인** → `OK`
- [ ] **Step 5: 커밋** "check-health 결과 저장과 보고서"

### Task 5: 에이전트, 스킬, 게이트, 문서

**Files:**
- Create: `agents/health-reviewer.md`, `skills/check-health/SKILL.md`
- Modify: `hooks/gate.py:35`, `hooks/test_gate.py`, `scripts/await_work.py`, `scripts/test_await_work.py`, `reference/standalone.md`, `skills/help/SKILL.md`, `README.md`, `README.ko.md`, `CLAUDE.md`, `.claude-plugin/plugin.json`, `../../.claude-plugin/marketplace.json`

- [ ] **Step 1: 실패하는 테스트 쓰기**

```python
# test_gate.py, test_write_boundaries 아래
def test_health_reviewer_writes_only_its_work_file(self):
    base = os.path.join(self.home, ".the-factory")
    self.assertEqual(self.write("health-reviewer", os.path.join(base, "work", "health-api.md")), "allow")
    self.assertEqual(self.write("health-reviewer", os.path.join(base, "HEALTH.md")), "deny")
    self.assertEqual(self.write("health-reviewer", os.path.join(self.repo, "src", "a.py")), "deny")

# test_await_work.py: role="health-reviewer", "STATUS: DONE" → 0
# test_health.py: agents/health-reviewer.md의 작업 파일 예시 블록을 꺼내 parse_result가 받아들이는지 확인
```

- [ ] **Step 2: 실패 확인.** 세 테스트 파일에서 새 테스트만 실패
- [ ] **Step 3: 게이트와 대기 스크립트.** `READ_ONLY_ROLES`에 `"health-reviewer"`, `TERMINAL`에 `"health-reviewer": ("DONE",)`를 넣는다.
- [ ] **Step 4: `agents/health-reviewer.md`.** frontmatter는 `model: sonnet`, `effort: medium`, `maxTurns: 40`, `tools: Read, Grep, Glob, Bash, Write`. 본문은 `agents/risk-reviewer.md`의 구성(역할, Rules, Boundaries, Work file, Contract)을 따르고 spec의 "2단계" 규칙을 모두 담는다. 작업 파일 예시는 Task 4 형식에 각 표마다 예시 한 줄을 넣은 완성된 블록이다. 읽지 못한 범위는 추측하지 말고 `Not read`에 적게 한다.
- [ ] **Step 5: `skills/check-health/SKILL.md`.** `disable-model-invocation: true`, `argument-hint: "[scan | ignore <id> <reason>] [path]"`. 순서:
  1. 인자를 해석하고 `reference/standalone.md`로 저장소를 정한다. `ignore`면 `health.py ignore`를 부르고 끝낸다.
  2. 홈이 있으면 `H/.the-factory/work/health-<repo>.{scan.json,brief.md,md}`, 없으면 `mktemp -d` 폴더의 `scan.json`과 `brief.md`를 쓴다. 시작 전에 지난 작업 파일이 있으면 지우지 말고 보여 준 뒤 덮어쓸지 묻는다. 저장에 실패한 결과일 수 있기 때문이다.
  3. `health.py scan`을 돌린다. `scan` 모드이거나 볼 것이 없으면 요약을 보여 주고 끝낸다.
  4. `the-factory:health-reviewer`를 `Read your brief at <brief> and carry it out. Work file: <work>`로 띄운다. 게이트가 막으면 `standalone.md`의 Panes를 따르되 `usage.py open`은 쓰지 않고 세션 ID만 기억해 `save --session`에 넘긴다.
  5. 홈이 있으면 `health.py save`의 출력을 그대로 보여 준다. 없으면 에이전트의 답과 `scan`의 린트, 검사 안 한 항목을 보여 주고, 기억하려면 `init`이 필요하다고 알린다.
  6. 성공하면 이번에 만든 파일만 지운다. 실패하면 남기고 경로를 알린다. 항목을 고치지 않는다.
- [ ] **Step 6: 문서.** `standalone.md` 첫 문단에 check-health만 `HEALTH.md`와 `work/`에 쓴다는 예외를 적는다. `help`와 두 README에 명령 세 형태, Agents 표, 파일 구조의 `HEALTH.md`를 넣는다. `CLAUDE.md`에는 `health.py`의 역할, 장부 형식이 바뀌면 파서도 바꿔야 한다는 점, 에이전트 수 열둘을 적는다. `plugin.json`은 1.6.0으로 올리고, 두 json 설명의 `nine`을 `twelve`로 고친다.
- [ ] **Step 7: 전체 테스트를 나눠서 동시에 돌리기**

```bash
for t in "hooks test_*.py" "scripts test_check.py" "scripts test_ui_probe.py" "scripts test_usage.py" "scripts test_await_work.py" "scripts test_health.py" "skills/dashboard test_*.py"; do set -- ${=t}; (python3 -m unittest discover -s "$1" -p "$2" > "/tmp/ch-${1//\//-}-${2//\*/all}.log" 2>&1; echo "$t: $?") & done; wait
```

Expected: 일곱 줄 모두 `: 0` (zsh 문법이다)

- [ ] **Step 8: 커밋** "check-health 스킬과 에이전트 (1.6.0)"

### Task 6: 실제로 한 번 돌리기

이 스킬은 사람만 시작할 수 있으므로 사용자가 직접 입력한다. API 정가로 약 $0.8로 추정한다.

- [ ] **Step 1:** 사용자가 `claude --plugin-dir <저장소>/plugins/the-factory`로 연 세션에서 `/the-factory:check-health scan nic-marketplace`를 돌린다. 읽을 범위와 린트 결과가 나오고 `HEALTH.md`는 생기지 않는다.
- [ ] **Step 2:** `/the-factory:check-health nic-marketplace`를 돌린다. 보고서와 `HEALTH.md`가 맞고, `work/`에 `health-*` 파일이 없으며, 저장소의 `git status --short`가 전과 같다.
- [ ] **Step 3:** 보고 항목을 코드와 대조하고, 틀린 항목 수와 실제 비용을 이슈 #42에 적을 초안으로 정리한다. 게시는 사용자가 확인한 뒤에 한다.
