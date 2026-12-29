"""Tests for health.py. They build a scratch home with a real git repository and run the script.

    python3 -m unittest discover -s scripts -p 'test_health.py' -v
"""
import contextlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import health
import health_checks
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
        command = "ruff check --no-cache --no-fix --isolated --select E9,F,B --output-format concise ."
        self.assertEqual(got["hits"], [{"path": "a.py", "line": 3, "rule": rule, "message": text, "command": command}
                                       for rule, text in (("-", "메시지"), ("F841", "F841 x"))])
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
                         [("b.js", 1, "no-undef")])
        self.assertEqual(got["broken"], ["b.js"])
        self.assertEqual((got["source"], got["ok"], got["skipped"]), ("repo", False, []))
        self.assertEqual(self.calls("eslint"), [["--format", "json", "."]])

    def test_eslint_that_prints_no_json(self):
        self.commit({"b.js": "x\n", "eslint.config.js": ""})
        self.eslint("Oops: bad config\n", code=2)
        got = self.lint(files=["b.js"])
        self.assertEqual((got["ok"], got["hits"], got["tail"]), (False, [], "Oops: bad config"))

    def test_syntax_errors_are_no_finding(self):
        for line in ("a.py:1:7: invalid-syntax: Expected", "a.py:1:7: SyntaxError: Expected",
                     "a.py:1:7: E999 SyntaxError: x", "a.py:1:0: E0001: Parsing failed",
                     "a.py:1: error: invalid syntax  [syntax]"):
            got = self.lint("echo '%s'; echo 'a.py:3:1: F841 x'; exit 1" % line)
            self.assertEqual(([h["rule"] for h in got["hits"]], got["broken"]), (["F841"], ["a.py"]), line)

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
        self.assertEqual(got["read"], got["commands"][:1])
        self.assertEqual([what for what, _ in self.skipped(got)], ["skip_not_run"])

    def test_unreadable_output(self):
        self.ruff(b"".join(b"line %d \xff\n" % n for n in range(25)), code=1)
        got = self.lint()
        self.assertEqual((got["hits"], got["ok"], got["read"]), ([], False, []))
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


def long_function(count, name="long"):
    """A Python function of `count` lines."""
    return "def %s():\n%s" % (name, "    x = 1\n" * (count - 1))


SUMMARY = {"Provides": ["`run`: runs"], "Expects": [], "Uses": []}


class Check(FakeTools):
    """Whole checks with the real commands; the test writes the agents' work files. The profile names no lint command
    and, unless a test adds one, there is no ruff. Every folder is an area, and `needs` names what an area uses."""

    def setUp(self):
        super().setUp()
        self.profile_lint("-")
        self.config = self.scratch()
        patch = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.config, CLAUDE_CODE_SESSION_ID="",
                                XDG_CACHE_HOME=self.config)
        patch.start()
        self.addCleanup(patch.stop)
        self.s = health.STR["ko"]
        self.base = os.path.join(self.home, ".the-factory")
        self.options = []  # for every command
        # Area -> role other than support. Small areas side by side with one role would share a unit, so the files at
        # the top, whose area stands between the others, have another role; they are read twice.
        self.roles = {"root": "core"}
        self.excluded = []  # folders the map leaves out
        self.replies = {}  # task id or kind -> the parts of its work file that say something

    def profile_lint(self, command, lang="ko"):
        self.put(os.path.join(self.home, ".the-factory", "PROJECT.md"),
                 PROJECT.replace(r"`ruff check . \| head`", command).replace("language: ko", "language: " + lang))

    # commands

    @property
    def work(self):
        return os.path.join(self.base, "work", "health-api")

    def command(self, name, *args):
        return self.run_it(name, self.repo, *args, *self.options)

    def run_health(self, name, *args):
        code, out, err = self.command(name, *args)
        self.assertEqual((code, err), (0, ""), (name, args))
        return out

    def refused(self, name, *args):
        """The message of a command that fails and leaves the ledger alone."""
        before = self.section_text()
        code, out, err = self.command(name, *args)
        self.assertEqual((code, self.section_text()), (1, before), out)
        self.assertTrue(err.strip())
        self.assertNotIn("Traceback", err)
        return err

    def next(self):
        return json.loads(self.run_health("next"))

    def ids(self):
        return [task["id"] for task in self.next()["tasks"]]

    def section_text(self):
        path = os.path.join(self.base, "HEALTH.md")
        return self.read(path) if os.path.exists(path) else None

    def section(self):
        return health.load_section(self.base if self.options else self.home, "api")

    def items(self, **wanted):
        return [i for i in self.section().open if all(i[key] == value for key, value in wanted.items())]

    def state(self):
        with open(os.path.join(self.base, "health", "api", "state.json"), encoding="utf-8") as f:
            return json.load(f)

    # the agents

    def map_text(self):
        paths = health_map.candidates(self.repo)
        folders = sorted({path.split("/")[0] for path in paths if "/" in path})
        plain = sorted(path for path in paths if "/" not in path)
        settings = [path for path in plain if path.endswith((".toml", ".cfg", ".gitattributes"))]
        rest = [path for path in plain if path not in settings]
        areas = [dict(name=f, paths=[f + "/**"], role=self.roles.get(f, "support"), needs=[], note="")
                 for f in folders if f not in self.excluded]
        if rest:
            areas.append(dict(name="root", paths=rest, role=self.roles.get("root", "support"), needs=[], note=""))
        areas.sort(key=lambda row: row["name"])
        m = health_map.Map("abc1234", "2026-12-29", ["Runs things."], [], areas,
                           [dict(paths=settings, what="tools")] if settings else [],
                           [dict(paths=[f + "/**"], why="generated") for f in folders if f in self.excluded])
        return "STATUS: DONE\n" + health_map.render_map("api", m, "en")

    def reply(self, task):
        """A valid work file for a task: finds nothing, says that open items are still there, confirms everything."""
        entry = self.state()["tasks"][task["id"]]
        said = self.replies.get(task["id"], self.replies.get(task["kind"], {}))
        if task["kind"] == "map":
            return said.get("text") or self.map_text()
        if task["kind"] == "verify":
            verdicts = said.get("verdicts", {})
            place = next(path for path in health_map.candidates(self.repo) if path.endswith(".py")) + ":1"
            rows = [key.split("/")[1] for key in entry["candidates"]] + entry["items"]
            return "STATUS: DONE\n## Verdicts\n" + self.table(("candidate", "verdict", "severity", "evidence"), [
                (row, verdicts.get(row, "confirmed"),
                 "-" if row[0] == "H" or verdicts.get(row) == "refuted" else said.get("severity", "P1"),
                 "seen at " + place)
                for row in rows])
        first, unit = entry["read"] == 1, task["kind"] == "unit"
        out = "STATUS: %s\n" % ("PARTIAL" if said.get("not_read") else "DONE")
        if unit and first:
            out += "## Summary\n" + "".join("### %s\n%s" % (title, "".join("- %s\n" % line for line in lines))
                                            for title, lines in dict(SUMMARY, **said.get("summary", {})).items())
        if first:
            answers = said.get("answers", {})
            out += "## Open items\n" + self.table(("id", "answer", "evidence"), [
                (item, answers.get(item, "still"), "looked") for item in entry["items"]])
        out += "## Findings\n" + "".join(said.get("findings", []))
        if unit:
            out += "## Suggestions\n" + self.table(("file", "function", "suggestion"), said.get("suggestions", []))
            out += "## Map\n" + "".join("- %s\n" % line for line in said.get("map", []))
        return out + "## Not read\n" + "".join("- %s\n" % path for path in said.get("not_read", []))

    def table(self, titles, rows):
        return "".join("| %s |\n" % " | ".join(row) for row in (titles, ["---"] * len(titles), *rows))

    def finding(self, number=1, file="src/a.py", function="load", kind="bug", title="빈 입력이면 죽음", line=1, more=()):
        return ("### F%d\nseverity: P2\nfile: %s\nfunction: %s\nkind: %s\ntitle: %s\nscenario: %s\nfix: 먼저 검사\n"
                "evidence:\n- %s:%d\n%s" % (number, file, function, kind, title, title + ", 그래서 멈춤", file, line,
                                           "".join("- %s\n" % place for place in more)))

    def do(self, tasks, failed=()):
        for task in tasks:
            if task["id"] in failed or task["kind"] in failed:
                self.run_health("take", "--give-up", task["id"])
            else:
                self.put(task["work"], self.reply(task))
                self.run_health("take", task["id"])

    def agents(self, failed=()):
        """Runs `next` and `take` until there is nothing left; the ids of all tasks."""
        done = []
        for _ in range(40):
            got = self.next()
            self.assertEqual(got["done"], not got["tasks"])
            if got["done"]:
                return done
            done += [task["id"] for task in got["tasks"]]
            self.do(got["tasks"], failed)
        self.fail("the check does not end: %s" % done)

    def full_check(self, failed=(), **replies):
        """One whole check; its report. `replies` are kept for this check only."""
        self.replies = {name.replace("_", "-"): said for name, said in replies.items()}
        self.run_health("scan")
        self.tasks = self.agents(failed)
        self.replies = {}
        return self.run_health("save")

    def quiet_check(self):
        """A check in which nothing may be left to do; its report."""
        self.run_health("scan")
        self.assertEqual(self.next()["tasks"], [])
        return self.run_health("save")

    def head(self):
        return sh(self.repo, "git", "rev-parse", "HEAD")

    def write(self, name, text):
        self.put(os.path.join(self.repo, name), text)

    def files(self, folder):
        return sorted(os.path.relpath(os.path.join(d, f), folder) for d, _, names in os.walk(folder) for f in names)


