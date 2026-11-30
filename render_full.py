"""Render a full map-and-timeline history video.

Reference implementation for the map-timeline-history-video skill.
Assembly: opening title card + engine segments + closing title
card, all derived from the JSON config (segment count, frame counts
and titles are never hard-coded — the segment count is re-derived
from len(cfg['segments']) in main(), so a config that gains or loses
segments can never silently truncate the film).

Frame counts (format parameters from the skill): opening 5 s,
one 4 s segment per key year, closing 6 s, 24 fps. The engine's
build_sequence() returns the segments plus a separate final hold;
the hold is NOT rendered separately here because the last segment
(a zero year span) is already a static hold at the final year —
rendering the hold again would freeze the final year twice as long.
Frames are piped as raw RGB to ffmpeg (libx264, yuv420p, faststart).

Every rendered frame is ALSO saved as a JPEG to frames/
(frame_NNNNNN.jpg). On startup, frames already on disk are loaded
and fed to ffmpeg instead of being re-rendered, so a crash resumes
from the last saved frame instead of starting over. Progress is
printed every 100 frames (flush=True) so a background run can be
monitored by frame count; every 100 frames the latest frame is also
saved as latest_frame.png for progress watching.

Usage:
  python3 render_full.py [--limit N] [--out PATH]
  --limit N renders only the first N frames (test).
"""
import argparse
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import timeline_engine
from timeline_engine import Engine, W, H

FPS = 24
OPENING_FRAMES = 5 * FPS          # 120
SEGMENT_FRAMES = 96               # 4 s per segment
# Placeholder only: main() re-derives these from
# len(cfg['segments']) after loading the config, so the segment
# count can never silently truncate the film if the config
# gains/loses segments.
N_SEGMENTS = 0
ENGINE_FRAMES = N_SEGMENTS * SEGMENT_FRAMES   # 6624
CLOSING_FRAMES = 6 * FPS          # 144
TOTAL_FRAMES = OPENING_FRAMES + ENGINE_FRAMES + CLOSING_FRAMES  # 6888


def _clamp01(x):
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def opening_frame(i, first_frame, main_title="", sub_title=""):
    """Opening frame i. 0-1.5 s main title fades in; 1.5-2.5 s
    subtitle fades in; 2.5-4 s hold; 4-5 s titles fade out AND the
    terrain brightens into the first engine frame (crossfade).
    Titles come from the config ("title", "opening_subtitle")."""
    from PIL import Image
    t = i / FPS
    main_a = _clamp01(t / 1.5) if t < 4.0 else _clamp01(1.0 - (t - 4.0))
    sub_a = 0.0
    if t >= 1.5:
        sub_a = _clamp01((t - 1.5) / 1.0) if t < 4.0 else _clamp01(1.0 - (t - 4.0))
    card = timeline_engine.render_opening_card(
        main_a, sub_a, main_title, sub_title)
    if t < 4.0:
        return card
    w = _clamp01(t - 4.0)  # 0 -> 1 across the last second
    return Image.blend(card, first_frame, w)


