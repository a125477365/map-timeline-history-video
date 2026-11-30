# Map-and-Timeline History Video

A general skill for making silent map-and-timeline history videos: a map of a region on top, a timeline along the bottom, no narration. The map shows who held which territory in each year; the timeline shows which powers were alive, when each was founded and when it fell. The viewer watches territory change colour and the timeline slide, reading a short introduction at each key year, with background music and optionally one real ruler quote per introduction.

This is a general method, not tied to one video, one region, or one period. It contains no specific states, dynasties, years, rulers, or territory data — those come from the dataset of the video being made. The format parameters (frame size, timeline scale, segment duration, type sizes) are the format's definition and are the same for every video made with this skill unless the user changes them.

Use it for any long-span history video built as a map plus a timeline: a country's dynasties, a region's states, or any sequence of polities over centuries. Build a short trial of one dense period first and show it to the user before the full video.

## Reference implementation

The skill ships with a config-driven reference implementation in Python (PIL + shapely + numpy + ffmpeg). It contains no production-specific data: every production-specific choice (time range, events, segments, lanes, colours, titles, ruler lists, territory builder) lives in the production's JSON config.

- `timeline_engine.py` — the rendering engine: map + timeline strip, dynamic timeline scale, division-point axis, ink-centred labels, ruler panels, highlight, opening/closing title cards. Inline comments cite the original production's cases as concrete examples of each rule.
- `render_full.py` — the full-video renderer: opening card + engine segments + closing card, piped to ffmpeg, with per-frame JPEGs for crash resume and a latest-frame snapshot for progress watching.
- `territories.py` — territory geometry helpers (splitting a region by a river, mountain range or wall; cleaning and simplifying polygons) and the `BUILDERS` registry. The only builder shipped here loads region geometries from a `territories.json` GeoJSON data file; each production registers its own builders for its own geography.

Territory building itself is per-production: each production writes its own builders for its own geography. Do not copy a builder from another production's geography.
