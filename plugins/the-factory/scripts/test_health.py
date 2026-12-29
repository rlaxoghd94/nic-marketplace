"""Tests for health.py. They build a scratch home with a real git repository and run the script.

    python3 -m unittest discover -s scripts -p 'test_health.py' -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import health
import health_map
import health_run
import test_usage

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "health.py")
AGENT = os.path.join(os.path.dirname(os.path.dirname(SCRIPT)), "agents", "health-reviewer.md")

PROJECT = r"""# 프로젝트 프로필

language: ko
mode: workspace

## 저장소

| repo | path | default-branch | format | lint | test | build | test-paths |
| --- | --- | --- | --- | --- | --- | --- | --- |
| api | api | main | UNKNOWN | `ruff check . \| head` | UNKNOWN | UNKNOWN | tests/** |

## UI

| repo | ui-paths | serve | url | pages | widths |
| --- | --- | --- | --- | --- | --- |
"""

# A section as 1.6.0 wrote it.
OLD_LEDGER = """## api
마지막 점검: 2026-12-28, 커밋 6456ad3, 에이전트 비용 $0.51, 다음 ID H8

### 열린 항목
| ID | 심각도 | 위치 | 종류 | 문제가 되는 상황 | 처음 발견 |
| --- | --- | --- | --- | --- | --- |
| H3 | P1 | `src/a.py` load | bug | 빈 입력이면 죽음 | 2026-12-21 |

### 무시한 항목
| ID | 위치 | 종류 | 이유 |
| --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | 그대로 둠 |

### 아직 못 읽은 범위
- src/a.py L10-90
- 그 밖에 3개
"""

OLD_LEDGER_EN = """## api
Last check: 2026-12-28, commit 6456ad3, agent cost $0.51, next ID H8

### Open items
| ID | Severity | Location | Kind | When it goes wrong | First seen |
| --- | --- | --- | --- | --- | --- |
| H3 | P1 | `src/a.py` load | bug | dies on empty input | 2026-12-21 |

### Ignored items
| ID | Location | Kind | Reason |
| --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | on purpose |

### Not read yet
- src/a.py L10-90
- and 3 more
"""

# A section of format 2, to the letter: one item with everything and one of a tool.
GOOD_LEDGER = """## api
마지막 점검: 2026-12-29, 커밋 abc1234, 에이전트 비용 $1.20, 다음 ID H11
검토 상태: 못 읽은 파일 2개

### 열린 항목
| ID | 심각도 | 제목 | 위치 | 종류 | 찾은 방법 | 처음 발견 | 열린 점검 수 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H7 | P0 | 만료된 토큰이 통과함 | `auth/jwt.py` verify | security | review | 2026-12-21 | 2 |
| H10 | P2 | F841 · 43 places | `-` F841 | maintenance | lint | 2026-12-29 | 1 |

### 무시한 항목
| ID | 위치 | 종류 | 찾은 방법 | 이유 |
| --- | --- | --- | --- | --- |
| H2 | `a.py` - | maintenance | review | 그대로 둠 |

### 항목 상세

#### H7
문제: `verify`가 `exp`를 보지 않는다.
고칠 방향: 옵션을 지운다.
근거:
- `auth/jwt.py:88` `jwt.decode(raw)`
  - exp를 읽지 않음
- `auth/jwt.py:90` `return True`

#### H10
근거: 43곳 중 1곳:
- `a.py:1` `x = 1`
다시 뽑기: `ruff check .`
"""


def sh(cwd, *args, env=None):
    return subprocess.run(list(args), cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


def item(**over):
    return dict(dict(id="H3", severity="P1", path="src/a.py", function="load", kind="bug",
                     title="빈 입력이면 죽음", source="review", since="2026-12-21", checks=1, problem="", fix="",
                     evidence=[], evidence_total=0, rerun=""), **over)


def place(path="a.py", line=1, code="x = 1", note=""):
    return dict(path=path, line=line, code=code, note=note)


class Home(unittest.TestCase):
    """A workspace home H (Korean) with one registered repository `api`."""

    def setUp(self):
        self.home = self.scratch()
        os.makedirs(os.path.join(self.home, ".the-factory"))
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT)
        self.repo = os.path.join(self.home, "api")
        self.init(self.repo)
        self.commit({"a.py": "x = 1\n"})
        self.ledger = os.path.join(self.home, ".the-factory", "HEALTH.md")

    def scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return os.path.realpath(tmp.name)

    def init(self, repo):
        os.makedirs(repo, exist_ok=True)
        sh(repo, "git", "init", "-q", "-b", "main")

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def get(self, path):
        with open(path, "rb") as f:
            return f.read()

    def read(self, path):
        return self.get(path).decode()

    def commit(self, files, days_ago=0):
        for name, text in files.items():
            self.put(os.path.join(self.repo, name), text)
        when = "%d +0000" % (time.time() - days_ago * 86400)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
           "commit", "-q", "-m", "c", env=dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when))

    def run_it(self, *args):
        out = subprocess.run([sys.executable, "-B", SCRIPT] + list(args), capture_output=True, text=True, timeout=30)
        return out.returncode, out.stdout, out.stderr

    def store(self, lang="ko", name="api", **fields):
        health.store_section(self.home, name, health.Section(**fields), lang)


class Ledger(Home):
    def refused_at(self, text, number):
        """The ledger `text` is refused for its line `number`, and nothing can be written over it."""
        self.put(self.ledger, text)
        with self.assertRaisesRegex(health.HealthError, r"HEALTH\.md:%d:" % number, msg=text):
            health.load_section(self.home, "api")
        self.assertEqual(self.read(self.ledger), text)

    def test_round_trip(self):
        s = health.Section(
            commit="6456ad3", date="2026-12-28", cost="$0.51", next_id=8, status="3",
            open=[item(path="src/한글 이름.py", title="a | b\n이면 빈 값", problem="c | d\n이면")],
            ignored=[dict(id="H2", path="a.py", function="-", kind="maintenance", source="review", reason="그대로 둠")])
        health.store_section(self.home, "api", s, "ko")
        got = health.load_section(self.home, "api")
        self.assertEqual((got.open[0]["title"], got.open[0]["problem"]), ("a | b 이면 빈 값", "c | d 이면"))
        self.assertEqual((got.open[0]["path"], got.status, got.ignored, got.next_id),
                         (s.open[0]["path"], "3", s.ignored, 8))
        self.assertEqual((got.commit, got.date, got.cost), ("6456ad3", "2026-12-28", "$0.51"))

    def test_round_trip_with_details(self):
        one = item(title="Expired tokens are accepted", source="review", checks=2, problem="`verify` skips exp.",
                   fix="Remove the option.", rerun="", evidence_total=2,
                   evidence=[{"path": "a.py", "line": 1, "code": "x = 1", "note": "never read"},
                             {"path": "a.py", "line": 1, "code": "x = 1", "note": ""}])
        section = health.Section(commit="abc1234", date="2026-12-29", cost="$1.20", status="", open=[one])
        health.store_section(self.home, "api", section, "ko")
        self.assertEqual(health.load_section(self.home, "api").open, [one])

    def test_the_format_to_the_letter(self):
        self.put(self.ledger, GOOD_LEDGER)
        got = health.load_section(self.home, "api")
        self.assertEqual(got, health.Section(
            commit="abc1234", date="2026-12-29", cost="$1.20", status="2", next_id=11,
            open=[item(id="H7", severity="P0", title="만료된 토큰이 통과함", path="auth/jwt.py", function="verify",
                       kind="security", checks=2, problem="`verify`가 `exp`를 보지 않는다.", fix="옵션을 지운다.",
                       evidence_total=2, evidence=[place("auth/jwt.py", 88, "jwt.decode(raw)", "exp를 읽지 않음"),
                                                   place("auth/jwt.py", 90, "return True")]),
                  item(id="H10", severity="P2", title="F841 · 43 places", path="-", function="F841",
                       kind="maintenance", source="lint", since="2026-12-29", evidence=[place()], evidence_total=43,
                       rerun="ruff check .")],
            ignored=[dict(id="H2", path="a.py", function="-", kind="maintenance", source="review",
                          reason="그대로 둠")]))
        health.store_section(self.home, "api", got, "ko")
        self.assertEqual(self.read(self.ledger), GOOD_LEDGER)

    def test_1_6_ledger_is_migrated(self):
        self.put(self.ledger, OLD_LEDGER)
        got = health.load_section(self.home, "api")
        self.assertEqual([(i["title"], i["problem"], i["source"], i["checks"]) for i in got.open],
                         [("빈 입력이면 죽음", "빈 입력이면 죽음", "review", 1)])
        self.assertEqual((got.open[0]["evidence"], got.open[0]["evidence_total"], got.next_id), ([], 0, 8))
        self.assertEqual((got.ignored[0]["source"], got.ignored[0]["reason"]), ("review", "그대로 둠"))
        health.store_section(self.home, "api", got, "ko")
        self.assertNotIn("못 읽은 범위", self.read(self.ledger))
        self.assertEqual(health.load_section(self.home, "api"), got)

    def test_english_1_6_ledger_is_migrated(self):
        self.put(self.ledger, OLD_LEDGER_EN)
        got = health.load_section(self.home, "api")
        self.assertEqual((got.open[0]["title"], got.open[0]["problem"]), ("dies on empty input",) * 2)
        self.store("en", open=got.open, ignored=got.ignored)
        self.assertNotIn("Not read yet", self.read(self.ledger))

    def test_what_is_no_range_of_a_1_6_ledger_is_not_thrown_away(self):
        number = OLD_LEDGER.count("\n") + 1
        self.refused_at(OLD_LEDGER + "내가 적은 글\n", number)
        self.refused_at(OLD_LEDGER + "### 내 메모\n", number)

    def test_evidence_without_a_note_has_no_note_line(self):
        self.store(open=[item(evidence=[place(), place(line=2, note="왜")], evidence_total=2)])
        self.assertIn("근거:\n- `a.py:1` `x = 1`\n- `a.py:2` `x = 1`\n  - 왜\n", self.read(self.ledger))

    def test_more_evidence_than_is_listed(self):
        one = item(evidence=[place(line=n) for n in (1, 2, 3)], evidence_total=43)
        for lang, line in (("ko", "\n근거: 43곳 중 3곳:\n"), ("en", "\nEvidence: 43 places, first 3:\n")):
            self.store(lang, open=[one])
            self.assertIn(line, self.read(self.ledger))
            self.assertEqual(health.load_section(self.home, "api").open, [one])

    def test_rerun_command_is_kept_as_it_is(self):
        one = item(rerun="grep 'a  b' `ls | head`")
        self.store(open=[one])
        self.assertIn("\n다시 뽑기: `grep 'a  b' `ls | head``\n", self.read(self.ledger))
        self.assertEqual(health.load_section(self.home, "api").open, [one])

    def test_code_of_evidence(self):
        for code, wanted in (("  a = `b`  # c", "a = 'b'  # c"), ("", ""), ("x\x0cy\u2028z", "x y z")):
            self.store(open=[item(evidence=[place("a `b` c:3.py", 7, code)], evidence_total=1)])
            self.assertEqual(health.load_section(self.home, "api").open[0]["evidence"],
                             [place("a `b` c:3.py", 7, wanted)])

    def test_items_without_a_file(self):
        items = [item(id="H1", path="-", function="F841", kind="maintenance", source="lint"),
                 item(id="H2", path="-", function="api ↔ web", kind="maintenance", source="cycle")]
        ignored = [dict(id="H4", path="-", function="E9", kind="bug", source="lint", reason="r")]
        self.store(open=items, ignored=ignored)
        self.assertIn("| `-` F841 |", self.read(self.ledger))
        got = health.load_section(self.home, "api")
        self.assertEqual((got.open, got.ignored), (items, ignored))

    def test_english_ledger_saved_in_korean(self):
        fields = dict(status="0", open=[item(problem="p", fix="f", evidence=[place()], evidence_total=1, rerun="r")])
        self.store("en", **fields)
        text = self.read(self.ledger)
        for wanted in ("Coverage: everything read\n", "### Open items\n", "### Item details\n", "Problem: p\n",
                       "Fix: f\n", "Evidence:\n", "Rerun: `r`\n"):
            self.assertIn(wanted, text)
        got = health.load_section(self.home, "api")
        self.assertEqual((got.status, got.open), (fields["status"], fields["open"]))
        health.store_section(self.home, "api", got, "ko")
        text = self.read(self.ledger)
        for wanted in ("검토 상태: 전체를 읽음\n", "### 열린 항목\n", "### 항목 상세\n", "문제: p\n", "고칠 방향: f\n",
                       "근거:\n", "다시 뽑기: `r`\n"):
            self.assertIn(wanted, text)
        self.assertNotRegex(text, "Open|Item|Problem|Coverage|Evidence")
        self.assertEqual(health.load_section(self.home, "api"), got)

    def test_status_line(self):
        for lang, status, line in (("ko", "4", "검토 상태: 못 읽은 파일 4개"), ("en", "4", "Coverage: 4 files not read"),
                                   ("en", "0", "Coverage: everything read")):
            self.store(lang, status=status)
            self.assertEqual(self.read(self.ledger).split("\n")[2], line)
            self.assertEqual(health.load_section(self.home, "api").status, status)
        self.store()
        self.assertNotIn("검토 상태", self.read(self.ledger))

    def test_more_than_ten_items_are_all_kept(self):
        items = [item(id="H%d" % n, function="f%d" % n) for n in range(1, 12)]
        self.store(open=items)
        self.assertEqual(health.load_section(self.home, "api").open, items)

    def test_item_without_a_detail_block(self):
        self.put(self.ledger, GOOD_LEDGER[:GOOD_LEDGER.index("#### H7")])
        got = health.load_section(self.home, "api").open[0]
        self.assertEqual((got["problem"], got["fix"], got["evidence"], got["evidence_total"], got["rerun"]),
                         ("", "", [], 0, ""))

    def test_broken_detail_block_stops(self):
        self.put(self.ledger, GOOD_LEDGER.replace("문제: ", "문 제: "))
        with self.assertRaisesRegex(health.HealthError, r"HEALTH\.md:\d+"):
            health.load_section(self.home, "api")

    def test_broken_lines_of_format_2_are_named(self):
        # what stands in the good ledger, what a hand made of it, how many lines below the first one the bad line is
        for old, new, below in (
                ("#### H10", "#### H99", 0), ("#### H10", "#### H7", 0), ("#### H7", "#### 7", 0),
                ("#### H7\n", "", 0), ("### 항목 상세", "### 상세", 0), ("문제: `", "문 제: `", 0),
                ("문제: `", "문제:`", 0), ("고칠 방향: 옵션을 지운다.", "옵션을 지운다.", 0),
                ("고칠 방향: 옵션을 지운다.", "문제: 둘째 문제", 0), ("근거:\n- `auth", "- `auth", 0),
                ("`auth/jwt.py:88`", "`auth/jwt.py`", 0), ("`auth/jwt.py:88`", "auth/jwt.py:88", 0),
                ("  - exp를", "- exp를", 0), ("  - exp를 읽지 않음", "  - 하나\n  - 둘", 1),
                ("근거: 43곳 중 1곳:", "근거: 43곳 중 2곳:", 0), ("근거: 43곳 중 1곳:", "근거: 1곳 중 1곳:", 0),
                ("근거: 43곳 중 1곳:", "근거: 여러 곳 중 1곳:", 0), ("다시 뽑기: `ruff check .`", "다시 뽑기: ruff", 0),
                ("다시 뽑기: `ruff check .`", "다시 뽑기: `ruff check .`\n고칠 방향: 늦은 줄", 1),
                ("검토 상태: 못 읽은 파일 2개", "검토 상태: 좋음", 0), ("| 2 |\n", "| 두 번 |\n", 0),
                ("| lint |", "| luck |", 0), ("| H10 |", "| H7 |", 0), ("| 제목 |", "| 이름 |", 0),
                ("| F841 · 43 places ", "", 0), ("| F841 · 43 places | `-` F841 ", "", 0)):
            self.assertIn(old, GOOD_LEDGER)
            at = GOOD_LEDGER[:GOOD_LEDGER.index(old)].count("\n") + 1
            with self.subTest(old=old, new=new):
                self.refused_at(GOOD_LEDGER.replace(old, new, 1), at + below)

    def test_a_table_without_its_column_titles_stops(self):
        titles = next(line for line in GOOD_LEDGER.split("\n") if "| 제목 |" in line)
        self.refused_at(GOOD_LEDGER.replace(titles + "\n| --- | --- | --- | --- | --- | --- | --- | --- |\n", ""), 6)

    def test_item_key(self):
        one = item(function="`load()`")
        self.assertEqual(health.item_key(one), ("src/a.py", "load", "bug"))
        for source in ("lint", "cycle", "complexity"):
            self.assertEqual(health.item_key(item(source=source)), (source, "src/a.py", "load"))

    def test_ledger_of_a_scratch_folder(self):
        folder = self.scratch()
        self.assertEqual(health.ledger_path(folder), os.path.join(folder, "HEALTH.md"))
        self.assertEqual(health.ledger_path(self.home), self.ledger)
        section = health.Section(commit="abc1234", open=[item()], next_id=4)
        health.store_section(folder, "api", section, "ko")
        self.assertEqual(health.load_section(folder, "api"), section)
        self.assertEqual(os.listdir(folder), ["HEALTH.md"])
        self.put(os.path.join(folder, "HEALTH.md"), "## api\nx\n")
        with self.assertRaisesRegex(health.HealthError, r"HEALTH\.md:2:"):
            health.load_section(folder, "api")

    def test_every_language_has_the_same_strings(self):
        self.assertEqual(set(health.STR["en"]), set(health.STR["ko"]))

    def test_spaces_and_pipes_in_a_path_survive(self):
        path = "a  b|c.py"
        self.store(open=[item(path=path, evidence=[place(path)], evidence_total=1)])
        got = health.load_section(self.home, "api").open[0]
        self.assertEqual((got["path"], got["evidence"][0]["path"]), (path, path))

    def test_backticks_are_dropped_from_a_function_name(self):
        self.store(open=[item(path="a.py", function="`load` method")])
        got = health.load_section(self.home, "api").open[0]
        self.assertEqual((got["path"], got["function"]), ("a.py", "load method"))

    def test_what_would_not_load_is_not_written(self):
        self.store(open=[item()])
        before = self.get(self.ledger)
        ignored = dict(id="7", path="a.py", function="-", kind="bug", source="review", reason="r")
        for fields in (dict(open=[item(id="3")]), dict(open=[item(severity="P7")]), dict(open=[item(path="")]),
                       dict(open=[item(source="luck")]), dict(open=[item(checks=0)]), dict(open=[item(), item()]),
                       dict(open=[item(path="a\x0cb.py")]), dict(open=[item(evidence=[place("")])]),
                       dict(open=[item(evidence=[place("a\nb.py")])]), dict(open=[item(evidence=[place(line=0)])]),
                       dict(ignored=[ignored]), dict(status="좋음")):
            with self.assertRaises(health.HealthError, msg=fields):
                self.store(**fields)
            self.assertEqual(self.get(self.ledger), before)

    def test_english_headings_are_read_too(self):
        self.store("en", open=[item()])
        self.assertIn(b"### Open items", self.get(self.ledger))
        self.assertEqual(health.load_section(self.home, "api").open, [item()])

    def test_no_file_or_no_section_is_an_empty_section(self):
        self.assertEqual(health.load_section(self.home, "api"), health.Section())
        self.store(name="web", open=[item()])
        self.assertEqual(health.load_section(self.home, "api"), health.Section())

    def test_other_repository_is_untouched(self):
        before = "손으로 쓴 머리말\r\n\r\n## web\r\n아무 글이나  |  그대로\r\n\r\n"
        after = "## zzz\n끝 줄, 개행 없음"
        self.put(self.ledger, before + "## api\n\n" + after)
        self.store(open=[item()])
        self.store(open=[item(severity="P0")])
        data = self.get(self.ledger)
        self.assertTrue(data.startswith((before + "## api\n").encode()), data)
        self.assertTrue(data.endswith(("\n\n" + after).encode()), data)
        self.assertEqual(data.count(b"## api"), 1)
        self.assertEqual(health.load_section(self.home, "api").open, [item(severity="P0")])
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.ledger))), ["HEALTH.md", "PROJECT.md"])

    def test_next_id_is_past_every_id_in_use(self):
        self.store(next_id=2, open=[item(id="H9")])
        self.assertEqual(health.load_section(self.home, "api").next_id, 10)

    def test_a_broken_ledger_names_the_line(self):
        self.store(open=[item()])
        good = self.get(self.ledger).decode()
        for old, new in (("| P1 |", "| P7 |"), ("| H3 |", "| 3 |"), ("다음 ID H4", "다음 ID 4"),
                         ("`src/a.py` load", "src/a.py load"), ("| H3 |", "H3 |"), ("| bug |", "| style |"),
                         ("### 열린 항목", "### 메모")):
            self.assertIn(old, good)
            self.put(self.ledger, good.replace(old, new))
            number = next(n for n, line in enumerate(good.split("\n"), 1) if old in line)
            with self.assertRaisesRegex(health.HealthError, "HEALTH.md:%d:" % number):
                health.load_section(self.home, "api")

    def test_an_unknown_kind_of_an_ignored_item_names_the_line(self):
        self.store(ignored=[dict(id="H2", path="a.py", function="-", kind="security", source="review", reason="r")])
        text = self.get(self.ledger).decode().replace("| security |", "| Security |")
        self.put(self.ledger, text)
        number = next(n for n, line in enumerate(text.split("\n"), 1) if "Security" in line)
        with self.assertRaisesRegex(health.HealthError, "HEALTH.md:%d:" % number):
            health.load_section(self.home, "api")

    def test_the_file_mode_is_kept(self):
        self.store()
        self.assertEqual(os.stat(self.ledger).st_mode & 0o777, 0o644)
        os.chmod(self.ledger, 0o640)
        self.store(open=[item()])
        self.assertEqual(os.stat(self.ledger).st_mode & 0o777, 0o640)

    def test_pipe_rows(self):
        self.assertEqual(health.pipe_rows("text\n| a \\| b | c |\n| --- | --- |\n| d |  |\n"),
                         [["a | b", "c"], ["d", ""]])


class Ignore(Home):
    def test_ignore_moves_the_item_with_its_reason(self):
        self.store(commit="6456ad3", next_id=8, open=[item(), item(id="H4")])
        code, out, err = self.run_it("ignore", self.repo, "H3", "--reason", "의도한 | 동작")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("H3", out)
        got = health.load_section(self.home, "api")
        self.assertEqual([i["id"] for i in got.open], ["H4"])
        self.assertEqual(got.ignored, [dict(id="H3", path="src/a.py", function="load", kind="bug",
                                            source="review", reason="의도한 | 동작")])
        self.assertEqual((got.next_id, got.commit), (8, "6456ad3"))

    def test_ignore_needs_a_reason_and_a_known_id(self):
        self.store(open=[item()])
        before = self.get(self.ledger)
        for ident, reason in (("H3", "  "), ("H99", "why")):
            code, _, err = self.run_it("ignore", self.repo, ident, "--reason", reason)
            self.assertEqual(code, 1)
            self.assertTrue(err.strip())
            self.assertEqual(self.get(self.ledger), before)

    def test_broken_table_stops_and_keeps_the_file(self):
        self.store(open=[item()])
        self.put(self.ledger, self.get(self.ledger).decode().replace(" bug |", ""))
        before = self.get(self.ledger)
        code, _, err = self.run_it("ignore", self.repo, "H3", "--reason", "why")
        self.assertEqual(code, 1)
        self.assertIn("HEALTH.md:", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.get(self.ledger), before)


class Finding(Home):
    def test_profile_reads_the_repos_table(self):
        self.assertEqual(health.profile(self.home, self.repo),
                         {"name": "api", "lint": "ruff check . | head", "lang": "ko"})

    def test_profile_without_a_row_or_a_lint_command(self):
        other = os.path.join(self.home, "web")
        self.init(other)
        self.assertEqual(health.profile(self.home, other), {"name": "web", "lint": None, "lang": "ko"})
        self.assertEqual(health.profile(None, other), {"name": "web", "lint": None, "lang": "en"})
        path = os.path.join(self.home, ".the-factory", "PROJECT.md")
        for empty in ("UNKNOWN", "-", "", "`UNKNOWN`"):
            self.put(path, PROJECT.replace(r"`ruff check . \| head`", empty))
            self.assertIsNone(health.profile(self.home, self.repo)["lint"], empty)

    def repository(self, path, *folders):
        repo = os.path.join(path, *folders)
        self.init(repo)
        sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
           "commit", "-q", "--allow-empty", "-m", "c")
        return repo

    def worktree(self, repo):
        tree = os.path.join(self.scratch(), "wt")
        sh(repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        return tree

    def name(self, top, home=None):
        return health.profile(home or self.home, top)["name"]

    def test_unregistered_repositories_are_named_by_their_path(self):
        for folder in ("work", "play"):
            repo = self.repository(self.home, folder, "api")
            self.assertEqual(self.name(repo), folder + "/api")
            self.assertEqual(self.name(self.worktree(repo)), folder + "/api")
        self.assertEqual(self.name(self.repo), "api")

    def test_submodules_are_named_by_their_own_folder(self):
        source, outer = self.repository(self.scratch(), "source"), self.repository(self.home, "outer")
        for path in ("libs/m1", "libs/m2"):
            sh(outer, "git", "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", source, path)
            module = os.path.join(outer, path)
            self.assertEqual(self.name(module), "outer/" + path)
            self.assertEqual(self.name(self.worktree(module)), "outer/" + path)
            self.assertEqual(health.profile(None, module)["name"], os.path.basename(path))

    def test_repository_whose_git_directory_is_elsewhere(self):
        # git does not say where the main worktree is, so the git directory names them all
        repo, folder = os.path.join(self.home, "sep"), os.path.join(self.home, "gits", "sep.git")
        os.makedirs(os.path.dirname(folder))
        sh(self.home, "git", "init", "-q", "--separate-git-dir", folder, repo)
        self.repository(repo)
        self.assertEqual([self.name(repo), self.name(self.worktree(repo))], ["gits/sep.git"] * 2)

    def test_home_that_is_the_repository_is_named_by_its_folder(self):
        home = self.repository(self.scratch(), "solo")
        self.put(os.path.join(home, ".the-factory", "PROJECT.md"), PROJECT)
        self.put(os.path.join(home, ".git", "info", "the-factory-home"), home + "\n")
        self.assertEqual(self.name(home, home), "solo")
        self.assertEqual(self.name(self.worktree(home), home), "solo")

    def test_worktree_that_is_its_own_home_keeps_the_name(self):
        repo = self.repository(self.scratch(), "solo")
        tree = self.worktree(repo)
        self.put(os.path.join(tree, ".the-factory", "PROJECT.md"), PROJECT)
        self.assertEqual(self.name(tree, health.find_home(tree)), "solo")

    def test_a_name_that_is_taken_stops(self):
        path = os.path.join(self.home, ".the-factory", "PROJECT.md")
        self.repository(self.home, "work", "api")
        for lang in health.STR:
            text = PROJECT.replace("language: ko", "language: " + lang)
            self.put(path, text.replace("| api | api |", "| api | work/api |"))
            for command in (("scan", self.repo), ("ignore", self.repo, "H1", "--reason", "why")):
                code, out, err = self.run_it(*command)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(health.STR[lang]["name_taken"].format(top=self.repo, name="api"), err)
                self.assertIn("PROJECT.md", err)

    def test_the_name_of_an_unregistered_home_is_taken_too(self):
        self.init(self.home)
        inner = self.repository(self.home, os.path.basename(self.home))
        with self.assertRaises(health.HealthError):
            self.name(inner)
        path = os.path.join(self.home, ".the-factory", "PROJECT.md")
        self.put(path, PROJECT.replace("| api | api |", "| root | . |"))
        self.assertEqual(self.name(inner), os.path.basename(self.home))

    def test_a_name_with_a_slash_is_read_back(self):
        repo = self.repository(self.home, "work", "api")
        self.store(name="play/api", open=[item(id="H1")])
        self.store(name="work/api", open=[item()])
        self.assertEqual(self.run_it("ignore", repo, "H3", "--reason", "why")[0], 0)
        self.assertEqual([i["id"] for i in health.load_section(self.home, "work/api").ignored], ["H3"])
        self.assertEqual([i["id"] for i in health.load_section(self.home, "play/api").open], ["H1"])

    def test_worktree_uses_the_same_section(self):
        tree = os.path.join(self.scratch(), "wt")
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        self.assertEqual(health.profile(self.home, tree)["name"], "api")

    def test_worktree_of_a_tracked_home_writes_the_main_ledger(self):
        # single mode with `.the-factory/` committed: the worktree has a PROJECT.md of its own
        profile = os.path.join(self.repo, ".the-factory", "PROJECT.md")
        self.commit({profile: PROJECT.replace("| api | api |", "| api | . |")})
        self.put(os.path.join(self.repo, ".git", "info", "the-factory-home"), self.repo + "\n")
        health.store_section(self.repo, "api", health.Section(open=[item()]), "ko")
        ledger = os.path.join(self.repo, ".the-factory", "HEALTH.md")
        self.commit({})
        tree = os.path.join(self.scratch(), "wt")
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        in_tree = os.path.join(tree, ".the-factory", "HEALTH.md")
        before = self.get(in_tree)
        code, _, err = self.run_it("ignore", tree, "H3", "--reason", "why")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("why".encode(), self.get(ledger))
        self.assertEqual(self.get(in_tree), before)

    def test_worktree_without_a_marker_keeps_its_own_home(self):
        self.commit({os.path.join(self.repo, ".the-factory", "PROJECT.md"): PROJECT})
        tree = os.path.join(self.scratch(), "wt")
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        self.assertEqual(health.find_home(tree), tree)

    def test_home_found_in_a_parent_folder(self):
        self.assertEqual(health.find_home(self.repo), self.home)

    def test_home_found_through_the_marker(self):
        outside = os.path.join(self.scratch(), "lib")
        self.init(outside)
        self.put(os.path.join(outside, ".git", "info", "the-factory-home"), self.home + "\n")
        self.assertEqual(health.find_home(outside), self.home)

    def test_no_home(self):
        outside = os.path.join(self.scratch(), "lib")
        self.init(outside)
        self.assertIsNone(health.find_home(outside))
        code, _, err = self.run_it("ignore", outside, "H1", "--reason", "why")
        self.assertEqual(code, 1)
        self.assertIn("/the-factory:init", err)

    def test_not_a_repository(self):
        with self.assertRaises(health.HealthError):
            health.git(self.scratch(), "rev-parse", "--show-toplevel")


class FakeTools(Home):
    """PATH holds only git, the tools the shell commands call and the fake linters, so no real ruff runs."""

    def setUp(self):
        super().setUp()
        self.bin, self.logs = self.scratch(), self.scratch()
        for tool in ("git", "sh", "sleep", "touch"):
            os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        patch = mock.patch.dict(os.environ, {"PATH": self.bin})
        patch.start()
        self.addCleanup(patch.stop)

    def fake(self, path, out="", code=0):
        """A linter at `path` that logs its arguments, prints `out` and exits with `code`."""
        log = os.path.join(self.logs, os.path.basename(path))
        data = out if isinstance(out, bytes) else out.encode()
        self.put(path, "#!%s\nimport json, sys\n"
                       "open(%r, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                       "sys.stdout.buffer.write(%r)\nsys.exit(%d)\n" % (sys.executable, log, data, code))
        os.chmod(path, 0o755)

    def ruff(self, out="", code=0):
        self.fake(os.path.join(self.bin, "ruff"), out, code)

    def eslint(self, out="[]", code=0):
        self.fake(os.path.join(self.repo, "node_modules", ".bin", "eslint"), out, code)

    def calls(self, name):
        try:
            with open(os.path.join(self.logs, name)) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []


class Lint(FakeTools):
    def lint(self, command=None, files=("a.py",)):
        return health.run_lint(self.repo, command, list(files))

    def skipped(self, got):
        for entry in got["skipped"]:
            for lang in health.STR:
                self.assertIn(entry["what"], health.STR[lang])
        return [(e["what"], e["detail"]) for e in got["skipped"]]

    def test_profile_command_wins(self):
        self.ruff()
        self.commit({"ruff.toml": ""})
        got = self.lint("true", files=["a.py", "b.js"])
        self.assertEqual((got["source"], got["commands"], got["ok"], got["skipped"], got["tail"]),
                         ("profile", ["true"], True, [], ""))
        self.assertEqual(self.calls("ruff"), [])

    def test_repo_config_before_fallback(self):
        self.ruff()
        self.commit({"ruff.toml": ""})
        got = self.lint()
        self.assertEqual((got["source"], got["ok"], got["skipped"]), ("repo", True, []))
        self.assertEqual(self.calls("ruff"),
                         [["check", "--no-cache", "--no-fix", "--output-format", "concise", "."]])

    def test_pyproject_counts_only_with_a_ruff_table(self):
        self.ruff()
        self.commit({"pyproject.toml": "[project]\nname = 'x'\n",
                     "tests/fixtures/p/ruff.toml": "", "mock/.ruff.toml": ""})
        self.assertEqual(self.lint()["source"], "fallback")
        self.commit({"sub/pyproject.toml": "[tool.ruff.lint]\nselect = ['E']\n"})
        self.assertEqual(self.lint()["source"], "repo")

    def test_fallback_uses_bug_rules_only(self):
        self.ruff()
        self.assertEqual(self.lint()["source"], "fallback")
        args = self.calls("ruff")[0]
        for wanted in ("--isolated", "--no-cache", "E9,F,B"):
            self.assertIn(wanted, args)

    def test_nothing_available(self):
        got = self.lint()
        self.assertEqual((got["source"], got["ok"], got["commands"]), ("none", None, []))
        self.assertEqual(self.skipped(got), [("skip_no_linter", "")])

    def test_no_python_files_no_fallback(self):
        self.ruff()
        got = self.lint(files=["a.go"])
        self.assertEqual((got["source"], self.calls("ruff")), ("none", []))

    def test_config_without_its_linter(self):
        self.commit({"ruff.toml": "", "eslint.config.js": ""})
        got = self.lint(files=["a.py", "eslint.config.js"])
        self.assertEqual(got["source"], "none")
        self.assertEqual(self.skipped(got), [("skip_no_exe", "ruff"), ("skip_no_exe", "eslint")])

    def test_javascript_without_eslint_is_reported(self):
        self.ruff()
        got = self.lint(files=["a.py", "web/b.tsx"])
        self.assertEqual(got["source"], "fallback")
        self.assertEqual(self.skipped(got), [("skip_js", "ESLint")])

    def test_python_beside_a_repo_eslint_is_reported(self):
        self.ruff()
        self.eslint()
        self.commit({".eslintrc.json": "{}"})
        got = self.lint(files=["a.py", "b.js"])
        self.assertEqual((got["source"], self.calls("ruff")), ("repo", []))
        self.assertEqual(self.skipped(got), [("skip_python", "ruff")])

    def test_no_ruff_python_is_reported_beside_javascript(self):
        got = self.lint(files=["a.py", "b.js"])
        self.assertEqual(self.skipped(got), [("skip_js", "ESLint"), ("skip_python", "ruff")])

    def test_both_position_formats(self):
        self.ruff("a.py:3: 메시지\na.py:3:7: F841 x\n", code=1)
        got = self.lint()
        self.assertEqual(got["hits"], [{"path": "a.py", "line": 3, "rule": "-", "message": "메시지"},
                                       {"path": "a.py", "line": 3, "rule": "F841", "message": "F841 x"}])
        self.assertEqual((got["ok"], got["tail"]), (False, ""))

    def test_hits_are_relative_however_printed(self):
        self.commit({"src/한글 이름.py": "x = 1\n"})
        self.ruff("%s/a.py:1: x\n./src/한글 이름.py:2: y\n" % self.repo)
        got = self.lint()
        self.assertEqual([h["path"] for h in got["hits"]], ["a.py", "src/한글 이름.py"])
        self.assertFalse(got["ok"])  # found something although it exited 0

    def test_eslint_json(self):
        self.commit({"b.js": "x\n", "eslint.config.mjs": ""})
        self.eslint(json.dumps([{"filePath": os.path.join(self.repo, "b.js"), "messages": [
            {"ruleId": "no-undef", "line": 1, "column": 1, "message": "'x' is not defined."},
            {"ruleId": None, "line": 1, "message": "Parsing error"}]}]), code=1)
        got = self.lint(files=["b.js"])
        self.assertEqual([(h["path"], h["line"], h["rule"]) for h in got["hits"]],
                         [("b.js", 1, "no-undef"), ("b.js", 1, "-")])
        self.assertEqual((got["source"], got["ok"], got["skipped"]), ("repo", False, []))
        self.assertEqual(self.calls("eslint"), [["--format", "json", "."]])

    def test_eslint_that_prints_no_json(self):
        self.commit({"b.js": "x\n", "eslint.config.js": ""})
        self.eslint("Oops: bad config\n", code=2)
        got = self.lint(files=["b.js"])
        self.assertEqual((got["ok"], got["hits"], got["tail"]), (False, [], "Oops: bad config"))

    def test_two_repo_linters_are_joined(self):
        self.commit({"b.js": "x\n", "eslint.config.js": "", "ruff.toml": ""})
        self.ruff()
        self.eslint(json.dumps([{"filePath": os.path.join(self.repo, "b.js"),
                                 "messages": [{"ruleId": "semi", "line": 1, "message": "m"}]}]), code=1)
        got = self.lint(files=["a.py", "b.js"])
        self.assertEqual((got["ok"], [h["rule"] for h in got["hits"]], len(got["commands"])), (False, ["semi"], 2))

    def test_one_of_two_repo_linters_cannot_run(self):
        self.commit({"b.js": "x\n", "eslint.config.js": "", "ruff.toml": ""})
        self.ruff()
        self.eslint(code=127)
        got = self.lint(files=["a.py", "b.js"])
        self.assertTrue(got["ok"])
        self.assertEqual([what for what, _ in self.skipped(got)], ["skip_not_run"])

    def test_unreadable_output(self):
        self.ruff(b"".join(b"line %d \xff\n" % n for n in range(25)), code=1)
        got = self.lint()
        self.assertEqual((got["hits"], got["ok"]), ([], False))
        self.assertEqual(got["tail"].split("\n"), ["line %d \ufffd" % n for n in range(5, 25)])

    def test_a_lot_of_output_does_not_hang(self):
        self.ruff("x" * 1_000_000 + "\na.py:1: x\n", code=1)
        self.assertEqual(len(self.lint()["hits"]), 1)

    def test_position_must_be_a_file_here(self):
        outside = os.path.join(self.scratch(), "o.py")
        self.put(outside, "")
        self.ruff("12:30: 시작\nnone.py:1: x\n%s:1: x\n" % outside, code=1)
        self.assertEqual(self.lint()["hits"], [])

    def test_missing_command_is_skipped(self):
        got = self.lint("no-such-linter .", files=["a.py", "b.js"])
        self.assertEqual((got["source"], got["ok"], got["tail"]), ("profile", None, ""))
        [(what, detail)] = self.skipped(got)
        self.assertEqual(what, "skip_not_run")
        self.assertTrue(detail.startswith("no-such-linter .: "), detail)
        self.assertIn("not found", detail)

    def test_fix_is_refused(self):
        self.ruff()
        for command in ("ruff check --fix .", "ruff check --fix=true .", "ruff check --fix-only .",
                        "prettier --write=true ."):
            got = self.lint(command)
            self.assertEqual((got["source"], got["ok"], got["commands"]), ("profile", None, []))
            self.assertEqual(self.skipped(got), [("skip_refused", command)])
        self.assertEqual(self.calls("ruff"), [])
        self.assertEqual(self.lint("ruff --fix-dry-run")["commands"], ["ruff --fix-dry-run"])
        self.assertEqual(self.calls("ruff"), [["--fix-dry-run"]])

    def test_linter_that_edits_is_reported(self):
        self.put(os.path.join(self.repo, "a.py"), "x = 2\n")
        self.assertFalse(self.lint("true")["changed_files"])
        self.assertTrue(self.lint("echo 'y = 3' >> a.py")["changed_files"])

    def test_positions_count_although_the_command_ends_in_127(self):
        got = self.lint("echo 'a.py:3: x'; no-such")
        self.assertEqual((got["ok"], [h["line"] for h in got["hits"]], got["skipped"]), (False, [3], []))

    def test_profile_ruff_gets_no_cache_and_concise_output(self):
        self.put(os.path.join(self.bin, "ruff"),
                 '#!/bin/sh\necho "a.py:1: $RUFF_NO_CACHE $RUFF_OUTPUT_FORMAT"\n')
        os.chmod(os.path.join(self.bin, "ruff"), 0o755)
        self.assertEqual([h["message"] for h in self.lint("ruff check .")["hits"]], ["true concise"])

    def test_nul_byte_is_not_a_position(self):
        self.ruff("a\0.py:1: x\na.py:2: y\n", code=1)
        self.assertEqual([h["line"] for h in self.lint()["hits"]], [2])

    def test_nul_byte_in_one_eslint_path_keeps_the_others(self):
        self.commit({"b.js": "x\n", "eslint.config.js": ""})
        messages = [{"ruleId": "semi", "line": 1, "message": "m"}]
        self.eslint(json.dumps([{"filePath": "b\0.js", "messages": messages},
                                {"filePath": os.path.join(self.repo, "b.js"), "messages": messages}]), code=1)
        self.assertEqual([h["path"] for h in self.lint(files=["b.js"])["hits"]], ["b.js"])

    def test_edit_of_an_untracked_file_is_reported(self):
        self.put(os.path.join(self.repo, "새 파일.py"), "x = 1\n")
        os.symlink("nowhere", os.path.join(self.repo, "dangling"))
        self.assertFalse(self.lint("true")["changed_files"])
        self.assertTrue(self.lint("echo 'y = 2' >> '새 파일.py'")["changed_files"])

    def test_timeout_kills_children(self):
        command = "(sleep 3; touch late) & sleep 30"
        with mock.patch.object(health, "LINT_TIMEOUT", 1):
            got = self.lint(command)
        self.assertIsNone(got["ok"])
        self.assertEqual(self.skipped(got), [("skip_timeout", command)])
        time.sleep(3)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "late")))

    def test_rule_counts(self):
        hits = [dict(path="a.py", line=n, rule="F401", message="") for n in range(1, 6)]
        hits.insert(0, dict(path="b.py", line=9, rule="B006", message=""))
        self.assertEqual(health.rule_counts(hits), [
            {"rule": "F401", "count": 5, "examples": ["a.py:1", "a.py:2", "a.py:3"]},
            {"rule": "B006", "count": 1, "examples": ["b.py:9"]}])


class Choosing(FakeTools):
    """What `scan` picks to read. The profile names no lint command and, unless a test adds one, there is no ruff."""

    def setUp(self):
        super().setUp()
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT.replace(r"`ruff check . \| head`", "-"))

    def head(self):
        return sh(self.repo, "git", "rev-parse", "HEAD")

    def checked(self, **fields):
        """A ledger whose last check was at the current commit."""
        self.store(commit=self.head()[:7], **fields)

    def scan(self):
        return health.scan(self.repo, "en")

    def write(self, name, text):
        self.put(os.path.join(self.repo, name), text)

    def paths(self, got):
        return [r["path"] for r in got["ranges"]]

    def spans(self, got, path, key="ranges"):
        return [(r["start"], r["end"]) for r in got[key] if r["path"] == path]

    def bytes_by_file(self, ranges):
        """Bytes on disk of the lines in `ranges`, failing on a line that is counted twice."""
        sizes, seen = {}, set()
        for r in ranges:
            lines = self.get(os.path.join(self.repo, r["path"])).split(b"\n")
            for n in range(r["start"], r["end"] + 1):
                self.assertNotIn((r["path"], n), seen)
                seen.add((r["path"], n))
                sizes[r["path"]] = sizes.get(r["path"], 0) + len(lines[n - 1]) + 1
        return sizes

    def skips(self, got):
        return [e["what"] for e in got["skipped"]]


def functions(count, body=20):
    """A Python file of `count` functions f0, f1, ... of `body` + 1 lines each, two blank lines after each."""
    line = "    x = 'some text that makes this line about sixty bytes long'\n"
    return "".join("def f%d():\n%s\n\n" % (n, line * body) for n in range(count))


def numbered(count, width=60):
    return "".join(("line %d " % n).ljust(width - 1, "x") + "\n" for n in range(1, count + 1))


def edited(text, number, line):
    lines = text.split("\n")
    lines[number - 1] = line
    return "\n".join(lines)


class Scan(Choosing):
    @unittest.skip("rewritten in task 10")
    def test_first_check_uses_thirty_days(self):
        self.commit({"old.py": "x = 1\n"}, days_ago=40)
        base = self.head()
        self.commit({"new.py": "x = 1\n"}, days_ago=5)
        got = self.scan()
        self.assertEqual((self.paths(got), got["base"], got["base_recorded"]), (["new.py"], base, False))
        self.assertEqual(got["churn"], {"new.py": 1})
        self.assertNotIn("skip_base", self.skips(got))

    @unittest.skip("rewritten in task 10")
    def test_result_keys(self):
        got = self.scan()
        self.assertEqual(set(got), set("top name home lang head base base_recorded lint complexity todos churn ranges "
                                       "unread unread_before open ignored skipped excluded".split()))
        self.assertEqual((got["top"], got["name"], got["home"], got["lang"], got["head"]),
                         (self.repo, "api", self.home, "ko", self.head()))

    @unittest.skip("rewritten in task 10")
    def test_young_repository_is_read_from_its_start(self):
        self.assertEqual(self.paths(self.scan()), ["a.py"])

    def test_no_commits(self):
        empty = os.path.join(self.home, "web")
        self.init(empty)
        with self.assertRaises(health.HealthError):
            health.scan(empty, "en")
        with self.assertRaises(health.HealthError):
            health.base_commit(empty, None)

    @unittest.skip("rewritten in task 10")
    def test_without_a_home(self):
        self.repo = os.path.join(self.scratch(), "lib")
        self.init(self.repo)
        self.commit({"b.py": "x = 1\n"})
        got = self.scan()
        self.assertEqual((got["home"], got["lang"], got["name"], self.paths(got)), (None, "en", "lib", ["b.py"]))

    @unittest.skip("rewritten in task 10")
    def test_later_check_uses_the_recorded_commit(self):
        self.checked()
        base = self.head()
        self.commit({"b.py": "x = 1\n"})
        got = self.scan()
        self.assertEqual((self.paths(got), got["base"], got["base_recorded"]), (["b.py"], base, True))

    @unittest.skip("rewritten in task 10")
    def test_unknown_recorded_commit_falls_back(self):
        for commit in ("deadbee", "main", "--all"):
            self.store(commit=commit)
            got = self.scan()
            self.assertFalse(got["base_recorded"], commit)
            self.assertIn({"what": "skip_base", "detail": commit}, got["skipped"])
            self.assertEqual(self.paths(got), ["a.py"])

    @unittest.skip("rewritten in task 10")
    def test_uncommitted_and_new_files_count(self):
        self.commit({"gone.py": "x = 1\n"})
        self.checked()
        self.write("a.py", "x = 2\n")
        self.write("새 파일.py", "x = 1\n")
        os.remove(os.path.join(self.repo, "gone.py"))
        got = self.scan()
        self.assertEqual(self.paths(got), ["a.py", "새 파일.py"])
        self.assertEqual(got["excluded"], 0)

    @unittest.skip("rewritten in task 10")
    def test_excluded_files(self):
        self.checked()
        self.commit({"README.md": "x\n", "LOGO.PNG": "x\n", "package-lock.json": "{}\n", "fixtures/x.py": "x = 1\n",
                     "mock/x.json": "{}\n", "blob.dat": "a\0b\n", "gen.py": "x = 1\n", "kept.py": "x = 1\n",
                     "lib.min.js": "x\n", "lib.min.css": "x\n", "go.sum": "x\n", "npm-shrinkwrap.json": "{}\n",
                     "app/gradle.lockfile": "x\n", ".the-factory/login/usage.jsonl": "{}\n",
                     "not_gen.py": "x = 1\n", "mock.py": "x = 1\n",
                     ".gitattributes": "gen.py linguist-generated\nnot_gen.py linguist-generated=false\n"})
        os.symlink("a.py", os.path.join(self.repo, "link.py"))
        got = self.scan()
        self.assertEqual(self.paths(got), [".gitattributes", "kept.py", "mock.py", "not_gen.py"])
        self.assertEqual(got["excluded"], 14)

    @unittest.skip("rewritten in task 10")
    def test_total_and_file_caps(self):
        self.checked()
        self.commit({"s%d.py" % n: numbered(39 * 1024 // 60) for n in range(6)})
        self.commit({"big.js": numbered(200 * 1024 // 60)})
        self.commit({"big.js": numbered(200 * 1024 // 60, 61)})  # changed twice, so it comes first
        got = self.scan()
        sizes = self.bytes_by_file(got["ranges"])
        self.assertLessEqual(sum(sizes.values()), health.TOTAL_CAP)
        self.assertGreater(sum(sizes.values()), health.TOTAL_CAP - 100)
        self.assertLessEqual(max(sizes.values()), health.FILE_CAP)
        self.assertGreater(sizes["big.js"], health.FILE_CAP - 100)
        [(_, end)] = self.spans(got, "big.js")
        self.assertEqual(self.spans(got, "big.js", "unread"), [(end + 1, 200 * 1024 // 60)])
        self.assertEqual({r["path"] for r in got["ranges"] + got["unread"]},
                         {"big.js"} | {"s%d.py" % n for n in range(6)})

    @unittest.skip("rewritten in task 10")
    def test_large_python_reads_the_changed_function(self):
        text = functions(45)
        self.commit({"big.py": text})
        self.checked()
        start = text.split("\n").index("def f7():") + 1
        self.write("big.py", edited(text, start + 5, "    x = 2"))
        self.assertEqual(self.spans(self.scan(), "big.py"), [(start, start + 20)])

    @unittest.skip("rewritten in task 10")
    def test_large_python_cuts_at_methods_and_decorators(self):
        text = "class A:\n    @property\n    def one(self):\n        return 1\n\n"
        text += "    def two(self):\n        return 2\n\n\n"
        text += functions(45)
        self.commit({"big.py": text})
        self.checked()
        self.write("big.py", edited(text, 4, "        return 3"))
        self.assertEqual(self.spans(self.scan(), "big.py"), [(2, 4)])

    @unittest.skip("rewritten in task 10")
    def test_new_large_python_is_cut_once(self):
        # functions, the blank lines between them and the code around are not scattered over read and unread
        self.checked()
        self.commit({"big.py": functions(60)})
        got = self.scan()
        [(start, end)] = self.spans(got, "big.py")
        self.assertEqual((start, self.spans(got, "big.py", "unread")), (1, [(end + 1, 60 * 23)]))

    @unittest.skip("rewritten in task 10")
    def test_large_python_outside_a_function(self):
        text = "X = 1\n" * 200 + functions(45)
        self.commit({"big.py": text})
        self.checked()
        self.write("big.py", edited(text, 100, "X = 2"))
        self.assertEqual(self.spans(self.scan(), "big.py"), [(40, 160)])

    @unittest.skip("rewritten in task 10")
    def test_large_python_adds_complex_functions(self):
        text = functions(45)
        self.commit({"big.py": text})
        self.checked()
        lines = text.split("\n")
        first, other = lines.index("def f7():") + 1, lines.index("def f30():") + 1
        self.write("big.py", edited(text, first + 5, "    x = 2"))
        self.ruff("big.py:%d:5: C901 `f30` is too complex (12 > 10)\n" % other, code=1)
        self.assertEqual(self.spans(self.scan(), "big.py"), [(first, first + 20), (other, other + 20)])

    @unittest.skip("rewritten in task 10")
    def test_large_js_reads_sixty_lines_around(self):
        text = numbered(2000)
        self.commit({"big one.js": text})
        self.checked()
        self.write("big one.js", edited(text, 1000, "changed"))
        self.assertEqual(self.spans(self.scan(), "big one.js"), [(940, 1060)])

    @unittest.skip("rewritten in task 10")
    def test_deleted_lines_are_read_around(self):
        lines = numbered(2000).split("\n")
        self.commit({"big.js": "\n".join(lines)})
        self.checked()
        self.write("big.js", "\n".join(lines[:500] + lines[510:]))
        self.assertEqual(self.spans(self.scan(), "big.js"), [(440, 560)])

    @unittest.skip("rewritten in task 10")
    def test_python_with_a_syntax_error(self):
        text = numbered(2000)
        self.commit({"big.py": text})
        self.checked()
        self.write("big.py", edited(text, 1000, "changed"))
        self.assertEqual(self.spans(self.scan(), "big.py"), [(940, 1060)])

    @unittest.skip("rewritten in task 10")
    def test_a_whole_large_file_of_an_open_item_comes_last(self):
        self.commit({"big.js": numbered(1000), "y.py": numbered(9)})
        self.checked(open=[item(id="H1", path="big.js", function="-"), item(id="H2", path="big.js", function="gone"),
                           item(id="H3", path="y.py", function="-")], unread=[dict(path="a.py", start=1, end=1)])
        self.commit({"b.py": "x = 1\n"})
        self.assertEqual(self.paths(self.scan()), ["y.py", "a.py", "b.py", "big.js"])

    @unittest.skip("rewritten in task 10")
    def test_open_item_whose_function_or_file_is_gone(self):
        self.checked(open=[item(id="H1", path="a.py", function="gone"), item(id="H2", path="gone.py")])
        got = self.scan()
        self.assertEqual(got["ranges"], [dict(path="a.py", start=1, end=1)])
        self.assertEqual([i["id"] for i in got["open"]], ["H1", "H2"])

    @unittest.skip("rewritten in task 10")
    def test_a_line_over_the_cap_is_named_and_stops_nothing(self):
        self.checked()
        self.commit({"one.js": "a\n" + "x" * 60_000 + "\nb\n"})
        got = self.scan()
        self.assertEqual((self.spans(got, "one.js"), got["unread"]), ([(1, 1), (3, 3)], []))
        self.assertIn({"what": "skip_long_line", "detail": "one.js"}, got["skipped"])

    @unittest.skip("rewritten in task 10")
    def test_large_untracked_file_that_the_base_has(self):
        text = numbered(1000)
        self.commit({"big.js": text})
        self.checked()
        sh(self.repo, "git", "rm", "-q", "--cached", "big.js")
        got = self.scan()
        [(start, end)] = self.spans(got, "big.js")
        self.assertEqual((start, self.spans(got, "big.js", "unread")), (1, [(end + 1, 1000)]))

    @unittest.skip("rewritten in task 10")
    def test_distant_changes_stay_apart_whatever_git_is_set_to(self):
        text = numbered(2000)
        self.commit({"big.js": text})
        self.checked()
        sh(self.repo, "git", "config", "diff.interHunkContext", "5000")
        self.write("big.js", edited(edited(text, 500, "changed"), 1500, "changed"))
        self.assertEqual(self.spans(self.scan(), "big.js"), [(440, 560), (1440, 1560)])

    @unittest.skip("rewritten in task 10")
    def test_hot_and_flagged_code_comes_first(self):
        self.commit({"ruff.toml": ""})
        self.checked()
        names = ("cold.py", "flagged.py", "hot.py", "fixtures/x.py")
        self.commit({n: "x = 1\n" for n in names})
        self.commit({"hot.py": "x = 2\n"})
        self.commit({"hot.py": "x = 3\n"})
        self.ruff("".join("%s:1:1: F841 x\n" % n for n in ("flagged.py", "fixtures/x.py")), code=1)
        # hot: 3 commits; flagged: 1 commit x (1 + one finding)
        self.assertEqual(self.paths(self.scan()), ["hot.py", "flagged.py", "cold.py"])
        self.ruff("flagged.py:1:1: F841 x\n" * 9, code=1)
        self.assertEqual(self.paths(self.scan()), ["flagged.py", "hot.py", "cold.py"])

    @unittest.skip("rewritten in task 10")
    def test_complexity_without_ruff_is_not_measured(self):
        got = self.scan()
        self.assertIsNone(got["complexity"])
        self.assertIn("skip_complexity", self.skips(got))
        self.ruff()
        got = self.scan()
        self.assertEqual((got["complexity"], got["skipped"]), ([], []))
        self.ruff("broken\n", code=2)
        got = self.scan()
        self.assertIsNone(got["complexity"])
        self.assertEqual(self.skips(got), ["skip_complexity_failed"])

    @unittest.skip("rewritten in task 10")
    def test_todos(self):
        self.commit({"t.py": "x = 1  # TODO: later\ny = 'TODO'\n", "t.js": "/**\n * FIXME this\n */\n",
                     "fixtures/t.py": "# HACK\n"})
        self.assertEqual([(h["path"], h["line"], h["rule"]) for h in self.scan()["todos"]],
                         [("t.js", 2, "FIXME"), ("t.py", 1, "TODO")])

    def test_todos_on_a_long_line(self):
        self.commit({"long.css": "--v:1;" * 40_000 + "\n" + "--v:1;" * 40_000 + "TODO\n"})
        start = time.monotonic()
        self.assertEqual([h["line"] for h in health.todo_hits(self.repo, ["long.css"])], [2])
        self.assertLess(time.monotonic() - start, 3)

    def test_locate_goes_by_the_class_first(self):
        self.commit({"b.py": "class A:\n    def __init__(self):\n        pass\n\n    def one(self):\n        pass\n\n\n"
                             "class B:\n    def __init__(self):\n        pass\n"})
        for function, want in (("A.__init__", (2, 3)), ("B.__init__", (10, 11)), ("__init__", (2, 3)),
                               ("B.one", (5, 6)), ("B", (9, 11))):
            self.assertEqual(health.locate(self.repo, "b.py", function), want, function)

    def test_locate_prefers_a_definition_to_a_mention(self):
        mentions = ("import { load } from './x'\nload(1)\nif (load(2)) {\n}\nload(function () {\n})\n"
                    "xs.map(load => 1)\nif (load === 1) y()\n")
        for definition in ("function load() {", "export async function load(a) {", "const load = () => {",
                           "  load: function () {", "  async load(a, b = f()) {", "public static int load(int a) {",
                           "def load", "func (s *Server) load(a int) error {", "pub fn load(a: i32) {", "class load {"):
            self.commit({"c.js": mentions + "\n" * 200 + definition + "\n"})
            self.assertEqual(health.locate(self.repo, "c.js", "load"), (149, 209), definition)
        self.commit({"c.js": mentions})
        self.assertEqual(health.locate(self.repo, "c.js", "load"), (1, 8))

    def test_locate(self):
        self.commit({"b.py": "class A:\n    def run(self):\n        def deep():\n            pass\n\nx = run\n",
                     "c.js": numbered(200) + "  loadAll()\n  load()\n", "e.py": ""})
        for path, function, want in (("b.py", "A.run", (2, 4)), ("b.py", "deep", (3, 4)), ("b.py", "run()", (2, 4)),
                                     ("b.py", "-", (1, 6)), ("b.py", "x", None), ("c.js", "load", (142, 202)),
                                     ("c.js", "nope", None), ("gone.py", "-", None), ("e.py", "-", None),
                                     ("../.the-factory/PROJECT.md", "-", None)):
            self.assertEqual(health.locate(self.repo, path, function), want, (path, function))


