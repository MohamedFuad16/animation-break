#!/usr/bin/env python3
"""Extract video evidence for UI animation reverse engineering.

This helper is timestamp-first and dependency-light. FFmpeg/ffprobe do decode
and timing work; Pillow provides coarse masks, components, duplicate checks, and
overlay artifacts. OpenCV can be layered on later for feature tracks and optical
flow without changing the core CSV evidence model.
"""

from __future__ import annotations

import argparse
from collections import deque
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def require_tool(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(
            f"Missing required tool: {name}\n"
            "Install FFmpeg first:\n"
            "  macOS:          brew install ffmpeg\n"
            "  Debian/Ubuntu:  sudo apt install ffmpeg\n"
            "  Windows:        winget install Gyan.FFmpeg"
        )


def parse_rate(value: str | None) -> float:
    if not value or value == "0/0":
        return 0.0
    if "/" in value:
        num, den = value.split("/", 1)
        denominator = float(den)
        return 0.0 if denominator == 0 else float(num) / denominator
    return float(value)


def parse_roi(value: str | None) -> tuple[int, int, int, int] | None:
    if not value:
        return None
    pieces = [piece.strip() for piece in value.split(",")]
    if len(pieces) != 4:
        raise SystemExit("--roi must be x,y,width,height")
    try:
        x, y, width, height = (int(piece) for piece in pieces)
    except ValueError as exc:
        raise SystemExit("--roi values must be integers") from exc
    if width <= 0 or height <= 0:
        raise SystemExit("--roi width and height must be positive")
    return x, y, width, height


def crop_filter(roi: tuple[int, int, int, int] | None) -> str:
    if not roi:
        return ""
    x, y, width, height = roi
    return f"crop=w={width}:h={height}:x={x}:y={y}:exact=1"


def probe(video: Path) -> dict:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,avg_frame_rate,r_frame_rate,nb_frames,duration,time_base,start_time,codec_name,pix_fmt",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(video),
        ]
    )
    data = json.loads(result.stdout)
    stream = data.get("streams", [{}])[0]
    fps = parse_rate(stream.get("avg_frame_rate")) or parse_rate(stream.get("r_frame_rate")) or 30.0
    duration = float(stream.get("duration") or data.get("format", {}).get("duration") or 0)
    nb_frames = stream.get("nb_frames")
    frame_count = int(nb_frames) if nb_frames and str(nb_frames).isdigit() else int(round(duration * fps))
    return {
        "width": int(stream.get("width") or 0),
        "height": int(stream.get("height") or 0),
        "codec_name": stream.get("codec_name"),
        "pix_fmt": stream.get("pix_fmt"),
        "time_base": stream.get("time_base"),
        "start_time": stream.get("start_time"),
        "avg_frame_rate": stream.get("avg_frame_rate"),
        "r_frame_rate": stream.get("r_frame_rate"),
        "fps": fps,
        "duration": duration,
        "frame_count_estimate": frame_count,
    }


FRAME_PTS_FIELDS = ["index", "frame_file", "pts", "pts_time", "frame_duration_s", "key_frame", "pict_type"]


def write_frame_pts(frame_rows: list[dict], analysis_dir: Path) -> Path:
    frame_pts_path = analysis_dir / "frame_pts.csv"
    with frame_pts_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FRAME_PTS_FIELDS)
        writer.writeheader()
        writer.writerows({key: row.get(key, "") for key in FRAME_PTS_FIELDS} for row in frame_rows)
    return frame_pts_path


def attach_frame_files(frame_rows: list[dict], frames_dir: Path, analysis_dir: Path) -> dict:
    """Pair extracted PNGs to timestamp rows by decode order and rewrite the CSV.

    PTS-named files sort lexicographically into decode order because the numbers
    are zero-padded, so position N in the sorted list is the frame described by
    row N. If the counts disagree, every downstream timestamp is suspect and the
    caller needs to know rather than silently trusting a shifted mapping.
    """
    frames = sorted(frames_dir.glob("frame_*.png"))
    for row, path in zip(frame_rows, frames):
        row["frame_file"] = path.name
    write_frame_pts(frame_rows, analysis_dir)
    alignment = {
        "timestamp_rows": len(frame_rows),
        "extracted_frames": len(frames),
        "aligned": len(frame_rows) == len(frames),
    }
    if not alignment["aligned"]:
        sys.stderr.write(
            f"Warning: {len(frame_rows)} timestamp rows but {len(frames)} extracted frames.\n"
            "Frame-to-timestamp mapping is unreliable; treat measured times as approximate.\n"
        )
    return alignment


