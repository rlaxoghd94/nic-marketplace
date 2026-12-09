"""Exercise non-Python binding declarations using real D2 and repo-relative evidence."""

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/repo-diagrams/scripts"
sys.path.insert(0, str(SCRIPTS))


class BindingsTest(unittest.TestCase):
    def test_split_bindings_use_qualified_evidence_and_transitive_uml_edges(self):
        from detail import verify_detail
        from validate import load_diagram

        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            (repo / "writers.ts").write_text(
                "export interface Writer { write(): void }\n"
                "export abstract class Base implements Writer { abstract write(): void }\n"
                "export class JsonWriter extends Base { write() {} }\n"
            )

            def sheet(kind, body):
                path = repo / (kind + ".d2")
                path.write_text("direction: down\n" + body)
                return load_diagram(path, kind, repo)

            def node(name, kind):
                shape = "  shape: class\n" if kind == "class" else ""
                return (
                    f'{name}: "{name}" {{\n{shape}  tooltip: "writers.ts#{name}"\n}}\n'
                )

            def relation(child, parent, label):
                return (
                    f'{child} -> {parent}: "{label}" {{\n'
                    f'  tooltip: "writers.ts#{child}"\n}}\n'
                )

            declaration = "# binding: writers.ts#Writer -> writers.ts#JsonWriter\n"
            sheets = {
                "api": [sheet("component", declaration + node("Writer", "component"))]
            }
            with self.assertRaisesRegex(ValueError, "구현체 노드"):
                verify_detail(repo, sheets, {"api"})
            sheets["api"].append(sheet("component", node("JsonWriter", "component")))
            verify_detail(repo, sheets, set())
            sheets["api"].append(
                sheet(
                    "class",
                    node("Writer", "class")
                    + node("Base", "class")
                    + relation("Base", "Writer", "implements"),
                )
            )
            with self.assertRaisesRegex(ValueError, "상속·구현 관계"):
                verify_detail(repo, sheets, {"api"})
            sheets["api"].append(
                sheet(
                    "class",
                    node("Base", "class")
                    + node("JsonWriter", "class")
                    + relation("JsonWriter", "Base", "extends"),
                )
            )
            verify_detail(repo, sheets, {"api"})
