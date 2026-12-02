"""Audit annotated content regions before mapping a cue onto multiple screens."""
import argparse
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

SCHEMA = "facade-safe-frame/v1"
REPORT = "facade-safe-frame-report/v1"
MAX_FILE = 512 * 1024
MAX_DIM = 32768
MAX_PROJECTIONS = 6000
ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z", re.ASCII)
KINDS = {"text", "critical", "decorative"}
Q = Fraction


class InputError(Exception):
    """Invalid layout, separate from a valid layout with visual findings."""


@dataclass(frozen=True)
class Rect:
    left: Fraction
    top: Fraction
    right: Fraction
    bottom: Fraction

    @property
    def area(self):
        return (self.right - self.left) * (self.bottom - self.top)

    def intersect(self, other):
        left, top = max(self.left, other.left), max(self.top, other.top)
        right, bottom = min(self.right, other.right), min(self.bottom, other.bottom)
        return Rect(left, top, right, bottom) if left < right and top < bottom else None

    def transform(self, scale, x_offset, y_offset):
        return Rect(self.left * scale + x_offset, self.top * scale + y_offset,
                    self.right * scale + x_offset, self.bottom * scale + y_offset)

    def exact(self):
        return [str(v) for v in (self.left, self.top, self.right, self.bottom)]


@dataclass(frozen=True)
class Region:
    id: str
    kind: str
    rect: Rect


@dataclass(frozen=True)
class Cue:
    id: str
    width: int
    height: int
    regions: tuple


@dataclass(frozen=True)
class Screen:
    id: str
    width: int
    height: int
    mode: str
    position: tuple
    safe_rect: Rect
    occlusions: tuple


def fields(obj, expected, context):
    if not isinstance(obj, dict) or set(obj) != set(expected):
        raise InputError(f"{context}: unexpected or missing keys")


def array(obj, minimum, maximum, context):
    if not isinstance(obj, list) or not minimum <= len(obj) <= maximum:
        raise InputError(f"{context}: expected an array of {minimum} to {maximum} entries")
    return obj


def values(obj, length, minimum, maximum, context):
    result = array(obj, length, length, context)
    if any(type(item) is not int or not minimum <= item <= maximum for item in result):
        raise InputError(f"{context}: expected integers between {minimum} and {maximum}")
    return result


def identifier(obj, context):
    if not isinstance(obj, str) or not ID.fullmatch(obj):
        raise InputError(f"{context}: expected a lowercase ASCII identifier")
    return obj


def dimensions(obj, context):
    return values(obj, 2, 1, MAX_DIM, context)


def contained_rect(spec, width, height, context):
    x, y, w, h = values(spec, 4, 0, MAX_DIM, context)
    if not w or not h or x + w > width or y + h > height:
        raise InputError(f"{context}: rectangle must have positive area inside its canvas")
    return Rect(Q(x), Q(y), Q(x + w), Q(y + h))


def unique(items, context):
    ids = [item.id for item in items]
    if len(set(ids)) != len(ids):
        raise InputError(f"{context}: duplicate identifier")
    return tuple(items)


def screen(obj):
    fields(obj, ("id", "size_px", "mode", "object_position_bp", "safe_margin_px", "occlusions"), "screen")
    name = identifier(obj["id"], "screen")
    width, height = dimensions(obj["size_px"], name)
    mode = obj["mode"]
    if mode not in ("contain", "cover"):
        raise InputError(f"{name}: mode must be contain or cover")
    pos_x, pos_y = values(obj["object_position_bp"], 2, 0, 10000, name)
    top, right, bottom, left = values(obj["safe_margin_px"], 4, 0, MAX_DIM, name)
    if left + right >= width or top + bottom >= height:
        raise InputError(f"{name}: safe margins leave no content area")
    safe = Rect(Q(left), Q(top), Q(width - right), Q(height - bottom))
    masks = []
    for mask in array(obj["occlusions"], 0, 32, name):
        fields(mask, ("id", "rect_px"), "occlusion")
        mask_id = identifier(mask["id"], "occlusion")
        masks.append(Region(mask_id, "occlusion", contained_rect(mask["rect_px"], width, height, mask_id)))
    return Screen(name, width, height, mode, (Q(pos_x, 10000), Q(pos_y, 10000)), safe, unique(masks, name))


def cue(obj):
    fields(obj, ("id", "size_px", "regions"), "cue")
    name = identifier(obj["id"], "cue")
    width, height = dimensions(obj["size_px"], name)
    regions = []
    for item in array(obj["regions"], 1, 128, name):
        fields(item, ("id", "kind", "rect_px"), "region")
        region_id = identifier(item["id"], "region")
        kind = item["kind"]
        if not isinstance(kind, str) or kind not in KINDS:
            raise InputError(f"{region_id}: kind must be text, critical or decorative")
        regions.append(Region(region_id, kind, contained_rect(item["rect_px"], width, height, region_id)))
    return Cue(name, width, height, unique(regions, name))


def reject_duplicates(pairs):
    output = {}
    for key, val in pairs:
        if key in output:
            raise InputError("duplicate JSON key")
        output[key] = val
    return output


def bad_number(_):
    raise InputError("non-finite JSON number")


