"""Acceptance tests for what the health check documents promise (R5-AC13, R8-AC9, R8-AC10). They only read files.

Run: python3 -m unittest discover -s scripts -p 'test_health_docs.py'
"""
import os
import re
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(PLUGIN, "README.md")
SKILL = os.path.join(PLUGIN, "skills", "health-check", "SKILL.md")
HEADING = "## What is enforced, and by what"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def enforcement_rows(text):
    """Table rows between the enforcement heading and the next `## ` heading."""
    rows, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == HEADING
        elif inside and line.startswith("|"):
            rows.append(line)
    return rows


def paragraphs(text):
    """Blank-line separated blocks of the body, without the frontmatter."""
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return [block for block in re.split(r"\n[ \t]*\n", body) if block.strip()]


def sections(text):
    """The body cut before every heading line: each piece is a heading and what follows it up to the next one."""
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return re.split(r"(?m)^(?=#)", body)


class HealthDocs(unittest.TestCase):
    def test_r5_ac13_enforcement_table_says_the_reviewer_bash_rule_is_instruction_only(self):
        rows = enforcement_rows(read(README))
        self.assertTrue(rows, "no table under %r" % HEADING)
        named = [row for row in rows if "health-reviewer" in row.lower() and "Bash" in row]
        self.assertTrue(named, "no row of the enforcement table names both health-reviewer and Bash")
        self.assertTrue(
            [row for row in named if "instruction" in row.lower()],
            "no health-reviewer Bash row says the rule is held by instructions only:\n" + "\n".join(named))

    def test_r8_ac9_one_paragraph_covers_cost_consent_and_autopilot_skipping_it(self):
        self.assertTrue(os.path.isfile(SKILL), "missing " + SKILL)
        found = [p for p in paragraphs(read(SKILL))
                 if "autopilot" in p and re.search(r"cost|비용", p, re.I)]
        self.assertTrue(found, "no paragraph mentions both autopilot and the cost")
        consent = r"consent|confirm|approv|agree|\bask|동의|확인|승인"
        skip = r"skip|without|\bnot\b|\bno\b|건너|생략|않|없이"
        self.assertTrue(
            [p for p in found if re.search(consent, p, re.I) and re.search(skip, p, re.I)],
            "no such paragraph says that consent is asked and that autopilot skips it:\n\n"
            + "\n\n".join(found))

    def test_r8_ac10_the_consent_section_shows_old_records_and_untracked_files(self):
        self.assertTrue(os.path.isfile(SKILL), "missing " + SKILL)
        consent = r"consent|confirm|approv|agree|\bask|동의|확인|승인"
        found = [s for s in sections(read(SKILL))
                 if re.search(r"cost|비용", s, re.I) and re.search(consent, s, re.I)]
        self.assertTrue(found, "no section speaks of both the cost and consent")
        self.assertTrue(
            [s for s in found
             if re.search(r"old record|옛 기록", s, re.I) and re.search(r"untracked|미추적", s, re.I)],
            "no such section names both the old records and the untracked files:\n\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