def closing_frame(j, base_frame, main_title="", sub_title=""):
    """Closing frame j. 0-1 s dim to ~35%; 1-2 s main title fades
    in; 2-3 s subtitle fades in; 3-5 s hold; 5-6 s fade the whole
    frame to black. Titles come from the config ("closing_title",
    "closing_subtitle")."""
    from PIL import Image, ImageEnhance
    t = j / FPS
    dim = 1.0 - 0.65 * _clamp01(t / 1.0) if t < 1.0 else 0.35
    main_a = 0.0 if t < 1.0 else _clamp01(t - 1.0)
    sub_a = 0.0 if t < 2.0 else _clamp01(t - 2.0)
    # Fade titles out in the last second (they go with the frame).
    if t >= 5.0:
        fade = 1.0 - (t - 5.0)
        main_a *= fade
        sub_a *= fade
    img = timeline_engine.render_closing_card(
        base_frame, main_a, sub_a, dim=dim,
        main_title=main_title, sub_title=sub_title)
    if t >= 5.0:
        img = ImageEnhance.Brightness(img).enhance(
            max(0.0, 1.0 - (t - 5.0)))
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0,
                    help="render only the first N frames (test)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    with open(os.path.join(BASE, "full_video_v1_config.json"),
              encoding="utf-8") as f:
        cfg = json.load(f)
    print(f"config: {cfg['name']}  {cfg['year_start']}-{cfg['year_end']}  "
          f"{len(cfg['events'])} events, {len(cfg['segments'])} segments",
          flush=True)
    # Derive the segment count from the config, not the module-level
    # fallback above: the rendered film must contain every segment
    # the config defines. Recompute the dependent frame counts too.
    global N_SEGMENTS, ENGINE_FRAMES, TOTAL_FRAMES
    N_SEGMENTS = len(cfg['segments'])
    ENGINE_FRAMES = N_SEGMENTS * SEGMENT_FRAMES
    TOTAL_FRAMES = OPENING_FRAMES + ENGINE_FRAMES + CLOSING_FRAMES
    print(f"segments: {N_SEGMENTS} x {SEGMENT_FRAMES} = {ENGINE_FRAMES} "
          f"engine frames, TOTAL_FRAMES={TOTAL_FRAMES} "
          f"({TOTAL_FRAMES / FPS:.0f} s)", flush=True)
    t0 = time.time()
    eng = Engine(cfg)
    print(f"engine init: {time.time()-t0:.1f}s", flush=True)

    seq = eng.build_sequence()
    print(f"build_sequence: {len(seq)} frames "
          f"({N_SEGMENTS} segs + hold); using first {ENGINE_FRAMES} "
          f"(dropping the redundant final hold)", flush=True)
    # Guard against silent truncation (P0 2026-11-30): the sequence
    # must hold every segment plus the final hold; the slice below
    # must yield exactly the engine frames, no fewer.
    hold_frames = cfg.get("final_hold", {}).get("frames", 0)
    assert len(seq) == ENGINE_FRAMES + hold_frames, (
        f"build_sequence {len(seq)} != {N_SEGMENTS} segs x "
        f"{SEGMENT_FRAMES} + {hold_frames} final_hold")
    engine_seq = seq[:ENGINE_FRAMES]
    assert len(engine_seq) == ENGINE_FRAMES

    # First engine frame (for the opening crossfade) and the frozen
    # final-year base frame (for the closing card).
    y0, ev0, ru0 = engine_seq[0]
    first_frame = eng.render_frame(y0, ev0, ru0)
    closing_base = eng.render_frame_plain(cfg["year_end"])
    print("first engine frame + closing base rendered", flush=True)

    n = TOTAL_FRAMES if not args.limit else min(args.limit, TOTAL_FRAMES)
    out = args.out or os.path.join(BASE, "full_video_v1.mp4")
    # v26: per-frame JPEGs for crash resume. Frames already on disk
    # are re-used (loaded and fed to ffmpeg); missing ones are
    # rendered and saved. A corrupt/partial JPEG is re-rendered.
    from PIL import Image
    frames_dir = os.path.join(BASE, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    n_saved = sum(1 for f in os.listdir(frames_dir)
                  if f.startswith("frame_") and f.endswith(".jpg"))
    print(f"frames dir: {frames_dir} ({n_saved} already saved)",
          flush=True)
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", out]
    print(f"rendering {n}/{TOTAL_FRAMES} frames -> {out}", flush=True)
    print("cmd:", " ".join(cmd), flush=True)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t_start = time.time()
    n_reused = 0
    n_rendered = 0
    try:
        for i in range(n):
            frame_path = os.path.join(
                frames_dir, f"frame_{i+1:06d}.jpg")
            img = None
            if os.path.exists(frame_path):
                try:
                    img = Image.open(frame_path).convert("RGB")
                    img.load()  # force decode; corrupt file raises
                    n_reused += 1
                except Exception:
                    img = None
            if img is None:
                if i < OPENING_FRAMES:
                    img = opening_frame(
                        i, first_frame, cfg.get("title", ""),
                        cfg.get("opening_subtitle", ""))
                elif i < OPENING_FRAMES + ENGINE_FRAMES:
                    year, event, rulers = engine_seq[i - OPENING_FRAMES]
                    img = eng.render_frame(year, event, rulers)
                else:
                    img = closing_frame(
                        i - OPENING_FRAMES - ENGINE_FRAMES, closing_base,
                        cfg.get("closing_title", ""),
                        cfg.get("closing_subtitle", ""))
                img.save(frame_path, "JPEG", quality=90)
                n_rendered += 1
            proc.stdin.write(img.tobytes())
            if (i + 1) % 100 == 0 or i + 1 == n:
                # Snapshot for progress watching: overwrite the latest
                # frame so an external watcher can show it. Write via
                # temp file + atomic rename so a concurrent reader
                # never sees a partial file. Errors are LOGGED, never
                # swallowed: a silent failure here once left the
                # snapshot stuck at the test run's 10/10 while the
                # render kept going (frames 100-400, 2026-11-30).
                try:
                    _png_tmp = os.path.join(BASE, "latest_frame.tmp.png")
                    _txt_tmp = os.path.join(BASE, "latest_frame.tmp.txt")
                    img.save(_png_tmp)
                    with open(_txt_tmp, "w", encoding="utf-8") as _f:
                        _f.write(f"frame {i+1}/{n} "
                                 f"({(i+1)/FPS:.1f}s of video)\n")
                    os.replace(_png_tmp,
                               os.path.join(BASE, "latest_frame.png"))
                    os.replace(_txt_tmp,
                               os.path.join(BASE, "latest_frame.txt"))
                except Exception as _e:
                    print(f"  WARNING: snapshot failed at frame {i+1}: "
                          f"{type(_e).__name__}: {_e}", flush=True)
                el = time.time() - t_start
                fps = (i + 1) / el if el > 0 else 0
                print(f"  rendered {i+1}/{n} "
                      f"({(i+1)/FPS:.1f}s of video, {el/60:.1f} min wall, "
                      f"{fps:.2f} fps)", flush=True)
    finally:
        proc.stdin.close()
        proc.wait()
    el = time.time() - t_start
    print(f"done: {n} frames in {el/60:.1f} min "
          f"(reused {n_reused} from disk, rendered {n_rendered}); "
          f"ffmpeg exit {proc.returncode}; out={out}", flush=True)
    if proc.returncode != 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
