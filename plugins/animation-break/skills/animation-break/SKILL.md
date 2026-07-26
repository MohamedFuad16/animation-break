---
name: animation-break
description: Use when the user says `/animation-break <video path>`, asks to break a local video frame-by-frame, reverse-engineer a UI animation, mimic a recorded interaction, infer timing/easing from a 30/60/VFR FPS video, or turn video motion into SwiftUI/CSS/React/AppKit guidance. Uses ffmpeg/ffprobe and the bundled helper to extract exact timestamps, frames, contact sheets, temporal diffs, masks, motion metrics, keyframes, ROI crops, and capture-compare evidence.
---

# Animation Break

Use this skill to reverse-engineer a local UI animation video and translate it into an implementable, measured motion plan.

The goal is not a vibes-based copy. The goal is a replica workflow: isolate the animated subject, decode real frame timestamps, measure visible motion, infer UI parameters, implement, recapture, compare, and iterate until the remaining error is explicit.

## Requirements

- `ffmpeg` and `ffprobe` on `PATH` — required. The helper exits with install instructions if either is missing.
- Python 3.9+ — required.
- Pillow (`python3 -m pip install --user pillow`) — strongly recommended. Without it you still get frames and contact sheets, but no motion metrics, masks, components, keyframes, or overlays.
- OpenCV (`python3 -m pip install --user opencv-python`) — optional, for the tracking and curve-fitting steps in phases 7 and 8. Not needed for the core evidence set.

## Invocation

The user may invoke this as:

```text
/animation-break /absolute/path/to/video.mp4
```

If the path is missing, ask for it. If the target implementation surface is missing, infer it from the active repo; otherwise ask whether the output should be SwiftUI, CSS, React, AppKit, etc.

If the user asks to improve this skill or do deep technique research, use a subagent for a bounded research lane while you inspect and improve the local helper or target implementation yourself.

## Core Workflow

1. Validate the video path and create an output directory.
   - Default: `<system temp>/animation-break/<video-name>-<timestamp>/`
   - Preserve the original video. The helper never writes to it.

2. Probe timing before trusting frame numbers.
   - Record `width`, `height`, codec, `avg_frame_rate`, `r_frame_rate`, stream duration, frame count, time base, and format duration.
   - Export a per-frame PTS table with `pts_time` / `best_effort_timestamp_time`.
   - Treat VFR as first-class: metric rows must use timestamps when available, not `frame_index / fps`.
   - Detect duplicated or held frames with exact/perceptual hashes, `mpdecimate`, or `framemd5`.

3. Isolate the animated subject.
   - If the source is a desktop recording, crop to the app/window/component before motion analysis.
   - Separate cursor, scrolling, camera movement, playback controls, browser chrome, and OS blur from the target UI layer.
   - Re-run the helper with `--roi x,y,width,height` once a useful crop is known.

4. Run the bundled helper:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/animation-break/scripts/animation_break.py" "/absolute/path/video.mp4"
   ```

   For a messy capture — crop to the subject, and cut the window down to the interaction:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/animation-break/scripts/animation_break.py" \
     "/absolute/path/video.mp4" \
     --roi 120,80,640,480 \
     --start 3.2 --duration 2.0
   ```

   Useful flags:
   - `--roi x,y,w,h` — crop before analysis. Do this before drawing conclusions about a desktop recording.
   - `--start` / `--duration` — analyze only the interaction. Cuts a lossless working clip, so timestamps in the report are relative to the clip; the report prints the offset to map back.
   - `--max-frames N` — guard, default 900. Per-frame extraction and mask analysis scale linearly, so a long 4K capture is slow and disk-hungry. The helper refuses early with advice rather than hanging.
   - `--no-components` — skip connected-component labeling. Much faster; keeps `motion.csv`, drops `components.csv` detail.
   - `--sample-fps` — contact sheet density. Defaults to `min(native fps, 12)`.
   - `--out DIR` — write artifacts somewhere you choose.

   Read `analysis/animation_report.md` first, then inspect contact sheets, diff sheets, keyframes, `motion.csv`, `components.csv`, `frame_pts.csv`, and bbox overlays.