class ScanCommand(Choosing):
    def setUp(self):
        super().setUp()
        out = self.scratch()
        self.out, self.brief = os.path.join(out, "scan.json"), os.path.join(out, "brief.md")

    def command(self, *args, repo=None):
        code, out, err = self.run_it("scan", repo or self.repo, "--out", self.out, "--brief", self.brief, *args)
        self.assertEqual((code, err), (0, ""))
        return out, json.loads(self.get(self.out))

    def test_sigterm_stops_the_linter_and_its_children(self):
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"),
                 PROJECT.replace(r"`ruff check . \| head`", "`touch started; (sleep 2; touch late) & sleep 30`"))
        process = subprocess.Popen([sys.executable, "-B", SCRIPT, "scan", self.repo], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 20
        while not os.path.exists(os.path.join(self.repo, "started")):
            self.assertLess(time.monotonic(), deadline, "the linter did not start")
            time.sleep(0.02)
        process.terminate()
        self.assertEqual((process.wait(10), process.stderr.read()), (143, b""))
        time.sleep(2.5)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "late")))

    @unittest.skip("rewritten in task 10")
    def test_nothing_to_read(self):
        self.checked()
        out, got = self.command()
        self.assertEqual((got["ranges"], got["open"]), ([], []))
        self.assertIn("볼 것 없음", out)
        self.assertFalse(os.path.exists(self.brief))

    @unittest.skip("rewritten in task 10")
    def test_nothing_to_read_because_all_was_excluded(self):
        self.checked()
        self.commit({"README.md": "x\n", "NOTES.md": "x\n"})
        out, got = self.command()
        self.assertEqual(got["excluded"], 2)
        self.assertIn(health.STR["ko"]["nothing_excluded"].format(n=2), out)
        self.assertFalse(os.path.exists(self.brief))

    @unittest.skip("rewritten in task 10")
    def test_scan_leaves_no_trace(self):
        self.store(open=[item(path="a.py", function="-")])
        self.commit({"b.js": numbered(2000)})

        def snapshot():
            return sorted(os.path.join(d, f) for d, _, files in os.walk(self.home) for f in files)
        before, ledger = snapshot(), self.get(self.ledger)
        self.command()
        self.assertEqual((snapshot(), self.get(self.ledger)), (before, ledger))
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    @unittest.skip("rewritten in task 10")
    def test_brief_names_ranges_items_and_work_file(self):
        self.store(open=[item(path="a.py", function="-")],
                   ignored=[dict(id="H2", path="b.py", function="run", kind="security", reason="r")])
        self.write("새 파일.py", "x = 1  # TODO: y\n")
        self.ruff("a.py:1:1: F841 unused\n", code=1)
        self.command("--work", "/w/health-api.md")
        brief = self.get(self.brief).decode()
        for wanted in ("Work file: /w/health-api.md\n", "Language: ko\n", "Repo: api    Work dir: %s\n" % self.repo,
                       "New files: 새 파일.py\n", "Project profile: %s/.the-factory/PROJECT.md\n" % self.home,
                       "- a.py L1-1\n", "- 새 파일.py L1-1\n", "- H3 `a.py` -, bug: 빈 입력이면 죽음\n",
                       "- `b.py` run, security\n", "F841 x1 (a.py:1)", "TODO x1 (새 파일.py:1)"):
            self.assertIn(wanted, brief)
        self.assertNotIn("No Work file", brief)
        self.command()
        self.assertIn("No Work file: reply with the full result.\n", self.get(self.brief).decode())

    @unittest.skip("rewritten in task 10")
    def test_diff_command_covers_what_is_read(self):
        self.command()
        self.assertNotIn("Diff command", self.get(self.brief).decode())  # the base is the empty tree
        self.checked()
        self.commit({"it's b.py": "x = 1\n", "README.md": "x\n"})
        self.command()
        line = next(n for n in self.get(self.brief).decode().split("\n") if "Diff command: " in n)
        shown = sh(self.repo, "sh", "-c", line.split("Diff command: ")[1])
        self.assertIn("b.py", shown)
        self.assertNotIn("README.md", shown)

    @unittest.skip("rewritten in task 10")
    def test_no_diff_command_without_ranges(self):
        self.checked(open=[item(path="gone.py")])
        self.command()
        self.assertNotIn("Diff command", self.get(self.brief).decode())

    @unittest.skip("rewritten in task 10")
    def test_brief_says_what_was_not_checked(self):
        self.command()
        s, brief = health.STR["ko"], self.get(self.brief).decode()
        for what in ("skip_no_linter", "skip_complexity"):
            self.assertIn("- Not checked: %s\n" % s[what], brief)

    @unittest.skip("rewritten in task 10")
    def test_brief_says_none_only_when_lint_found_nothing(self):
        for out, code, none in (("", 0, True), ("boom\n", 2, False), ("", 2, False)):
            self.ruff(out, code)
            self.command()
            brief = self.get(self.brief).decode()
            self.assertEqual("- Lint: none\n" in brief, none, (out, code))
            self.assertEqual("- Lint failed, positions could not be read" in brief, not none, (out, code))

    @unittest.skip("rewritten in task 10")
    def test_summary_names_the_base(self):
        s = health.STR["ko"]
        self.assertIn(s["sum_whole"], self.command()[0])
        self.commit({"old.py": "x = 1\n"}, days_ago=40)
        out, got = self.command()
        self.assertIn(s["sum_days"].format(days=health.CHURN_DAYS, base=got["base"][:7]), out)

    @unittest.skip("rewritten in task 10")
    def test_brief_leaves_out_findings_in_excluded_files(self):
        self.commit({"fixtures/x.py": "x = 1\n"})
        self.ruff("fixtures/x.py:1:1: F841 unused\n", code=1)
        out, _ = self.command()
        self.assertIn("F841", out)
        self.assertNotIn("F841", self.get(self.brief).decode())

    @unittest.skip("rewritten in task 10")
    def test_summary(self):
        self.store(commit="deadbee", open=[item(path="a.py", function="-")])
        self.commit({"README.md": "x\n"})
        out, _ = self.command()
        s = health.STR["ko"]
        for wanted in (s["skip_base"] + ": deadbee", s["skip_complexity"], s["skip_no_linter"], "- a.py L1-1",
                       s["sum_excluded"].format(n=1), s["sum_items"].format(open=1, ignored=0)):
            self.assertIn(wanted, out)

    @unittest.skip("rewritten in task 10")
    def test_subfolder_and_worktree_paths(self):
        self.commit({"src/b.py": "x = 1\n"})
        self.assertEqual(self.command(repo=os.path.join(self.repo, "src"))[1]["top"], self.repo)
        tree = os.path.join(self.scratch(), "wt")
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        got = self.command(repo=os.path.join(tree, "src"))[1]
        self.assertEqual((got["top"], got["name"]), (tree, "api"))