def probe_frame_timestamps(video: Path, analysis_dir: Path, fps: float) -> tuple[list[dict], dict]:
    """Write frame_pts.csv and summarize CFR/VFR timing behavior."""
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            # duration_time is the modern field name; pkt_duration_time is the
            # pre-FFmpeg-7 spelling. Ask for both so the column is populated on
            # any ffprobe the user happens to have.
            "frame=pts,pts_time,best_effort_timestamp_time,duration_time,pkt_duration_time,key_frame,pict_type",
            "-of",
            "json",
            str(video),
        ]
    )
    data = json.loads(result.stdout)
    frame_rows: list[dict] = []
    for index, frame in enumerate(data.get("frames", [])):
        pts_time = frame.get("best_effort_timestamp_time") or frame.get("pts_time")
        try:
            pts_value = float(pts_time)
        except (TypeError, ValueError):
            pts_value = index / fps if fps else 0.0
        try:
            duration_value = float(frame.get("duration_time") or frame.get("pkt_duration_time") or 0)
        except (TypeError, ValueError):
            duration_value = 0.0
        frame_rows.append(
            {
                "index": index,
                # Filled in after extraction. ffmpeg's -frame_pts names PNGs by
                # presentation timestamp, not by decode order, so the filename
                # for row N is generally NOT frame_{N}.png. Guessing it sends
                # readers to the wrong frame.
                "frame_file": "",
                "pts": frame.get("pts", ""),
                "pts_time": round(pts_value, 6),
                "frame_duration_s": round(duration_value, 6) if duration_value else "",
                "key_frame": frame.get("key_frame", ""),
                "pict_type": frame.get("pict_type", ""),
            }
        )

    write_frame_pts(frame_rows, analysis_dir)
    frame_pts_path = analysis_dir / "frame_pts.csv"

    deltas = [
        float(current["pts_time"]) - float(previous["pts_time"])
        for previous, current in zip(frame_rows, frame_rows[1:])
    ]
    expected = 1 / fps if fps else 0.0
    max_error = max((abs(delta - expected) for delta in deltas), default=0.0)
    unique_deltas = sorted({round(delta, 6) for delta in deltas if delta > 0})
    timing_summary = {
        "frame_pts_csv": str(frame_pts_path),
        "timestamp_rows": len(frame_rows),
        "expected_frame_delta_s": round(expected, 6) if expected else "",
        "unique_positive_deltas": unique_deltas[:12],
        "unique_positive_delta_count": len(unique_deltas),
        "max_delta_error_s": round(max_error, 6),
        "timing_verdict": "vfr_or_irregular" if max_error > max(0.002, expected * 0.2) else "likely_cfr",
    }
    return frame_rows, timing_summary


def make_clip(video: Path, out_dir: Path, start: float | None, duration: float | None) -> Path:
    """Cut a losslessly-encoded working clip so every later stage agrees on frames.

    Trimming inside each ffmpeg/ffprobe call separately invites off-by-one
    disagreements between the PTS table and the extracted PNGs. Cutting once up
    front keeps frame indices, timestamps, and contact sheets aligned. FFV1 is
    lossless, so the analysis sees the source pixels, not a second generation of
    compression artifacts.
    """
    clip = out_dir / "source_clip.mkv"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:g}"]
    cmd += ["-i", str(video)]
    if duration is not None:
        cmd += ["-t", f"{duration:g}"]
    cmd += ["-map", "0:v:0", "-an", "-c:v", "ffv1", "-level", "3", str(clip)]
    run(cmd)
    return clip


def extract_frames(video: Path, frames_dir: Path, roi: tuple[int, int, int, int] | None = None) -> None:
    frames_dir.mkdir(parents=True, exist_ok=True)
    vf = crop_filter(roi)
    vf_args = ["-vf", vf] if vf else []
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-map",
            "0:v:0",
            *vf_args,
            "-fps_mode",
            "passthrough",
            "-frame_pts",
            "1",
            str(frames_dir / "frame_%06d.png"),
        ]
    )


