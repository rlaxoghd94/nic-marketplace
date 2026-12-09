import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
from PIL import Image

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/repo-diagrams/scripts")
)
from layout import Layout, arrange, bounds, graph_layers
from render import ASSETS, render_diagram, svg


THEME = yaml.safe_load((ASSETS / "theme.yaml").read_text(encoding="utf-8"))


def node(key, parent=None):
    return {"id": key, "parent": parent, "label": key, "rows": []}


def edge(src, dst, label="reads"):
    return {"src": src, "dst": dst, "label": label}


class RendererTest(unittest.TestCase):
    def test_uml_members_and_relations(self):
        implementation = dict(node("adapter"), shape="class", rows=[
            {"id": "execute()", "label": "(job: Job): Result"},
            {"id": "queue", "label": "Queue"},
        ])
        for relation, dashed in (("implements", True), ("extends", False)):
            model = {"kind": "class", "nodes": [implementation, node("contract")],
                     "edges": [edge("adapter", "contract", relation)]}
            layout = Layout(model, THEME, ASSETS)
            root, _ = svg(layout, layout.run())
            self.assertLess(layout.ports["adapter", "queue"].y, layout.ports["adapter", "execute()"].y)
            self.assertIn("execute(job: Job): Result", list(root.itertext()))
            self.assertLess(layout.anchors["contract"].bottom, layout.anchors["adapter"].y)
            line = root.find("polyline[@marker-end='url(#generalization)']")
            self.assertIsNotNone(line)
            self.assertEqual("stroke-dasharray" in line.attrib, dashed)

    def test_module_cards_use_explicit_role_and_manifest(self):
        known = dict(
            node("api"),
            label="Billing (app type: webapi)",
            evidence="apps/billing/package.json",
        )
        unknown = dict(node("worker"), label="Worker guide")
        layout = Layout(
            {"kind": "module-dependency", "nodes": [known, unknown]}, THEME, ASSETS
        )
        scene = layout.run()
        self.assertEqual([icon[0] for icon in scene.icons], ["webapi", "module"])
        labels = [line[0] for line in scene.labels]
        self.assertIn("Billing", labels)
        self.assertIn("Web API", labels)
        self.assertIn(known["evidence"], labels)
        self.assertIn("Worker guide", labels)

    def test_card_text_alignment_and_centered_layer(self):
        parent = dict(node("parent"), label="Source", evidence="repo.py#source")
        model = {
            "kind": "component",
            "nodes": [parent, node("a"), node("b")],
            "edges": [edge("parent", k) for k in ("a", "b")],
        }
        layout = Layout(model, THEME, ASSETS)
        scene = layout.run()
        labels = {line[0]: line for line in scene.labels}
        self.assertEqual(labels["Source"][1], labels["repo.py#source"][1])
        band = scene.frames[0][0]
        self.assertEqual(layout.anchors["parent"].cx, band.cx)
        self.assertEqual(layout.anchors["a"].x, band.x + layout.pad)

    def test_nodes_beside_a_container_stay_centered(self):
        nodes = [node("entry"), node("group"), node("a", "group"), node("b", "group"), node("leaf")]
        edges = [edge("entry", "a"), edge("b", "leaf")]
        for kind in ("component", "deployment"):
            with self.subTest(kind=kind):
                layout = Layout({"kind": kind, "nodes": nodes, "edges": edges}, THEME, ASSETS)
                layout.run()
                middle = layout.enclosures["group"].cx
                self.assertEqual(layout.anchors["entry"].cx, middle)
                self.assertEqual(layout.anchors["leaf"].cx, middle)

    def test_declared_layers_become_named_coloured_bands(self):
        nodes = [node(k) for k in ("api", "other", "svc", "repo")]
        model = {
            "kind": "component", "nodes": nodes,
            "edges": [edge("api", "svc"), edge("svc", "repo")],
            "layers": [
                {"type": "presentation", "label": "API endpoints", "nodes": ["api", "other"]},
                {"type": "business", "label": "Services", "nodes": ["svc"]},
                {"type": "domain", "label": "Storage", "nodes": ["repo"]},
            ],
        }
        layout, scene = arrange(model, THEME, ASSETS)
        self.assertEqual([role for _, role in scene.outlines], ["presentation", "business", "domain"])
        self.assertEqual([role for role, _, _ in scene.icons], ["presentation", "business", "domain"])
        names = [line for line in scene.labels if line[0] in ("API endpoints", "Services", "Storage")]
        self.assertEqual([line[5] for line in names], ["presentation", "business", "domain"])
        for (band, _), layer in zip(scene.outlines, model["layers"]):
            row = [layout.anchors[k] for k in layer["nodes"]]
            self.assertEqual((row[0].x + row[-1].right) / 2, band.cx)
            for rect in row:
                self.assertTrue(band.y < rect.y and rect.bottom < band.bottom)
        root, _ = svg(layout, scene)
        strokes = {el.get("stroke") for el in root.iter() if el.get("fill") == "none"}
        self.assertTrue({THEME["roles"][k] for k in ("presentation", "business", "domain")} <= strokes)

    def test_layer_order_is_searched_until_edges_route(self):
        nodes = [node(k) for k in ("a", "b", "c", "x", "y", "z")]
        model = {
            "kind": "component", "nodes": nodes,
            "edges": [edge("a", "z"), edge("b", "y"), edge("c", "x"), edge("a", "c")],
            "layers": [
                {"type": "presentation", "label": "Top", "nodes": ["a", "b", "c"]},
                {"type": "domain", "label": "Bottom", "nodes": ["x", "y", "z"]},
            ],
        }
        layout, _ = arrange(model, THEME, ASSETS)
        self.assertEqual(sorted(layout.anchors), ["a", "b", "c", "x", "y", "z"])
        self.assertEqual(model["layers"][0]["nodes"], ["a", "b", "c"])

    def test_only_the_labelled_rank_gap_grows(self):
        layout = Layout(
            {
                "kind": "data-flow",
                "nodes": [node(k) for k in "abc"],
                "edges": [
                    edge("a", "b", "from the incoming notification"),
                    edge("b", "c", "ok"),
                ],
            },
            THEME,
            ASSETS,
        )
        layout.run()
        a, b, c = [layout.anchors[k] for k in "abc"]
        self.assertGreater(b.x - a.right, c.x - b.right)
        self.assertEqual(c.x - b.right, layout.gap)

    def test_long_sequence_message_only_spreads_its_participants(self):
        nodes = [node(k) for k in "abc"]
        layout = Layout(
            {
                "kind": "sequence",
                "nodes": nodes,
                "edges": [
                    edge("a", "b", "ack"),
                    edge("b", "c", "multi-stage acknowledgement"),
                ],
            },
            THEME,
            ASSETS,
        )
        layout.run()
        first, middle, last = [layout.anchors[k] for k in "abc"]
        self.assertEqual(middle.x - first.right, layout.pad)
        self.assertGreater(last.x - middle.right, layout.pad)

    def test_word_wrap_preserves_sql_constraints(self):
        layout = Layout({"kind": "erd"}, THEME, ASSETS)
        label = "customer_id  INTEGER NOT NULL FK"
        self.assertEqual(" ".join(layout.wrap(label)).split(), label.split())

    def test_scc_condensation_longest_path(self):
        edges = [edge(a, b) for a, b in ("ab", "bc", "ba", "cd", "ad")]
        self.assertEqual(graph_layers("abcd", edges), [["a", "b"], ["c"], ["d"]])

    def test_pure_cycle_has_forward_ranks_and_return_arrow(self):
        # Lexical order differs from the evidenced sequence a -> c -> b.
        nodes = [node(k) for k in "abc"]
        edges = [edge(a, b) for a, b in ("ac", "cb", "ba")]
        model = {"kind": "state-machine", "nodes": nodes, "edges": edges}
        layout = Layout(model, THEME, ASSETS)
        routes = [pts for pts, _, arrow in layout.run().lines if arrow]
        self.assertLess(layout.anchors["a"].right, layout.anchors["c"].x)
        self.assertLess(layout.anchors["c"].right, layout.anchors["b"].x)
        self.assertLess(routes[-1][-1][0], routes[-1][0][0])
        with self.assertRaisesRegex(ValueError, "cycle"):
            Layout(dict(model, kind="component-tree"), THEME, ASSETS).run()

    def test_neighbor_order_and_deployment_direction(self):
        edges = [edge("a", "d"), edge("b", "c")]
        self.assertEqual(graph_layers("abcd", edges), [["a", "b"], ["d", "c"]])
        infra = [
            node("cluster"),
            node("pod", "cluster"),
            node("ci"),
            node("runner", "ci"),
        ]
        layout = Layout(
            {
                "kind": "deployment",
                "nodes": infra,
                "edges": [edge("runner", "pod", "deploy")],
            },
            THEME,
            ASSETS,
        )
        layout.run()
        self.assertLess(layout.anchors["runner"].bottom, layout.anchors["cluster"].y)

    def test_direction_member_ports_and_routing(self):
        nodes = [node(k) for k in "abc"]
        for n in nodes:
            n["rows"] = [{"id": "pk", "label": "integer"}]
        edges = [
            dict(edge(a, b), src_port="pk", dst_port="pk")
            for a, b in ("ab", "bc", "ac")
        ]
        layout = Layout({"kind": "erd", "nodes": nodes, "edges": edges}, THEME, ASSETS)
        scene = layout.run()
        routed = [pts for pts, _, arrow in scene.lines if arrow]
        self.assertEqual(len(routed), 3)
        for (src, dst), pts in zip(("ab", "bc", "ac"), routed):
            self.assertLess(layout.anchors[src].cx, layout.anchors[dst].cx)
            for key, (x, y) in ((src, pts[0]), (dst, pts[-1])):
                port = layout.ports[key, "pk"]
                self.assertIn(x, (port.x, port.right))
                self.assertTrue(port.y < y < port.bottom)
            for a, b in zip(pts, pts[1:]):
                self.assertTrue(a[0] == b[0] or a[1] == b[1])
        detour = [bounds(a, b) for a, b in zip(routed[-1], routed[-1][1:])]
        self.assertFalse(any(r.touches(layout.anchors["b"]) for r in detour))

    def test_row_connection_bends_halfway_between_tables(self):
        nodes = [dict(node(k), rows=[{"id": "key", "label": "INTEGER"}]) for k in "ab"]
        layout = Layout({"kind": "erd", "nodes": nodes}, THEME, ASSETS)
        layout.node("a", 0, 0)
        layout.node("b", 370, 128)
        layout.route(dict(edge("a", "b", ""), src_port="key", dst_port="key"), True)
        pts, _, _ = layout.scene.lines[-1]
        start, end = pts[0], pts[-1]
        mid = (start[0] + end[0]) / 2
        self.assertEqual(list(pts), [start, (mid, start[1]), (mid, end[1]), end])

    def test_overlapping_member_rows_allow_a_straight_arrow(self):
        nodes = [dict(node(k), rows=[{"id": "key", "label": "INTEGER"}]) for k in "ab"]
        layout = Layout({"kind": "erd", "nodes": nodes}, THEME, ASSETS)
        layout.node("a", 0, 0)
        layout.node("b", 320, 20)
        layout.route(
            dict(edge("a", "b", "references"), src_port="key", dst_port="key"), True
        )
        pts, _, _ = layout.scene.lines[-1]
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[0][1], pts[1][1])
        for key, (_, y) in zip("ab", pts):
            row = layout.ports[key, "key"]
            self.assertLess(row.y + THEME["arrow_size"] / 2, y)
            self.assertLess(y, row.bottom - THEME["arrow_size"] / 2)

    def test_bypass_uses_both_gaps_and_clears_intervening_node(self):
        nodes = [dict(node(k), rows=[{"id": "key", "label": "INTEGER"}]) for k in "abc"]
        layout = Layout({"kind": "erd", "nodes": nodes}, THEME, ASSETS)
        for key, pos in zip("abc", [(0, 0), (320, 32), (620, 0)]):
            layout.node(key, *pos)
        layout.route(dict(edge("a", "c", ""), src_port="key", dst_port="key"), True)
        pts, _, _ = layout.scene.lines[-1]
        mid = layout.anchors["b"]
        self.assertEqual(pts[1][0], (pts[0][0] + mid.x) / 2)
        self.assertEqual(pts[-2][0], (pts[-1][0] + mid.right) / 2)
        for a, b in zip(pts, pts[1:]):
            self.assertFalse(bounds(a, b).touches(mid.expand(layout.track)))

    def test_container_uses_outline_externally_and_header_internally(self):
        nodes = [node("box"), node("box.child", "box"), node("outside")]
        for dst in ("outside", "box.child"):
            with self.subTest(dst=dst):
                layout = Layout(
                    {
                        "kind": "deployment",
                        "nodes": nodes,
                        "edges": [edge("box", dst, "")],
                    },
                    THEME,
                    ASSETS,
                )
                pts, _, _ = layout.run().lines[-1]
                box = (
                    layout.enclosures["box"]
                    if dst == "outside"
                    else layout.anchors["box"]
                )
                self.assertEqual(pts[0][1], box.bottom)
                self.assertEqual(pts[-1][1], layout.anchors[dst].y)
                self.assertEqual(len(pts), 2)

    def test_impossible_graph_identifies_split(self):
        nodes = [node(k) for k in "abcdef"]
        edges = [edge(a, b) for a in "abc" for b in "def"]
        with self.assertRaisesRegex(ValueError, r"split diagram.*[abc] -> [def]"):
            Layout(
                {"kind": "data-flow", "nodes": nodes, "edges": edges}, THEME, ASSETS
            ).run()

    def test_nested_deployment_and_shared_tree(self):
        nodes = [node("cluster"), node("pod", "cluster"), node("worker", "pod")]
        nested = Layout(
            {"kind": "deployment", "nodes": nodes, "edges": []}, THEME, ASSETS
        )
        frames = [box for box, style in nested.run().frames if style == "group"]
        self.assertEqual(len(frames), 2)
        worker = nested.anchors["worker"]
        for frame in frames:
            self.assertTrue(frame.x < worker.x < worker.right < frame.right)
            self.assertTrue(frame.y < worker.y < worker.bottom < frame.bottom)
        nodes = [node(k) for k in "abcd"]
        edges = [edge(a, b) for a, b in ("ab", "ac", "bd", "cd")]
        tree = Layout(
            {"kind": "component-tree", "nodes": nodes, "edges": edges}, THEME, ASSETS
        )
        self.assertEqual(len(tree.run().boxes), 4)
        for e in edges:
            self.assertLess(tree.anchors[e["src"]].cy, tree.anchors[e["dst"]].cy)

    def test_sequence_self_call_and_reversed_reply(self):
        model = {
            "kind": "sequence",
            "nodes": [node(k) for k in "ab"],
            "edges": [edge("a", "a", "재시도"), edge("b", "a", "응답")],
        }
        scene = Layout(model, THEME, ASSETS).run()
        loop, reply = [pts for pts, _, arrow in scene.lines if arrow]
        self.assertEqual(len(loop), 4)
        self.assertEqual(loop[0][0], loop[-1][0])
        self.assertLess(loop[-1][1], reply[0][1])
        self.assertLess(reply[-1][0], reply[0][0])
        self.assertEqual(sum(style == "guide" for _, style, _ in scene.lines), 2)

    def test_overlapping_timing_intervals_get_separate_rows(self):
        model = {
            "kind": "timing",
            "lanes": [
                {
                    "id": "handler",
                    "label": "처리",
                    "relative": True,
                    "events": [
                        {"id": "send", "label": "send", "start_ms": 0, "end_ms": 8},
                        {"id": "wait", "label": "wait", "start_ms": 0, "end_ms": 4},
                    ],
                }
            ],
        }
        scene = Layout(model, THEME, ASSETS).run()
        short, long = [r for r, key in scene.boxes if key == "accent"]
        self.assertEqual(long.w, short.w * 2)
        self.assertEqual(long.x, short.x)
        self.assertFalse(short.touches(long))
        self.assertIn("(relative)", [line[0] for line in scene.labels])

    def test_svg_and_png_are_reproducible(self):
        m = {
            "kind": "data-flow",
            "nodes": [node("한글 & XML"), node("sink")],
            "edges": [edge("한글 & XML", "sink")],
        }
        with tempfile.TemporaryDirectory() as tmp:
            svg, png = [Path(tmp) / ("one." + suffix) for suffix in ("svg", "png")]
            width, height, drawing_height = render_diagram(m, svg, png)
            first = svg.read_bytes(), png.read_bytes()
            root = ET.fromstring(first[0])
            self.assertEqual((width, height), (int(root.get("width")), int(root.get("height"))))
            self.assertEqual(height - drawing_height, THEME["line_height"] + 2 * THEME["padding"])
            with Image.open(png) as img:
                self.assertEqual(img.format, "PNG")
                self.assertGreater(img.width, img.height)
            self.assertIn(b"data:font/ttf;base64,", first[0])
            self.assertIn("한글 & XML", list(ET.fromstring(first[0]).itertext()))
            render_diagram(m, svg, png)
            self.assertEqual(first, (svg.read_bytes(), png.read_bytes()))
