# animation-break

A Claude Code plugin that reverse-engineers UI animations from video.

Point it at a screen recording of an animation you like. It decodes real frame
timestamps, measures the visible motion, segments the animation into phases, and
hands back a motion plan you can implement in SwiftUI, CSS, React, or AppKit —
along with an explicit statement of what it could *not* measure.

The point is not a vibes-based copy. The point is a measured replica plus an
error report.

## Install

```bash
/plugin marketplace add MohamedFuad16/animation-break
```

```bash
/plugin install animation-break@animation-break
```

## Use

```bash
/animation-break ~/Desktop/recording.mov
```

Or just ask — the skill triggers on requests like "break down this animation
frame by frame", "figure out the easing in this video", or "mimic this
interaction in SwiftUI".

## Requirements

| Dependency | Needed for |
| --- | --- |
| `ffmpeg` + `ffprobe` | Required. Decoding, timestamps, contact sheets. |
| Python 3.9+ | Required. The analysis helper. |
| [Pillow](https://pypi.org/project/pillow/) | Motion metrics, masks, components, keyframes, overlays. Without it you get frames and contact sheets only. |
| [OpenCV](https://pypi.org/project/opencv-python/) | Optional. Feature tracking and curve fitting. |

```bash
brew install ffmpeg                      # macOS
sudo apt install ffmpeg                  # Debian/Ubuntu
python3 -m pip install --user pillow
```

## What you get

Artifacts land in `<temp>/animation-break/<video>-<timestamp>/`:

```
analysis/animation_report.md   read this first
analysis/metadata.json         stream metadata, ROI, CFR/VFR verdict
analysis/frame_pts.csv         decoded frame order -> exact timestamps
analysis/motion.csv            per-frame diff, changed bbox, centroid, duplicates
analysis/components.csv        independent changed regions per frame
analysis/keyframes.json        segments, thresholds, chosen keyframes
analysis/bbox_overlays/        peak-motion frames with the changed box drawn
contact_sheets/contact_*.jpg   sampled visual overview
contact_sheets/diff_*.jpg      temporal-difference overview
frames/frame_*.png             exact decoded frames
```

## Helper flags

The skill drives this for you, but it is a plain CLI:

```bash
python3 skills/animation-break/scripts/animation_break.py VIDEO [options]
```

| Flag | Effect |
| --- | --- |
| `--roi x,y,w,h` | Crop to the subject before analysis. Essential for desktop recordings. |
| `--start S` `--duration S` | Analyze only the interaction. Cuts a lossless working clip. |
| `--max-frames N` | Guard, default 900. Per-frame analysis scales linearly. |
| `--no-components` | Skip connected-component labeling. Much faster. |
| `--sample-fps N` | Contact sheet density. Default `min(native fps, 12)`. |
| `--out DIR` | Choose the artifact directory. |

## Design notes

- **Timestamp-first.** Screen recordings are frequently variable-frame-rate.
  Every metric row carries a real `pts_time`, never `frame_index / fps`.
- **Duplicate-aware.** Held frames are detected by hash, so a 60fps container
  holding 30 distinct frames does not read as smooth motion.
- **Lossless trimming.** `--start`/`--duration` cuts with FFV1 rather than
  re-encoding lossily, so the analysis sees source pixels — not a second
  generation of compression artifacts that would register as motion.
- **Honest about limits.** Private OS easing curves, compositor blur,
  compression, dropped frames, refresh mismatch, and font rasterization can all
  block exact hidden-parameter recovery. The report says so instead of
  pretending otherwise.

## License

MIT