def make_contact_sheets(
    video: Path,
    out_dir: Path,
    sample_fps: float,
    roi: tuple[int, int, int, int] | None = None,
) -> tuple[list[Path], list[Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    fps_expr = f"fps={sample_fps:g}"
    crop = crop_filter(roi)
    prefix = f"{crop}," if crop else ""
    contact_pattern = out_dir / "contact_%03d.jpg"
    diff_pattern = out_dir / "diff_%03d.jpg"
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            f"{prefix}{fps_expr},scale=320:-1,tile=5x6",
            "-q:v",
            "3",
            str(contact_pattern),
        ]
    )
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            f"{prefix}tblend=all_mode=difference,format=gray,{fps_expr},scale=320:-1,tile=5x6",
            "-q:v",
            "4",
            str(diff_pattern),
        ]
    )
    return sorted(out_dir.glob("contact_*.jpg")), sorted(out_dir.glob("diff_*.jpg"))


def image_hash(path: Path, max_size: int = 96) -> str:
    with Image.open(path) as raw:
        image = raw.convert("RGB")
        image.thumbnail((max_size, max_size))
        return hashlib.sha1(image.tobytes()).hexdigest()


def connected_components(mask: Image.Image, min_pixels: int = 12) -> list[dict]:
    width, height = mask.size
    pixels = mask.load()
    visited: set[tuple[int, int]] = set()
    components: list[dict] = []
    for y in range(height):
        for x in range(width):
            if pixels[x, y] == 0 or (x, y) in visited:
                continue
            queue: deque[tuple[int, int]] = deque([(x, y)])
            visited.add((x, y))
            min_x = max_x = x
            min_y = max_y = y
            count = 0
            sum_x = 0
            sum_y = 0
            while queue:
                px, py = queue.popleft()
                count += 1
                sum_x += px
                sum_y += py
                min_x = min(min_x, px)
                max_x = max(max_x, px)
                min_y = min(min_y, py)
                max_y = max(max_y, py)
                for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                    if nx < 0 or ny < 0 or nx >= width or ny >= height:
                        continue
                    if pixels[nx, ny] == 0 or (nx, ny) in visited:
                        continue
                    visited.add((nx, ny))
                    queue.append((nx, ny))
            if count >= min_pixels:
                components.append(
                    {
                        "bbox": (min_x, min_y, max_x + 1, max_y + 1),
                        "pixels": count,
                        "centroid_x": sum_x / count,
                        "centroid_y": sum_y / count,
                    }
                )
    components.sort(key=lambda item: item["pixels"], reverse=True)
    return components


def image_diff_metrics(
    previous: Path,
    current: Path,
    previous_hash: str = "",
    current_hash: str = "",
    with_components: bool = True,
) -> dict:
    with Image.open(previous) as a_raw, Image.open(current) as b_raw:
        analysis_width = 240
        a = a_raw.convert("L")
        b = b_raw.convert("L")
        scale = analysis_width / max(a.width, 1)
        analysis_height = max(1, int(a.height * scale))
        a = a.resize((analysis_width, analysis_height))
        b = b.resize((analysis_width, analysis_height))
        diff = ImageChops.difference(a, b).filter(ImageFilter.MedianFilter(3))
        stat = ImageStat.Stat(diff)
        mean = float(stat.mean[0])
        max_diff = float(diff.getextrema()[1])
        threshold = 10
        mask = diff.point(lambda px: 255 if px >= threshold else 0)
        mask = mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
        bbox = mask.getbbox()
        changed_pixels = int((ImageStat.Stat(mask).sum[0] or 0) / 255)
        changed_fraction = changed_pixels / float(analysis_width * analysis_height)
        centroid_x = ""
        centroid_y = ""
        if bbox:
            x1, y1, x2, y2 = bbox
            centroid_x = round((x1 + x2) / (2 * analysis_width), 4)
            centroid_y = round((y1 + y2) / (2 * analysis_height), 4)
            bbox_value = f"{x1},{y1},{x2},{y2}"
        else:
            bbox_value = ""
        components = (
            connected_components(mask, min_pixels=max(10, int(analysis_width * analysis_height * 0.0007)))
            if bbox and with_components
            else []
        )
        return {
            "analysis_width": analysis_width,
            "analysis_height": analysis_height,
            "mean_diff": round(mean, 4),
            "max_diff": round(max_diff, 4),
            "duplicate_hash": previous_hash == current_hash if previous_hash and current_hash else "",
            "changed_bbox": bbox_value,
            "changed_fraction": round(changed_fraction, 6),
            "centroid_x": centroid_x,
            "centroid_y": centroid_y,
            "components": components,
        }