class Flow(Check):
    def test_second_check_of_unchanged_code_runs_nothing(self):
        self.commit({"src/a.py": long_function(81, "load"), "lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(more=["lib/b.py:1"])]})
        self.assertEqual(len(self.section().open), 2)
        before = self.read(self.ledger)
        for _ in range(2):
            self.quiet_check()
            self.assertEqual(self.read(self.ledger), before)

    def test_unchanged_code_keeps_the_ledger_as_time_passes(self):
        # the number of recent commits in the text of a long function depends on the day
        for n in range(3):
            self.commit({"b.py": long_function(81 + n)}, days_ago=29)
        self.full_check()
        self.assertIn("커밋 3개", self.read(self.ledger))
        text = self.read(self.ledger).replace("커밋 3개", "커밋 7개")
        text = re.sub("마지막 점검: [0-9-]+", "마지막 점검: 2026-01-01", text)
        self.put(self.ledger, text)
        self.quiet_check()
        self.assertEqual(self.read(self.ledger), text)

    def test_uncommitted_settings_file_does_not_restart_the_map(self):
        self.full_check()
        self.write("pyproject.toml", "[tool.ruff]\nline-length = 100\n")  # not committed
        self.full_check()
        # the summary of the new unit is news to the one that uses it
        self.assertEqual(self.tasks, ["map-1", "unit-settings-r1", "link-root-1"])
        self.run_health("scan")
        self.assertEqual(self.ids(), [])

    def test_changed_file_has_only_its_unit_read(self):
        self.commit({"src/a.py": "import lib.b\n", "lib/b.py": "x = 1\n"})
        self.full_check()
        self.write("lib/b.py", "x = 2\n")
        self.full_check()
        self.assertEqual(self.tasks, ["unit-lib-r1"])  # its summary says the same: no link

    def test_changed_summary_makes_a_link(self):
        self.commit({"src/a.py": "import lib.b\n", "lib/b.py": "x = 1\n"})
        self.full_check()
        self.write("lib/b.py", "x = 2\n")
        self.full_check(unit_lib_r1={"summary": {"Expects": ["`run`: called once"]}})
        self.assertEqual(self.tasks, ["unit-lib-r1", "link-src-1"])

    def test_changed_evidence_file_makes_a_link(self):
        self.commit({"src/a.py": "def load(): pass\n", "lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(more=["lib/b.py:1"])]})
        self.assertEqual(list(self.state()["evidence_files"]["H1"]), ["lib/b.py"])
        self.write("lib/b.py", "x = 2\n")
        self.run_health("scan")
        self.run_health("scan")  # one that was cut off adds nothing
        self.assertEqual(sorted(self.agents()), ["link-src-1", "unit-lib-r1"])
        self.run_health("scan")  # nor does one after the link is over
        self.assertEqual(self.ids(), [])
        self.run_health("save")
        self.assertEqual(self.section().open[0]["checks"], 2)
        self.quiet_check()

    def test_unchecked_answer_has_the_link_come_again(self):
        self.commit({"src/a.py": "def load(): pass\n", "lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(more=["lib/b.py:1"])]})
        self.write("lib/b.py", "x = 2\n")
        self.full_check(link={"answers": {"H1": "unchecked"}})
        self.full_check()
        self.assertEqual(self.tasks, ["link-src-1"])
        self.quiet_check()

    def test_taken_tasks_do_not_come_again(self):
        self.commit({"src/a.py": "x = 1\n", "lib/b.py": "x = 1\n"})
        self.run_health("scan")
        self.do(self.next()["tasks"])
        first, *others = self.next()["tasks"]
        self.do([first])
        self.assertEqual(self.next()["tasks"], others)  # every command is a new process
        self.assertFalse(os.path.exists(self.ledger))
        self.run_health("scan")
        self.assertEqual(self.next()["tasks"], others)

    def test_next_prints_the_tasks_and_the_plan(self):
        self.commit({"src/a.py": "x = 1\n"})
        self.run_health("scan")
        out = self.run_health("next")
        self.assertEqual(out.count("\n"), 1)
        got = json.loads(out)
        brief, work = (os.path.join(self.work, "map-1" + end) for end in (".brief.md", ".md"))
        self.assertEqual(got["tasks"], [{"id": "map-1", "kind": "map", "brief": brief, "work": work,
                                         "prompt": "Read your brief at %s and carry it out. Work file: %s"
                                                   % (brief, work)}])
        self.assertEqual((got["done"], got["plan"]), (False, {"first": True, "units": 0, "reads": 0, "runs": 0,
                                                              "cost_low": 0, "cost_high": 0}))
        self.do(got["tasks"])
        plan = self.next()["plan"]
        self.assertEqual((plan["first"], plan["units"], plan["reads"], plan["runs"]), (True, 2, 3, 9))
        self.agents()
        self.assertFalse(self.next()["plan"]["first"])

    def test_brief_has_the_signals(self):
        self.commit({"src/a.py": long_function(81)})
        self.ruff("src/a.py:1:1: F841 x\n", code=1)
        self.run_health("scan")
        self.do(self.next()["tasks"])
        (brief,) = [task["brief"] for task in self.next()["tasks"] if task["id"] == "unit-src-r1"]
        self.assertIn("- Lint `F841`: 1, at src/a.py:1\n", self.read(brief))
        self.assertIn("- Long function `long` at src/a.py:1", self.read(brief))

    def test_commands_need_a_scan(self):
        for command in (("next",), ("take", "map-1"), ("save",)):
            self.assertIn("scan", self.refused(*command))
        self.full_check()
        self.assertIn("scan", self.refused("save"))

    def test_scan_of_another_folder_is_refused(self):
        self.run_health("scan")
        path = os.path.join(self.work, "scan.json")
        found = json.loads(self.read(path))
        for text in (json.dumps(dict(found, top="/elsewhere")), "{", "[]", "{}"):
            self.put(path, text)
            self.assertIn(path, self.refused("next"))

    def test_broken_map_or_ledger_stops_every_command(self):
        self.full_check()
        path = os.path.join(self.base, "health", "api", "map.md")
        good = self.read(path)
        self.run_health("scan")
        for broken in (path, self.ledger):
            text = self.read(broken)
            self.put(broken, text + "내가 적은 글\n")
            for command in ("scan", "next", "save"):
                self.assertRegex(self.refused(command), re.escape(broken) + r":\d+: ")
            self.assertEqual(self.read(broken), text + "내가 적은 글\n")
            self.put(broken, text)
        self.assertEqual(self.read(path), good)

    def test_repository_without_files_to_review(self):
        self.repo = os.path.join(self.home, "pics")
        self.init(self.repo)
        self.commit({"a.png": "x\n"})
        nothing = self.s["sum_nothing"].format(name="pics")
        self.assertIn(nothing, self.run_health("scan"))
        got = self.next()
        self.assertEqual((got["tasks"], got["done"], got["message"]), ([], True, nothing))
        out = self.run_health("save")
        self.assertIn(self.s["cov_none"], out)
        ledger = self.read(self.ledger)
        self.assertIn("## pics\n", ledger)
        self.assertIn(self.s["nothing"], ledger)
        self.assertNotIn(self.s["covered"], ledger)
        self.run_health("scan")
        self.run_health("save")
        self.assertEqual(self.read(self.ledger), ledger)

    def test_files_to_review_that_all_went_away(self):
        self.full_check()
        for name in os.listdir(self.repo):
            if name != ".git":
                sh(self.repo, "git", "rm", "-rqf", name)
        self.commit({"a.png": "x\n"})
        self.run_health("scan")
        self.assertEqual(self.ids(), [])
        self.run_health("save")
        self.assertEqual(self.section().status, health.NOTHING)

    def test_messages_have_one_language(self):
        self.base = os.path.join(self.scratch(), ".the-factory")
        self.repo = os.path.join(self.scratch(), "api")
        self.init(self.repo)
        self.commit({"a.py": "x = 1\n"})
        self.options = ["--dir", self.base, "--lang", "ko"]
        self.full_check()
        self.run_health("scan")
        for name in ("HEALTH.md", "health/api/map.md", "health/api/state.json"):
            path = os.path.join(self.base, name)
            good = self.read(path)
            for bad in (good + "oops\n", "## api\noops\n"):
                self.put(path, bad)
                self.assertRegex(self.command("save")[2], "[가-힣]", name)
            self.put(path, good)

    def test_two_repositories_with_one_folder_name(self):
        self.full_check()
        path = os.path.join(self.base, "health", "api", "state.json")
        self.put(path, json.dumps(dict(self.state(), name="other/api")))
        self.assertIn("other/api", self.refused("scan"))


class Take(Check):
    def test_malformed_work_file(self):
        self.commit({"src/a.py": "x = 1\n"})
        self.run_health("scan")
        self.do(self.next()["tasks"])
        tasks = self.next()["tasks"]
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            self.put(task["work"], self.reply(task))
        good = self.read(tasks[0]["work"])
        self.put(tasks[0]["work"], good.replace("## Findings", "Findings"))
        code, out, err = self.command("take", *(task["id"] for task in tasks))
        self.assertEqual((code, out), (1, "TOOK 1\n"))  # the other one counts
        self.assertTrue(err.startswith(tasks[0]["work"] + ": "), err)
        self.assertIn(health_run.STR["ko"]["bad_heading"], err)
        self.assertEqual(self.next()["tasks"], tasks[:1])
        self.put(tasks[0]["work"], good)
        self.assertEqual(self.run_health("take", tasks[0]["id"]), "TOOK 1\n")
        self.assertNotIn(tasks[0]["id"], self.ids())

    def test_id_that_waits_for_nothing(self):
        self.run_health("scan")
        self.next()
        for args in (("unit-x-r1",), ("--give-up", "unit-x-r1"), ("map-1", "unit-x-r1")):
            code, _, err = self.command("take", *args)
            self.assertEqual(code, 1)
            self.assertRegex(err, "(?m)^unit-x-r1: ")
        self.assertEqual(self.command("take")[0], 2)

    def test_missing_work_file(self):
        self.run_health("scan")
        (task,) = self.next()["tasks"]
        self.assertTrue(self.refused("take", "map-1").startswith(task["work"] + ": "))

    def test_files_of_a_taken_task_are_removed(self):
        self.run_health("scan")
        self.do(self.next()["tasks"])
        self.assertEqual(os.listdir(self.work), ["scan.json"])

    def test_given_up_unit_is_in_the_report(self):
        self.commit({"src/a.py": "x = 1\n"})
        out = self.full_check(failed=["unit-src-r1"])
        part = out.split(self.s["sum_skipped"])[1]
        self.assertIn(self.s["fail_unit"].format(unit="src"), part)
        self.assertIn("src/a.py", part)
        self.assertEqual(self.section().status, "1")
        self.assertIn("묶음 2개 중 1개", out)
        self.full_check()
        self.assertEqual((self.tasks, self.section().status), (["unit-src-r1"], "0"))

    def test_failed_first_map(self):
        self.run_health("scan")
        self.next()
        self.assertEqual(self.run_health("take", "--give-up", "map-1"), "GAVE UP map-1\n")
        for command in ("next", "save"):
            self.assertIn(self.s["no_map"].format(name="api"), self.refused(command))
        self.assertIsNone(self.section_text())
        self.full_check()
        self.assertEqual(self.tasks[0], "map-1")

    # what the agents cost

    def transcript(self, name, *replies, prompt="go"):
        path = os.path.join(self.config, "projects", "p", name + ".jsonl")
        test_usage.write_jsonl(path, [test_usage.prompt(1000, prompt), *replies])
        return path

    def test_cost_from_a_pane_session(self):
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000))
        self.assertEqual(health.agent_cost("/w.md", "pane-1"), (2.0, True))
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000), {"type": "cost-state", "totalCostUSD": 2.5})
        self.assertEqual(health.agent_cost("/w.md", "pane-1"), (2.5, True))  # Claude Code's own total wins

    def test_cost_from_a_subagent_that_names_the_work_file(self):
        self.transcript("main")
        for n, (role, work) in enumerate((("health-reviewer", "/w.md"), ("health-reviewer", "/other.md"),
                                          ("verifier", "/w.md"))):
            path = self.transcript("main/subagents/agent-%d" % n, test_usage.reply(1010, "a", o=(n + 1) * 100_000),
                                   prompt="Work file: " + work)
            self.put(path[:-len(".jsonl")] + ".meta.json", json.dumps({"agentType": "the-factory:" + role}))
        with mock.patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="main"):
            self.assertEqual(health.agent_cost("/w.md", ""), (2.0, True))

    def test_cost_that_cannot_be_told(self):
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000), test_usage.reply(1020, "b", "other", o=5))
        self.assertEqual(health.agent_cost("/w.md", "pane-1"), (2.0, False))
        self.assertEqual(health.agent_cost("/w.md", "nobody"), (None, False))
        self.assertEqual(health.agent_cost("/w.md", ""), (None, False))
        with mock.patch.object(health.usage, "session_transcript", side_effect=RuntimeError("boom")):
            self.assertEqual(health.agent_cost("/w.md", "pane-1"), (None, False))

    def test_costs_are_added_by_kind(self):
        for name, tokens in (("pane-1", 100_000), ("pane-2", 50_000), ("pane-3", 25_000)):
            self.transcript(name, test_usage.reply(1010, "a", o=tokens))
        self.write("pyproject.toml", "")
        self.run_health("scan")
        for name, session in (("map-1", "pane-1"), ("unit-settings-r1", "pane-2")):
            (task,) = self.next()["tasks"]
            self.put(task["work"], self.reply(task))
            self.run_health("take", name + "=" + session)
        self.next()
        self.run_health("take", "--give-up", "unit-root-r1=pane-3")  # what failed cost something too
        out = self.run_health("save")
        self.assertEqual(self.section().cost, "$3.50")
        self.assertIn("$3.50 (지도 $2.00, 묶음 읽기 $1.50)", out)
        self.assertEqual(set(self.state()["costs"].values()), {0.0})

    def test_unknown_cost_does_not_stop_the_check(self):
        out = self.full_check()
        self.assertEqual(self.section().cost, self.s["cost_unknown"])
        self.assertIn(self.s["cost_unknown"], out)
        self.transcript("pane-1", test_usage.reply(1010, "a", o=100_000))
        self.commit({"a.py": "x = 2\n", "src/b.py": "x = 1\n"})
        self.run_health("scan")
        self.do(self.next()["tasks"])  # the map, at an unknown cost
        first, second = self.next()["tasks"]
        self.put(first["work"], self.reply(first))
        self.run_health("take", first["id"] + "=pane-1")
        self.do([second])
        self.agents()
        self.run_health("save")
        self.assertEqual(self.section().cost, self.s["cost_partial"].format(cost="$2.00"))