class Save(Choosing):
    """`save` with a hand-written result of the reviewer. `src/a.py` has the function `load`."""

    def setUp(self):
        super().setUp()
        out = self.scratch()
        self.scan_file, self.work = os.path.join(out, "scan.json"), os.path.join(out, "health-api.md")
        self.config = self.scratch()
        patch = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.config, CLAUDE_CODE_SESSION_ID="",
                                XDG_CACHE_HOME=self.config)
        patch.start()
        self.addCleanup(patch.stop)
        self.commit({"src/a.py": "def load():\n    pass\n\n\ndef run():\n    pass\n"})
        self.s = health.STR["ko"]

    def finding(self, severity="P1", file="src/a.py", function="run", kind="bug", scenario="빈 입력이면 죽음",
                fix="먼저 검사"):
        return (severity, file, function, kind, scenario, fix)

    def result(self, answers=(), findings=(), suggestions=(), not_read=()):
        def table(title, rows):
            columns = health.RESULT_COLUMNS[title]
            return ["## " + title] + ["| %s |" % " | ".join(row) for row in (columns, ["---"] * len(columns), *rows)]
        lines = ["STATUS: DONE", ""] + table("Open items", answers) + table("Findings", findings)
        lines += table("Suggestions", suggestions) + ["## Not read"] + ["- " + r for r in not_read]
        return "\n".join(lines) + "\n"

    def scanned(self, **over):
        """Scan, with `over` in place of what was found, and write the JSON."""
        found = dict(self.scan(), **over)
        self.put(self.scan_file, json.dumps(found, default=vars))
        return found

    def save(self, text, *args):
        self.put(self.work, text)
        return self.run_it("save", self.repo, "--scan", self.scan_file, "--work", self.work, *args)

    def saved(self, text, *args):
        """The report and the ledger after a save that works."""
        code, out, err = self.save(text, *args)
        self.assertEqual((code, err), (0, ""))
        return out, health.load_section(self.home, "api")

    def merged(self, text):
        """The outcome of a merge into the ledger as it is now."""
        with open(self.scan_file, encoding="utf-8") as f:
            found = json.load(f)
        return health.merge(health.load_section(self.home, "api"), found, health.parse_result(text), "2026-12-28")

    def ids(self, items):
        return [i["id"] for i in items]

    def refused(self, text, *args):
        """The message of a save that fails and leaves ledger and work file alone."""
        before = self.get(self.ledger) if os.path.exists(self.ledger) else None
        code, out, err = self.save(text, *args)
        self.assertEqual((code, out), (1, ""), text)
        self.assertTrue(err.strip())
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.get(self.ledger) if os.path.exists(self.ledger) else None, before)
        self.assertEqual(self.get(self.work).decode(), text)
        return err

    @unittest.skip("rewritten in task 10")
    def test_new_still_resolved_unchecked(self):
        self.checked(next_id=5, open=[item(id="H%d" % n, function="f%d" % n) for n in (1, 2, 3, 4)])
        self.scanned()
        text = self.result([("H1", "still", ""), ("H2", "resolved", "f2가 \\| 검사함"), ("H3", "unchecked", "")],
                           [self.finding()])
        _, outcome = self.merged(text)
        self.assertEqual({k: self.ids(outcome[k]) for k in ("new", "still", "resolved", "unchecked")},
                         dict(new=["H5"], still=["H1"], resolved=["H2"], unchecked=["H3", "H4"]))
        out, got = self.saved(text)
        self.assertEqual(self.ids(got.open), ["H1", "H3", "H4", "H5"])
        self.assertEqual({k: got.open[3][k] for k in ("severity", "path", "function", "kind", "scenario")},
                         dict(severity="P1", path="src/a.py", function="run", kind="bug", scenario="빈 입력이면 죽음"))
        self.assertRegex(got.open[3]["since"], r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(got.open[3]["since"], got.date)
        self.assertIn(self.s["rep_summary"].format(new=1, still=1, unchecked=2, resolved=1, ignored=0), out)
        self.assertIn("f2가 | 검사함", out)

    @unittest.skip("rewritten in task 10")
    def test_ids_are_not_reused(self):
        self.checked(next_id=8, open=[item(id="H7")])
        self.scanned()
        _, got = self.saved(self.result([("H7", "resolved", "고침")], [self.finding()]))
        self.assertEqual((self.ids(got.open), got.next_id), (["H8"], 9))

    @unittest.skip("rewritten in task 10")
    def test_finding_beats_a_resolved_answer(self):
        self.checked(open=[item(function="load()")])
        self.scanned()
        out, got = self.saved(self.result([("H3", "resolved", "고침")],
                                          [self.finding(function="`load`", scenario="다른 말")]))
        self.assertEqual([(i["id"], i["scenario"]) for i in got.open], [("H3", "빈 입력이면 죽음")])
        self.assertIn("먼저 검사", out)
        self.assertIn(self.s["rep_found"].format(severity="P1", scenario="다른 말"), out)
        self.assertNotIn("고침", out)

    @unittest.skip("rewritten in task 10")
    def test_a_graver_finding_is_shown_on_the_item_it_matches(self):
        self.checked(open=[item(severity="P2", scenario="분기가 겹침"), item(id="H4", severity="P0", function="run")])
        self.scanned()
        out, got = self.saved(self.result(findings=[
            self.finding("P0", function="load", scenario="데이터가 지워짐"), self.finding("P2", scenario="작은 일")]))
        self.assertEqual([(i["id"], i["severity"], i["scenario"]) for i in got.open],
                         [("H4", "P0", "빈 입력이면 죽음"), ("H3", "P2", "분기가 겹침")])
        s = self.s
        self.assertNotIn("## " + s["P2"], out)
        label = "[%s, %s]" % (s["still"], s["rep_ledger"].format(severity="P2"))
        for wanted in ("- H3 %s `src/a.py` load" % label, "- H4 [%s] `src/a.py` run" % s["still"],
                       s["rep_when"].format(text="분기가 겹침"),
                       s["rep_found"].format(severity="P0", scenario="데이터가 지워짐"),
                       s["rep_found"].format(severity="P2", scenario="작은 일")):
            self.assertIn(wanted, out)

    @unittest.skip("rewritten in task 10")
    def test_a_finding_that_says_the_same_is_not_repeated(self):
        self.checked(open=[item()])
        self.scanned()
        out, _ = self.saved(self.result(findings=[self.finding(function="load")]))
        self.assertEqual(out.count("빈 입력이면 죽음"), 1)

    @unittest.skip("rewritten in task 10")
    def test_a_graver_finding_keeps_its_item_under_the_limit(self):
        self.checked(open=[item(id="H%d" % n, function="f%d" % n) for n in range(1, 11)]
                     + [item(id="H11", severity="P2")])
        self.scanned()
        out, got = self.saved(self.result(findings=[self.finding("P0", function="load", scenario="데이터가 지워짐")]))
        self.assertEqual(self.ids(got.open), ["H%d" % n for n in (*range(1, 10), 11)])
        self.assertIn("데이터가 지워짐", out)

    @unittest.skip("rewritten in task 10")
    def test_spellings_of_one_function_are_one_function(self):
        ignored = dict(id="H4", path="src/a.py", function="def run", kind="bug", reason="의도")
        whole = dict(id="H5", path="src/a.py", function="<module>", kind="bug", reason="의도")
        self.checked(open=[item(function="load(self)")], ignored=[ignored, whole])
        self.scanned()
        names = ("load", "load(a, b=f())", "def load", "async def load(self)", "function load()", "`load()`",
                 "run", "run(path)", "async run", "<module>", "module", "Module level", "none", "N/A", "-", "")
        _, got = self.saved(self.result(findings=[self.finding(function=name) for name in names]))
        self.assertEqual((self.ids(got.open), self.ids(got.ignored)), (["H3"], ["H4", "H5"]))

    @unittest.skip("rewritten in task 10")
    def test_methods_with_a_go_receiver_stay_apart(self):
        self.scanned()
        _, got = self.saved(self.result(findings=[
            self.finding(function="(s *Server) %s(a int)" % name) for name in ("load", "run")]))
        self.assertEqual([i["function"] for i in got.open], ["load", "run"])

    @unittest.skip("rewritten in task 10")
    def test_ignored_item_stays_silent(self):
        ignored = [dict(id="H2", path="src/a.py", function="run", kind="bug", reason="의도")]
        self.checked(ignored=ignored)
        self.scanned()
        out, got = self.saved(self.result(findings=[self.finding(file="./src/a.py")]))
        self.assertEqual((got.open, got.ignored), ([], ignored))
        self.assertNotIn("빈 입력이면 죽음", out)

    @unittest.skip("rewritten in task 10")
    def test_ignore_between_scan_and_save_is_kept(self):
        self.checked(open=[item(), item(id="H4", function="run"), item(id="H5", kind="security")])
        self.scanned()
        self.assertEqual(self.run_it("ignore", self.repo, "H3", "--reason", "의도")[0], 0)
        now = health.load_section(self.home, "api")
        now.open = [dict(now.open[0], severity="P0", scenario="사람이 고침")]  # and H5 was deleted
        now.open.append(item(id="H9", function="-", kind="security"))
        health.store_section(self.home, "api", now, "ko")
        text = self.result([("H3", "still", ""), ("H4", "still", ""), ("H5", "still", ""), ("H9", "resolved", "x")],
                           [self.finding(function="load"), self.finding(function="load", kind="security")])
        _, got = self.saved(text)
        self.assertEqual([(i["id"], i["severity"], i["scenario"]) for i in got.open],
                         [("H4", "P0", "사람이 고침"), ("H9", "P1", "빈 입력이면 죽음")])
        self.assertEqual(self.ids(got.ignored), ["H3"])

    @unittest.skip("rewritten in task 10")
    def test_an_answer_does_not_count_for_an_item_moved_by_hand(self):
        self.checked(open=[item()])
        self.scanned()
        self.checked(open=[item(function="run")])
        _, got = self.saved(self.result([("H3", "resolved", "load를 고침")]))
        self.assertEqual(self.ids(got.open), ["H3"])

    @unittest.skip("rewritten in task 10")
    def test_commit_between_scan_and_save_is_seen_next_time(self):
        self.checked()
        self.commit({"early.py": "x = 1\n"})  # the scan's head is not its base
        head = self.head()
        self.assertNotEqual(self.scanned()["base"], head)
        self.commit({"late.py": "x = 1\n"})
        _, got = self.saved(self.result())
        self.assertEqual(got.commit, head)
        self.assertEqual(self.paths(self.scan()), ["late.py"])

    @unittest.skip("rewritten in task 10")
    def test_open_items_are_sorted(self):
        rows = (("H10", "P1", "2026-12-01"), ("H9", "P1", "2026-12-01"), ("H2", "P1", "2026-12-20"),
                ("H3", "P0", "2026-12-21"))
        self.checked(open=[item(id=i, severity=p, since=d, function=i) for i, p, d in rows])
        self.scanned()
        self.assertEqual(self.ids(self.saved(self.result())[1].open), ["H3", "H9", "H10", "H2"])

    @unittest.skip("rewritten in task 10")
    def test_missing_file_is_gone(self):
        def ignored(ident, path, function):
            return dict(id=ident, path=path, function=function, kind="bug", reason="의도")
        now = self.get(os.path.join(self.repo, "src/a.py")).decode()
        self.commit({"gone.py": "load = 1\n", "src/a.py": now + "loa = 1\n"})
        self.checked(open=[item(path="gone.py")],
                     ignored=[ignored("H4", "gone.py", "-"), ignored("H5", "src/a.py", "loa"),
                              ignored("H6", "src/a.py", "A.load"), ignored("H7", "src/a.py", "-")])
        os.remove(os.path.join(self.repo, "gone.py"))
        self.commit({"src/a.py": now})
        self.scanned()
        out, got = self.saved(self.result([("H3", "resolved", "파일을 지움")]))
        self.assertEqual((got.open, self.ids(got.ignored)), ([], ["H6", "H7"]))
        self.assertEqual(out.count("H3"), 1)
        self.assertIn(self.s["rep_gone"], out)
        self.assertNotIn("## " + self.s["rep_resolved"], out)
        for line in ("- H4 `gone.py` -, bug: 의도", "- H5 `src/a.py` loa, bug: 의도"):
            self.assertIn(line, out.split("## " + self.s["rep_ignored_gone"])[1])
        for ident in ("H6", "H7"):
            self.assertNotIn(ident, out)

    def on_an_older_branch(self, **fields):
        """Record a check of main, which has `only.py`, then go to a branch that never had that file."""
        sh(self.repo, "git", "branch", "older")
        self.commit({"only.py": "def load():\n    pass\n"})
        self.checked(**fields)
        sh(self.repo, "git", "checkout", "-q", "older")

    @unittest.skip("rewritten in task 10")
    def test_items_of_another_branch_are_kept(self):
        ignored = [dict(id="H4", path="only.py", function="load", kind="bug", reason="의도")]
        self.on_an_older_branch(open=[item(path="only.py"), item(id="H5", path="only.py", function="-")],
                                ignored=ignored)
        self.scanned()
        text = self.result([("H3", "resolved", "파일이 없음"), ("H5", "still", "")])
        _, outcome = self.merged(text)
        self.assertEqual([self.ids(outcome[k]) for k in ("unchecked", "resolved", "gone", "ignored_gone")],
                         [["H3", "H5"], [], [], []])
        out, got = self.saved(text)
        self.assertEqual((self.ids(got.open), got.ignored), (["H3", "H5"], ignored))
        self.assertNotIn(self.s["rep_gone"], out)
        self.assertNotIn(self.s["rep_ignored_gone"], out)

    @unittest.skip("rewritten in task 10")
    def test_items_of_main_are_kept_by_a_check_in_a_linked_worktree(self):
        ignored = [dict(id="H4", path="only.py", function="load", kind="bug", reason="의도")]
        sh(self.repo, "git", "branch", "older")
        self.commit({"only.py": "x = 1\n"})
        self.checked(open=[item(path="only.py")], ignored=ignored)
        main, self.repo = self.repo, os.path.join(self.home, "wt")
        sh(main, "git", "worktree", "add", "-q", self.repo, "older")
        self.scanned()
        _, got = self.saved(self.result([("H3", "resolved", "파일이 없음")]))
        self.assertEqual((self.ids(got.open), got.ignored), (["H3"], ignored))

    @unittest.skip("rewritten in task 10")
    def test_items_are_kept_when_the_recorded_commit_is_unknown(self):
        for commit in ("", "deadbee", "main"):
            self.store(commit=commit, open=[item(path="gone.py")],
                       ignored=[dict(id="H4", path="gone.py", function="-", kind="bug", reason="의도")])
            self.scanned()
            _, got = self.saved(self.result())
            self.assertEqual((self.ids(got.open), self.ids(got.ignored)), (["H3"], ["H4"]), commit)

    @unittest.skip("rewritten in task 10")
    def test_items_outlive_two_checks_on_an_older_branch(self):
        """A file and a function that only main has outlive two checks of a linked worktree and one back on main."""
        def ignored(ident, path, function):
            return dict(id=ident, path=path, function=function, kind="security", reason="의도")
        sh(self.repo, "git", "branch", "older")
        now = self.get(os.path.join(self.repo, "src/a.py")).decode()
        self.commit({"only.py": "def load():\n    pass\n", "src/a.py": now + "\n\ndef extra():\n    pass\n"})
        self.checked(open=[item(path="only.py"), item(id="H5", function="extra")],
                     ignored=[ignored("H4", "only.py", "load"), ignored("H6", "src/a.py", "extra")])
        main, tree = self.repo, os.path.join(self.home, "wt")
        sh(main, "git", "worktree", "add", "-q", tree, "older")
        for n, self.repo in enumerate((tree, tree, main)):
            if n == 1:
                self.commit({"src/b.py": "x = 1\n"})
            self.scanned()
            out, got = self.saved(self.result([] if self.repo == main else [("H3", "resolved", "파일이 없음")]))
            self.assertEqual((self.ids(got.open), self.ids(got.ignored)), (["H3", "H5"], ["H4", "H6"]), n)
            for title in ("rep_gone", "rep_ignored_gone", "rep_resolved"):
                self.assertNotIn("## " + self.s[title], out)

    @unittest.skip("rewritten in task 10")
    def test_a_deletion_is_seen_and_named(self):
        for lang, s in health.STR.items():
            self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"),
                     PROJECT.replace("language: ko", "language: " + lang))
            self.commit({"only.py": "def load():\n    pass\n", "src/a.py": "def load(): pass\ndef extra(): pass\n"})
            self.checked(open=[item(path="only.py"), item(id="H5", function="extra")],
                         ignored=[dict(id="H4", path="only.py", function="load", kind="bug", reason="why"),
                                  dict(id="H6", path="src/a.py", function="extra", kind="bug", reason="why")])
            os.remove(os.path.join(self.repo, "only.py"))
            self.commit({"src/a.py": "def load(): pass\n"})
            self.scanned()
            # an open item whose file is there waits for the reviewer: the function may have a new name
            out, got = self.saved(self.result([("H5", "resolved", "removed")]))
            self.assertEqual((got.open, got.ignored), ([], []))
            for wanted in ("## %s\n- H3 `only.py` load, bug\n" % s["rep_gone"],
                           "## %s\n- H4 `only.py` load, bug: why\n- H6 `src/a.py` extra, bug: why\n"
                           % s["rep_ignored_gone"], "## %s\n- H5 " % s["rep_resolved"]):
                self.assertIn(wanted, out)

    @unittest.skip("rewritten in task 10")
    def test_what_the_recorded_commit_never_had_is_kept(self):
        self.commit({"gone.py": "x = 1\n"})
        self.write("new.py", "def load():\n    pass\n")  # never committed
        self.checked(open=[item(path="new.py"), item(id="H5", path="gone.py")],
                     ignored=[dict(id="H4", path="new.py", function="load", kind="bug", reason="의도"),
                              dict(id="H6", path="src/a.py", function="never", kind="bug", reason="의도")])
        for name in ("new.py", "gone.py"):
            os.remove(os.path.join(self.repo, name))
        self.scanned()
        _, got = self.saved(self.result([("H3", "resolved", "파일이 없음")]))
        self.assertEqual((self.ids(got.open), self.ids(got.ignored)), (["H3", "H5"], ["H4", "H6"]))

    @unittest.skip("rewritten in task 10")
    def test_the_recorded_commit_is_read_once_per_file(self):
        self.commit({"gone.py": "def load():\n    pass\n"})
        self.checked(open=[item(id="H%d" % n, path="gone.py", kind=kind) for n, kind in enumerate(health.KINDS, 1)]
                     + [item(id="H9")])
        os.remove(os.path.join(self.repo, "gone.py"))
        self.scanned()
        with mock.patch.object(health, "git", wraps=health.git) as git:
            _, outcome = self.merged(self.result())
        self.assertEqual(len(outcome["gone"]), len(health.KINDS))
        self.assertEqual([c.args[-1].split(":")[1] for c in git.call_args_list if "cat-file" in c.args], ["gone.py"])

    @unittest.skip("rewritten in task 10")
    def test_finding_in_an_unknown_file_is_dropped(self):
        self.scanned()
        text = self.result(findings=[self.finding(file=f) for f in ("nope.py", "../.the-factory/PROJECT.md", "")],
                           not_read=["nope.py L1-2"])
        self.assertEqual(len(self.merged(text)[1]["dropped"]), 4)
        out, got = self.saved(text)
        self.assertEqual((got.open, got.unread), ([], []))
        self.assertIn(self.s["rep_dropped"].format(n=4), out)
        self.assertIn("nope.py", out)

    @unittest.skip("rewritten in task 10")
    def test_paths_are_stored_relative(self):
        self.scanned()
        _, got = self.saved(self.result(
            findings=[self.finding(file=os.path.join(self.repo, "src/a.py")), self.finding(file="./a.py")],
            not_read=["./a.py L1-1", os.path.join(self.repo, "a.py") + " L1-1"]))
        self.assertEqual([i["path"] for i in got.open], ["src/a.py", "a.py"])
        self.assertEqual(got.unread, [dict(path="a.py", start=1, end=1)])

    @unittest.skip("rewritten in task 10")
    def test_equal_findings_become_one(self):
        self.scanned()
        _, got = self.saved(self.result(findings=[
            self.finding(p, scenario=text) for p, text in (("P2", "작은 일"), ("P0", "큰 일"), ("P1", "중간 일"))]))
        self.assertEqual([(i["id"], i["severity"], i["scenario"]) for i in got.open], [("H1", "P0", "큰 일")])

    def check(self):
        """One whole check whose reviewer reads everything and answers nothing; what it read by path."""
        read = {}
        for r in self.scanned()["ranges"]:
            read.setdefault(r["path"], set()).update(range(r["start"], r["end"] + 1))
        self.saved(self.result())
        return read

    @unittest.skip("rewritten in task 10")
    def test_a_whole_large_file_does_not_starve_its_later_part(self):
        self.commit({"big.js": numbered(3000)})  # 180 KB: four checks
        for function in ("-", "gone"):
            self.checked(open=[item(path="big.js", function=function)])
            seen = set()
            for n in range(4):
                name = "new%d.py" % n
                self.commit({name: "# %s\nx = 1\n" % function})
                read = self.check()
                self.assertIn(name, read)
                seen |= read["big.js"]
            self.assertEqual(seen, set(range(1, 3001)), function)

    @unittest.skip("rewritten in task 10")
    def test_whole_large_files_do_not_starve_new_code(self):
        # each of them fills its cap at every check, together more than the total
        big = ["big%d.js" % n for n in range(4)]
        self.commit({name: numbered(1700) for name in big})
        self.checked(open=[item(id="H%d" % n, path=name, function="-") for n, name in enumerate(big, 1)])
        self.check()
        self.commit({"new.py": "x = 1\n"})
        seen = {}
        for _ in range(6):
            for path, numbers in self.check().items():
                seen.setdefault(path, set()).update(numbers)
        self.assertEqual({path: len(numbers) for path, numbers in seen.items()},
                         {"new.py": 1, **{name: 1700 for name in big}})

    @unittest.skip("rewritten in task 10")
    def test_malformed_results_change_nothing(self):
        self.checked(open=[item()])
        self.scanned()
        good = self.result([("H3", "resolved", "고침")], [self.finding()], [("a.py", "-", "줄이기")], ["a.py L1-1"])
        for old, new in (("STATUS: DONE\n", ""), ("STATUS: DONE", "STATUS: BLOCKED"), ("## Not read", "## Rest"),
                         ("## Findings", "Findings"), ("## Suggestions", "## Findings"), ("| P1 |", "| P9 |"),
                         ("| bug |", "| style |"), ("| resolved |", "| fixed |"), ("| 고침 |", "|  |"),
                         *(("| 고침 |", "| %s |" % v) for v in ("-", "–", "—", "none", "N/A", "없음")),
                         *(("| 빈 입력이면 죽음 |", "| %s |" % v) for v in ("-", "—", "None", "n/a", "없음")),
                         ("## Not read", "## Notes\n| P0 | a |\n## Not read"), ("L1-1", "L1-1, L4-5"),
                         ("L1-1", "L1, L4-5"),
                         ("| 빈 입력이면 죽음 |", "|  |"), ("| 빈 입력이면 죽음 |", "| a | b |"),
                         ("| H3 |", "| H77 |"), ("| P1 |", "P1 |"), ("- a.py L1-1", "- a.py"), ("L1-1", "L5-1"),
                         ("| H3 | resolved | 고침 |", "| H3 | still | |\n| H3 | resolved | 고침 |")):
            self.assertIn(old, good)
            self.assertIn(self.work, self.refused(good.replace(old, new, 1)))
        self.saved(good)

    @unittest.skip("rewritten in task 10")
    def test_sections_that_say_none(self):
        self.scanned()
        _, got = self.saved("STATUS: DONE\n## Open items\nnone\n## Findings\n- none\n## Suggestions\n없음\n"
                            "## Not read\n- none\n")
        self.assertEqual((got.open, got.unread), ([], []))

    @unittest.skip("rewritten in task 10")
    def test_a_table_without_its_titles_loses_no_row(self):
        self.scanned()
        titles = "| severity | file | function | kind | scenario | fix |\n"
        text = self.result(findings=[self.finding()]).replace(titles, "")
        self.assertEqual(self.ids(self.saved(text)[1].open), ["H1"])

    @unittest.skip("rewritten in task 10")
    def test_a_scan_that_does_not_fit_changes_nothing(self):
        self.checked(open=[item()])
        found = self.scanned()
        partial = [json.dumps({k: v for k, v in found.items() if k != key}, default=vars)
                   for key in ("head", "name", "open", "ignored", "unread", "unread_before", "lint", "skipped",
                               "excluded")]
        for text in (*partial, "{", "[]", "{}", json.dumps(dict(found, top=self.home), default=vars)):
            self.put(self.scan_file, text)
            self.assertIn(self.scan_file, self.refused(self.result()))
        os.remove(self.scan_file)
        self.refused(self.result())

    @unittest.skip("rewritten in task 10")
    def test_without_a_home(self):
        self.repo = os.path.join(self.scratch(), "lib")
        self.init(self.repo)
        self.commit({"a.py": "x = 1\n"})
        self.scanned()
        self.assertIn("/the-factory:init", self.refused(self.result()))

    @unittest.skip("rewritten in task 10")
    def test_suggestions_are_three_at_most_and_not_stored(self):
        self.scanned()
        out, _ = self.saved(self.result(suggestions=[("./a.py", "-", "제안 %d" % n) for n in range(1, 5)]))
        self.assertIn("`a.py` -: 제안 3", out)
        self.assertNotIn("제안 4", out)
        self.assertIn(self.s["rep_more"].format(n=1), out)
        self.assertNotIn("제안", self.get(self.ledger).decode())

    def transcript(self, name, *replies, prompt="go"):
        path = os.path.join(self.config, "projects", "p", name + ".jsonl")
        test_usage.write_jsonl(path, [test_usage.prompt(1000, prompt), *replies])
        return path

    @unittest.skip("rewritten in task 10")
    def test_cost_from_a_pane_session(self):
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000))
        self.scanned()
        out, got = self.saved(self.result(), "--session", "pane-1")
        self.assertEqual(got.cost, "$2.00")
        self.assertIn(self.s["rep_cost"].format(cost="$2.00"), out)

    def test_claude_codes_own_total_wins_for_a_pane(self):
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000), {"type": "cost-state", "totalCostUSD": 2.5})
        self.assertEqual(health.agent_cost(self.work, "pane-1", self.s), "$2.50")

    def test_cost_from_a_subagent_that_names_the_work_file(self):
        self.transcript("main")
        for n, (role, work) in enumerate((("health-reviewer", self.work), ("health-reviewer", "/other.md"),
                                          ("verifier", self.work))):
            path = self.transcript("main/subagents/agent-%d" % n, test_usage.reply(1010, "a", o=(n + 1) * 100_000),
                                   prompt="Work file: " + work)
            self.put(path[:-len(".jsonl")] + ".meta.json", json.dumps({"agentType": "the-factory:" + role}))
        with mock.patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="main"):
            self.assertEqual(health.agent_cost(self.work, None, self.s), "$2.00")

    def test_a_cost_with_unpriced_replies_is_a_lower_bound(self):
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000), test_usage.reply(1020, "b", "other", o=5))
        self.assertEqual(health.agent_cost(self.work, "pane-1", self.s), self.s["cost_partial"].format(cost="$2.00"))

    @unittest.skip("rewritten in task 10")
    def test_unknown_cost_does_not_stop_the_save(self):
        self.scanned()
        for args in ((), ("--session", "nobody")):
            out, got = self.saved(self.result(), *args)
            self.assertEqual(got.cost, self.s["cost_unknown"])
            self.assertIn(self.s["rep_cost"].format(cost=self.s["cost_unknown"]), out)
        with mock.patch.object(health.usage, "session_transcript", side_effect=RuntimeError("boom")):
            self.assertEqual(health.agent_cost(self.work, "pane-1", self.s), self.s["cost_unknown"])

    @unittest.skip("rewritten in task 10")
    def test_report_names_what_was_not_checked(self):
        self.scanned()
        out, _ = self.saved(self.result())
        self.assertIn(self.s["sum_skipped"], out)
        self.assertIn(self.s["skip_no_linter"], out)
        self.assertIn(self.s["sum_lint_none"], out)

    @unittest.skip("rewritten in task 10")
    def test_report_counts_the_changed_files_that_are_not_read(self):
        self.checked()
        self.scanned()
        line = self.s["sum_excluded"]
        self.assertNotIn(line.format(n=0), self.saved(self.result())[0])
        self.commit({"README.md": "x\n", "NOTES.md": "x\n"})
        self.scanned()
        self.assertIn(line.format(n=2), self.saved(self.result())[0])

    @unittest.skip("rewritten in task 10")
    def test_report_on_lint(self):
        found = self.scanned()
        hits = [health.lint_hit("a.py", 1, rule, "m") for rule in ("X1", "X1", "Y2")]
        for source, changed, tail in (("profile", True, ""), ("fallback", False, "eslint broke")):
            lint = dict(found["lint"], source=source, hits=hits, ok=False, changed_files=changed, tail=tail)
            self.scanned(lint=lint)
            out, _ = self.saved(self.result())
            self.assertIn(self.s["sum_lint_hits"].format(n=3, rules="X1 2, Y2 1"), out)
            self.assertEqual(self.s["rep_lint_hint"] in out, source == "fallback")
            self.assertEqual(self.s["sum_lint_changed"] in out, changed)
            self.assertEqual("eslint broke" in out, bool(tail))

    @unittest.skip("rewritten in task 10")
    def test_report_order(self):
        self.checked(next_id=5, open=[item(id="H1", severity="P2"), item(id="H2"), item(id="H4", function="-")])
        self.scanned()
        out, _ = self.saved(self.result(
            [("H2", "still", ""), ("H4", "resolved", "이제 검사함")], [self.finding()], [("a.py", "-", "줄이기")],
            ["a.py L1-1"]))
        s = self.s
        wanted = [s["rep_summary"].format(new=1, still=1, unchecked=1, resolved=1, ignored=0),
                  s["P1"], "H5", s["new"], "`src/a.py` run", "빈 입력이면 죽음", "먼저 검사", "H2", s["still"],
                  s["P2"], "H1", s["unchecked"], s["rep_resolved"], "H4", "이제 검사함", s["rep_suggestions"], "줄이기",
                  s["sum_lint_none"], s["sum_skipped"], s["sum_unread"].format(n=1), "- a.py L1-1",
                  s["rep_cost"].format(cost=s["cost_unknown"])]
        at = -1
        for text in wanted:
            self.assertIn(text, out[at + 1:])
            at = out.index(text, at + 1)

    @unittest.skip("rewritten in task 10")
    def test_report_in_english(self):
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"), PROJECT.replace("language: ko", "language: en"))
        self.scanned()
        out, _ = self.saved(self.result(findings=[self.finding(scenario="dies", fix="check")]))
        self.assertNotRegex(out, "[가-힣]")
        self.assertIn(health.STR["en"]["P1"], out)