def build_segments(rows: list[dict], threshold: float, quiet_frames: int = 4, min_active_frames: int = 3) -> list[dict]:
    segments: list[dict] = []
    start: dict | None = None
    last_active: dict | None = None
    quiet_count = 0
    for row in rows:
        is_active = float(row["mean_diff"]) >= threshold
        if is_active:
            if start is None:
                start = row
            last_active = row
            quiet_count = 0
            continue
        if start is not None:
            quiet_count += 1
            if quiet_count > quiet_frames and last_active is not None:
                frames = int(last_active["frame"]) - int(start["frame"]) + 1
                if frames >= min_active_frames:
                    segments.append(
                        {
                            "start_frame": int(start["frame"]),
                            "end_frame": int(last_active["frame"]),
                            "start_time_s": start["time_s"],
                            "end_time_s": last_active["time_s"],
                            "duration_s": round(float(last_active["time_s"]) - float(start["time_s"]), 5),
                        }
                    )
                start = None
                last_active = None
                quiet_count = 0
    if start is not None and last_active is not None:
        frames = int(last_active["frame"]) - int(start["frame"]) + 1
        if frames >= min_active_frames:
            segments.append(
                {
                    "start_frame": int(start["frame"]),
                    "end_frame": int(last_active["frame"]),
                    "start_time_s": start["time_s"],
                    "end_time_s": last_active["time_s"],
                    "duration_s": round(float(last_active["time_s"]) - float(start["time_s"]), 5),
                }
            )
    return segments


def make_overlay_artifacts(frames: list[Path], rows: list[dict], overlays_dir: Path) -> list[Path]:
    if not PIL_AVAILABLE:
        return []
    overlays_dir.mkdir(parents=True, exist_ok=True)
    peaks = sorted(rows, key=lambda row: float(row["mean_diff"]), reverse=True)[:12]
    overlay_paths: list[Path] = []
    for row in peaks:
        frame_index = int(row["frame"])
        if frame_index < 0 or frame_index >= len(frames):
            continue
        bbox = str(row.get("changed_bbox") or "")
        if not bbox:
            continue
        with Image.open(frames[frame_index]) as raw:
            image = raw.convert("RGB")
            scale_x = image.width / int(row.get("analysis_width") or image.width)
            scale_y = image.height / int(row.get("analysis_height") or image.height)
            try:
                x1, y1, x2, y2 = (int(value) for value in bbox.split(","))
            except ValueError:
                continue
            draw = ImageDraw.Draw(image)
            draw.rectangle((x1 * scale_x, y1 * scale_y, x2 * scale_x, y2 * scale_y), outline=(0, 255, 190), width=4)
            draw.text((12, 12), f"f{frame_index} t={row['time_s']} diff={row['mean_diff']}", fill=(0, 255, 190))
            out_path = overlays_dir / f"overlay_{frame_index:06d}.jpg"
            image.save(out_path, quality=88)
            overlay_paths.append(out_path)
    return overlay_paths