class Scan(Check):
    def test_no_commits(self):
        self.repo = os.path.join(self.home, "web")
        self.init(self.repo)
        self.assertIn(self.s["no_commits"].format(top=self.repo), self.refused("scan"))

    def test_scan_writes_nothing_in_the_repository(self):
        self.commit({"src/b.py": "x = 1\n"})
        self.full_check()
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain", "--ignored"), "")
        self.assertEqual(self.files(self.base), [
            "HEALTH.md", "PROJECT.md", "health/api/map.md", "health/api/state.json", "health/api/units/root.md",
            "health/api/units/src.md"])

    def test_without_a_home(self):
        self.repo = os.path.join(self.scratch(), "api")
        self.init(self.repo)
        self.commit({"a.py": long_function(81)})
        before = self.files(os.path.dirname(self.repo))
        for lang in health.STR:
            out = self.run_health("scan", "--lang", lang)
            self.assertIn(health.STR[lang]["sum_map_none"], out)
            self.assertIn(health.STR[lang]["sum_long"].format(n=1), out)
        self.assertEqual(self.files(os.path.dirname(self.repo)), before)
        for command in (("next",), ("take", "map-1"), ("save",), ("ignore", "H1", "--reason", "why")):
            code, _, err = self.command(*command)
            self.assertEqual(code, 1)
            self.assertIn("/the-factory:init", err)

    def test_folder_instead_of_a_home(self):
        self.repo = os.path.join(self.scratch(), "api")
        self.init(self.repo)
        self.commit({"a.py": long_function(81)})
        self.base = os.path.join(self.scratch(), ".the-factory")
        self.options = ["--dir", self.base, "--lang", "ko"]
        out = self.full_check()
        self.assertRegex(out, re.escape(self.s["rep_forgotten"].format(folder=self.base)) + r"\n\nCOUNTS \{.*\}\n$")
        self.assertEqual(self.files(self.base), ["HEALTH.md", "health/api/map.md", "health/api/state.json",
                                                 "health/api/units/root.md"])
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain", "--ignored"), "")
        self.run_health("ignore", "H1", "--reason", "의도")
        self.assertEqual([i["id"] for i in self.section().ignored], ["H1"])

    def test_left_over_files(self):
        work = os.path.join(self.base, "work")
        old = [os.path.join(work, "health-api" + end) for end in (".md", ".scan.json", ".brief.md")]
        lost = os.path.join(self.work, "unit-core-r1.md")
        for path in (*old, lost, os.path.join(work, "other.md")):
            self.put(path, "x\n")
        lines = self.run_health("scan").split("\n")
        self.assertEqual((lines[0], sorted(lines[1:5])), ("LEFTOVER 4", sorted((*old, lost))))
        self.assertTrue(all(map(os.path.exists, (*old, lost))))
        lines = self.run_health("scan", "--move-leftover").split("\n")
        self.assertRegex(lines[0], "^MOVED %s$" % (re.escape(self.work) + r"\.old-\d{8}-\d{6}"))
        self.assertEqual(self.files(lines[0].split(" ", 1)[1]),
                         sorted(["health-api.md", "health-api.scan.json", "health-api.brief.md", "unit-core-r1.md"]))
        self.assertFalse(any(map(os.path.exists, (*old, lost))))
        self.assertTrue(os.path.exists(os.path.join(work, "other.md")))
        self.assertNotRegex(self.run_health("scan", "--move-leftover"), "LEFTOVER|MOVED")

    def test_files_of_tasks_that_are_out_are_not_left_over(self):
        self.commit({"src/a.py": "x = 1\n"})
        self.run_health("scan")
        self.do(self.next()["tasks"])
        first, second = self.next()["tasks"]
        self.do([first])
        self.put(second["work"], self.reply(second))
        self.assertNotIn("LEFTOVER", self.run_health("scan"))
        self.run_health("scan", "--move-leftover")
        self.run_health("take", second["id"])

    def test_summary(self):
        s = self.s
        self.commit({"src/a.py": long_function(81), "lib/b.py": "x = 1\n"})
        out = self.run_health("scan")
        for wanted in (s["sum_map_none"], s["sum_long"].format(n=1), s["sum_no_cycles"], s["skip_no_linter"],
                       s["sum_items"].format(open=0, ignored=0)):
            self.assertIn(wanted, out)
        self.agents()
        self.run_health("save")
        self.commit({"src/a.py": "import lib.b\n" + long_function(81), "lib/b.py": "import src.a\n"})
        out = self.run_health("scan")
        for wanted in ("health/api/map.md", s["sum_units"].format(total=3, due=2), s["sum_cycles"].format(n=1),
                       s["sum_items"].format(open=1, ignored=0)):
            self.assertIn(wanted, out)
        self.do(self.next()["tasks"][:1])
        self.assertIn(s["sum_resume"].format(done=1, out=1), self.run_health("scan"))
        self.commit({"docs/c.py": "x = 1\n"})
        out = self.run_health("scan")
        self.assertIn(s["sum_map_stale"], out)
        self.assertIn(health_map.STR["ko"]["unmatched"].format(path="docs/c.py"), out)

    def test_subfolder_and_worktree(self):
        self.commit({"src/b.py": "x = 1\n"})
        self.full_check()
        self.repo = os.path.join(self.repo, "src")
        self.assertIn("api", self.run_health("scan"))
        self.assertEqual(self.ids(), [])
        self.repo = os.path.dirname(self.repo)
        tree = os.path.join(self.scratch(), "wt")
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "other", tree)
        self.put(os.path.join(self.repo, ".git", "info", "the-factory-home"), self.home + "\n")
        self.repo = os.path.join(tree, "src")
        self.run_health("scan")
        self.assertEqual(self.ids(), [])  # the same code, the same record

    def test_sigterm_stops_the_linter_and_its_children(self):
        self.profile_lint("`touch started; (sleep 2; touch late) & sleep 30`")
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


