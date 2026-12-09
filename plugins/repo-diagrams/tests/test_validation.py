"""Exercise D2 compilation, the supported subset, source evidence and size limits."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "repo-diagrams"
sys.path.insert(0, str(SKILL / "scripts"))

from validate import KINDS, load_diagram  # noqa: E402


def node(key):
    return f'{key}: "{key}" {{\n  tooltip: "src.py#run"\n}}\n'


def edge(src, dst):
    return f'{src} -> {dst}: "calls" {{\n  tooltip: "src.py#run"\n}}\n'


class DiagramValidation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name, "repo")
        self.repo.mkdir()
        (self.repo / "src.py").write_text("def run(): pass\n")

    def load(self, source, kind="component"):
        path = Path(self.temp.name, "source")
        path.write_text(source)
        return load_diagram(path, kind, self.repo)

    def test_all_documented_examples(self):
        doc = (SKILL / "references" / "grammar.md").read_text()
        seen = set()
        for kind, section in re.findall(r"^### ([\w-]+)\n(.*?)(?=^### |\Z)", doc, re.MULTILINE | re.DOTALL):
            for code in re.findall(r"^```(?:d2|yaml)\n(.*?)^```", section, re.MULTILINE | re.DOTALL):
                for evidence in re.findall(r'(?:tooltip|evidence):\s*"?([^"#\n]+)', code):
                    path = self.repo / evidence
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                with self.subTest(kind=kind):
                    model = self.load(code, kind)
                    self.assertEqual(model["kind"], kind)
                    seen.add(kind)
        self.assertEqual(seen, set(KINDS))

    def test_compiler_runs_before_subset_and_blocks_local_imports(self):
        with self.assertRaisesRegex(ValueError, "D2 compilation failed"):
            self.load("style.opacity: 5\na: {\n")
        (self.repo / "external.d2").write_text(node("elsewhere"))
        with self.assertRaisesRegex(ValueError, "local-file access is disabled"):
            self.load(f'direction: down\na: @{self.repo}/external.d2\n')

    def test_valid_d2_outside_subset_fails(self):
        src = "direction: down\n" + node("a")
        with self.assertRaisesRegex(ValueError, "unsupported repo-diagrams syntax"):
            self.load(src + "a.style.opacity: 0.4\n")
        with self.assertRaisesRegex(ValueError, "requires 'direction: right'"):
            self.load(src, "module-dependency")
        nested = "direction: right\na: \"A\" {\n tooltip: \"src.py\"\n" + node("nested") + "}\n"
        with self.assertRaisesRegex(ValueError, "containers"):
            self.load(nested, "state-flow")

    def test_component_layers_cover_every_node_once(self):
        body = node("api") + node("svc") + node("repo") + edge("api", "svc")
        head = '# layer: presentation "API" = api\n# layer: business "Services" = svc\n'
        model = self.load(head + '# layer: domain "Storage" = repo\ndirection: down\n' + body)
        self.assertEqual([(l["type"], l["label"], l["nodes"]) for l in model["layers"]],
                         [("presentation", "API", ["api"]), ("business", "Services", ["svc"]), ("domain", "Storage", ["repo"])])
        with self.assertRaisesRegex(ValueError, "exactly one layer: repo"):
            self.load(head + "direction: down\n" + body)
        with self.assertRaisesRegex(ValueError, "component layer requires"):
            self.load('# layer: magic "X" = api\ndirection: down\n' + body)
        with self.assertRaisesRegex(ValueError, "component layer requires"):
            self.load('# layer: domain "X" = a\ndirection: right\n' + node("a"), "data-flow")

    def test_container_and_row_endpoints(self):
        src = "direction: down\nbox: \"Group\" {\n tooltip: \"src.py\"\n" + node("child") + "}\n"
        model = self.load(src + node("other") + edge("box.child", "other"))
        self.assertEqual([(n["id"], n["parent"]) for n in model["nodes"]],
                         [("box", None), ("box.child", "box"), ("other", None)])
        self.assertEqual(model["edges"][0]["src"], "box.child")

        sql = 'direction: right\na: "A" {\n shape: sql-table\n tooltip: "src.py"\n' + node("id") + "}\n"
        model = self.load(sql + edge("a.id", "a"), "erd")
        self.assertEqual(model["edges"][0]["src_port"], "id")
        self.assertNotIn("dst_port", model["edges"][0])
        self.assertEqual(model["nodes"][0]["rows"][0]["evidence"], "src.py#run")
        with self.assertRaisesRegex(ValueError, "endpoint|D2 compilation failed"):
            self.load(sql + edge("a.missing", "a"), "erd")
        with self.assertRaisesRegex(ValueError, "D2 compilation failed|unsupported repo-diagrams syntax"):
            self.load(sql + edge("a..id", "a"), "erd")

    def test_missing_evidence_and_path_escape(self):
        src = "direction: down\n" + node("a") + node("b")
        with self.assertRaisesRegex(ValueError, "a -> b: missing evidence"):
            self.load(src + 'a -> b: "calls" {\n}\n')
        with self.assertRaisesRegex(ValueError, "a.field: missing evidence"):
            self.load('direction: down\na: "A" {\nshape: class\ntooltip: "src.py"\nfield: "str" {\n}\n}\n', "class")
        outside = self.repo.parent / "outside.py"
        outside.touch()
        (self.repo / "link.py").symlink_to(outside)
        for evidence in ("missing.py", str(outside), "../outside.py", "link.py", "src.py#"):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(ValueError, "evidence"):
                self.load(src.replace("src.py#run", evidence))

    def test_sequence_order_and_limits(self):
        nodes = node("b") + node("a")
        messages = edge("a", "b") + edge("a", "b") + edge("b", "b")
        model = self.load("shape: sequence-diagram\n" + nodes + messages, "sequence")
        self.assertEqual([n["id"] for n in model["nodes"]], ["b", "a"])
        self.assertEqual([(e["src"], e["dst"]) for e in model["edges"]],
                         [("a", "b"), ("a", "b"), ("b", "b")])
        for kind, header, count, message in [
            ("sequence", "shape: sequence-diagram", 9, "8 participants"),
            ("component", "direction: down", 16, "15 nodes"),
        ]:
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, message):
                self.load(header + "\n" + "".join(node(f"n{i}") for i in range(count)), kind)
        with self.assertRaisesRegex(ValueError, "25 messages"):
            self.load("shape: sequence-diagram\n" + nodes + edge("a", "b") * 26, "sequence")

    def test_timing_schema_evidence_and_limit(self):
        lane = "lanes:\n- id: worker\n  label: Worker\n  evidence: src.py\n  relative: true\n  events:\n"
        event = "  - id: e{}\n    label: Wait\n    evidence: src.py\n    duration_ms: 2\n"
        source = lane + event.format(1) + event.format(2)
        events = self.load(source, "timing")["lanes"][0]["events"]
        self.assertEqual([(e["start_ms"], e["end_ms"]) for e in events], [(0, 2), (2, 4)])
        for malformed, pattern in [
            (source.replace("duration_ms: 2", "duration_ms: -1"), "nonnegative"),
            (source.replace("duration_ms: 2", "duration_ms: true"), "integer"),
            (source.replace("duration_ms: 2", "duration_ms: 1\n    duration_ms: 2"), "duplicate"),
            (source.replace("src.py", "absent.py"), "evidence file missing"),
            (source.replace("relative: true", "relative: false"), "missing keys"),
            (source.replace("id: e2", "id: e1"), "duplicate id"),
            (source.replace("label: Wait", "label: &name Wait"), "anchors"),
            (lane + "".join(event.format(i) for i in range(15)), "15 nodes"),
        ]:
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                self.load(malformed, "timing")
        absolute = source.replace("relative: true", "relative: false").replace(
            "duration_ms: 2", "start_ms: 3\n    end_ms: 2")
        with self.assertRaisesRegex(ValueError, "end_ms precedes"):
            self.load(absolute, "timing")


if __name__ == "__main__":
    unittest.main()