5. Segment the animation into phases.
   - Idle / pre-roll
   - Trigger
   - Anticipation
   - Expansion / entry
   - Content reveal
   - Settling / overshoot
   - Hold
   - Exit / collapse
   - Post-roll

   Use debounced temporal diff peaks and quiet windows. Do not let compression shimmer become a phase.

6. Build masks and changed boxes.
   - For each frame pair, compute absolute diff, threshold, denoise, and connected components.
   - Export bbox, area, centroid, changed fraction, masks/overlays, and likely layer type.
   - Treat geometry, opacity, blur/material, shadows, text rasterization, and cursor motion as separate layers whenever possible.

7. Track objects when exactness matters.
   - Start with stable UI masks and template matching for rigid pieces: pills, cards, panels, icons, knobs, sheets, and clipped content.
   - Use sparse feature tracking such as Shi-Tomasi corners plus pyramidal Lucas-Kanade optical flow for textured UI regions.
   - Use dense optical flow such as Farneback when motion is broad, blurred, non-rigid, or mostly reveal/mask based.
   - Fit translation, scale, rotation, and shear from tracked points with outlier rejection.
   - Build time series per object: `x(t)`, `y(t)`, `scale(t)`, `width(t)`, `height(t)`, `cornerRadius(t)`, `opacity(t)`, `blur(t)`, `shadow(t)`, `clip/reveal(t)`, and content offsets.

8. Fit curves, but stay honest.
   - Normalize each property from start to end over real timestamps.
   - Test likely primitives: linear, ease-in, ease-out, ease-in-out, cubic Bezier, steps, smooth spring, snappy spring, bouncy spring, or explicit spring.
   - Use CSS cubic Bezier/Web Animations keyframe offsets for web output.
   - Use SwiftUI `.smooth`, `.snappy`, `.bouncy`, explicit `spring`, `matchedGeometryEffect`, `phaseAnimator`, `contentTransition`, and `withAnimation` for SwiftUI output.
   - Prefer measured keyframes when a single curve cannot explain the motion.

9. Implement the replica in the active codebase when requested.
   - Prefer animation primitives already used by the project.
   - Keep reduced-motion behavior intact.
   - Use measured durations, delays, geometry, and layer ordering as starting values.
   - If the source is a screen recording of another video, decide whether to recreate the embedded target UI or the entire recording, and state that decision.

10. Capture-compare.
    - Capture the implementation at the same viewport, scale, color scheme, refresh rate, and reduced-motion setting.
    - Align source and implementation by first active frame or diff-energy cross-correlation.
    - Compare per-frame bbox, centroid, property curves, SSIM/PSNR if available, and visual contact sheets.
    - Iterate until the remaining mismatch is known.

## Exactness Checklist

Before claiming a match:

- Verify source FPS, duration, frame count, CFR/VFR verdict, and duplicate/held frames.
- Identify first changed frame, peak motion frame, first settled frame, and phase boundaries.
- Confirm the subject ROI and whether the output copies the embedded UI or the whole recording.
- Measure geometry over time: position, size, scale, corner radius, clip, and reveal.
- Measure layer behavior: opacity, blur/material, shadow, text/content reveal, and z-order.
- Compare implementation against source at the same viewport size.
- Re-capture the implemented animation and run this skill on both source and implementation.
- Report confidence separately for timing, easing, geometry, opacity, blur/material, and layering.

## Helper Artifacts

The bundled helper produces:

- `analysis/metadata.json`: stream metadata, ROI, trim offset, CFR/VFR verdict.
- `analysis/frame_pts.csv`: decoded frame order mapped to exact timestamps.
- `analysis/motion.csv`: mean/max diff, duplicate flags, changed bbox, changed fraction, centroid.
- `analysis/components.csv`: connected changed regions per frame.
- `analysis/keyframes.json`: keyframes, segments, thresholds, overlay paths.
- `analysis/bbox_overlays/`: frames with changed-region boxes.
- `contact_sheets/contact_*.jpg`: sampled visual overview.
- `contact_sheets/diff_*.jpg`: temporal-difference overview.
- `frames/frame_*.png`: exact decoded frame images.
- `source_clip.mkv`: lossless working clip, only when `--start`/`--duration` was used.

If OpenCV or another CV stack is available, add optional:

