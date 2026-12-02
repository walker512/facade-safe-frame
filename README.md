# Facade Safe Frame

A preflight tool for one composition presented across screens of different
shapes. It maps every annotated region onto every target screen, then reports
cropping, unsafe margins, and positive-area intersections with explicit
occlusions. It runs locally; it never touches a screen, show controller,
camera, or real site.

## Quick start

Python 3.10+, standard library only.

```sh
python facade_safe_frame.py check demo.json
python facade_safe_frame.py check demo.json --strict
python -m unittest -v
```

The synthetic demo deliberately blocks. The title fits on the wide
`west-wall`, but touches two overlapping occlusions on `east-wall`. The
same square screen also crops part of a credit and all of the decorative
confetti. A separate regression repositions the three regions and requires
all six projections to pass. A same-ratio check cannot detect either safe
margin or occlusion, and a same-size count cannot distinguish a fixed layout
from a broken one.

## Layout

- Each cue has a source size in pixels and manually annotated regions.
  A region is `text`, `critical`, or `decorative`.
- Each screen has a size in pixels, `contain` (whole image) or `cover`
  (fill the target and crop overflow), a horizontal/vertical object
  position, safe margins, and named rectangular occlusions.
- All input rectangles are `[x, y, width, height]`, with origin at the
  top-left; region rectangles belong to the cue and occlusions belong to
  a screen. Safe margin order is `[top, right, bottom, left]`.
- `object_position_bp` is a pair of integers from 0 to 10,000. 0 aligns
  against the left/top, 5,000 is center, and 10,000 aligns against the
  right/bottom. It applies to the remaining space (negative on a covered
  axis), as in an ordinary percentage anchor.

The JSON report includes the source-layout SHA-256, exact scale/mapping
for all cue/screen pairs, visible source crop, projected region, edges
outside viewport and margins, and per-occlusion intersections. Output
rectangles are `[left, top, right, bottom]`, with exact rational strings
(e.g., `"313/3"`) in pixels. `view_fraction` is the proportion inside
the screen; `usable_safe_fraction` is the proportion inside safe margins
and not occluded; both divide by projected region area. Mask overlaps
count once. A zero-area contact with a mask is not coverage, and touching
the safe edge is allowed.

| Exit | Meaning |
| --- | --- |
| 0 | No blockers (`--strict` additionally requires no warnings). |
| 2 | Invalid, unsupported, or unavailable layout. |
| 3 | Text or critical content was cropped, outside a margin, or occluded; under `--strict`, a warning also blocks. |

Missing annotations, fonts, animation, controller rounding, color, brightness,
and 3D viewing angle are not validated. A geometric pass covers only supplied
regions and masks, not legibility or on-site safety. Limits: 512 KiB of JSON,
dimensions through 32,768 px, up to 24 screens, 32 masks per screen, 32 cues,
128 regions per cue, and 6,000 projections. No third-party software or media
is bundled. Use local, authorized layouts and do not share sensitive site
geometry. MIT · walker512
