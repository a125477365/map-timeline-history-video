# Map-and-Timeline History Video

A silent showcase of a region's history over a long span: a map of the region on top, a timeline along the bottom, no narration. The map shows who held which territory in each year; the timeline shows which powers were alive, when each was founded and when it fell. The viewer watches territory change colour and the timeline slide, and reads a short introduction at each key year.

## The format

- Horizontal 16:9, 1920x1080, 24fps, silent — no narration, no voiceover.
- Top: the map of the region. Bottom: the timeline. The two use the same colours for the same state, so a colour means the same power in both places.
- The map is a real terrain base (not a stylised drawing) filling the whole frame; territories are drawn by code from real geography, following real physical features (rivers, mountain ranges, walls) as boundaries.
- A state too small to read at full-frame scale gets a zoomed explanation, then the view returns to the full map.
- Build a short trial first (one dense period, roughly 80-90 seconds) and show it to the user before the full video.

## The map

- Draw territories from the merged, audited territory dataset only — never from a pre-audit or superseded copy.
- A region with no state covering it stays blank (bare terrain, no fill). Never invent territory.
- Key states are filled with their colour. Non-key states get no fill — name only, in the smallest label tier.
- Territory fills are semi-opaque so the terrain shows through; highlighted states are full saturation with a bright border, all others dimmed — dimmed hard enough that the highlighted state jumps out at a glance (dimming that is barely visible is not dimming).
- The terrain base is slightly darkened so map text stays readable.
- The map is driven by year: at every territorial change year in the data (not only key years) the map updates, with a short smooth transition (border fade / crossfade, about half a second), never a hard jump. In a stretch with no change year the map holds that year's state and does not move on its own.
- Territory polygons must not overlap — they must share a border, not cover each other. Where they overlap, the later-drawn state covers the earlier one, and the border line is drawn on top of another state's fill, reading as a stray line inside one country. No colour change fixes this. (Root causes to check: a region tile assigned wholesale to a later state while a smaller state's own polygon still sits inside that tile; a polygon that extends into a neighbour after an audit correction.) Fix the data (carve the smaller state out of the tile, or trim the polygon) or the draw order.
- A non-key state gets no fill and no border — name only, with the bare terrain showing through. Do not draw a border for a non-key state: in a crowded area dozens of small states' borders merge into solid patches that read as filled territory, and a border drawn on a key state's fill reads as a stray line inside that key state.
- Borders are thin and light; labels only where they fit, never overlapping; in crowded areas, label the large states first.
- Check fronts and borders against a reference for every segment; do not draw a straight line where the real line bends. Clip every front line and arrow to the landmass it describes — keep fronts and arrows out of neighbouring countries and out of the sea.
- When the user points out one map error, self-check every analogous case across the whole film to the same standard before reporting the fix.

### Map labels

- A state's name sits at the centre of its territory (the pole of inaccessibility — the centre of the largest inscribed circle), at a size that fits INSIDE the shape (not just inside its bounding box), and at most roughly three-quarters of the shape's width and about half its height, so a label never dominates its state.
- Three label sizes: the state named in the current introduction gets the largest; key states get medium; non-key states get the smallest.
- A state too small to fit even the smallest label inside gets its name OUTSIDE, joined to the state by a thin leader line to the nearest free spot.
- A map-only state whose fill is a pale wash may be invisible at preview resolution — its name is then the only thing marking its territory, so give it a label even when its fill cannot be seen. A state with no visible fill and no label is indistinguishable from bare land.
- A label appears on the frame whose interpolated year first reaches the state's founding year; the displayed year may therefore lag the founding year by up to about one year. This is inherent to interpolated rendering, not a missing label — check the next frame before reporting it.
- Labels never overlap. Leader lines never cross another label or the fixed overlays (ruler panel, event text, title, current-year label).
- A map label must sit INSIDE its own state's filled territory, never on a neighbour's fill. Verify an in-state label's anchor against the actually-rendered fill (after draw order), not only against its own polygon — an anchor can be inside its own polygon yet covered by a neighbour drawn later when polygons overlap.
- Leader-line label placement must verify the label does not sit on a neighbouring state's fill — unless a documented exception permits it (recorded in the engine source, with the reason). Checking only that it does not overlap placed names, that it avoids fixed zones, and that the leader line does not cross text is NOT enough — most misplaced labels are leader-line labels for small states, so check those first and hardest.
- Non-highlighted labels are dimmed so a name cannot pull the eye away from the highlighted state. Dimming covers the name as well as the fill — a bright name on a dimmed state still pulls the eye.
- A state's name is placed at the centre of its territory; if the territory is too small for the name, use a leader line to place the name outside — never squeeze it into a neighbour's territory.
- The residual sweep checks every label anchor for every state and every year (see Data and verification); spot checks alone are not enough.