- `analysis/tracks.csv`: object tracks and feature points.
- `analysis/fit_report.json`: candidate easing/spring fits and residuals.
- `analysis/compare_report.md`: source-vs-implementation error report.

## Manual FFmpeg Commands

Use these if the helper cannot run or if you need a narrower probe. Substitute your own output directory for `$OUT`.

Probe metadata:

```bash
ffprobe -v error -select_streams v:0 \
  -show_entries stream=width,height,avg_frame_rate,r_frame_rate,nb_frames,duration,time_base,start_time \
  -show_entries format=duration \
  -of json "/absolute/path/video.mp4"
```

Export frame timestamps (`duration_time` is the modern field; `pkt_duration_time` on FFmpeg 6 and older):

```bash
ffprobe -v error -select_streams v:0 -show_frames \
  -show_entries frame=pts,pts_time,best_effort_timestamp_time,duration_time,key_frame,pict_type \
  -of csv=p=0 "/absolute/path/video.mp4" > "$OUT/frame_pts.csv"
```

Extract exact decoded frames:

```bash
ffmpeg -hide_banner -loglevel error -i "/absolute/path/video.mp4" \
  -map 0:v:0 -fps_mode passthrough -frame_pts 1 \
  "$OUT/frames/frame_%06d.png"
```

Extract an ROI:

```bash
ffmpeg -hide_banner -loglevel error -i "/absolute/path/video.mp4" \
  -map 0:v:0 -vf "crop=640:480:120:80" -fps_mode passthrough -frame_pts 1 \
  "$OUT/frames/frame_%06d.png"
```

Create a sampled overview contact sheet:

```bash
ffmpeg -hide_banner -loglevel error -i "/absolute/path/video.mp4" \
  -vf "fps=12,scale=320:-1,tile=5x6" -q:v 3 \
  "$OUT/contact_%03d.jpg"
```

Create a temporal-difference contact sheet:

```bash
ffmpeg -hide_banner -loglevel error -i "/absolute/path/video.mp4" \
  -vf "tblend=all_mode=difference,format=gray,fps=12,scale=320:-1,tile=5x6" \
  -q:v 4 "$OUT/diff_%03d.jpg"
```

Find scene/cut spikes:

```bash
ffmpeg -hide_banner -i "/absolute/path/video.mp4" \
  -vf "select='gt(scene,0.08)',showinfo" -f null -
```

Find duplicate/held frames:

```bash
ffmpeg -hide_banner -i "/absolute/path/video.mp4" \
  -vf "mpdecimate,showinfo" -f null -
```

Generate frame hashes:

```bash
ffmpeg -hide_banner -i "/absolute/path/video.mp4" -f framemd5 "$OUT/frames.framemd5"
```

Compare source and implementation when both captures exist:

```bash
ffmpeg -hide_banner -i source.mp4 -i implementation.mp4 \
  -lavfi "ssim;[0:v][1:v]psnr" -f null -
```

## Output Template

When reporting results, use this shape:

```markdown
**Animation Breakdown**
- Source: `<video>`
- FPS / duration: `<fps>` / `<duration>`
- Timing verdict: `<likely_cfr | vfr_or_irregular>`
- ROI: `<full frame | x,y,w,h>`
- Active frames: `<start>` to `<end>` (`<seconds>s`)
- Main phases: `<phase summary>`
- Likely easing: `<curve/spring>` with confidence `<low/medium/high>`

**Implementation Plan**
- Geometry: `<translation/scale/reveal/corner radius>`
- Opacity/material: `<fade/blur/shadow>`
- Timing: `<durations/delays/keyframes>`
- SwiftUI/CSS/React notes: `<specific primitives>`

**Replica Confidence**
- Timing: `<low/medium/high>`
- Easing: `<low/medium/high>`
- Geometry: `<low/medium/high>`
- Opacity/material: `<low/medium/high>`
- Layering: `<low/medium/high>`

**Artifacts**
![overview](<out>/contact_sheets/contact_001.jpg)
![diff](<out>/contact_sheets/diff_001.jpg)
```

Keep the report honest: pixel analysis can estimate timing and geometry, but private OS curves, compositor blur, compression, dropped frames, refresh mismatch, color management, and font rasterization may prevent perfect hidden-parameter recovery. Promise a measured replica with an error report, not magic access to unknown system internals.
