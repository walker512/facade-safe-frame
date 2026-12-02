import copy
from hashlib import sha256
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import facade_safe_frame as frame

HERE = Path(__file__).resolve().parent
DEMO = HERE / "demo.json"
COMMAND = [sys.executable, str(HERE / "facade_safe_frame.py"), "check"]


def minimal(mode="cover", screen=(10, 10), source=(20, 10)):
    return {"schema": frame.SCHEMA,
            "screens": [{"id": "west-wall", "size_px": list(screen), "mode": mode,
                         "object_position_bp": [5000, 5000], "safe_margin_px": [0, 0, 0, 0], "occlusions": []}],
            "cues": [{"id": "welcome", "size_px": list(source), "regions": [
                {"id": "tag", "kind": "text", "rect_px": [0, 2, 2, 4]}]}]}


def inspect(doc):
    return frame.analyze(json.dumps(doc).encode())


class LayoutTests(unittest.TestCase):
    def test_demo_matches_evidence_and_cli_exit(self):
        raw = DEMO.read_bytes()
        result = subprocess.run([*COMMAND, str(DEMO)], capture_output=True)
        self.assertEqual(result.returncode, 3, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["layout_sha256"], sha256(raw).hexdigest())
        self.assertEqual(actual["counts"], {"pass": 2, "blocker": 3, "warning": 1})
        west, east = actual["frames"]
        self.assertEqual(west["regions"][0]["severity"], "pass")
        self.assertEqual(east["regions"][0]["findings"], ["occluded"])
        self.assertEqual(east["visible_source_px"], ["420", "0", "1500", "1080"])

    def test_repositioned_regions_pass_on_both_screens(self):
        doc = json.loads(DEMO.read_bytes())
        for region, rect in zip(doc["cues"][0]["regions"],
                                ([590, 310, 500, 210], [550, 160, 370, 110], [960, 650, 260, 220])):
            region["rect_px"] = rect
        updated = inspect(doc)
        self.assertEqual(updated["status"], "pass")
        self.assertEqual(updated["counts"], {"pass": 6, "blocker": 0, "warning": 0})

    def test_cover_anchor_is_geometry_not_just_aspect_ratio(self):
        doc = minimal()
        middle = inspect(doc)["frames"][0]
        self.assertEqual(middle["offset_px"], ["-5", "0"])
        self.assertEqual(middle["visible_source_px"], ["5", "0", "15", "10"])
        self.assertEqual(middle["regions"][0]["crop_edges"], ["left"])
        self.assertEqual(middle["regions"][0]["view_fraction"], "0")
        doc["screens"][0]["object_position_bp"] = [0, 5000]
        left = inspect(doc)
        self.assertEqual(left["status"], "pass")
        self.assertEqual(left["frames"][0]["visible_source_px"], ["0", "0", "10", "10"])
        doc["screens"][0]["object_position_bp"] = [10000, 5000]
        right = inspect(doc)["frames"][0]
        self.assertEqual(right["visible_source_px"], ["10", "0", "20", "10"])

    def test_contain_uses_exact_fractional_vertical_alignment(self):
        doc = minimal("contain", (10, 10), (18, 7))
        doc["screens"][0]["object_position_bp"] = [5000, 2500]
        info = inspect(doc)["frames"][0]
        self.assertEqual(info["offset_px"], ["0", "55/36"])
        self.assertEqual(info["scale"], "5/9")
        self.assertEqual(info["visible_source_px"], ["0", "0", "18", "7"])
        self.assertEqual(info["regions"][0]["view_fraction"], "1")

    def test_cover_vertical_anchor(self):
        doc = minimal("cover", (10, 10), (10, 20))
        doc["screens"][0]["object_position_bp"] = [5000, 2500]
        info = inspect(doc)["frames"][0]
        self.assertEqual(info["offset_px"], ["0", "-5/2"])
        self.assertIn("top", info["regions"][0]["crop_edges"])
        self.assertEqual(info["regions"][0]["view_fraction"], "7/8")

    def test_occlusion_union_counts_overlap_only_once(self):
        doc = minimal("contain", (20, 10), (20, 10))
        doc["cues"][0]["regions"][0]["rect_px"] = [0, 0, 10, 10]
        doc["screens"][0]["occlusions"] = [
            {"id": "a", "rect_px": [1, 1, 4, 4]},
            {"id": "b", "rect_px": [3, 2, 4, 4]},
        ]
        item = inspect(doc)["frames"][0]["regions"][0]
        self.assertEqual(item["severity"], "blocker")
        self.assertEqual(item["occluded_area_px2"], "26")
        self.assertEqual(item["usable_safe_fraction"], "37/50")
        self.assertEqual([h["occlusion"] for h in item["occlusions"]], ["a", "b"])

    def test_touching_is_not_overlap_and_edges_are_inclusive(self):
        doc = minimal("contain", (20, 10), (20, 10))
        doc["cues"][0]["regions"][0]["rect_px"] = [2, 2, 3, 5]
        doc["screens"][0]["safe_margin_px"] = [2, 0, 3, 2]
        doc["screens"][0]["occlusions"] = [{"id": "touch", "rect_px": [5, 0, 1, 10]}]
        self.assertEqual(inspect(doc)["status"], "pass")
        doc["screens"][0]["safe_margin_px"] = [3, 0, 3, 2]
        region = inspect(doc)["frames"][0]["regions"][0]
        self.assertEqual(region["findings"], ["outside_safe_margin"])
        self.assertEqual(region["usable_safe_fraction"], "4/5")

    def test_decorative_warnings_and_switch(self):
        doc = minimal()
        doc["cues"][0]["regions"][0]["kind"] = "decorative"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            for opts, expected in [((), 0), (("--strict",), 3)]:
                child = subprocess.run([*COMMAND, str(path), *opts], capture_output=True)
                self.assertEqual(child.returncode, expected, child.stderr)
                self.assertEqual(json.loads(child.stdout)["status"], "warnings")

    def test_malformed_values_fail_closed(self):
        baseline = minimal()
        for key, value in (("size_px", [True, 10]), ("mode", "stretch"),
                           ("object_position_bp", [10001, 2500]), ("safe_margin_px", [5, 0, 5, 0]),
                           ("occlusions", [{"id": "o", "rect_px": [10, 0, 1, 1]}])):
            changed = copy.deepcopy(baseline)
            changed["screens"][0][key] = value
            with self.subTest(key=key), self.assertRaises(frame.InputError):
                inspect(changed)
        for raw in (b'{"schema":"first","schema":"last"}', b'{"cues":NaN}', b'x' * (frame.MAX_FILE + 1)):
            with self.assertRaises(frame.InputError):
                frame.analyze(raw)

    def test_reports_all_cue_screen_pairs_and_rejects_duplicate_ids(self):
        doc = minimal()
        second_cue = copy.deepcopy(doc["cues"][0])
        second_cue["id"] = "farewell"
        doc["cues"].append(second_cue)
        east = copy.deepcopy(doc["screens"][0])
        east["id"] = "east-wall"
        doc["screens"].append(east)
        self.assertEqual([(f["cue"], f["screen"]) for f in inspect(doc)["frames"]],
                         [("welcome", "west-wall"), ("welcome", "east-wall"),
                          ("farewell", "west-wall"), ("farewell", "east-wall")])
        east["id"] = "west-wall"
        with self.assertRaisesRegex(frame.InputError, "duplicate"):
            inspect(doc)

    def test_projection_work_cap(self):
        doc = minimal()
        doc["screens"] = [dict(doc["screens"][0], id=f"s{i}") for i in range(24)]
        cue = doc["cues"][0]
        cue["regions"] = [dict(cue["regions"][0], id=f"r{i}") for i in range(84)]
        doc["cues"] = [dict(cue, id=f"cue{i}") for i in range(3)]
        with self.assertRaisesRegex(frame.InputError, "6000"):
            inspect(doc)

    def test_union_property_on_integer_rectangles(self):
        # Independent brute grid oracle for deterministic small inputs.
        rng = random.Random(321)
        for _ in range(100):
            rects, unit_cells = [], set()
            for _ in range(rng.randrange(8)):
                x, y, w, h = (rng.randrange(5) + 1 for _ in range(4))
                rects.append(frame.Rect(frame.Q(x), frame.Q(y), frame.Q(x + w), frame.Q(y + h)))
                unit_cells.update((i, j) for i in range(x, x + w) for j in range(y, y + h))
            self.assertEqual(frame.union_area(rects), len(unit_cells))


if __name__ == "__main__":
    unittest.main()
