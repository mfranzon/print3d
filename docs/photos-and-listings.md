# Photos and shop listings

## From a photo

![From a museum photo of a wooden peg to a sliced, printable model, in eight steps](workflow.gif)

*[Full-resolution video](workflow.mp4) · [stills](workflow/).*

Photograph the object square-on, from a distance, next to something of known
size: a bank card, a coin, an A4 sheet, a ruler. print3d turns the photo into
measurements you can trace back, and checks that the model looks like it.

```bash
print3d grid knob.jpg --crop 120,340,260,420     # read exact pixels off a zoomed crop
print3d measure knob scale front knob.jpg --ref card --points 131,352,559,352
print3d measure knob dim diameter --view front --points 610,400,790,400
print3d measure knob dim bore --mm 6 --source user
print3d measure knob outline front --points 610,300,790,300,790,520,610,520
print3d make "knob"                               # the model reads params["dims"]
```

Each dimension in `jobs/<slug>/spec.json` records where it came from (measured,
given by you, or assumed with a reason) and, when measured, the pixels, the
reference and a tolerance. Whatever no photo shows is listed as an unknown.

Every outlined view adds a **likeness** check to the run. The STL is projected
along that view, scaled to the photo, and laid over it. If the shape or size is
wrong, or the part is turned or mirrored, the run fails just as it does for an
overhang. `jobs/<slug>/likeness/<view>.png` shows the difference: red is in the
photo but missing from the model, blue is in the model but not in the photo.

Most photos are taken at an angle. `measure rectify` takes the four corners of a
flat face of known size (the object's own top, a card it lies on) and warps the
photo so that face is seen square-on; every later point for that view is read off
the rectified image. When a corner hides behind something, `print3d meet` finds
it where its two edges cross.

The full workflow is in [`skills/print3d/references/from-photo.md`](../skills/print3d/references/from-photo.md).

## Benchmark: a clothes peg from a museum photo

A wooden dolly peg from the Auckland Museum collection, photographed square-on
beside a centimetre ruler. The scale comes from the ruler (6 to 20 cm, 140 mm
across 905 px), never from the peg, and the result is scored against the
museum's catalogue record:

| | from the photo | catalogue |
| --- | --- | --- |
| length | 114.9 ± 1.2 mm | 115 mm |
| diameter, widest (across the spring) | 18.7 ± 0.7 mm | 20 mm |
| slot | 49% of the length | "approximately half way" |

The catalogue rounds to 5 mm, so both readings land inside it; the diameter's
1.3 mm gap is about what that rounding allows, not a measurement to trust to a
tenth. The knob, neck, body and slot are measured too; the catalogue has nothing
to score them against.

The peg built from those numbers (`examples/dolly_peg.py`) covers the photo's
outline at 90%, after the likeness check levels the photo by 1.5 degrees, and
slices clean: 575 layers, 49 minutes, 7.2 g. It prints standing on its knob, and
the run says so: a 115 mm part on a 14.5 mm foot is slender, so add a brim in
Studio. What the photo cannot give is recorded as such: the spring is steel wire
and is not printed, and the end chamfers are assumed.

Replay it with `pytest tests/test_peg_benchmark.py`; the end-to-end Blender and
Studio run is in `tests/test_studio_it.py`. Rebuild the media with
`scripts/workflow_media.py`.

Photo: "Peg, clothes (AM 1999.92.3-1)", Collection of Auckland Museum Tāmaki
Paenga Hira, 1999.92.3,
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), via
[Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Peg,_clothes_(AM_1999.92.3-1).jpg).

## From a shop listing

![From a shelf bracket's listing to a sliced, printable model, in eight steps](listing.gif)

*A shelf bracket from its stated sizes: quote them, scale the photo from one,
measure the rest back, model, check the match, slice.
[Full-resolution video](listing.mp4) · [stills](listing/). Photo:
Fructibus, CC0.*

You usually don't have the thing you are about to buy, so there is no photo of it
next to a bank card. The shop listing stands in: its stated sizes are the
evidence, and one of them scales its product photos.

```bash
print3d measure hook listing https://shop.example/hook --price 4.99 --currency EUR
print3d measure hook dim length --mm 120 --source listing --quote "Dimensions: 120 x 45 x 30 mm"
print3d measure hook scale side hook-side.jpg --ref dim:length --points 52,410,1490,402
print3d measure hook dim length_measured --view side --points ...   # measure a second listed size back
```

A listed dimension needs its `--quote`, the listing's own words, and carries the
listing's rounding (`--tolerance 5` for a size given in cm) into everything
measured off a photo it scaled. Measuring a second listed size back off the photo
catches a photo in perspective, a different variant, or the box's size quoted as
the product's. The run reports the listing's price beside the print's grams and
time. The workflow is in [`skills/print3d/references/from-listing.md`](../skills/print3d/references/from-listing.md).

## Benchmark: a shelf bracket from its stated sizes

A heavy-duty shelf bracket, photographed lying on its side, with its sizes stated
the way a listing states them: "20 x 12 cm. Width: 2 cm. Thickness: 4 mm". The
long leg scales the photo; the other three are measured back and scored against
what was stated:

| | stated | from the photo |
| --- | --- | --- |
| short leg | 12 cm (115 to 125 mm) | 126.9 ± 4.2 mm |
| width (across the strut, same bar) | 2 cm | 21.6 ± 1.2 mm |
| thickness | 4 mm | 3.4 ± 0.7 mm |

All three agree within the stated rounding plus the photo's tolerance. The short
leg is the interesting one: the listing rounds it to the centimetre, and the photo
pins it tighter, so the model uses the photo's 127 mm. A 120 mm leg would have
missed the photo by 7 mm. The screw holes (29 mm from the corner on both legs) and
the strut are measured too; the bore is assumed, since the photo sees the holes
edge-on.

`examples/shelf_bracket.py` prints it lying on its side with teardrop screw
holes, covers the photo's outline at 89%, and slices clean: 100 layers, 40
minutes, 25.6 g. The legs stand 20 mm off the table, so their sides show in
perspective; every point is read on the top plane, and 89% is about what that
allows. Steel at 4 mm carries a shelf and PLA at 4 mm will not, so the run records
it as an unknown rather than pretending the replica is a drop-in.

Replay it with `pytest tests/test_bracket_benchmark.py`; rebuild the media with
`scripts/listing_media.py`. Photo: Fructibus,
[CC0](https://commons.wikimedia.org/wiki/File:Gray_metallic_shelf_bracket_-_20_x_12_cm_-_F.jpg).