class Lock(Check):
    """Commands for one repository that overlap."""

    def setUp(self):
        super().setUp()
        self.lock = os.path.join(self.base, "health", "api", "lock")
        self.signs = self.scratch()  # what the slow linter says and waits for

    def slow_scan(self):
        """A `scan` whose linter runs until `go_on`."""
        started, go = (os.path.join(self.signs, name) for name in ("started", "go"))
        self.profile_lint("`touch %s; while [ ! -e %s ]; do sleep 0.05; done`" % (started, go))
        process = subprocess.Popen([sys.executable, "-B", SCRIPT, "scan", self.repo], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.wait)
        self.addCleanup(self.put, go, "")
        for stream in (process.stdout, process.stderr):
            self.addCleanup(stream.close)
        deadline = time.monotonic() + 20
        while not os.path.exists(started):
            self.assertLess(time.monotonic(), deadline, "the linter did not start")
            time.sleep(0.02)
        return process

    def go_on(self, process):
        self.put(os.path.join(self.signs, "go"), "")
        self.assertEqual((process.wait(20), process.stderr.read()), (0, ""))

    def test_take_during_a_scan_loses_nothing(self):
        self.run_health("scan")
        self.do(self.next()["tasks"])
        (task,) = self.next()["tasks"]
        self.put(task["work"], self.reply(task))
        scan = self.slow_scan()
        self.assertEqual(self.read(self.lock), str(scan.pid))
        for command in (("take", task["id"]), ("next",), ("save",), ("scan",), ("ignore", "H1", "--reason", "x"),
                        ("take", "--give-up", task["id"])):
            self.assertEqual(self.refused(*command),
                             self.s["locked"].format(path=self.lock, name="api", pid=scan.pid) + "\n", command)
        self.assertEqual(self.command("take", task["id"])[1], "")  # no TOOK line
        self.assertTrue(os.path.exists(task["work"]))
        self.go_on(scan)
        self.assertFalse(os.path.exists(self.lock))
        self.run_health("take", task["id"])
        entry = self.state()["tasks"][task["id"]]
        self.assertEqual((entry["status"], self.state()["units"]["root"]["reads"]), ("done", 1))
        self.run_health("scan")
        self.assertEqual(self.state()["units"]["root"]["reads"], 1)

    def test_scan_uses_the_records_as_they_are_after_the_linters(self):
        self.commit({"src/a.py": "def load(): pass\n"})
        self.full_check(unit_src_r1={"findings": [self.finding()]})
        scan = self.slow_scan()
        path = os.path.join(self.base, "health", "api", "state.json")
        self.put(path, json.dumps(dict(self.state(), map_fixes=["written meanwhile"])))
        self.put(self.ledger, self.read(self.ledger).replace("| P1 |", "| P0 |").replace("H1", "H7"))
        self.go_on(scan)
        self.assertEqual(self.state()["map_fixes"], ["written meanwhile"])
        self.assertEqual(list(json.loads(self.read(os.path.join(self.work, "scan.json")))["open"]), ["H7"])

    def test_lock_that_was_left_behind(self):
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        alive = subprocess.Popen(["sleep", "60"])
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        self.full_check()
        for text, age, taken_over in ((str(ended.pid), 0, True), (str(alive.pid), 0, False),
                                      (str(alive.pid), health.LOCK_AGE + 5, True), ("", 0, False),
                                      ("", health.LOCK_GRACE + 5, True), ("9" * 30, 0, True)):
            with self.subTest(text=text, age=age):
                self.put(self.lock, text)
                then = time.time() - age
                os.utime(self.lock, (then, then))
                if taken_over:
                    self.run_health("scan")
                    self.assertFalse(os.path.exists(self.lock))
                else:
                    self.assertIn(self.lock, self.refused("scan"))
                    self.assertEqual(self.read(self.lock), text)
        self.assertEqual([name for name in self.files(os.path.dirname(self.lock)) if "lock" in name], [])

    def test_age_counts_where_processes_cannot_be_asked(self):
        with mock.patch.object(health.os, "name", "nt"):
            self.assertIsNone(health.is_running(os.getpid()))
        with mock.patch.object(health, "is_running", return_value=None):
            self.assertFalse(health.is_abandoned("1", 5))
            self.assertTrue(health.is_abandoned("1", health.LOCK_AGE + 1))

    def test_lock_of_a_faster_process_goes_back(self):
        self.put(self.lock, "123")  # it took the abandoned lock over after this one had looked at it
        health.remove_abandoned(self.lock, "99")
        self.assertEqual(self.files(os.path.dirname(self.lock)), ["lock"])
        self.assertEqual(self.read(self.lock), "123")

    def test_lock_is_gone_after_every_way_to_end(self):
        self.run_health("scan")
        for command in (("take", "nothing-1"), ("save",), ("ignore", "H9", "--reason", "x")):
            self.refused(*command)
            self.assertFalse(os.path.exists(self.lock), command)
        self.put(self.ledger, "## api\noops\n")
        self.refused("scan")
        self.assertFalse(os.path.exists(self.lock))
        os.remove(self.ledger)
        for sent, code in ((signal.SIGTERM, 143), (signal.SIGINT, None)):
            scan = self.slow_scan()
            scan.send_signal(sent)
            got = scan.wait(20)
            self.assertNotEqual(got, 0)
            self.assertIn(code, (got, None))
            self.assertFalse(os.path.exists(self.lock), sent)
            os.remove(os.path.join(self.signs, "started"))

    def test_repositories_do_not_lock_each_other(self):
        self.put(self.lock, str(os.getppid()))
        self.repo = os.path.join(self.home, "web")
        self.init(self.repo)
        self.commit({"a.py": "x = 1\n"})
        self.run_health("scan")