class AgentFile(unittest.TestCase):
    """agents/health-reviewer.md states the formats that the script reads."""

    def setUp(self):
        with open(AGENT, encoding="utf-8") as f:
            self.text = f.read()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = folder.name
        # What the examples name.
        self.files = {"src/store.py": 60, "src/api.py": 20, "src/big.py": 5, "tools/gen.py": 5, "tests/test_api.py": 5,
                      "docs/api.md": 5, "README.md": 5, "pyproject.toml": 5, "Makefile": 9}
        for path, count in self.files.items():
            os.makedirs(os.path.dirname(os.path.join(self.repo, path)), exist_ok=True)
            with open(os.path.join(self.repo, path), "w", encoding="utf-8") as f:
                f.write("x = 1\n" * count)

    def example(self, title):
        """The one work file shown under a `### ` heading."""
        (section,) = re.findall(r"(?ms)^### %s\n(.*?)(?=^### Work file|^## Contract|\Z)" % re.escape(title), self.text)
        (block,) = re.findall(r"(?ms)^```\n(STATUS:.*?)^```$", section)
        return block

    def test_states_the_words_the_script_reads(self):
        for heading in ("## Summary", "### Provides", "### Expects", "### Uses", "## Open items", "## Findings",
                        "## Suggestions", "## Map", "## Not read", "## Verdicts"):
            self.assertRegex(self.text, "(?m)^%s$" % heading)
        for word in (*health.KINDS, *health.SEVERITIES, *health_run.ANSWERS, *health_run.VERDICTS, *health_map.ROLES,
                     "at most %d areas" % health_map.MAX_AREAS, "`Task: map`", "`Task: unit (first read)`",
                     "`Task: unit (later read)`", "`Task: verify`", "`Task: link`"):
            self.assertIn(word, self.text)

    def test_frontmatter(self):
        for line in ("tools: Read, Grep, Glob, Bash, Write, LSP", "model: sonnet", "effort: medium", "maxTurns: 40"):
            self.assertIn("\n%s\n" % line, self.text.split("\n---\n")[0] + "\n")

    def test_every_example_is_shown_once(self):
        self.assertEqual(len(re.findall(r"(?m)^```\nSTATUS:", self.text)), 5)

    def test_first_read_example(self):
        got = health_run.parse_unit(self.example("Work file: first read"), self.repo)
        self.assertTrue(all(got["summary"].values()))
        self.assertEqual(got["answers"].keys(), {"H3"})
        self.assertEqual([(e["path"], e["line"], bool(e["note"])) for e in got["findings"][0]["evidence"]],
                         [("src/store.py", 52, True), ("src/api.py", 17, False)])
        self.assertEqual((got["status"], got["not_read"]), ("PARTIAL", ["src/big.py"]))

    def test_later_read_example(self):
        got = health_run.parse_unit(self.example("Work file: later read"), self.repo, first=False)
        self.assertEqual(len(got["findings"]), 1)

    def test_verify_example(self):
        got = health_run.parse_verify(self.example("Work file: verify"))
        self.assertEqual({name: (v["verdict"], v["severity"]) for name, v in got.items()},
                         {"F1": ("confirmed", "P1"), "F2": ("refuted", ""), "H3": ("refuted", "")})

    def test_link_example(self):
        got = health_run.parse_link(self.example("Work file: link"), self.repo)
        self.assertEqual((got["answers"].keys(), len(got["findings"])), ({"H3"}, 1))

    def test_map_example(self):
        got = health_run.parse_map_work(self.example("Work file: map"))
        self.assertEqual(health_map.problems(got, sorted(self.files)), [])
        self.assertTrue(got.purpose and got.entries and got.settings and got.excluded)
        self.assertEqual(got.fixes, [])


if __name__ == "__main__":
    unittest.main()