def analyze_motion(
    frames_dir: Path,
    analysis_dir: Path,
    fps: float,
    frame_rows: list[dict] | None = None,
    with_components: bool = True,
) -> dict:
    analysis_dir.mkdir(parents=True, exist_ok=True)
    frames = sorted(frames_dir.glob("frame_*.png"))
    metrics_path = analysis_dir / "motion.csv"
    components_path = analysis_dir / "components.csv"
    summary = {
        "pil_available": PIL_AVAILABLE,
        "frames_analyzed": len(frames),
        "active_start_frame": None,
        "active_end_frame": None,
        "peak_motion_frame": None,
        "motion_threshold": None,
        "high_motion_threshold": None,
        "duplicate_frame_pairs": 0,
        "duplicate_frame_fraction": 0.0,
        "segments": [],
        "high_motion_segments": [],
    }
    if not PIL_AVAILABLE:
        sys.stderr.write(
            "Pillow is not installed, so frames and contact sheets were produced but no\n"
            "motion metrics, masks, or keyframes. Install it for the full evidence set:\n"
            "  python3 -m pip install --user pillow\n"
        )
        return summary
    if len(frames) < 2:
        return summary

    rows: list[dict] = []
    component_rows: list[dict] = []
    raw_diffs: list[float] = []
    hashes = [image_hash(path) for path in frames]
    for index in range(1, len(frames)):
        metric = image_diff_metrics(
            frames[index - 1], frames[index], hashes[index - 1], hashes[index], with_components
        )
        metric["frame"] = index
        metric["frame_file"] = frames[index].name
        if frame_rows and index < len(frame_rows):
            metric["time_s"] = frame_rows[index]["pts_time"]
            previous_time = float(frame_rows[index - 1]["pts_time"])
            metric["delta_time_s"] = round(float(metric["time_s"]) - previous_time, 6)
        else:
            metric["time_s"] = round(index / fps, 5) if fps else 0
            metric["delta_time_s"] = round(1 / fps, 6) if fps else ""
        rows.append(metric)
        raw_diffs.append(float(metric["mean_diff"]))
        if metric.get("duplicate_hash") is True:
            summary["duplicate_frame_pairs"] += 1
        for component_index, component in enumerate(metric.get("components") or []):
            x1, y1, x2, y2 = component["bbox"]
            component_rows.append(
                {
                    "frame": index,
                    "time_s": metric["time_s"],
                    "component": component_index,
                    "pixels": component["pixels"],
                    "bbox": f"{x1},{y1},{x2},{y2}",
                    "centroid_x": round(component["centroid_x"] / metric["analysis_width"], 4),
                    "centroid_y": round(component["centroid_y"] / metric["analysis_height"], 4),
                }
            )

    if raw_diffs:
        sorted_diffs = sorted(raw_diffs)
        median = sorted_diffs[len(sorted_diffs) // 2]
        peak = max(raw_diffs)
        threshold = max(1.25, median + (peak - median) * 0.08)
        high_threshold = max(threshold, median + (peak - median) * 0.18)
        active = [row for row in rows if float(row["mean_diff"]) >= threshold]
        summary["motion_threshold"] = round(threshold, 4)
        summary["high_motion_threshold"] = round(high_threshold, 4)
        if active:
            summary["active_start_frame"] = int(active[0]["frame"])
            summary["active_end_frame"] = int(active[-1]["frame"])
            summary["active_start_time_s"] = active[0]["time_s"]
            summary["active_end_time_s"] = active[-1]["time_s"]
            summary["active_duration_s"] = round(float(active[-1]["time_s"]) - float(active[0]["time_s"]), 5)
        peak_index = raw_diffs.index(peak)
        summary["peak_motion_frame"] = int(rows[peak_index]["frame"])
        summary["segments"] = build_segments(rows, threshold)
        summary["high_motion_segments"] = build_segments(rows, high_threshold)
    summary["duplicate_frame_fraction"] = round(summary["duplicate_frame_pairs"] / max(1, len(rows)), 6)

    with metrics_path.open("w", newline="", encoding="utf-8") as handle:
        fieldnames = [
            "frame",
            "frame_file",
            "time_s",
            "delta_time_s",
            "mean_diff",
            "max_diff",
            "duplicate_hash",
            "changed_fraction",
            "changed_bbox",
            "centroid_x",
            "centroid_y",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})

    with components_path.open("w", newline="", encoding="utf-8") as handle:
        fieldnames = ["frame", "time_s", "component", "pixels", "bbox", "centroid_x", "centroid_y"]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(component_rows)

    keyframes = choose_keyframes(frames, summary)
    summary["keyframes"] = [str(path) for path in keyframes]
    overlay_paths = make_overlay_artifacts(frames, rows, analysis_dir / "bbox_overlays")
    summary["bbox_overlays"] = [str(path) for path in overlay_paths]
    return summary