class Tools(Check):
    """Items that the script computes."""

    def test_vanished_tool_item_is_reported_once(self):
        self.commit({"a.py": long_function(81)})
        self.full_check()
        self.assertIn("complexity", self.read(self.ledger))
        self.commit({"a.py": "x = 1\n"})
        report = self.full_check()
        self.assertIn("해결됨", report)
        self.assertIn("## 해결됨\n- H1 ", report)
        self.assertNotIn("complexity", self.read(self.ledger))
        self.assertNotIn("H1", self.quiet_check())

    def test_changed_tool_item_is_updated(self):
        self.commit({"a.py": long_function(81)})
        self.full_check()
        self.commit({"a.py": long_function(90)})
        self.full_check()
        (one,) = self.items(source="complexity")
        self.assertEqual((one["id"], one["checks"]), ("H1", 2))
        self.assertIn("90줄", one["title"])

    def test_change_that_no_agent_reads_updates_the_item_alone(self):
        self.roles["tests"] = "test"
        self.commit({"tests/t.py": long_function(81)})
        self.full_check()
        header = self.read(self.ledger).split("\n")[1]
        self.commit({"tests/t.py": long_function(90)})
        self.quiet_check()
        (one,) = self.items(source="complexity")
        self.assertIn("90줄", one["title"])
        self.assertEqual((one["checks"], self.read(self.ledger).split("\n")[1]), (1, header))

    def test_ring_of_areas(self):
        self.commit({"one/a.py": "import two.b\n", "two/b.py": "import one.a\n"})
        self.full_check()
        (one,) = self.items(source="cycle")
        self.assertEqual(one["function"], "one <-> two")
        self.quiet_check()
        self.commit({"two/b.py": "x = 1\n"})
        self.assertIn("## 해결됨", self.full_check())
        self.assertEqual(self.items(source="cycle"), [])

    def test_ignored_tool_item_stays_silent_until_it_is_gone(self):
        self.ruff("a.py:1:1: F841 x\n", code=1)
        self.full_check()
        self.run_health("ignore", "H1", "--reason", "의도")
        self.commit({"a.py": "x = 2\n"})
        self.assertNotIn("F841 ·", self.full_check())
        self.assertEqual((self.section().open, [i["function"] for i in self.section().ignored]), ([], ["F841"]))
        self.ruff()
        out = self.quiet_check()
        self.assertIn("## %s\n- H1 " % self.s["rep_ignored_gone"], out)
        self.assertEqual(self.section().ignored, [])

    def test_lint_item_outlives_a_linter_that_did_not_run(self):
        self.commit({"ruff.toml": ""})
        self.ruff("a.py:1:1: F841 x\n", code=1)
        self.full_check()
        before = self.read(self.ledger)
        os.remove(os.path.join(self.bin, "ruff"))
        self.assertIn(self.s["skip_no_exe"], self.quiet_check())
        self.assertEqual(self.read(self.ledger), before)
        self.ruff("broken\n", code=2)  # it ran, but nobody can tell what it found
        self.quiet_check()
        self.assertEqual(self.read(self.ledger), before)
        self.ruff()
        self.quiet_check()
        self.assertEqual(self.items(source="lint"), [])

    def test_syntax_error_does_not_close_lint_items(self):
        for ignored in (True, False):
            with self.subTest(ignored=ignored):
                shutil.rmtree(os.path.join(self.base, "health"), ignore_errors=True)
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                self.write("a.py", "def f():\n    x = 1\n")
                self.ruff("a.py:2:5: F841 x\n", code=1)
                self.full_check()
                if ignored:
                    self.run_health("ignore", "H1", "--reason", "의도")
                before = self.section()
                self.write("a.py", "def f(:\n    x = 1\n")
                self.ruff("a.py:1:7: invalid-syntax: Expected a parameter\n", code=1)
                out = self.full_check()
                self.assertEqual((self.section().open, self.section().ignored),
                                 ([dict(i, checks=2) for i in before.open], before.ignored))
                self.assertIn(self.s["left_broken"].format(paths="a.py"), out.split(self.s["sum_skipped"])[1])
                self.assertIn(self.s["sum_lint_broken"], out)
                for title in ("rep_resolved", "rep_ignored_gone"):
                    self.assertNotIn("## " + self.s[title], out)
                self.write("a.py", "def f():\n    x = 1\n")
                self.ruff("a.py:2:5: F841 x\n", code=1)
                self.full_check()
                now = self.section()
                self.assertEqual(([i["id"] for i in now.open], [i["id"] for i in now.ignored]),
                                 ([], ["H1"]) if ignored else (["H1"], []))
                self.assertEqual(now.next_id, 2)

    def test_syntax_error_in_a_file_that_is_not_reviewed_holds_nothing_up(self):
        self.roles["tests"], self.excluded = "test", ["gen"]
        broken = "def f(:\n"
        self.commit({"tests/broken.py": broken, "gen/broken.py": broken, "b.py": "x = 1\n"})
        errors = "tests/broken.py:1:7: invalid-syntax: x\ngen/broken.py:1:7: invalid-syntax: x\n"
        self.ruff("a.py:1:1: F841 x\nb.py:1:1: E711 x\n" + errors, code=1)
        self.full_check()
        self.run_health("ignore", "H1", "--reason", "의도")
        self.assertEqual((len(self.section().open), len(self.section().ignored)), (1, 1))
        self.ruff(errors, code=1)
        out = self.quiet_check()
        self.assertEqual((self.section().open, self.section().ignored), ([], []))
        self.assertIn(self.s["left_broken_other"].format(paths="gen/broken.py, tests/broken.py"), out)
        self.assertNotIn(self.s["left_broken"].split("{")[0], out)
        self.assertIn(self.s["left_broken_other"].split("{")[0], self.run_health("scan"))

    def test_what_is_left_out_is_named(self):
        inner = os.path.join(self.repo, "vendor", "inner")
        self.init(inner)
        sh(inner, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c")
        self.commit({"odd\nname.py": "x = 1\n", "min.js": "x = 1;" * 2000})
        lines = [self.s["left_submodules"].format(paths="vendor/inner"),
                 self.s["left_names"].format(paths='"odd\\nname.py"')]
        for out in (self.run_health("scan"), self.full_check(), self.run_health("scan")):
            for line in lines:
                self.assertIn("- %s\n" % line, out + "\n")
        self.assertIn(health_checks.STR["ko"]["imports_too_big"].format(paths="min.js"), out)
        self.assertNotIn("odd", json.dumps(self.state()))

    def test_syntax_error_says_nothing_about_another_language(self):
        self.commit({"ruff.toml": "", "eslint.config.js": "", "b.js": "x\n", ".gitignore": "node_modules\n"})
        self.ruff("a.py:1:1: F841 x\n", code=1)
        found = [{"filePath": os.path.join(self.repo, "b.js"), "messages": [
            {"ruleId": "semi", "line": 1, "message": "m"}]}]
        self.eslint(json.dumps(found), code=1)
        self.full_check()
        self.write("a.py", "def f(:\n")
        self.ruff("a.py:1:7: invalid-syntax: x\n", code=1)
        self.eslint("[]")
        self.full_check()
        self.assertEqual([i["function"] for i in self.items(source="lint")], ["F841"])

    def test_places_that_a_syntax_error_leaves_do_not_shrink_an_item(self):
        self.commit({"b.py": "x = 1\n"})
        self.ruff("a.py:1:1: F841 x\nb.py:1:1: F841 x\n", code=1)
        self.full_check()
        before = [dict(i, checks=2) for i in self.items(source="lint")]
        self.write("a.py", "def f(:\n")
        self.ruff("a.py:1:7: invalid-syntax: x\nb.py:1:1: F841 x\n", code=1)
        self.full_check()
        self.assertEqual(self.items(source="lint"), before)

    def test_only_the_items_of_the_linter_that_ran_can_go(self):
        self.commit({"ruff.toml": "", "eslint.config.js": "", "b.js": "x\n", ".gitignore": "node_modules\n"})
        self.ruff("a.py:1:1: F841 x\n", code=1)
        found = [{"filePath": os.path.join(self.repo, "b.js"), "messages": [
            {"ruleId": "semi", "line": 1, "message": "m"}]}]
        self.eslint(json.dumps(found), code=1)
        self.full_check()
        self.assertEqual({i["function"]: i["rerun"].split()[0] for i in self.items(source="lint")},
                         {"F841": "ruff", "semi": "node_modules/.bin/eslint"})
        self.ruff()
        self.eslint("Oops\n", code=2)
        self.quiet_check()
        self.assertEqual([i["function"] for i in self.items(source="lint")], ["semi"])

    def test_item_of_a_rule_that_falls_behind_is_not_resolved(self):
        self.ruff("a.py:1:1: Z100 x\n", code=1)
        self.full_check()
        self.ruff("a.py:1:1: Z100 x\n" + "".join("a.py:1:1: A%d x\n" % n * 2 for n in range(100, 111)), code=1)
        out = self.quiet_check()
        self.assertIn("Z100", [i["function"] for i in self.items(source="lint")])
        self.assertIn(self.s["rep_rules"].format(n=1), out)
        self.assertEqual(len(self.items(source="lint")), 11)

    def test_long_function_of_a_file_that_cannot_be_parsed_stays(self):
        self.commit({"a.py": long_function(81)})
        self.full_check()
        before = [dict(i, checks=2) for i in self.items(source="complexity")]
        self.commit({"a.py": long_function(81) + "def (:\n"})
        out = self.full_check()
        self.assertEqual(self.items(source="complexity"), before)
        self.assertRegex(out.split(self.s["sum_skipped"])[1], "Python 3.*: a.py\n")

    def test_files_not_looked_at_have_no_items(self):
        self.excluded = ["gen"]
        self.commit({"gen/a.py": long_function(81)})
        out = self.full_check()
        self.assertEqual(self.section().open, [])
        self.assertIn("보지 않는 것: gen/** (generated), 파일 1개", out)


class Save(Check):
    """`save` after reviews. `src/a.py` has the functions `load` and `run`."""

    def setUp(self):
        super().setUp()
        self.commit({"src/a.py": "def load():\n    pass\n\n\ndef run():\n    pass\n"})

    def edit(self, text="# changed\n"):
        self.write("src/a.py", text + self.read(os.path.join(self.repo, "src/a.py")))

    def found(self, *items, **fields):
        """A finished check, with `items` in the ledger as if it had found them."""
        self.full_check()
        section = self.section()
        for key, value in dict(fields, open=list(items)).items():
            setattr(section, key, value)
        health.store_section(self.home, "api", section, "ko")

    def test_unfinished_check_is_not_saved(self):
        self.run_health("scan")
        self.assertIn("map-1", self.refused("save"))  # not handed out
        self.next()
        self.assertIn("map-1", self.refused("save"))
        self.do(self.next()["tasks"])
        self.assertIn("unit-src-r1", self.refused("save"))
        self.assertTrue(all(task["status"] != "out" for task in self.state()["tasks"].values()))
        self.agents()
        self.run_health("save")
        self.assertFalse(os.path.exists(self.work))

    def test_new_item(self):
        self.commit({"lib/b.py": "x = `1`\n"})
        out = self.full_check(unit_src_r1={"findings": [self.finding(line=5, function="def run()",
                                                                      more=["lib/b.py:1", "src/a.py:1"])]})
        (one,) = self.section().open
        self.assertEqual({k: one[k] for k in ("id", "severity", "title", "path", "function", "kind", "source", "checks",
                                              "problem", "fix", "evidence_total")},
                         dict(id="H1", severity="P1", title="빈 입력이면 죽음", path="src/a.py", function="run",
                              kind="bug", source="review", checks=1, problem="빈 입력이면 죽음, 그래서 멈춤",
                              fix="먼저 검사", evidence_total=3))
        self.assertEqual(one["evidence"][0], place("src/a.py", 5, "def run():"))
        self.assertEqual(one["since"], self.section().date)
        self.assertEqual(self.section().commit, self.head()[:7])
        for wanted in ("## P1 이번 주\n- H1 [새로 생김] 빈 입력이면 죽음\n", "`src/a.py` run", "먼저 검사"):
            self.assertIn(wanted, out)
        self.assertEqual(list(self.state()["evidence_files"]["H1"]), ["lib/b.py"])

    def test_answers(self):
        self.found(*[item(id="H%d" % n, function="f%d" % n) for n in (1, 2, 3, 4)], next_id=5)
        self.edit()
        out = self.full_check(unit_src_r1={"answers": {"H2": "resolved", "H3": "unchecked", "H4": "resolved"},
                                           "findings": [self.finding(function="run")]},
                              verify={"verdicts": {"H4": "refuted"}})
        self.assertEqual([(i["id"], i["checks"]) for i in self.section().open],
                         [("H1", 2), ("H3", 2), ("H4", 2), ("H5", 1)])
        self.assertIn(self.s["rep_summary"].format(new=1, still=2, unchecked=1, resolved=1, ignored=0), out)
        self.assertIn("## 해결됨\n- H2 ", out)
        self.assertIn("looked", out)
        self.assertNotIn("H2", self.quiet_check())

    def test_item_of_a_unit_that_was_not_read_stays_as_it_is(self):
        self.commit({"lib/b.py": "x = 1\n"})
        self.found(item())
        self.write("lib/b.py", "x = 2\n")
        out = self.full_check()
        self.assertEqual(self.section().open, [item(checks=2)])
        self.assertIn("- H3 [이번에 확인 안 함] ", out)  # nobody was ever asked about it
        self.assertIn(self.s["why_unasked"], out)

    def test_item_is_still_there_only_for_code_that_was_read(self):
        self.found(item())
        self.edit()
        out = self.full_check(failed=["unit-src-r1"])
        self.assertIn("- H3 [이번에 확인 안 함] ", out)
        self.assertIn(self.s["why_changed"], out)
        self.assertEqual(self.counts(out)["not_checked"], 1)
        self.assertIn("- H3 [아직 있음] ", self.full_check())
        self.assertIn("- H3 [아직 있음] ", self.quiet_check())

    def test_unchecked_answer_is_remembered(self):
        self.found(item())
        self.edit()
        self.full_check(unit_src_r1={"answers": {"H3": "unchecked"}})
        self.assertEqual(self.state()["answers"], {})
        self.assertEqual(self.state()["last_answers"]["H3"]["answer"], "unchecked")
        for _ in range(2):
            out = self.quiet_check()
            self.assertIn("- H3 [이번에 확인 안 함] ", out)
            self.assertIn(self.s["why_told"], out)

    def test_unchecked_answer_does_not_replace_still_for_the_same_code(self):
        self.commit({"src/a.py": "import lib.b\ndef load(): pass\n", "lib/b.py": "x = 1\n", "etc/c.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(more=["etc/c.py:1"])]})
        for number, changed in enumerate(("lib/b.py", "etc/c.py", "src/a.py")):
            self.write(changed, self.read(os.path.join(self.repo, changed)) + "# %d\n" % number)
            # `etc` and `lib` are small enough to be one unit
            out = self.full_check(unit_etc_r1={"summary": {"Expects": ["`run`: called once"]}},
                                  link={"answers": {"H1": "unchecked"}}, unit_src_r1={"answers": {"H1": "unchecked"}})
            same = changed == "lib/b.py"  # the unit was asked, but none of the code of the item changed
            self.assertIn("link-src-1" if changed != "src/a.py" else "unit-src-r1", self.tasks)
            self.assertIn("- H1 [%s] " % self.s["still" if same else "unchecked"], out)
            if same:
                self.assertIn("- H1 [아직 있음] ", self.quiet_check())

    def test_items_on_files_that_are_not_read_are_not_asked_about(self):
        self.commit({"src/b.py": "def run(): pass\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(), self.finding(2, "src/b.py", "run")]})
        self.write("src/b.py", "def run(): return 1\n")
        self.full_check(unit_src_r1={"answers": {"H2": "resolved"}})  # `reply` answers for what was asked
        self.assertEqual([(i["id"], i["checks"]) for i in self.section().open], [("H1", 2)])
        self.assertIn("- H1 [아직 있음] ", self.quiet_check())

    def test_every_check_with_work_counts_for_every_open_item(self):
        self.commit({"lib/b.py": "x = 1\n", "b.py": long_function(81)})
        self.full_check(unit_src_r1={"findings": [self.finding()]})
        self.assertEqual({i["checks"] for i in self.section().open}, {1})
        self.quiet_check()  # leaves the ledger as it is, to the letter
        self.write("lib/b.py", "x = 2\n")
        self.full_check()
        self.assertEqual([(i["source"], i["checks"]) for i in self.section().open],
                         [("review", 2), ("complexity", 2)])

    def test_two_spellings_of_a_function_are_one_item(self):
        code = "class Store:\n    def next_id(self): pass\n    def load(self): pass\n"
        self.commit({"src/a.py": code, "lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(function="next_id")]},
                        unit_lib_r1={"findings": [self.finding(function="Store.next_id")]})
        self.assertEqual([i["function"] for i in self.section().open], ["Store.next_id"])
        self.found(item(function="next_id"), ignored=[
            dict(id="H2", path="src/a.py", function="load", kind="bug", source="review", reason="의도")])
        self.edit()
        self.full_check(unit_src_r1={"findings": [self.finding(function="Store.next_id"),
                                                  self.finding(2, function="Store.load")]})
        self.assertEqual([(i["id"], i["function"]) for i in self.section().open], [("H3", "Store.next_id")])
        self.write("src/a.py", code + "class Other:\n    def next_id(self): pass\n")  # now the bare name says less
        self.full_check(unit_src_r1={"findings": [self.finding(function="Store.next_id")]})
        self.assertEqual([i["id"] for i in self.section().open], ["H3"])

    def test_refuted_resolution_counts_as_still_there(self):
        self.found(item())
        self.edit()
        self.full_check(unit_src_r1={"answers": {"H3": "resolved"}}, verify={"verdicts": {"H3": "refuted"}})
        self.assertIn("- H3 [아직 있음] ", self.quiet_check())

    def test_changed_evidence_that_nobody_looked_at(self):
        self.commit({"lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(more=["lib/b.py:1"])]})
        self.write("lib/b.py", "x = 2\n")
        out = self.full_check(failed=["link"])
        self.assertIn("- H1 [이번에 확인 안 함] ", out)
        self.assertIn(self.s["why_evidence"], out)

    def test_answer_is_forgotten_when_a_person_points_the_item_elsewhere(self):
        self.full_check(unit_src_r1={"findings": [self.finding()]})
        section = self.section()
        section.open[0]["function"] = "run"
        health.store_section(self.home, "api", section, "ko")
        self.assertIn("- H1 [이번에 확인 안 함] ", self.quiet_check())

    # code that nobody read

    def test_file_that_came_after_the_scan_is_not_read(self):
        self.commit({"lib/b.py": "x = 1\n"})
        self.run_health("scan")
        self.agents()
        self.write("lib/new.py", "x = 1\n")
        out = self.run_health("save")
        self.assertNotIn("코드 전체", out)
        self.assertIn("lib/new.py", out.split(self.s["sum_skipped"])[1])
        self.assertEqual(self.section().status, "1")
        self.full_check()
        self.assertEqual((self.tasks, self.section().status), (["unit-lib-r1"], "0"))

    def test_file_that_changed_after_its_unit_was_read_is_not_read(self):
        for scan_again in (True, False):
            self.run_health("scan")
            self.agents()
            self.edit("# %s\n" % scan_again)
            if scan_again:
                self.run_health("scan")
            self.assertEqual(self.ids(), [])
            out = self.run_health("save")
            self.assertNotIn("코드 전체", out)
            self.assertIn("src/a.py", out.split(self.s["sum_skipped"])[1])
            self.assertEqual(self.section().status, "1")
            self.full_check()
            self.assertEqual((self.tasks[0], self.section().status), ("unit-src-r1", "0"))
            self.edit("# next\n")

    def test_test_files_do_not_count_as_not_read(self):
        self.roles["tests"] = "test"
        self.commit({"tests/t.py": "x = 1\n"})
        self.full_check()
        self.assertEqual(self.section().status, "0")

    def test_later_check_says_how_much_it_read(self):
        self.commit({"lib/b.py": "x = 1\n"})
        self.assertIn("본 범위: 코드 전체(묶음 3개)를 한 번 읽었고, 그중 1개는 두 번 이상 읽었습니다.\n", self.full_check())
        self.edit()
        out = self.full_check()
        self.assertIn(self.s["cov_now"].format(total=3, now=1, twice=0) + "\n" + self.s["cov_same"].format(n=2), out)
        self.assertNotIn("코드 전체", out)

    # a save that was cut off

    def in_process(self, *args):
        """A command in this process, so that parts of it can be made to fail."""
        before = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            try:
                health.main([*args, self.repo])
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def cut_off_save(self, target, name, code):
        """The report of a `save` that fails in `name`, for a check with something new and something resolved."""
        self.found(item(), item(id="H4", function="run"))
        self.edit()
        self.replies = {"unit-src-r1": {"answers": {"H4": "resolved"},
                                        "findings": [self.finding(function="-", title="새 것")]}}
        self.run_health("scan")
        self.agents()
        with mock.patch.object(target, name, side_effect=OSError("disk")):
            got, out = self.in_process("save")
        self.assertEqual(got, code)
        return out

    def test_save_cut_off_after_the_ledger(self):
        for target, name in ((health.health_run, "close_check"), (health.shutil, "rmtree")):
            with self.subTest(name):
                if os.path.exists(self.ledger):
                    shutil.rmtree(os.path.join(self.base, "health"))
                    os.remove(self.ledger)
                first = self.cut_off_save(target, name, 1)
                self.assertEqual(self.counts(first)["new"]["total"], 1)
                ledger = self.read(self.ledger)
                self.assertTrue(self.next()["done"] if os.path.exists(self.work) else True)
                self.assertEqual(self.run_health("save"), first)
                self.assertEqual(self.read(self.ledger), ledger)
                self.assertEqual((self.state()["tasks"], self.state()["saved"], os.path.exists(self.work)),
                                 ({}, {}, False))
                self.quiet_check()

    def test_save_cut_off_before_the_ledger(self):
        self.assertEqual(self.cut_off_save(health, "store_section", 1), "")
        self.assertEqual([i["checks"] for i in self.section().open], [1, 1])
        out = self.run_health("save")
        self.assertEqual((self.counts(out)["new"]["total"], self.counts(out)["resolved"]["total"]), (1, 1))
        self.assertEqual([(i["id"], i["checks"]) for i in self.section().open], [("H3", 2), ("H5", 1)])

    def test_scan_finishes_a_save_that_was_cut_off(self):
        self.cut_off_save(health.health_run, "close_check", 1)
        ledger = self.read(self.ledger)
        self.run_health("ignore", "H3", "--reason", "의도")  # a person goes on meanwhile
        self.run_health("scan")
        self.assertEqual((self.ids(), self.state()["saved"]), ([], {}))
        self.run_health("save")
        self.assertNotEqual(self.read(self.ledger), ledger)
        self.assertEqual([i["id"] for i in self.section().ignored], ["H3"])

    # what the skill reads

    def counts(self, out):
        last = out.rstrip("\n").split("\n")[-1]
        self.assertTrue(last.startswith("COUNTS "), last)
        return json.loads(last[len("COUNTS "):])

    def test_counts(self):
        self.commit({"src/only.py": "def load():\n    pass\n"})
        self.found(item(id="H1", severity="P0"), item(id="H2", severity="P2", function="run"),
                   item(id="H4", function="-"), item(id="H5", path="src/only.py"), next_id=6)
        os.remove(os.path.join(self.repo, "src/only.py"))
        self.commit({})
        self.edit()
        out = self.full_check(unit_src_r1={"answers": {"H2": "resolved", "H4": "unchecked"},
                                           "findings": [self.finding(kind="security")]})

        def numbers(*values):
            return dict(zip(("P0", "P1", "P2", "total"), values))
        self.assertEqual(self.counts(out), {
            "new": numbers(0, 1, 0, 1), "still_open": numbers(1, 1, 0, 2), "resolved": numbers(0, 0, 1, 1),
            "gone": numbers(0, 1, 0, 1), "not_checked": 1})
        self.assertEqual(self.counts(self.quiet_check())["still_open"], numbers(1, 2, 0, 3))

    # items and repositories that no agent looks at

    def test_old_items_on_files_that_are_in_no_unit(self):
        self.roles["tests"] = "test"
        self.commit({"tests/t.py": "def load():\n    pass\n"})
        self.found(item(path="tests/t.py"), item(id="H4"))
        self.edit()
        for out in (self.full_check(), self.quiet_check()):
            self.assertEqual(out.count(self.s["left_old"].format(n=1, ids="H3")), 1)
            self.assertIn("- H3 [이번에 확인 안 함] ", out)
        self.profile_lint("-", "en")
        self.assertIn("1 older item on files that this check does not review: H3. ", self.quiet_check())

    def test_finding_beats_a_resolved_answer(self):
        self.found(item(severity="P2", function="load()", problem="옛 문제"))
        self.edit()
        out = self.full_check(unit_src_r1={"answers": {"H3": "resolved"}, "findings": [self.finding(title="다른 말")]},
                              verify={"severity": "P0"})
        (one,) = self.section().open
        self.assertEqual((one["id"], one["severity"], one["problem"], one["checks"], one["since"]),
                         ("H3", "P0", "다른 말, 그래서 멈춤", 2, "2026-12-21"))
        self.assertEqual(one["evidence"], [place("src/a.py", 1, "# changed")])
        self.assertNotIn("## 해결됨", out)

    def test_the_graver_severity_stays(self):
        self.found(item(severity="P0"))
        self.edit()
        self.full_check(unit_src_r1={"findings": [self.finding()]}, verify={"severity": "P2"})
        self.assertEqual(self.section().open[0]["severity"], "P0")

    def test_unconfirmed_candidates_reach_no_ledger(self):
        findings = {"findings": [self.finding(), self.finding(2, function="run")]}
        out = self.full_check(unit_src_r1=findings, verify={"verdicts": {"F1": "refuted"}})
        self.assertEqual([i["function"] for i in self.section().open], ["run"])
        self.assertIn("기각된 후보 1개", out)
        self.edit()
        out = self.full_check(failed=["verify"], unit_src_r1={"answers": {"H1": "resolved"}, "findings": [
            self.finding()]})
        self.assertEqual([(i["id"], i["function"]) for i in self.section().open], [("H1", "run")])
        self.assertIn(self.s["fail_verify"].format(unit="src", n=1), out)
        self.full_check()
        self.assertEqual(self.tasks, ["unit-src-r1"])  # it is read again

    def test_one_problem_seen_from_two_units_is_one_item(self):
        self.commit({"lib/b.py": "x = 1\n"})
        self.full_check(unit_src_r1={"findings": [self.finding(function="load()")]},
                        unit_lib_r1={"findings": [self.finding(function="def load", title="큰 일")]},
                        verify_lib_r1={"severity": "P0"})
        self.assertEqual([(i["id"], i["severity"], i["title"]) for i in self.section().open], [("H1", "P0", "큰 일")])

    def test_ignored_item_stays_silent(self):
        ignored = [dict(id="H2", path="src/a.py", function="load", kind="bug", source="review", reason="의도")]
        self.found(ignored=ignored)
        self.edit()
        out = self.full_check(unit_src_r1={"findings": [self.finding()]})
        self.assertEqual((self.section().open, self.section().ignored), ([], ignored))
        self.assertNotIn("빈 입력이면 죽음", out)
        self.assertIn(self.s["rep_nothing"], out)

    def test_hand_edits_during_a_check_are_kept(self):
        self.found(item(), item(id="H4", function="run"), item(id="H5", kind="security"), item(id="H6", function="-"))
        self.edit()
        self.run_health("scan")
        self.replies = {"unit": {"answers": {"H4": "resolved", "H6": "resolved"}, "findings": [
            self.finding(), self.finding(2, kind="security")]}}
        self.agents()
        self.run_health("ignore", "H3", "--reason", "의도")
        now = self.section()  # H5 is deleted, H4 is about something else, H6 is graver
        now.open = [dict(now.open[0], function="other"), dict(now.open[2], severity="P0")]
        health.store_section(self.home, "api", now, "ko")
        self.run_health("save")
        self.assertEqual([(i["id"], i["function"]) for i in self.section().open], [("H4", "other")])
        self.assertEqual([i["id"] for i in self.section().ignored], ["H3"])

    def test_ids_are_not_reused(self):
        self.found(item(id="H7"), next_id=8)
        self.edit()
        self.full_check(unit_src_r1={"answers": {"H7": "resolved"}, "findings": [self.finding(function="run")]})
        self.assertEqual(([i["id"] for i in self.section().open], self.section().next_id), (["H8"], 9))

    def test_open_items_are_sorted(self):
        rows = (("H10", "P1", "2026-12-01"), ("H9", "P1", "2026-12-01"), ("H2", "P1", "2026-12-20"),
                ("H3", "P0", "2026-12-21"))
        self.found(*[item(id=i, severity=p, since=d, function=i) for i, p, d in rows])
        self.edit()
        self.full_check()
        self.assertEqual([i["id"] for i in self.section().open], ["H3", "H9", "H10", "H2"])

    def test_twelve_open_items(self):
        self.found(*[item(id="H%d" % n, function="f%d" % n) for n in range(1, 13)])
        out = self.quiet_check()
        self.assertEqual(len(self.section().open), 12)
        self.assertEqual(len(re.findall(r"(?m)^- H\d+ \[", out)), 10)
        self.assertIn("외 2개", out)

    def test_item_of_1_6_0_stays_until_it_is_answered(self):
        self.put(self.ledger, OLD_LEDGER)
        self.full_check(unit_src_r1={"answers": {"H3": "unchecked"}})
        (one,) = self.section().open
        self.assertEqual((one["id"], one["title"], one["checks"]), ("H3", "빈 입력이면 죽음", 2))
        self.assertNotIn("못 읽은 범위", self.read(self.ledger))
        self.assertEqual(self.section().ignored[0]["id"], "H2")
        self.edit()
        self.full_check(unit_src_r1={"answers": {"H3": "resolved"}})
        self.assertEqual(self.section().open, [])

    # files that are gone

    def ignored(self, ident, path, function="load"):
        return dict(id=ident, path=path, function=function, kind="security", source="review", reason="의도")

    def test_deletion_is_seen_and_named(self):
        self.commit({"src/only.py": "def load():\n    pass\n", "src/b.py": "def load(): pass\ndef extra(): pass\n"})
        self.found(item(path="src/only.py"), item(id="H5", path="src/b.py", function="extra"),
                   ignored=[self.ignored("H4", "src/only.py"), self.ignored("H6", "src/b.py", "extra"),
                            self.ignored("H7", "src/b.py")])
        os.remove(os.path.join(self.repo, "src/only.py"))
        self.commit({"src/b.py": "def load(): pass\n"})
        # an open item whose file is there waits for the reviewer: the function may have a new name
        out = self.full_check()
        self.assertEqual(([i["id"] for i in self.section().open], [i["id"] for i in self.section().ignored]),
                         (["H5"], ["H7"]))
        self.assertIn("## %s\n- H3 `src/only.py` load, bug\n" % self.s["rep_gone"], out)
        self.assertIn("## %s\n- H4 `src/only.py` load, security: 의도\n- H6 " % self.s["rep_ignored_gone"], out)

    def test_items_of_another_branch_are_kept(self):
        sh(self.repo, "git", "branch", "older")
        self.commit({"src/only.py": "def load():\n    pass\n"})
        self.found(item(path="src/only.py"), ignored=[self.ignored("H4", "src/only.py")])
        sh(self.repo, "git", "checkout", "-q", "older")
        for checks, text in ((2, "# one\n"), (3, "# two\n")):
            self.edit(text)
            out = self.full_check()
            self.assertEqual((self.section().open, len(self.section().ignored)),
                             ([item(path="src/only.py", checks=checks)], 1))
            self.assertIn("- H3 [이번에 확인 안 함] ", out)
            for title in ("rep_gone", "rep_ignored_gone", "rep_resolved"):
                self.assertNotIn("## " + self.s[title], out)

    def test_items_are_kept_when_the_recorded_commit_is_unknown(self):
        for commit in ("", "deadbee", "main"):
            self.found(item(path="gone.py"), ignored=[self.ignored("H4", "gone.py")], commit=commit)
            self.quiet_check()
            self.assertEqual((len(self.section().open), len(self.section().ignored)), (1, 1), commit)

    def test_what_the_recorded_commit_never_had_is_kept(self):
        self.write("src/new.py", "def load():\n    pass\n")  # never committed
        self.found(item(path="src/new.py"), ignored=[self.ignored("H4", "src/new.py"),
                                                     self.ignored("H6", "src/a.py", "never")])
        os.remove(os.path.join(self.repo, "src/new.py"))
        self.quiet_check()
        self.assertEqual((len(self.section().open), len(self.section().ignored)), (1, 2))

    def test_the_recorded_commit_is_read_once_per_file(self):
        items = [item(id="H%d" % n, path="gone.py", kind=kind) for n, kind in enumerate(health.KINDS, 1)]
        self.commit({"gone.py": "def load():\n    pass\n"})
        commit = self.head()
        os.remove(os.path.join(self.repo, "gone.py"))
        with mock.patch.object(health, "git", wraps=health.git) as git:
            self.assertEqual(health.seen_removals(self.repo, commit[:7], commit, [*items, item()]), items)
        self.assertEqual([c.args[-1].split(":")[1] for c in git.call_args_list if "cat-file" in c.args], ["gone.py"])

    # what was not read

    def test_files_nobody_read(self):
        left = {"not_read": ["src/a.py"]}
        out = self.full_check(unit_src_r1=left, unit_src_r1c1=left, unit_src_r1c2=left)
        self.assertIn("unit-src-r1c2", self.tasks)
        self.assertEqual(self.section().status, "1")
        self.assertIn("src/a.py", out.split(self.s["sum_skipped"])[1])
        self.assertNotIn("코드 전체", out)
        self.full_check()
        self.assertEqual((self.tasks, self.section().status), (["unit-src-r1"], "0"))

    def test_file_that_a_later_read_left(self):
        self.roles["src"] = "entry"
        out = self.full_check(unit_src_r2={"not_read": ["src/a.py"]})
        self.assertEqual(self.section().status, "0")  # the first read finished it
        self.assertIn("코드 전체(묶음 2개)를 한 번 읽었고, 그중 1개는 두 번", out)
        self.assertIn(self.s["left_later"].format(paths="src/a.py"), out.split(self.s["sum_skipped"])[1])
        self.assertNotIn(self.s["left_files"].split("{")[0], out)
        before = self.read(self.ledger)
        self.assertNotIn(self.s["left_later"].split("{")[0], self.quiet_check())
        self.assertEqual(self.read(self.ledger), before)

    def test_file_that_a_link_left(self):
        self.commit({"src/a.py": "import lib.b\n", "lib/b.py": "x = 1\n"})
        self.full_check()
        self.write("lib/b.py", "x = 2\n")
        out = self.full_check(unit_lib_r1={"summary": {"Expects": ["`run`: called once"]}},
                              link={"not_read": ["src/a.py"]})
        self.assertIn(self.s["left_link"].format(paths="src/a.py"), out)
        self.assertEqual(self.section().status, "0")
        self.full_check()
        self.assertEqual((self.tasks, self.section().status), (["unit-src-r1"], "0"))

    def test_file_whose_content_is_back_to_what_was_read(self):
        self.full_check()
        good = self.read(os.path.join(self.repo, "src/a.py"))
        self.edit()
        left = {"not_read": ["src/a.py"]}
        self.full_check(unit_src_r1=left, unit_src_r1c1=left, unit_src_r1c2=left)
        self.assertEqual(self.section().status, "1")
        self.write("src/a.py", good)
        self.assertNotIn(self.s["left_files"].split("{")[0], self.quiet_check())
        self.assertEqual(self.section().status, "0")

    def test_failed_map_update(self):
        self.full_check()
        self.commit({"new/c.py": "x = 1\n"})
        out = self.full_check(failed=["map"])
        self.assertIn(self.s["fail_map"], out)
        self.assertIn("new/c.py", out.split(self.s["sum_skipped"])[1])
        self.assertEqual(self.section().status, "1")

    def test_failed_map_update_at_the_end(self):
        self.full_check(failed=["map-2"], unit_src_r1={"map": ["src is an entry"]})
        self.assertEqual(self.tasks[-1], "map-2")
        self.assertEqual(self.section().status, "")  # all files were read, but the check was not whole
        self.full_check()
        self.assertEqual((self.tasks, self.section().status), (["map-1"], "0"))

    def test_what_the_map_update_left_out(self):
        text = self.map_text().replace("## To fix\n", "## To fix\n- cannot tell what x is\n")
        out = self.full_check(unit_src_r1={"map": ["nothing names this"]}, map={"text": text})
        part = out.split(self.s["sum_skipped"])[1]
        self.assertIn(self.s["left_to_fix"].format(text="cannot tell what x is"), part)
        self.assertIn(self.s["left_note"].format(text="nothing names this"), part)

    def test_failed_later_read_and_link(self):
        self.roles["src"] = "entry"
        out = self.full_check(failed=["unit-src-r2"])
        self.assertIn(self.s["fail_read"].format(unit="src", n=2), out)

    # the report

    def test_report_order(self):
        self.found(item(id="H1", severity="P2", function="a"), item(id="H2", function="b"),
                   item(id="H4", function="-"), next_id=5)
        self.edit()
        out = self.full_check(unit_src_r1={"answers": {"H4": "resolved"}, "findings": [self.finding()],
                                           "suggestions": [("src/a.py", "-", "줄이기 %d" % n) for n in range(3)]},
                              unit_root_r1={"suggestions": [("a.py", "-", "그만")]})
        s = self.s
        wanted = ["본 범위: 묶음 2개 중 1개를 이번에 읽었고, 그중 0개는 두 번 이상 읽었습니다.\n",
                  "다시 읽지 않은 묶음 1개.\n",
                  "확인에서 기각된 후보 0개.", s["rep_summary"].format(new=1, still=2, unchecked=0, resolved=1, ignored=0),
                  "## P1", "H5 [새로 생김]", "H2 [아직 있음]", "## P2", "H1", "## 해결됨", "H4", "looked",
                  "## " + s["rep_suggestions"], "줄이기 2", s["sum_lint_none"],
                  "대상: 영역 2개(파일 2개), 프로젝트 설정 0개\n", "지도: .the-factory/health/api/map.md\n",
                  s["sum_skipped"], s["skip_no_linter"], s["not_tests"], s["not_dependencies"], "에이전트 비용: ",
                  "\n\nCOUNTS {"]
        at = -1
        for text in wanted:
            self.assertIn(text, out[at + 1:])
            at = out.index(text, at + 1)
        self.assertNotIn("문제 없음", out)

    def test_suggestions_are_three_at_most_and_not_stored(self):
        rows = [("src/a.py", "-", "제안 %d" % n) for n in range(1, 4)]
        out = self.full_check(unit_src_r1={"suggestions": rows}, unit_root_r1={"suggestions": [("a.py", "-", "제안 4")]})
        self.assertEqual(len(re.findall("제안 [1-4]", out)), 3)
        self.assertIn(self.s["rep_more"].format(n=1), out)
        self.assertNotIn("제안", self.read(self.ledger))
        self.assertNotIn("제안 1", self.quiet_check())

    def test_report_on_lint(self):
        self.ruff("a.py:1:1: X1 m\na.py:2:1: X1 m\na.py:1:1: Y2 m\n", code=1)
        out = self.full_check()
        self.assertIn(self.s["sum_lint_hits"].format(n=3, rules="X1 2, Y2 1"), out)
        self.assertIn(self.s["rep_lint_hint"], out)
        self.profile_lint("`echo broken; echo 'y = 1' >> a.py; exit 3`")
        self.run_health("scan")
        self.agents()
        out = self.run_health("save")
        self.assertIn(self.s["sum_lint_changed"], out)
        self.assertIn(self.s["sum_lint_failed"].format(last="broken"), out)
        self.assertNotIn(self.s["rep_lint_hint"], out)

    def test_report_of_a_quiet_check(self):
        self.full_check(unit_src_r1={"findings": [self.finding()]})
        out = self.quiet_check()
        self.assertIn(self.s["cov_quiet"], out)
        self.assertIn("- H1 [아직 있음] ", out)
        self.assertIn(self.s["rep_no_cost"], out)

    def test_first_line_of_a_section_has_one_language(self):
        self.full_check(unit_src_r1={"findings": [self.finding()]})
        for cost, wanted in (("알 수 없음", "unknown"), ("$1.20 이상", "at least $1.20"), ("$1.20", "$1.20")):
            section = self.section()
            section.cost, section.open = cost, self.items()
            health.store_section(self.home, "api", section, "ko")
            self.assertIn("에이전트 비용 " + cost, self.read(self.ledger))
            health.store_section(self.home, "api", self.section(), "en")
            self.assertIn("agent cost %s, next ID" % wanted, self.read(self.ledger))
            health.store_section(self.home, "api", self.section(), "ko")
            self.assertIn("에이전트 비용 " + cost, self.read(self.ledger))

    def test_report_in_english(self):
        self.profile_lint("-", "en")
        self.commit({"src/b.py": long_function(81)})
        finding = self.finding(title="dies").replace("그래서 멈춤", "stops").replace("먼저 검사", "check")
        out = self.run_health("scan")
        self.replies = {"unit-src-r1": {"findings": [finding]}}
        self.agents()
        out += self.run_health("save")
        self.assertNotRegex(out + self.read(self.ledger), "[가-힣]")
        self.assertIn(health.STR["en"]["P1"], out)
        self.assertIn("Coverage: everything read", self.read(self.ledger))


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


class SkillFile(unittest.TestCase):
    """skills/check-health/SKILL.md runs the commands as they are."""

    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.dirname(SCRIPT)), "skills", "check-health", "SKILL.md")
        with open(path, encoding="utf-8") as f:
            self.text = f.read()

    def test_names_every_command_and_marker(self):
        for word in ("health.py scan", "health.py next", "health.py take", "--give-up", "health.py save",
                     "health.py ignore", "--move-leftover", "LEFTOVER", "MOVED", "autopilot", "--dir",
                     '/.the-factory"', "disable-model-invocation: true"):
            self.assertIn(word, self.text)
        self.assertNotIn("--scan", self.text)
        for line in self.text.splitlines():
            if "--brief" in line:  # an option of the wait only; health.py has none of that name any more
                self.assertIn("--work", line)
                self.assertNotIn("health.py", line)

    def test_health_commands_take_the_options_shown(self):
        shown = re.findall(r"(?m)^\s*health\.py (\w+) (.*)$", self.text)
        self.assertEqual({name for name, _ in shown}, {"scan", "next", "take", "save", "ignore"})
        for name, rest in shown:
            usage = subprocess.run([sys.executable, SCRIPT, name, "--help"], capture_output=True, text=True, check=True)
            for option in re.findall(r"--[a-z-]+", rest):
                self.assertIn(option, usage.stdout, name)

    def test_names_the_fields_of_next(self):
        for field in ("tasks", "done", "prompt", "brief", "work", "first", "units", "reads", "runs", "cost_low",
                      "cost_high", "message"):
            self.assertIn("`%s`" % field, self.text)

    def test_names_the_counts_of_save(self):
        line = health.counts_line(dict.fromkeys(("new", "still", "unchecked", "resolved", "gone"), []))
        word, _, counts = line.partition(" ")
        self.assertIn("`%s <json>`" % word, self.text)
        for key in json.loads(counts):
            self.assertIn("`%s`" % key, self.text)
        self.assertNotIn("awk", self.text)

    def step(self, number):
        (text,) = re.findall(r"(?ms)^### %d\. .*?(?=^### |\Z)" % number, self.text)
        return text

    def test_resuming_starts_no_agent_before_the_next_tasks_are_known(self):
        (resume,) = [p for p in self.step(2).split("\n\n") if "whose `work` file already exists" in p]
        for said in ("once per run", "Start no agent", "always go back to the start of step 2"):
            self.assertIn(said, resume)
        for unsaid in ("step 3", "start a new agent"):
            self.assertNotIn(unsaid, resume)

    def test_cost_question_covers_the_whole_check(self):
        """Every field of the plan is in the question, and what the number of runs is made of."""
        for said in ("`units`", "`reads`", "`runs`", "`cost_low`", "`cost_high`", "agent runs in total", "connections",
                     "third reading", "updating the map", "estimates"):
            self.assertIn(said, self.step(3))

    def test_another_check_that_is_running(self):
        (said,) = [p for p in self.text.split("\n\n") if p.startswith("One message can come from every command")]
        for word in ("`<path>/lock: <reason>`", "stop", "do not wait", "in a loop", "never remove the lock"):
            self.assertIn(word, said)
        for number in (2, 5, 6):
            self.assertIn("`<path>/lock: ", self.step(number))

    def test_unreadable_file_does_not_mean_that_nothing_was_reviewed(self):
        self.assertIn("`<path>:<line>: <reason>`", self.step(2))
        self.assertIn("`<path>:<line>: <reason>`", self.step(5))
        self.assertIn("only when no task except the map was taken", self.step(2))


if __name__ == "__main__":
    unittest.main()
