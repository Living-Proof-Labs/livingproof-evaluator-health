# SPDX-License-Identifier: Apache-2.0
"""Static, recorded-sample-only Health timeline charts."""

from __future__ import annotations

import math
from xml.etree import ElementTree as ET

WIDTH = 820
LEFT, RIGHT = 95, 795


def filename(index: int) -> str:
    if type(index) is not int or index < 1:
        raise ValueError("Invalid trial index")
    return f"health-timeline-trial-{index}.svg"


def _tilt_degrees(quat):
    """Normalize after scaling so extreme finite quaternion norms remain safe."""
    from .metrics import _finite

    if isinstance(quat, dict):
        quat = [quat.get(key) for key in ("w", "x", "y", "z")]
    if not isinstance(quat, (list, tuple)) or len(quat) != 4:
        return None
    values = [_finite(v) for v in quat]
    if any(v is None for v in values):
        return None
    scale = max(abs(v) for v in values)
    if scale == 0:
        return None
    scaled = [v / scale for v in values]
    norm = math.hypot(*scaled)
    x, y = scaled[1] / norm, scaled[2] / norm
    cosine = max(-1.0, min(1.0, 1.0 - 2.0 * (x * x + y * y)))
    return math.degrees(math.acos(cosine))


def render(index: int, snapshots, threshold, clock: str, source: str) -> bytes:
    """Do not join discrete observations or interpolate across missing samples."""
    from .metrics import _finite

    height, tilt, times = [], [], []
    frames = set()
    for snap in snapshots:
        time_ns = int(snap["time_ns"])
        times.append(time_ns)
        items = snap["items"]
        pose = items.get("base_pose")
        tilt_deg = None
        if isinstance(pose, dict):
            pos = pose.get("position")
            if isinstance(pos, dict):
                z = _finite(pos.get("z"))
                if z is not None and pose.get("unit") == "m":
                    frame = pose.get("frame_id")
                    frames.add(frame if isinstance(frame, str) else None)
                    height.append((time_ns, z))
            # The base pose names its frame. Generic sensor orientations are
            # model-specific, so they cannot establish world-referenced tilt.
            if pose.get("frame_id") == "world":
                tilt_deg = _tilt_degrees(pose.get("orientation"))
        if tilt_deg is not None:
            tilt.append((time_ns, tilt_deg))

    ambiguous = bool(height) and frames != {"world"}
    if ambiguous:
        height = []
    start, end = (min(times), max(times)) if times else (0, 0)
    duration = (end - start) / 1e9
    threshold = _finite(threshold)
    svg = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        viewBox=f"0 0 {WIDTH} 500",
        role="img",
        width=str(WIDTH),
        height="500",
        **{"aria-labelledby": "title description"},
    )

    def elem(tag, **attrs):
        return ET.SubElement(svg, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})

    def label(x, y, content, *, size=14, **attrs):
        elem("text", x=x, y=y, font_size=size, fill="#172b42", **attrs).text = content

    elem("title", id="title").text = f"Trial {index} recorded health timeline"
    elem("desc", id="description").text = (
        "Two separate plots: world-Z base position in metres (not height above ground) "
        "with recorded fall threshold if available, "
        "and body tilt in degrees. Marks represent samples only; no interpolation. "
        "Only world-referenced base poses are plotted; missing measurements are not inferred."
    )
    elem("rect", width=WIDTH, height=500, fill="#ffffff")
    label(24, 28, f"Trial {index}: Health timeline", size=21, font_weight="bold")
    label(24, 52, f"{source} — {clock}; marks are recorded samples, not continuous lines.")

    def panel(title, points, top, reference=None, *, fixed_range=None, missing="Not recorded"):
        bottom = top + 126
        label(24, top - 15, title, font_weight="bold")
        values = [v for _, v in points]
        if reference is not None:
            values.append(reference)
        lo, hi = fixed_range or ((min(values), max(values)) if values else (0.0, 1.0))
        if lo == hi:
            # Scale without overflow, including unusually large finite measurements.
            lo, hi = (0.0, hi) if hi > 0 else ((lo, 0.0) if lo < 0 else (-1.0, 1.0))
        scale = max(abs(lo), abs(hi), 1.0)
        a, b = lo / scale, hi / scale

        def y(value):
            fraction = (value / scale - a) / (b - a) if b != a else 0.5
            return bottom - fraction * (bottom - top)

        elem(
            "rect",
            x=LEFT,
            y=top,
            width=RIGHT - LEFT,
            height=bottom - top,
            fill="none",
            stroke="#8092a4",
        )
        for value in (lo, hi):
            label(LEFT - 8, round(y(value) + 4, 1), f"{value:.4g}", text_anchor="end")
        if reference is not None:
            ref_y = round(y(reference), 1)
            elem(
                "line",
                x1=LEFT,
                x2=RIGHT,
                y1=ref_y,
                y2=ref_y,
                stroke="#923c16",
                stroke_width=2,
                stroke_dasharray="6 4",
            )
        if points:
            # Coalesce only marks landing on the same display pixel. Use individual
            # path subpaths, not a polyline implying observations between samples.
            pixels = {
                (
                    round(
                        LEFT
                        + ((t - start) / (end - start) if end != start else 0.5) * (RIGHT - LEFT)
                    ),
                    round(y(v)),
                )
                for t, v in points
            }
            elem(
                "path",
                d=" ".join(f"M{x} {py}h1" for x, py in sorted(pixels)),
                fill="none",
                stroke="#175078",
                stroke_width=3,
                stroke_linecap="round",
            )
        else:
            label((LEFT + RIGHT) // 2, top + 55, missing, text_anchor="middle", size=17)
        label(LEFT, bottom + 20, "0 s" if times else "Time not recorded")
        if times:
            label(RIGHT, bottom + 20, f"{duration:.5g} s", text_anchor="end")
        label(LEFT, bottom + 40, f"{len(points)} of {len(times)} timed samples recorded")

    panel(
        "Base height: world Z (m, not ground clearance)",
        height,
        90,
        threshold,
        missing="Not recorded (mixed, non-world or unknown frames)"
        if ambiguous
        else "Not recorded",
    )
    label(
        LEFT,
        273,
        (
            f"Dashed: recorded fall threshold {threshold:g} m"
            if threshold is not None
            else "Fall threshold not declared"
        ),
    )
    panel("Body tilt from world vertical (deg)", tilt, 310, fixed_range=(0.0, 180.0))
    label((LEFT + RIGHT) // 2, 494, "Elapsed recorded time (s)", text_anchor="middle")
    return ET.tostring(svg, encoding="utf-8", xml_declaration=False)