## The timeline

- The timeline is one long strip sliding under a fixed triangle. The triangle never moves (it sits at the centre of the frame); the strip slides underneath it, and the current year is always aligned to the triangle.
- The scale is dynamic: the strip is divided into segments by the key years, and each segment's pixel length is set by its year span and event density — a long span with few events is compressed, a short span with many events is expanded — so that several key events are always visible in one screen width. Within a segment the scale is linear; across segments it is piecewise linear (year to strip pixel is a cumulative sum over segments). Each segment keeps its base duration regardless of scale, and the triangle stays fixed at the centre — only the strip's scale changes with span and density, never the pacing. (A segment's duration is extended only when it introduces multiple states; see Pacing and duration.)
- Each segment's pixel length is clamped between a minimum and a maximum (a long span is capped, a short span is floored), and no segment is shorter than a hard floor of 20 pixels. The floor matters: a segment shorter than the gap between two ticks would put two ticks on different scales and make the scale ambiguous to the viewer.
- The timeline spans the full width of the frame, edge to edge. Sliding left, the strip exits at the left edge and new strip enters at the right edge.
- Only key states get bands. Non-key states do not enter the timeline; they appear on the map only.
- No lane lines, no reserved empty lanes. However many key states are alive at a moment, that many bands fill the whole timeline height with zero gaps. When a state is founded or falls, the bands re-divide from that year onward — never reserve space in advance.
- Band heights are equal: the alive states share the timeline height equally. Territory size is shown on the map only; the timeline does not encode area.
- A state's band is drawn only within its own lifetime — it starts at its founding year and stops at its fall, and never changes colour.
- Stacking is stable and geographic: north on top, south below, fixed once by the founding-year area-weighted centroid latitude, never changing (unless a state falls and later rises again, which is a new band).
- When a band is split into pieces (because the alive-state count changed and the bands re-divided), every piece carries the state's name; the widest piece carries the full "name + years" label and the other pieces carry the bare name.
- The full "name + years" label is centred horizontally on the WHOLE band — its centre is the midpoint between the state's founding and fall years, not the midpoint of its widest piece. The other pieces' bare names are centred on their own piece.
- The full label is drawn in the piece that contains the whole-band midpoint, sized by that piece. If it spills past that piece into neighbouring pieces of the same state, its vertical position must keep it inside the state's band in every interval it covers (neighbouring pieces sit at different heights). If no size down to the smallest readable size keeps it on the band, the state gets bare names only — record this as an explicit fallback, never silently place the label off-centre.
- Band labels are pure white, sized by the band piece's area (wider and taller pieces get larger type), and capped so they never overflow the piece. The white playhead line crosses the text as before — do not break the line around labels.
- No dark bar or strip below the bands: the axis follows directly under the bands. If the bar is removed from a layer, remove it from every layer it appears in (it is drawn in multiple layers; removing it from one leaves it in the others). Removing it leaves a gap between the band bottom and the axis — decide whether the axis moves up; do not leave a blank band. There is also a soft shadow under the whole timeline extending below the bands — confirm whether it stays or goes when the bar is removed; do not leave a stray shadow that reads as a bar.
- The axis carries only division-point ticks: every scale-change division point gets a tick and a year label, and there are no other ticks. A tick without a year is never drawn, and a year is never labelled without a tick. Each division point is the last tick of the previous scale — the scale before it and the scale after it meet at that tick, so the viewer can tell the scale differs on either side. Ticks are at least 20 pixels apart, matching the 20-pixel segment floor, so no two adjacent ticks ever straddle different scales.
- Axis ticks are short white vertical marks and year labels are white sans-serif type with a dark outline, on the main row just below the axis. There is no separate year row below the axis — the axis row is the only place years are written on the timeline.
- Year labels at the sliding edges are clipped — that is inherent to a sliding strip.
- The same text is written only once on the timeline — never repeat a label in the same stretch.

### Labelling — centre by ink, not by the font box

- Centre every label — timeline band labels and map names alike — by the VISIBLE INK of its glyphs, not by the font's em box. For the CJK bold face used here the ink centre sits roughly 28-30% of the font size BELOW the em-box centre at every size (a small label sits a few pixels low; a large highlighted name sits tens of pixels low), so em-box centring leaves every label visibly low in its band or territory. This applies to every drawing point that centres a label: all timeline-band label sites (full labels and bare names, in every layer) and the map-name routine, and the ruler-panel block.
- Compute a label's collision/overlap box from its INK box, not its em box — a large label's ink extends well below its em box and can cover a neighbour's name even when the boxes do not overlap.
- Top-anchored text (axis year labels, event text, titles, the current-year label) has no centring target, so it is not affected by this — but do not assume a top-anchored element is centred.
- Verify centring by LOOKING at the rendered frame the way the viewer sees it. A pixel measurement that says "centred" does not count if the eye sees it off-centre.

## Which states enter the timeline

- A state enters the timeline only if it ruled the whole region, or the entire north, or the entire south at the time. A state that ruled only part of the north or part of the south stays map-only: it is labelled on the map but gets no band and no introduction.
- This is an editorial standard, not a historiographical law. Borderline cases are flagged for the user to review; do not silently promote or demote a state.
- A container dynasty — a dynasty that sits above several parallel states as their common sovereign, rather than competing with them as one state among others — gets a container band on the timeline: a band that fills the whole timeline height as a background, with the states inside it drawn as nested bands within it (a name strip for the container at the top and a thin edge at the bottom, the nested bands sharing the remaining height equally). The container band carries the dynasty's name and lifetime; the states inside it are drawn on the map and enter the timeline as key states in their own right, nested inside the container. Give the container an introduction and a ruler panel at both the founding and the fall, exactly as a banded state gets. The container band is a timeline device only — it adds no map territory and does not change the segment or event count.
- Whether a renamed, interrupted, or restored polity counts as a new state or as a continuation is decided in the dataset and flagged for the user; do not merge or split silently.

## Introductions and ruler panels

- Every state on the timeline gets an introduction at its founding. No timeline state is introduced late or skipped — a long stretch with no introduction means a state was missed.
- The introduction text is a short gold line (or two) at the top centre of the frame: the year, then what happened ("in this year, this person founded this state" / "in this year, this state destroyed that state"). It is bright gold, serif bold, large, centred, with a dark outline and no box; it is repositioned in the frame as needed so it never covers the state being discussed.
- When a state falls to a state that already exists, the introduction names the conqueror ("in this year, this state destroyed that state") and the ruler panel shows the CONQUEROR's ruler list.
- When a state falls to a newly founded state, the introduction names both ("in this year, this person founded this state, and that state fell") and the ruler panel shows the NEW state's list.
- When a founding and a fall happen in the same year, the introduction covers both, and the ruler panel shows the new state's list.
- At a battle or war key year, the ruler panel shows the WINNER's list.
- When a segment introduces more than one state, show each state's ruler panel separately, in its own slot (side by side where space allows), never merged into a single combined list. Each state's quote, where one exists, is played in turn (one after another), not simultaneously. The segment duration is extended so all panels and quotes fit (see Pacing and duration).
- The ruler panel lists that state's rulers (with reign years and names) in the empty space at the side of the frame. It has no background, is transparent, has no frame — only text with a dark outline. Where no reliable list exists, it shows "no references" rather than inventing one.
- The panel's columns are tiered by the number of rows: a short list uses one column, a longer list two columns, a still longer list three columns, and the longest lists four columns. Prefer adding a column over shrinking the type — the type never goes below a readable floor. Widen the panel leftward to fit more columns rather than shrinking the type.
- The period title sits at the bottom right, above the timeline, with no underline. It changes with the period: the title is the title of the period the current year belongs to, and it changes the moment the period changes. Define the period titles as an ordered list of (start year, title) covering the whole range with no gaps; the title for a year is the last entry whose start year is not after that year.
- The current year is shown at the bottom right, above the period title, in a conspicuous colour (gold), bold, with a dark outline. It is never placed in the middle or lower centre of the frame.
- Keep essential on-screen text clear of the zones where the publishing platform overlays its own controls (for example the like, comment, and share buttons, which typically sit along one edge of the frame). If a label (such as the current year) would sit under a platform button, shift it inward from the edge until it clears the button, keeping the rest of the layout unchanged. Verify by viewing the finished video in the platform's own player, not only in the editor — the editor does not show the platform's overlay.

## Highlight

- The highlight shows only the parties named in the current introduction: one state for a founding, two for a conflict / destruction / war (who attacked whom).
- The highlighted state is full saturation with a bright border and its name in large bright type; all other key states keep their own colours but are dimmed — dimmed hard enough that the highlighted state jumps out at a glance.
- When a state is introduced, its territory and name enter with a brief zoom-and-settle: scale up to about 10% larger with a decaying oscillation and a small positional shake over roughly the first second of the segment, then settle to normal size. Apply it only to the highlighted (introduced) state, only at the start of its introduction segment; other states and the rest of the frame stay still.
- Non-key states keep name-only (no fill) and their names are dimmed too.
- The highlight on the map and the highlight on the timeline change together, on the same frame as the introduction text.

## Colours

- A state has one colour for its whole lifetime, the same on the map and on the timeline, never changing.
- States alive at the same time must be visually clearly different — different hues, obvious at a glance, not just different RGB values.
- States that succeed one another in time (one falls, another takes over) must also be clearly different, or the viewer reads them as one continuing state.
- States that follow one another in the same lane must also be clearly different, or a change of dynasty is invisible.
- A colour is reused only for states that do not overlap in time and are not adjacent in succession.
- Map colours are soft (political-map style); neighbouring states always have different colours; borders are thin and light.

## Pacing and duration

- There is no duration limit: the video runs until every introduction is done. Its length is decided by the number of key years.
- The founding AND the fall of every key state both count as key years, and each key year gets one segment. Several events in the same year share one segment, and the introduction covers them all.
- Each segment has a base duration, sliding at a uniform speed within the segment, the triangle moving continuously without stopping or jumping. A one-year difference still gets a full segment. The segment shows that segment's starting event's introduction.
- The segment duration is extended when a segment introduces more than one state: each state introduced in the segment gets its own introduction, ruler panel, and (where one exists) spoken quote, played in turn, and the segment is lengthened so all of them complete before the segment ends. A segment that introduces one state keeps the base duration; the extension is per segment, based on its content, never a global change to the pacing.
- The opening is a fixed-duration title card (5 seconds): the title on screen, mysterious, with background music, no narration, no introduction.
- A final hold of one segment's duration closes the video on the last event.
- Verify each event's on-screen duration by frame inspection — event text, ruler panel, and highlight must all switch on the same frame — not only by the config. The config saying a fixed duration does not prove the viewer sees that duration.
- If the viewer still perceives an event as longer than its segment, the cause is the ~0.5s map crossfade or a segment with few year-changes feeling slow, not a timing error. Do not lengthen or shorten segments to chase the perception; check the specific timestamp by frame inspection instead.

## Music and sound

- The full video has no narration. The only sound is background music and, optionally, ruler quotes.
- Background music is generated for the video — never an existing commercial track, and never a track the viewer would recognise from another video.
- The music's mood follows the situation: calm in peaceful periods, urgent in war periods.
- Use instruments from the period being shown where possible; where there is no suitable period instrument, omit the music rather than forcing one.
- When introducing a state, at most one real famous quote from that state's ruler may be played, in a voice matching that person's character. The quote must be real; if there is no suitable real quote, or the voice cannot be matched, do not play one. A quote is a single line, never expanded into an explanation.
- When a ruler quote is spoken, show a subtitle of the quote at the bottom left, above the timeline, in a size readable at a glance, in the form 'ruler: quote', with a dark outline. The subtitle appears only while the quote is being spoken and disappears in the gaps; a segment with no quote shows no subtitle. The subtitle must not overlap the timeline, the period title, or the current-year label — check the longest quote against the title position, and move the subtitle (or the title) if they would collide.

## Data and verification

- The dataset must cover the whole range with no gap years and no missing states, however small or short-lived. Every state in the range is in the dataset, with founding year, fall year, and territory.
- Key a state by (name, founding year, fall year), not by name alone. Two entries with the same name are different states unless they are the same continuous polity split by a data boundary; a state split across a data boundary is one state, keyed by its full span.
- A state's founding base must be its ACTUAL territory in its founding year — not its peak extent. The commonest data error is drawing a long-lived great state at its peak extent for its whole life; check the founding base first.
- Every intermediate territorial change must be recorded at its change year — a major expansion or contraction is never left to the founding base alone. Changes are applied as a union with the existing territory at that year.
- Ruler lists are verified against sources; a reign is dated by accession year, and its end is the year the ruler died (or ceased to rule), not the year they were captured if the two differ.
- The dataset is audited before the build: every state is checked one by one, none skipped. Corrections go into the merged dataset and the build renders only from that merged, audited dataset — never from a pre-audit or superseded copy. Keep a backup of the pre-merge dataset.
- Territory corrections go into the territory source file (county/province unit lists) or into fix files (geometry overlays), never by hand-editing the generated polygon file. The polygon file is only ever produced by the build script (with its overlay layers applied); a hand edit to it is lost the next time the script runs, and a rebuild from source alone silently reverts every hand edit. If a correction cannot be expressed as county/province units (a geometry that no unit combination reproduces), record it as a geometry overlay entry with its source, not as a hand edit to the polygon file.
- The build script applies overlay layers in a fixed precedence order (earliest audit fixes first, later fix batches and source writebacks last), matched by state name and founding year, later layers winning. Keep the layer order fixed and record each overlay entry's source, so a rebuild reproduces the current polygons exactly.
- If two dataset entries share a name and the same year range but different geometry, they are one state split by a data boundary — merge them into a single entry taking the larger geometry, and update every file that lists the state (source, merged, territory map) together.
- When the source data and the generated polygons disagree on a state's founding or fall year, pair records by (name, founding year) for the rebuild and record the year discrepancies as separate data corrections; do not silently drop the mismatched records.
- A territory that no state covers in a given year is left blank — never filled in by invention. A state whose sources are too thin to draw precisely is drawn as approximate and marked as such in the data, not silently drawn as exact.

### Residual sweep (before every build)

Before any build — and again after any data correction — run a full residual sweep over the whole range and every state (a reusable sweep script, not spot checks). A single pointed-out error is always generalised: the sweep checks the same failure mode everywhere. The sweep covers five checks; a finding is a located item for adjudication (state, year, size or position), not an automatic error — frontier land that genuinely reverts to unclaimed is left blank by design, and each finding is judged against the territory sources before any fix.

- **Label spans match lifetimes.** Every control span must equal its state's lifetime under the half-open rule (a state is drawn through its fall year, so its span ends the year after). Compare per region key against the geometry versions rebuilt from the polygon data, and per state against the union of its lifetime intervals. Deliberate, documented span cuts (recorded in the engine source) are deducted before comparing; anything else that differs is a finding.
- **No geometry after a fall.** No polygon record may claim a geometry dated after its own state's fall year, and no polygon entry may exist that no state references. Separately, for every fall year, the falling state's geometry minus the union of every other state alive the year after must be empty above the engine's small-fragment floor — otherwise territory is orphaned when the state falls. Orphaned patches are triaged by whether they touch held land (most likely a successor that did not absorb them) or lie remote from every holder (most likely frontier reverting to unclaimed); neither class is filled in by invention.
- **No label after a fall.** A control span must not run past its state's fall year plus one, and must not start before its founding year. A label is governed by its control span alone: covering a dead state's fill with a successor's fill removes the colour but never the name, so a post-fall label can only be fixed by correcting the span. The same check applies to timeline bands.
- **No interior bare land.** For every year, every county-level unit must be covered by some state alive that year, or be frontier (its neighbours uncovered too). A county that is uncovered while at least half of the counties bordering it are covered is an interior hole and is a finding, with its year, name, and position. Coverage is constant between consecutive control-boundary years, so evaluating at every boundary year is exactly equivalent to evaluating every year; a sampled run (key years only) is a quick check, never the final sweep.
- **Labels sit on their own fill.** Every labelled state's anchor (pole of inaccessibility of its largest component, the same definition the renderer uses) must lie inside its own geometry that year, and must not be covered by a state drawn later — verify against the actually rendered fill after draw order, not only against the state's own polygon. Small states whose names do not fit inside are still listed, so their leader-line origins can be reviewed.

The sweep is re-run after every fix, and the build does not proceed while it reports new findings. Its report lists every finding with state, year, and size or position, the run's coverage (sampled or full), and the per-frame checklist below.

## Workflow and verification

- Build a short trial first (one dense period) and show it to the user before the full video. Do not render the full video until the trial is approved.
- Render with the project's own virtual-environment Python and the project's font directory, with the ffmpeg binary directory on PATH. A system Python may carry an older geometry library that crashes on certain boundaries — the crash is an environment mismatch, not a data error, and the fix is to use the project's environment, not to edit the data.
- Before a full re-render, delete the old frames first so the render starts clean with no resume or reuse of stale frames. After rendering, verify the frame count, that no frame is zero bytes, and spot-check key frames against the previous version for regressions.
- Verify by LOOKING at rendered frames the way the user sees them. A pixel measurement that says "centred" or "correct" does not count if the eye sees it off-centre or wrong. Read the frames yourself; do not substitute numbers for the viewer's eye.
- Verify each event's on-screen duration by frame inspection, and verify every map label sits inside its own fill by inspecting the rendered frames at several sampled years.

### Per-frame verification (during rendering)

During rendering, verify frames against this checklist — every frame checked must pass every item; a failure stops the render at that frame, the data is fixed, the full sweep is re-run, and the affected frames are re-rendered and re-checked. Never ship with a known residual.

- **Label set matches the living states.** Every name on the frame belongs to a state alive that year; every state alive that year has a label (in-state or leader-line). No more, no fewer.
- **Fallen states have neither label nor fill.** A state whose fall year is before the frame's year appears nowhere on the frame; its former territory is either its successor's fill or blank, never a leftover patch of its own colour.
- **No interior bare land.** No county-sized blank patch sits inside held territory; frontier beyond the settled area stays blank by design.
- **Label anchors sit on their own fill.** Every in-state label's anchor is inside its own state's geometry that year; every leader line points at its own state's geometry and does not land on a neighbour's fill (unless a documented exception permits it).
- **Bands match the map.** Each timeline band's colour is the same state's map fill; no state changes colour over its life; states alive together or succeeding one another are clearly different.
- **Bands start and stop with the state.** A band appears at its state's founding year and ends at its fall year; it never continues past the fall.
- **Introduction, ruler panel, and highlight agree.** The event text, the ruler panel, and the highlighted states name the same parties (one for a founding, two for a conflict or destruction); all other states are visibly dimmed.
- **No overlapping labels, no stray lines.** Labels never overlap; leader lines never cross another label or a fixed overlay; border lines appear only on borders, never inside a state's own fill.

Sample every segment's first and last frame at minimum; sample every year in which any territory changes; re-check the frames around every year the sweep flagged, and the founding and fall years of every state. Record each checked frame's year, pass or fail, and findings; a fixed frame is re-rendered and re-checked, never cleared by analogy with another fix.

- When the user points out one error, self-check every analogous case across the whole film to the same standard before reporting the fix — check all drawing sites, all label positions, all adjacent pairs, all segments, not just the one they pointed at. Report what else was found, not only the one fix.
- A video with known problems does not ship — fix it properly even if it delays delivery. Quality is a hard gate; output frequency is flexible.
- Do not adopt a technique from a reference video without deciding it explicitly. In particular: do not use an existing commercial track for the music — it was considered and rejected for this format.

## Format parameters

These settings define the format; keep them the same across every video made with this skill unless the user changes them.

- Frame 1920x1080, 24fps, silent.
- Timeline scale (dynamic): per segment, pixel length = clamp(span in years × base, minimum, maximum), with a hard floor of 20 pixels per segment; year to strip pixel is piecewise linear (cumulative over segments). Reference build: base 10 pixels per year, minimum 200 pixels, maximum 300 pixels per segment, floor 20 pixels — so at least 6 key events are visible in any 1920-pixel window. The segment duration does not vary with scale; it is extended only when a segment introduces multiple states (see Pacing and duration).
- One segment per key year: base duration 4 seconds (96 frames at 24fps) in the reference build, uniform speed within each segment; extended when a segment introduces multiple states, so each introduction and quote completes (see Pacing and duration); a final hold of one segment's duration closes the video.
- Opening title card: 5 seconds.
- Triangle (playhead): fixed at the horizontal centre of the frame (x=960 on a 1920-wide frame), below the axis pointing up, with a white vertical line from its tip up to the top of the bands.
- Timeline band area: a fixed height (120px in the reference build); the alive states divide it equally, with zero gaps. The axis follows directly under the bands; there is no separate year row below the axis.
- Axis: only division-point ticks, one per segment boundary, each with a year label; no other ticks and no other year labels. Ticks are white, short (10 pixels above and below the axis), 4 pixels wide; year labels are white sans-serif bold, 28 pixels, with a dark outline, on the main row just below the axis. Ticks are at least 20 pixels apart.
- Band-label type: pure white, sized by the band piece's area, capped at about 28px so it never overflows the piece; the smallest readable size is 12px — below that, the state gets a bare name only.
- Event text: bright gold (#FFB300), serif bold, 56px, top centre, dark outline, no box; repositioned in the frame as needed.
- Period title: bottom right, above the timeline, no underline.
- Current-year label: bottom right, above the period title, gold, 44px bold, dark outline.
- Ruler-quote subtitle: bottom left, above the timeline, bold, readable at a glance (about 48px in the reference build), dark outline, shown only while the quote is spoken.
- Territory fills: semi-opaque (alpha about 210 of 255) so the terrain shows through; highlighted states full saturation with a bright border; other key states dimmed (alpha about 150); terrain base slightly darkened (brightness about 0.85) so map text stays readable.
- Map projection: linear in longitude and latitude (a real terrain base in equirectangular projection), so a year-to-pixel mapping is exact with no fitting error.
- Ruler panel columns (reference build): 1 column for up to 4 rows, 2 columns up to 15 rows, 3 columns up to 30 rows, 4 columns beyond 30 rows; type 30px (1 column), 24px (2 columns), 20px (3–4 columns) and never below 20px; row heights 52px (1–2 columns), 36px (3–4 columns).
- Container-dynasty bands: a band filling the whole timeline height as a background, with nested state bands inside it; a name strip for the container at the top and a thin edge at the bottom, the nested bands sharing the remaining height equally.
- Territory change transition: about 0.5s crossfade.
