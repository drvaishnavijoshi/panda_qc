"""Drawing a case: background (DICOM, mask or blank) plus vector annotations, as a Plotly figure."""
from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
from PIL import Image

MAX_BG_WIDTH = 1800          # background is downsampled for speed; annotations stay at full resolution
FLAG_COLOUR = "#E5484D"
FALLBACK = {"point": "#E69F00", "line": "#D55E00", "polyline": "#F0E442", "box": "#56B4E9",
            "roi_rect": "#56B4E9", "polygon": "#009E73"}


def _hex_to_rgb(h):
    h = (h or "#888888").lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def load_dicom_array(path) -> np.ndarray:
    import pydicom
    ds = pydicom.dcmread(str(path))
    a = ds.pixel_array.astype(np.float32)
    if a.ndim == 3 and a.shape[-1] in (3, 4):
        a = a[..., :3].mean(-1)
    a = a * float(getattr(ds, "RescaleSlope", 1) or 1) + float(getattr(ds, "RescaleIntercept", 0) or 0)
    lo, hi = np.percentile(a, (0.5, 99.5))
    a = np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1)
    if str(getattr(ds, "PhotometricInterpretation", "")).upper() == "MONOCHROME1":
        a = 1 - a
    return (a * 255).astype(np.uint8)


def mask_rgb(mask_path, classmap) -> tuple[np.ndarray, np.ndarray]:
    m = np.array(Image.open(mask_path))
    pal = np.zeros((256, 3), np.uint8)
    for c in (classmap or {}).get("classes", []):
        pal[c["index"]] = _hex_to_rgb(c.get("colour"))
    return pal[m], m > 0


def background(width, height, dicom=None, mask_path=None, classmap=None, mask_alpha=0.35, mode="auto"):
    """Return an RGB uint8 background at full image size (downsampled later)."""
    if mode in ("auto", "dicom") and dicom is not None:
        bg = np.repeat(dicom[..., None], 3, axis=2).astype(np.float32)
        if mask_path is not None and mask_alpha > 0:
            rgb, on = mask_rgb(mask_path, classmap)
            if rgb.shape[:2] == bg.shape[:2]:
                bg[on] = (1 - mask_alpha) * bg[on] + mask_alpha * rgb[on]
        return bg.astype(np.uint8)
    bg = np.full((height, width, 3), 24, np.uint8)
    if mode in ("auto", "mask") and mask_path is not None:
        rgb, on = mask_rgb(mask_path, classmap)
        if rgb.shape[:2] == bg.shape[:2]:
            bg[on] = (0.45 * rgb[on] + 0.55 * 24).astype(np.uint8)
    return bg


def _downsample(rgb):
    h, w = rgb.shape[:2]
    if w <= MAX_BG_WIDTH:
        return rgb, 1.0
    f = w / MAX_BG_WIDTH
    small = Image.fromarray(rgb).resize((MAX_BG_WIDTH, int(round(h / f))), Image.BILINEAR)
    return np.array(small), f


def region_for(case, view, width, height, pad=60):
    """x/y ranges for the requested view."""
    if view == "Full image":
        return (0, width), (height, 0)
    pts = []
    sides = {"Right side": ("R",), "Left side": ("L",)}.get(view, ("R", "L", "M", "NA"))
    for o in case.objects:
        if o["presence"] == "present" and o["points"] and o["side"] in sides:
            pts.extend(o["points"])
    if not pts:
        return (0, width), (height, 0)
    a = np.array(pts)
    x0, y0 = a.min(0) - pad
    x1, y1 = a.max(0) + pad
    # keep the panoramic aspect from getting too extreme
    if (x1 - x0) < 1.6 * (y1 - y0):
        cx = (x0 + x1) / 2
        half = 0.8 * (y1 - y0)
        x0, x1 = cx - half, cx + half
    return (max(0, x0), min(width, x1)), (min(height, y1), max(0, y0))


def figure(case, bg_rgb, flagged_ids=(), view="Full image", hidden_classes=(), height_px=640, label_points=True):
    H, W = bg_rgb.shape[:2]
    small, f = _downsample(bg_rgb)
    fig = go.Figure(go.Image(z=small, x0=f / 2, y0=f / 2, dx=f, dy=f, hoverinfo="skip"))
    flagged_ids = set(flagged_ids)
    seen_groups = set()
    for o in case.objects:
        if o["presence"] != "present" or not o["points"] or o["class_key"] in hidden_classes:
            continue
        pts = np.asarray(o["points"], float)
        g = o["geometry_type"]
        if g in ("box", "roi_rect") and len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            pts = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]])
        elif g == "polygon" and len(pts) > 2:
            pts = np.vstack([pts, pts[:1]])
        flag = o["id"] in flagged_ids
        colour = FLAG_COLOUR if flag else (o.get("colour") or FALLBACK.get(g, "#AAAAAA"))
        group = o["class_key"]
        name = f"{o['display']}"
        hover = f"<b>{o['display']}</b> ({o['side']})<br>{o['id']}<extra></extra>"
        common = dict(legendgroup=group, name=name, showlegend=group not in seen_groups, hovertemplate=hover)
        seen_groups.add(group)
        if g == "point" or len(pts) == 1:
            fig.add_trace(go.Scatter(x=pts[:, 0], y=pts[:, 1], mode="markers+text" if label_points else "markers",
                                     text=[f"{o['side']}"] if label_points else None, textposition="middle right",
                                     textfont=dict(color=colour, size=10),
                                     marker=dict(size=11 if flag else 8, color=colour, symbol="x" if flag else "circle",
                                                 line=dict(width=1, color="black")), **common))
        else:
            fig.add_trace(go.Scatter(x=pts[:, 0], y=pts[:, 1], mode="lines+markers" if g == "line" else "lines",
                                     line=dict(color=colour, width=4 if flag else 2, dash="solid"),
                                     marker=dict(size=5, color=colour), **common))
    (x0, x1), (y0, y1) = region_for(case, view, W, H)
    fig.update_xaxes(range=[x0, x1], showgrid=False, zeroline=False, visible=False, constrain="domain")
    fig.update_yaxes(range=[y0, y1], showgrid=False, zeroline=False, visible=False, scaleanchor="x", scaleratio=1)
    fig.update_layout(height=height_px, margin=dict(l=0, r=0, t=0, b=0), dragmode="pan",
                      paper_bgcolor="#14171C", plot_bgcolor="#14171C",
                      legend=dict(orientation="h", y=-0.02, yanchor="top", x=0, font=dict(size=11, color="#C9CED6"),
                                  bgcolor="rgba(0,0,0,0)"),
                      hoverlabel=dict(font_size=12))
    return fig
