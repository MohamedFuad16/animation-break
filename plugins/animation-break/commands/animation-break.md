---
description: Reverse-engineer a UI animation from a local video into a measured, implementable motion plan.
argument-hint: <video path> [target surface, e.g. SwiftUI | CSS | React]
allowed-tools: Bash, Read, Glob, Grep, Edit, Write
---

Break down the animation in this video and turn it into an implementable motion plan: $ARGUMENTS

Follow the `animation-break` skill's Core Workflow. Specifically:

1. Resolve the video path. If none was given above, ask for it and stop.
2. Run the bundled helper on it, then read `analysis/animation_report.md` before anything else.
3. If the capture is a desktop recording, or the changed regions are dominated by cursor / chrome / scrolling, re-run with `--roi` around the actual subject before drawing conclusions. Use `--start`/`--duration` to isolate the interaction from a long recording.
4. Report using the skill's Output Template, with per-dimension confidence.
5. Only implement if the user asked for it, or if the target surface is unambiguous from the repo. State which primitives you matched to and what remains uncertain.

Do not claim a match you have not measured. Timing and geometry come from the artifacts; easing is an inference — label it as one.