def decode(raw):
    if len(raw) > MAX_FILE:
        raise InputError("layout exceeds 512 KiB")
    try:
        doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=reject_duplicates, parse_constant=bad_number)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise InputError("expected valid UTF-8 JSON") from exc
    fields(doc, ("schema", "screens", "cues"), "layout")
    if doc["schema"] != SCHEMA:
        raise InputError("unsupported layout schema")
    screens = unique([screen(item) for item in array(doc["screens"], 1, 24, "screens")], "screens")
    cues = unique([cue(item) for item in array(doc["cues"], 1, 32, "cues")], "cues")
    if len(screens) * sum(len(item.regions) for item in cues) > MAX_PROJECTIONS:
        raise InputError("layout exceeds 6000 region-screen projections")
    return screens, cues


def area(rect):
    return rect.area if rect is not None else Q(0)


def union_area(rects):
    """Exact union area of overlapping rectangular masks via vertical slabs."""
    xs = sorted({x for r in rects for x in (r.left, r.right)})
    total = Q(0)
    for left, right in zip(xs, xs[1:]):
        intervals = sorted((r.top, r.bottom) for r in rects if r.left < right and left < r.right)
        if not intervals:
            continue
        start, end = intervals[0]
        covered = Q(0)
        for lo, hi in intervals[1:]:
            if lo > end:
                covered += end - start
                start, end = lo, hi
            else:
                end = max(end, hi)
        total += (right - left) * (covered + end - start)
    return total


def missing_edges(inner, outer):
    tests = (("left", inner.left < outer.left), ("top", inner.top < outer.top),
             ("right", inner.right > outer.right), ("bottom", inner.bottom > outer.bottom))
    return [edge for edge, clipped in tests if clipped]


def measure_region(region, scale, x, y, screen_spec, viewport):
    mapped = region.rect.transform(scale, x, y)
    visible = mapped.intersect(viewport)
    safe = mapped.intersect(screen_spec.safe_rect)
    covered = []
    covered_safe = []
    hits = []
    if visible is not None:
        for mask in screen_spec.occlusions:
            hit = visible.intersect(mask.rect)
            if hit is not None:
                covered.append(hit)
                hits.append({"occlusion": mask.id, "intersection_px": hit.exact()})
                inside_safe = hit.intersect(screen_spec.safe_rect)
                if inside_safe is not None:
                    covered_safe.append(inside_safe)

    crop_edges = missing_edges(mapped, viewport)
    margin_edges = missing_edges(visible, screen_spec.safe_rect) if visible is not None else []
    findings = []
    if crop_edges:
        findings.append("cropped")
    if margin_edges:
        findings.append("outside_safe_margin")
    if hits:
        findings.append("occluded")
    severity = "pass" if not findings else "warning" if region.kind == "decorative" else "blocker"
    usable_area = area(safe) - union_area(covered_safe)
    return {"region": region.id, "kind": region.kind, "severity": severity, "findings": findings,
            "source_px": region.rect.exact(), "mapped_px": mapped.exact(),
            "in_view_px": visible.exact() if visible is not None else None,
            "safe_intersection_px": safe.exact() if safe is not None else None,
            "crop_edges": crop_edges, "margin_edges": margin_edges,
            "occlusions": hits, "occluded_area_px2": str(union_area(covered)),
            "view_fraction": str(area(visible) / mapped.area),
            "usable_safe_fraction": str(usable_area / mapped.area)}


def project(cue_spec, screen_spec):
    viewport = Rect(Q(0), Q(0), Q(screen_spec.width), Q(screen_spec.height))
    source = Rect(Q(0), Q(0), Q(cue_spec.width), Q(cue_spec.height))
    scale_x = Q(screen_spec.width, cue_spec.width)
    scale_y = Q(screen_spec.height, cue_spec.height)
    scale = min(scale_x, scale_y) if screen_spec.mode == "contain" else max(scale_x, scale_y)
    x = (screen_spec.width - cue_spec.width * scale) * screen_spec.position[0]
    y = (screen_spec.height - cue_spec.height * scale) * screen_spec.position[1]
    display = source.transform(scale, x, y)
    visible_canvas = display.intersect(viewport)
    return {"cue": cue_spec.id, "screen": screen_spec.id, "mode": screen_spec.mode, "scale": str(scale),
            "offset_px": [str(x), str(y)], "screen_px": viewport.exact(),
            "mapped_canvas_px": display.exact(), "safe_screen_px": screen_spec.safe_rect.exact(),
            "visible_source_px": visible_canvas.transform(1 / scale, -x / scale, -y / scale).exact(),
            "regions": [measure_region(item, scale, x, y, screen_spec, viewport) for item in cue_spec.regions]}


def analyze(raw):
    screens, cues = decode(raw)
    frames = [project(cue_spec, screen_spec) for cue_spec in cues for screen_spec in screens]
    tally = Counter(row["severity"] for frame in frames for row in frame["regions"])
    return {"schema": REPORT, "layout_sha256": sha256(raw).hexdigest(),
            "status": "blocked" if tally["blocker"] else "warnings" if tally["warning"] else "pass",
            "counts": {key: tally[key] for key in ("pass", "blocker", "warning")},
            "frames": frames}


def read(path):
    if not path.is_file() or path.is_symlink():
        raise InputError("layout must be a regular non-symlink file")
    with path.open("rb") as stream:
        return stream.read(MAX_FILE + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="evaluate every declared cue/screen pair")
    check.add_argument("layout", type=Path)
    check.add_argument("--strict", action="store_true", help="also fail on decorative warnings")
    args = parser.parse_args(argv)
    try:
        result = analyze(read(args.layout))
    except InputError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError:
        print("could not read the layout file", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 3 if result["counts"]["blocker"] or (args.strict and result["counts"]["warning"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