def choose_keyframes(frames: list[Path], summary: dict) -> list[Path]:
    if not frames:
        return []
    indices = {0, len(frames) - 1}
    for key in ("active_start_frame", "active_end_frame", "peak_motion_frame"):
        value = summary.get(key)
        if isinstance(value, int):
            indices.add(max(0, min(len(frames) - 1, value)))
    for segment in (summary.get("high_motion_segments") or summary.get("segments") or [])[:8]:
        for key in ("start_frame", "end_frame"):
            value = segment.get(key)
            if isinstance(value, int):
                indices.add(max(0, min(len(frames) - 1, value)))
    return [frames[index] for index in sorted(indices)]


def write_report(video: Path, out_dir: Path, metadata: dict, motion: dict, contacts: list[Path], diffs: list[Path]) -> Path:
    analysis_dir = out_dir / "analysis"
    report_path = analysis_dir / "animation_report.md"
    active_start = motion.get("active_start_frame")
    active_end = motion.get("active_end_frame")
    # Prefer measured timestamps. Dividing a frame count by nominal fps is wrong
    # the moment the capture is variable-frame-rate, which screen recordings
    # routinely are.
    active_duration = ""
    if motion.get("active_duration_s") is not None:
        active_duration = f"{motion['active_duration_s']}s measured"
    elif isinstance(active_start, int) and isinstance(active_end, int) and metadata.get("fps"):
        active_duration = f"{max(0, active_end - active_start) / metadata['fps']:.3f}s assuming CFR"
    report = [
        "# Animation Break Report",
        "",
        f"- Source: `{video}`",
        f"- Output: `{out_dir}`",
    ]
    if metadata.get("working_clip"):
        report.append(
            f"- Working clip: `{metadata['working_clip']}` "
            f"(lossless, starts at {metadata.get('clip_start_offset_s', 0)}s of source; "
            "add that offset to map report times back to the original)"
        )
    report += [
        f"- Size: {metadata['width']}x{metadata['height']}",
        f"- ROI: `{metadata.get('roi', 'full frame')}`",
        f"- FPS: {metadata['fps']:.4f}",
        f"- Duration: {metadata['duration']:.3f}s",
        f"- Container frame count: {metadata['frame_count_estimate']}",
        f"- Frames actually decoded: {motion.get('frames_analyzed', 0)}",
        f"- Timestamp verdict: {metadata.get('timing', {}).get('timing_verdict', 'unknown')}",
        f"- Duplicate frame pairs: {motion.get('duplicate_frame_pairs', 0)} ({motion.get('duplicate_frame_fraction', 0)})",
        f"- Active frame range: {active_start} to {active_end}" + (f" ({active_duration})" if active_duration else ""),
        f"- Peak motion frame: {motion.get('peak_motion_frame')}",
        f"- Frame/timestamp alignment: {metadata.get('timing', {}).get('frame_alignment', {}).get('aligned', 'unknown')}",
        f"- Motion threshold: {motion.get('motion_threshold')}",
        f"- High-motion threshold: {motion.get('high_motion_threshold')}",
        "",
        "## Motion Segments",
        "",
    ]
    segments = motion.get("segments") or []
    if segments:
        for segment in segments[:20]:
            report.append(
                f"- f{segment['start_frame']} to f{segment['end_frame']} "
                f"({segment['start_time_s']}s to {segment['end_time_s']}s, {segment['duration_s']}s)"
            )
    else:
        report.append("- No debounced motion segments detected.")
    report.extend(["", "## Artifacts", ""])
    if contacts:
        report.append(f"- Overview contact sheet: `{contacts[0]}`")
    if diffs:
        report.append(f"- Difference contact sheet: `{diffs[0]}`")
    report.append(f"- Frame PTS CSV: `{analysis_dir / 'frame_pts.csv'}`")
    report.append(f"- Motion CSV: `{analysis_dir / 'motion.csv'}`")
    report.append(f"- Components CSV: `{analysis_dir / 'components.csv'}`")
    keyframes = motion.get("keyframes") or []
    if keyframes:
        report.append("- Keyframes:")
        for path in keyframes:
            report.append(f"  - `{path}`")
    overlays = motion.get("bbox_overlays") or []
    if overlays:
        report.append("- BBox overlays:")
        for path in overlays[:8]:
            report.append(f"  - `{path}`")
    report.extend(
        [
            "",
            "## How To Interpret",
            "",
            "- The active range estimates when visible motion starts and settles.",
            "- `frame` columns are decode positions; open the file named in `frame_file`. PTS-named "
            "PNGs are not numbered contiguously, so `frame_<N>.png` is usually not row N.",
            "- A container frame count above the decoded count means the container metadata is "
            "optimistic. Trust the decoded timestamps, not nominal fps.",
            "- The peak frame often marks the fastest expansion, collapse, or crossfade.",
            "- Compare centroid movement and changed bounding boxes in `motion.csv` to infer translation, scale, or reveal direction.",
            "- Use `components.csv` to separate independent moving regions before fitting a UI property curve.",
            "- If the input is a desktop recording, re-run with `--roi x,y,w,h` around the target UI before drawing conclusions.",
            "- Run a capture-compare pass after implementation for a closer match.",
            "",
        ]
    )
    report_path.write_text("\n".join(report), encoding="utf-8")
    return report_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Break a UI animation video into timestamped frames, masks, and motion metrics.")
    parser.add_argument("video", type=Path, help="Absolute or relative path to the source video")
    parser.add_argument("--out", type=Path, default=None, help="Output directory")
    parser.add_argument("--sample-fps", type=float, default=None, help="FPS for contact sheets. Defaults to min(native fps, 12).")
    parser.add_argument("--roi", default=None, help="Optional analysis crop as x,y,width,height before frame extraction.")
    parser.add_argument("--start", type=float, default=None, help="Trim: start offset in seconds before analysis.")
    parser.add_argument("--duration", type=float, default=None, help="Trim: seconds to analyze from --start.")
    parser.add_argument(
        "--max-frames",
        type=int,
        default=900,
        help="Refuse to analyze more frames than this. Raise it, or narrow with --start/--duration.",
    )
    parser.add_argument(
        "--no-components",
        action="store_true",
        help="Skip per-frame connected-component labeling. Much faster; drops components.csv detail.",
    )
    args = parser.parse_args()

    require_tool("ffmpeg")
    require_tool("ffprobe")

    video = args.video.expanduser().resolve()
    if not video.exists():
        raise SystemExit(f"Video not found: {video}")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    default_root = Path(tempfile.gettempdir()) / "animation-break"
    out_dir = (args.out or default_root / f"{video.stem}-{stamp}").expanduser().resolve()
    frames_dir = out_dir / "frames"
    contact_dir = out_dir / "contact_sheets"
    analysis_dir = out_dir / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    source = video
    if args.start is not None or args.duration is not None:
        source = make_clip(video, out_dir, args.start, args.duration)

    metadata = probe(source)
    metadata["source_video"] = str(video)
    if source != video:
        metadata["working_clip"] = str(source)
        metadata["clip_start_offset_s"] = args.start or 0.0
    roi = parse_roi(args.roi)
    if roi:
        metadata["roi"] = {"x": roi[0], "y": roi[1], "width": roi[2], "height": roi[3]}

    estimated = metadata["frame_count_estimate"]
    if estimated > args.max_frames:
        raise SystemExit(
            f"{estimated} frames exceeds --max-frames {args.max_frames}.\n"
            "Frame extraction and mask analysis are per-frame, so long captures get slow and large.\n"
            "Narrow the window with --start/--duration, crop with --roi, or raise --max-frames."
        )

    frame_rows, timing = probe_frame_timestamps(source, analysis_dir, metadata["fps"])
    metadata["timing"] = timing
    sample_fps = args.sample_fps or min(max(metadata["fps"], 1), 12)
    (analysis_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    extract_frames(source, frames_dir, roi)
    metadata["timing"]["frame_alignment"] = attach_frame_files(frame_rows, frames_dir, analysis_dir)
    (analysis_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    contacts, diffs = make_contact_sheets(source, contact_dir, sample_fps, roi)
    motion = analyze_motion(frames_dir, analysis_dir, metadata["fps"], frame_rows, not args.no_components)
    (analysis_dir / "keyframes.json").write_text(json.dumps(motion, indent=2), encoding="utf-8")
    report = write_report(video, out_dir, metadata, motion, contacts, diffs)

    print(report)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        sys.stderr.write(error.stderr or str(error))
        raise SystemExit(error.returncode)
