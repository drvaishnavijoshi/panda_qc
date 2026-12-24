"""Core of PANDA-QC: load an ARIA export folder, recompute measurements, run configurable checks.

Kept free of Streamlit so it can be imported and tested on its own:
    from qc_core import load_export, run_checks, default_config
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

SEVERITIES = ["RETURN", "CHECK", "INFO", "OFF"]
VERDICT_ORDER = {"RETURN": 0, "CHECK": 1, "ACCEPT": 2, "NO ANNOTATION FILE": 3, "NOT SUBMITTED": 4}

# --------------------------------------------------------------------------------------
# Check registry. Every check has a severity the user can change and optional numeric
# parameters (in image pixels unless stated). The UI is generated from this list.
# --------------------------------------------------------------------------------------
CHECKS = [
    dict(id="missing_required", label="Required object missing",
         help="A required class has neither an annotation nor an explicit omission state.",
         severity="RETURN", params={}),
    dict(id="required_omitted", label="Required object marked absent",
         help="A required class was explicitly marked not visible / not assessable.",
         severity="INFO", params={}),
    dict(id="empty_object", label="Empty object",
         help="An object is marked present but has no points (lost or never drawn geometry).",
         severity="RETURN", params={}),
    dict(id="duplicate_object", label="Duplicate object",
         help="More than one drawn object of the same class on the same side.",
         severity="CHECK", params={}),
    dict(id="laterality", label="Left/right swapped",
         help="Patient right should appear on the image left: right foramen x < left foramen x.",
         severity="RETURN", params={}),
    dict(id="side_label", label="Object on the wrong side",
         help="A right/left object lies on the opposite half of the image (side label swapped).",
         severity="RETURN", params={}),
    dict(id="border_coverage", label="Cortex border stops short of foramen",
         help="Periosteal/endosteal border tracing should extend past the mental foramen.",
         severity="CHECK", params={"margin_px": (20.0, 0.0, 200.0, 5.0)}),
    dict(id="foramen_order", label="Foramen points out of order",
         help="Superior margin must be above the centre, and the centre above the inferior margin.",
         severity="RETURN", params={}),
    dict(id="foramen_small", label="Foramen very small",
         help="Superior-to-inferior margin distance below the threshold; margins may be misplaced.",
         severity="CHECK", params={"min_height_px": (18.0, 5.0, 60.0, 1.0)}),
    dict(id="mcw_offset", label="MCW line away from foramen",
         help="Horizontal distance between the MCW line midpoint and the mental foramen centre.",
         severity="CHECK", params={"max_offset_px": (60.0, 10.0, 300.0, 5.0)}),
    dict(id="mcw_offset_far", label="MCW line far from foramen",
         help="Same measure, stricter tier: the line was almost certainly drawn at the wrong site.",
         severity="RETURN", params={"max_offset_px": (100.0, 20.0, 400.0, 5.0)}),
    dict(id="mcw_on_borders", label="MCW ends not on cortex borders",
         help="One MCW endpoint should touch the periosteal border and the other the endosteal border.",
         severity="CHECK", params={"tolerance_px": (8.0, 1.0, 40.0, 1.0)}),
    dict(id="pmi_start", label="PMI line not starting at foramen margin",
         help="Top of each PMI height line should sit on its own foramen margin point.",
         severity="RETURN", params={"tolerance_px": (10.0, 1.0, 50.0, 1.0)}),
    dict(id="pmi_on_border", label="PMI line not reaching inferior border",
         help="Bottom of each PMI height line should touch the periosteal (inferior) border.",
         severity="CHECK", params={"tolerance_px": (8.0, 1.0, 40.0, 1.0)}),
    dict(id="pmi_order", label="PMI inferior height >= superior height",
         help="The inferior-margin height must be shorter than the superior-margin height.",
         severity="RETURN", params={}),
    dict(id="perpendicular", label="Line not perpendicular to border",
         help="Angle between an MCW/PMI line and the normal to the inferior border at its foot.",
         severity="CHECK", params={"max_angle_deg": (25.0, 5.0, 60.0, 1.0)}),
    dict(id="antegonial_position", label="Antegonial point behind gonion",
         help="The antegonial notch lies anterior to gonion (towards the midline).",
         severity="RETURN", params={}),
    dict(id="side_asymmetry", label="Left/right height asymmetry",
         help="Ratio of left to right foramen-to-border (PMI superior) height.",
         severity="CHECK", params={"max_ratio": (1.30, 1.05, 2.0, 0.05)}),
    dict(id="pmi_range", label="PMI outside plausible range",
         help="Recomputed PMI (inferior and superior) outside the range.",
         severity="CHECK", params={"min": (0.15, 0.0, 0.5, 0.01), "max": (0.50, 0.2, 1.0, 0.01)}),
    dict(id="calc_mismatch", label="ARIA value differs from recomputed",
         help="ARIA's exported PMI differs from the value recomputed from the geometry (software check).",
         severity="CHECK", params={"tolerance": (0.002, 0.0001, 0.05, 0.0005)}),
    dict(id="mci_side_diff", label="MCI grade differs by side",
         help="Right and left MCI grades are not the same.", severity="INFO", params={}),
    dict(id="mci_unlinked", label="MCI grade without a region",
         help="An MCI grade was recorded on a side that has no MCI assessment region drawn. Grades are matched to "
              "regions by side; ARIA only stores an explicit link when the region is drawn before the grade.",
         severity="INFO", params={}),
    dict(id="duplicate_image", label="Same radiograph as another case",
         help="Perceptual-hash distance at or below the threshold.",
         severity="INFO", params={"max_hamming": (8.0, 0.0, 20.0, 1.0)}),
]
CHECK_BY_ID = {c["id"]: c for c in CHECKS}

DEFAULT_REQUIRED = [
    "mental_foramen_centre", "mental_foramen_superior", "mental_foramen_inferior",
    "periosteal_border", "endosteal_border", "mcw_line", "pmi_superior_line", "pmi_inferior_line",
    "gonion", "antegonial_point", "mci_region",
]
BILATERAL_SIDES = ("R", "L")
MIDLINE_CLASSES = {"menton", "mandible_whole", "symphysis_roi", "free_measurement", "free_area"}


def default_config() -> dict:
    return {
        "severity": {c["id"]: c["severity"] for c in CHECKS},
        "params": {c["id"]: {k: v[0] for k, v in c["params"].items()} for c in CHECKS},
        "required_classes": list(DEFAULT_REQUIRED),
        "mm_per_px": 0.076076,
    }


def merge_config(saved: dict | None) -> dict:
    cfg = default_config()
    if not saved:
        return cfg
    cfg["severity"].update({k: v for k, v in saved.get("severity", {}).items() if k in cfg["severity"]})
    for cid, p in saved.get("params", {}).items():
        if cid in cfg["params"]:
            cfg["params"][cid].update({k: v for k, v in p.items() if k in cfg["params"][cid]})
    cfg["required_classes"] = saved.get("required_classes", cfg["required_classes"])
    cfg["mm_per_px"] = saved.get("mm_per_px", cfg["mm_per_px"])
    return cfg


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------
@dataclass
class Case:
    pseudonym: str
    meta: dict
    objects: list  # dicts with class_key, side, geometry_type, points (list of [x,y]), presence, id
    labels: list
    omissions: list
    measurements: list = field(default_factory=list)
    mask_path: Path | None = None
    classmap: dict | None = None

    def get(self, class_key, side=None, present_only=True):
        out = [o for o in self.objects if o["class_key"] == class_key and (side is None or o["side"] == side)]
        if present_only:
            out = [o for o in out if o["presence"] == "present" and len(o["points"]) > 0]
        return out

    def one(self, class_key, side=None):
        r = self.get(class_key, side)
        return r[0] if r else None


@dataclass
class Export:
    root: Path
    cases: dict            # pseudonym -> Case
    case_table: pd.DataFrame
    tables: dict           # name -> DataFrame (whatever tables/ contained)
    coco: dict | None
    warnings: list


def find_export_root(path: Path) -> Path:
    """Accept the export folder itself or any parent of it (zip extracts often nest a level)."""
    path = Path(path)
    for cand in [path, *sorted(path.glob("*/")), *sorted(path.glob("*/*/"))]:
        if (cand / "annotations").is_dir() or (cand / "tables").is_dir():
            return cand
    raise FileNotFoundError(f"No 'annotations' or 'tables' folder found under {path}")


def _read_csv(p: Path) -> pd.DataFrame:
    return pd.read_csv(p, encoding="utf-8-sig")


def _objects_from_json(doc: dict) -> list:
    out = []
    for a in doc.get("annotations", []):
        pts = a.get("points") or []
        if not pts and a.get("coordinates"):
            c = a["coordinates"]
            pts = [[c[i], c[i + 1]] for i in range(0, len(c) - 1, 2)]
        out.append(dict(id=a.get("id"), class_key=a.get("class_key"), side=a.get("side") or "NA",
                        geometry_type=a.get("geometry_type"), points=[list(map(float, p)) for p in pts],
                        presence=a.get("presence", "present"), colour=(a.get("class") or {}).get("colour"),
                        display=(a.get("class") or {}).get("display_name", a.get("class_key")),
                        revision=a.get("revision"), notes=a.get("notes", "")))
    return out


def _objects_from_csv(df: pd.DataFrame) -> list:
    """Fallback when per-case JSON is absent: rebuild approximate geometry from bounding boxes."""
    out = []
    for r in df.itertuples():
        pts = []
        if pd.notna(r.bbox_x):
            x0, y0, w, h = r.bbox_x, r.bbox_y, r.bbox_width, r.bbox_height
            pts = [[x0, y0]] if r.geometry_type == "point" else [[x0, y0], [x0 + w, y0 + h]]
        out.append(dict(id=r.annotation_id, class_key=r.class_key, side=r.side, geometry_type=r.geometry_type,
                        points=pts, presence=r.presence, colour=None, display=r.class_display,
                        revision=r.revision, notes=""))
    return out


def load_export(path) -> Export:
    root = find_export_root(Path(path))
    warnings = []
    tables = {p.stem: _read_csv(p) for p in sorted((root / "tables").glob("*.csv"))} if (root / "tables").is_dir() else {}
    coco = None
    cp = root / "coco" / "instances.json"
    if cp.exists():
        coco = json.loads(cp.read_text(encoding="utf-8"))

    cases = {}
    ann_dir = root / "annotations"
    if ann_dir.is_dir():
        for d in sorted(p for p in ann_dir.iterdir() if p.is_dir()):
            f = d / "annotations.json"
            if not f.exists():
                continue
            doc = json.loads(f.read_text(encoding="utf-8"))
            meas = []
            mf = d / "measurements.json"
            if mf.exists():
                m = json.loads(mf.read_text(encoding="utf-8"))
                meas = m.get("measurements", []) + m.get("grades", [])
            meta = {k: v for k, v in doc.items() if k not in ("annotations", "categorical_labels", "omissions", "quality_flags")}
            cases[doc.get("case_pseudonym", d.name)] = Case(
                pseudonym=doc.get("case_pseudonym", d.name), meta=meta, objects=_objects_from_json(doc),
                labels=doc.get("categorical_labels", []), omissions=doc.get("omissions", []), measurements=meas)
    elif "annotations" in tables:
        warnings.append("No per-case JSON found; geometry rebuilt from bounding boxes in tables/annotations.csv (less precise).")
        lab = tables.get("labels", pd.DataFrame())
        om = tables.get("omissions", pd.DataFrame())
        for cpn, df in tables["annotations"].groupby("case_pseudonym"):
            labels = [dict(key=r.label_key, side=r.side, value=r.label_value,
                           region_annotation_id=None if pd.isna(r.region_annotation_id) else r.region_annotation_id)
                      for r in lab[lab.case_pseudonym == cpn].itertuples()] if len(lab) else []
            oms = om[om.case_pseudonym == cpn].to_dict("records") if len(om) else []
            cases[cpn] = Case(cpn, {"case_pseudonym": cpn}, _objects_from_csv(df), labels, oms)

    # masks
    for cpn, c in cases.items():
        md = root / "masks" / cpn
        if (md / "mask.png").exists():
            c.mask_path = md / "mask.png"
        if (md / "classmap.json").exists():
            c.classmap = json.loads((md / "classmap.json").read_text(encoding="utf-8"))

    # case table: prefer tables/cases.csv, else build from JSON metadata
    if "cases" in tables:
        ct = tables["cases"].copy()
    else:
        ct = pd.DataFrame([{**{k: v for k, v in c.meta.items() if not isinstance(v, (dict, list))}} for c in cases.values()])
        warnings.append("tables/cases.csv not found; patient metadata and image hashes unavailable.")
    for cpn in cases:
        if cpn not in set(ct.get("case_pseudonym", [])):
            warnings.append(f"{cpn} has annotations but is not listed in cases.csv")
    return Export(root=root, cases=cases, case_table=ct, tables=tables, coco=coco, warnings=warnings)


# --------------------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------------------
def _seg_dist(p, a, b):
    p, a, b = map(np.asarray, (p, a, b))
    ab = b - a
    t = 0.0 if not ab.any() else float(np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0, 1))
    proj = a + t * ab
    return float(np.linalg.norm(p - proj)), ab


def polyline_distance(p, pts):
    """Distance from p to a polyline, plus the tangent of the nearest segment."""
    if len(pts) < 2:
        return (math.inf, None) if not pts else (float(np.linalg.norm(np.subtract(p, pts[0]))), None)
    best = (math.inf, None)
    for a, b in zip(pts[:-1], pts[1:]):
        d, ab = _seg_dist(p, a, b)
        if d < best[0]:
            best = (d, ab)
    return best


def length(pts):
    return float(sum(np.linalg.norm(np.subtract(b, a)) for a, b in zip(pts[:-1], pts[1:]))) if len(pts) > 1 else float("nan")


def angle_to_normal(line_pts, tangent):
    """Degrees between a line and the normal of a border tangent (0 = perfectly perpendicular)."""
    if tangent is None or len(line_pts) < 2:
        return None
    v = np.subtract(line_pts[-1], line_pts[0]).astype(float)
    t = np.asarray(tangent, float)
    if not v.any() or not t.any():
        return None
    cos_t = abs(np.dot(v, t)) / (np.linalg.norm(v) * np.linalg.norm(t))
    return float(90.0 - math.degrees(math.acos(min(1.0, cos_t))))


def hamming_hex(a, b):
    try:
        return bin(int(str(a), 16) ^ int(str(b), 16)).count("1")
    except ValueError:
        return None


# --------------------------------------------------------------------------------------
# Measurements recomputed from geometry
# --------------------------------------------------------------------------------------
def recompute(case: Case) -> dict:
    out = {}
    for s in BILATERAL_SIDES:
        mcw, ps, pi = case.one("mcw_line", s), case.one("pmi_superior_line", s), case.one("pmi_inferior_line", s)
        w = length(mcw["points"]) if mcw else np.nan
        hs = length(ps["points"]) if ps else np.nan
        hi = length(pi["points"]) if pi else np.nan
        out[f"mcw_{s}_px"] = w
        out[f"pmi_sup_height_{s}_px"] = hs
        out[f"pmi_inf_height_{s}_px"] = hi
        out[f"pmi_superior_{s}"] = w / hs if hs and not np.isnan(hs) else np.nan
        out[f"pmi_inferior_{s}"] = w / hi if hi and not np.isnan(hi) else np.nan
    for k in ("mcw", "pmi_superior", "pmi_inferior"):
        suf = "_px" if k == "mcw" else ""
        vals = [out[f"{k}_{s}{suf}"] for s in BILATERAL_SIDES]
        vals = [v for v in vals if not np.isnan(v)]
        out[f"{k}_mean{suf}"] = float(np.mean(vals)) if vals else np.nan
    for lab in case.labels:
        if lab.get("key") == "mci_grade":
            out[f"mci_{lab.get('side')}"] = lab.get("value")
    return out


# --------------------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------------------
@dataclass
class Issue:
    case: str
    check_id: str
    severity: str
    side: str
    message: str
    object_ids: list = field(default_factory=list)


def _is_submitted(row) -> bool:
    return str(row.get("case_status", "submitted")) not in ("unassigned", "assigned", "in progress", "in_progress")


def run_checks(exp: Export, cfg: dict):
    sev, prm = cfg["severity"], cfg["params"]
    issues: list[Issue] = []
    measures = {}
    status = {r["case_pseudonym"]: r for r in exp.case_table.to_dict("records")} if "case_pseudonym" in exp.case_table else {}

    def add(case, cid, side, msg, ids=()):
        if sev.get(cid, "OFF") != "OFF":
            issues.append(Issue(case, cid, sev[cid], side, msg, list(ids)))

    wide = exp.tables.get("measurements_wide")
    wide = wide.set_index("case_pseudonym") if wide is not None and "case_pseudonym" in wide else None

    for cpn, c in exp.cases.items():
        row = status.get(cpn, c.meta)
        if not _is_submitted(row):
            continue
        measures[cpn] = m = recompute(c)
        omitted = {(o.get("class_key"), o.get("side")): o.get("state") for o in c.omissions}

        # completeness
        for k in cfg["required_classes"]:
            for s in (("M",) if k in MIDLINE_CLASSES else BILATERAL_SIDES):
                if c.get(k, s):
                    continue
                if (k, s) in omitted and omitted[(k, s)] != "not_recorded":
                    add(cpn, "required_omitted", s, f"{k} marked {omitted[(k, s)]}")
                else:
                    add(cpn, "missing_required", s, f"{k} not annotated")
        empties = [o for o in c.objects if o["presence"] == "present" and not o["points"]]
        if empties:
            kinds = sorted({f"{o['class_key']} {o['side']}" for o in empties})
            add(cpn, "empty_object", "", f"{len(empties)} empty object(s): {', '.join(kinds)}; delete them",
                [o["id"] for o in empties])
        counts = {}
        for o in c.objects:
            if o["presence"] == "present" and o["points"] and o["class_key"] not in ("free_measurement", "free_area", "user_landmark"):
                counts.setdefault((o["class_key"], o["side"]), []).append(o["id"])
        for (k, s), ids in counts.items():
            if len(ids) > 1:
                add(cpn, "duplicate_object", s, f"{len(ids)} '{k}' objects drawn", ids)

        fR, fL = c.one("mental_foramen_centre", "R"), c.one("mental_foramen_centre", "L")
        if fR and fL and fR["points"][0][0] > fL["points"][0][0]:
            add(cpn, "laterality", "", "right foramen lies to the right of the left foramen on the image", [fR["id"], fL["id"]])

        # side labels: patient right is on the image left of the midline
        mt = c.one("menton", "M")
        midline = mt["points"][0][0] if mt else (
            (fR["points"][0][0] + fL["points"][0][0]) / 2 if fR and fL and fR["points"][0][0] < fL["points"][0][0]
            else float(row.get("image_columns") or c.meta.get("image_columns") or 0) / 2)
        if midline:
            for o in c.objects:
                if o["side"] in BILATERAL_SIDES and o["presence"] == "present" and o["points"]:
                    cx = float(np.mean([p[0] for p in o["points"]]))
                    if (o["side"] == "R" and cx > midline) or (o["side"] == "L" and cx < midline):
                        add(cpn, "side_label", o["side"],
                            f"{o['class_key']} labelled {o['side']} but lies on the other half of the image", [o["id"]])

        for s in BILATERAL_SIDES:
            fc, fs, fi = (c.one(k, s) for k in ("mental_foramen_centre", "mental_foramen_superior", "mental_foramen_inferior"))
            mcw, ps, pi = (c.one(k, s) for k in ("mcw_line", "pmi_superior_line", "pmi_inferior_line"))
            per, endo = c.one("periosteal_border", s), c.one("endosteal_border", s)
            go, ag = c.one("gonion", s), c.one("antegonial_point", s)

            if fc and fs and fi:
                ys, yc, yi = fs["points"][0][1], fc["points"][0][1], fi["points"][0][1]
                if not (ys < yc < yi):
                    add(cpn, "foramen_order", s, "superior / centre / inferior points out of order", [fs["id"], fc["id"], fi["id"]])
                if yi - ys < prm["foramen_small"]["min_height_px"]:
                    add(cpn, "foramen_small", s, f"foramen only {yi-ys:.0f}px tall", [fs["id"], fi["id"]])

            if fc and mcw:
                mid_x = float(np.mean([p[0] for p in mcw["points"]]))
                d = abs(mid_x - fc["points"][0][0])
                mm = d * cfg["mm_per_px"]
                if d > prm["mcw_offset_far"]["max_offset_px"]:
                    add(cpn, "mcw_offset_far", s, f"MCW line {d:.0f}px (~{mm:.1f} mm) from foramen; redraw at the foramen", [mcw["id"]])
                elif d > prm["mcw_offset"]["max_offset_px"]:
                    add(cpn, "mcw_offset", s, f"MCW line {d:.0f}px (~{mm:.1f} mm) from foramen", [mcw["id"]])

            def covers(border, x):
                xs = [p[0] for p in border["points"]]
                mg = prm["border_coverage"]["margin_px"]
                return (min(xs) - mg <= x <= max(xs) + mg), (min(xs) - x if x < min(xs) else x - max(xs))

            if fc:
                for b, nm in ((per, "periosteal"), (endo, "endosteal")):
                    if b:
                        ok, short = covers(b, fc["points"][0][0])
                        if not ok:
                            add(cpn, "border_coverage", s, f"{nm} border stops {short:.0f}px short of the foramen", [b["id"]])

            if mcw and per and endo and len(mcw["points"]) >= 2 and covers(per, mcw["points"][0][0])[0] and covers(endo, mcw["points"][0][0])[0]:
                a, b = mcw["points"][0], mcw["points"][-1]
                tol = prm["mcw_on_borders"]["tolerance_px"]
                fit = min(max(polyline_distance(a, per["points"])[0], polyline_distance(b, endo["points"])[0]),
                          max(polyline_distance(b, per["points"])[0], polyline_distance(a, endo["points"])[0]))
                if fit > tol:
                    add(cpn, "mcw_on_borders", s, f"MCW endpoint {fit:.0f}px off the cortex borders", [mcw["id"]])

            for line, margin, nm in ((ps, fs, "superior"), (pi, fi, "inferior")):
                if not (line and len(line["points"]) >= 2):
                    continue
                top, bottom = sorted(line["points"], key=lambda p: p[1])[0], sorted(line["points"], key=lambda p: p[1])[-1]
                if margin:
                    err = float(np.linalg.norm(np.subtract(top, margin["points"][0])))
                    if err > prm["pmi_start"]["tolerance_px"]:
                        add(cpn, "pmi_start", s, f"PMI {nm} line starts {err:.0f}px from the {nm} foramen margin",
                            [line["id"], margin["id"]])
                if per and covers(per, bottom[0])[0]:
                    d, tan = polyline_distance(bottom, per["points"])
                    if d > prm["pmi_on_border"]["tolerance_px"]:
                        add(cpn, "pmi_on_border", s, f"PMI {nm} line ends {d:.0f}px from the inferior border", [line["id"]])
                    ang = angle_to_normal(line["points"], tan)
                    if ang is not None and ang > prm["perpendicular"]["max_angle_deg"]:
                        add(cpn, "perpendicular", s, f"PMI {nm} line {ang:.0f}° off perpendicular", [line["id"]])
            if mcw and per and len(mcw["points"]) >= 2 and covers(per, mcw["points"][0][0])[0]:
                foot = sorted(mcw["points"], key=lambda p: p[1])[-1]
                ang = angle_to_normal(mcw["points"], polyline_distance(foot, per["points"])[1])
                if ang is not None and ang > prm["perpendicular"]["max_angle_deg"]:
                    add(cpn, "perpendicular", s, f"MCW line {ang:.0f}° off perpendicular", [mcw["id"]])

            if ps and pi and m[f"pmi_inf_height_{s}_px"] >= m[f"pmi_sup_height_{s}_px"]:
                add(cpn, "pmi_order", s, "PMI inferior height >= superior height", [ps["id"], pi["id"]])

            if go and ag:
                ant = (ag["points"][0][0] - go["points"][0][0]) if s == "R" else (go["points"][0][0] - ag["points"][0][0])
                if ant <= 0:
                    add(cpn, "antegonial_position", s, f"antegonial point {abs(ant):.0f}px behind gonion", [ag["id"], go["id"]])

            lo, hi = prm["pmi_range"]["min"], prm["pmi_range"]["max"]
            for k in ("pmi_inferior", "pmi_superior"):
                v = m[f"{k}_{s}"]
                if not np.isnan(v) and not (lo <= v <= hi):
                    add(cpn, "pmi_range", s, f"{k} = {v:.3f} outside {lo}-{hi}")
                if wide is not None and cpn in wide.index:
                    col = f"{k}_{s.lower()}"
                    av = wide.at[cpn, col] if col in wide.columns else np.nan
                    if pd.notna(av) and not np.isnan(v) and abs(av - v) > prm["calc_mismatch"]["tolerance"]:
                        add(cpn, "calc_mismatch", s, f"ARIA {col} = {av:.4f}, recomputed {v:.4f}")

        hR, hL = m["pmi_sup_height_R_px"], m["pmi_sup_height_L_px"]
        if not (np.isnan(hR) or np.isnan(hL)) and min(hR, hL) > 0:
            r = max(hR, hL) / min(hR, hL)
            if r > prm["side_asymmetry"]["max_ratio"]:
                add(cpn, "side_asymmetry", "", f"L/R foramen-to-border height differ {r:.2f}x; confirm the foramen on both sides")

        grades = {lab.get("side"): lab for lab in c.labels if lab.get("key") == "mci_grade"}
        if "R" in grades and "L" in grades and grades["R"].get("value") != grades["L"].get("value"):
            add(cpn, "mci_side_diff", "", f"MCI R {grades['R'].get('value')} vs L {grades['L'].get('value')}")
        unl = [s for s, g in grades.items() if not g.get("region_annotation_id") and not c.get("mci_region", s)]
        if unl:
            add(cpn, "mci_unlinked", "/".join(sorted(unl)), "MCI grade recorded but no MCI region drawn on this side")

    # duplicate radiographs
    ct = exp.case_table
    if "perceptual_hash" in ct:
        hs = ct[["case_pseudonym", "perceptual_hash"]].dropna().values
        thr = prm["duplicate_image"]["max_hamming"]
        for (a, x), (b, y) in itertools.combinations(hs, 2):
            d = hamming_hex(x, y)
            if d is not None and d <= thr:
                for p, q in ((a, b), (b, a)):
                    if p in measures:
                        add(p, "duplicate_image", "", f"same radiograph as {q} (hash distance {d}); keep one in the dataset")

    return issues, measures


def verdicts(exp: Export, issues: list[Issue]) -> pd.DataFrame:
    by_case = {}
    for i in issues:
        by_case.setdefault(i.case, []).append(i)
    rows = []
    for r in exp.case_table.to_dict("records") if len(exp.case_table) else [c.meta for c in exp.cases.values()]:
        cpn = r.get("case_pseudonym")
        iss = by_case.get(cpn, [])
        lv = {i.severity for i in iss}
        if not _is_submitted(r):
            v = "NOT SUBMITTED"
        elif cpn not in exp.cases:
            v = "NO ANNOTATION FILE"
        else:
            v = "RETURN" if "RETURN" in lv else "CHECK" if "CHECK" in lv else "ACCEPT"
        rows.append(dict(case=cpn, auto_verdict=v, status=r.get("case_status", ""), annotator=r.get("annotator_pseudonym", ""),
                         n_return=sum(i.severity == "RETURN" for i in iss), n_check=sum(i.severity == "CHECK" for i in iss),
                         n_info=sum(i.severity == "INFO" for i in iss),
                         issues=" | ".join(f"[{i.severity}] {i.side + ': ' if i.side else ''}{i.message}" for i in iss
                                           if i.severity != "INFO")))
    df = pd.DataFrame(rows)
    return df.sort_values(["auto_verdict", "case"], key=lambda s: s.map(VERDICT_ORDER) if s.name == "auto_verdict" else s)


# --------------------------------------------------------------------------------------
# Batch-level summary and repeat agreement
# --------------------------------------------------------------------------------------
def batch_summary(exp: Export) -> dict:
    ct = exp.case_table
    out = {"n_cases": len(ct), "status": ct["case_status"].value_counts().to_dict() if "case_status" in ct else {}}
    out["annotators"] = ct["annotator_pseudonym"].value_counts().to_dict() if "annotator_pseudonym" in ct else {}
    sub = ct[ct["case_status"] == "submitted"] if "case_status" in ct else ct

    def filled(col, empty_values=("", "unknown", "not_stated", "none", "nan")):
        if col not in sub:
            return None
        s = sub[col].astype(object).where(sub[col].notna(), "").astype(str).str.strip().str.lower()
        return int((~s.isin(empty_values)).sum())

    out["metadata"] = {
        "Age recorded": filled("patient_age_years"),
        "Sex recorded": filled("patient_sex"),
        "Menopausal status recorded": filled("patient_menopausal_status"),
        "Reference standard (e.g. DXA)": filled("reference_modality"),
        "Usable as BMD target": int(sub["reference_usable_as_target"].astype(object).astype(str).str.lower().eq("true").sum()) if "reference_usable_as_target" in sub else None,
        "Calibration validated": int(sub["calibration_status"].astype(str).eq("validated").sum()) if "calibration_status" in sub else None,
        "Laterality confirmed": int(sub["laterality_confirmed"].astype(object).astype(str).str.lower().eq("true").sum()) if "laterality_confirmed" in sub else None,
        "Reviewer assigned": filled("reviewer_pseudonym"),
        "Split assigned": filled("split"),
    }
    out["n_submitted"] = len(sub)
    om = []
    for c in exp.cases.values():
        for o in c.omissions:
            if o.get("state") != "not_recorded":
                om.append((o.get("class_key"), o.get("state"), c.pseudonym))
    omdf = pd.DataFrame(om, columns=["class_key", "state", "case"])
    out["omissions"] = (omdf.groupby(["class_key", "state"]).case.nunique().rename("cases").reset_index()
                        .sort_values("cases", ascending=False) if len(omdf) else omdf)
    vis = [o for c in exp.cases.values() for o in c.objects]
    out["warnings"] = list(exp.warnings)
    out["n_objects"] = len(vis)
    if "patient_group" in ct:
        g = ct["patient_group"].value_counts()
        out["multi_image_patients"] = g[g > 1].to_dict()
    return out


def repeat_pairs(exp: Export, cfg: dict) -> list[tuple]:
    """Pairs of cases that are the same radiograph (perceptual hash) or an explicit duplicate set."""
    ct = exp.case_table
    pairs = set()
    if "perceptual_hash" in ct:
        thr = cfg["params"]["duplicate_image"]["max_hamming"]
        hs = ct[["case_pseudonym", "perceptual_hash"]].dropna().values
        for (a, x), (b, y) in itertools.combinations(hs, 2):
            d = hamming_hex(x, y)
            if d is not None and d <= thr and a in exp.cases and b in exp.cases:
                pairs.add(tuple(sorted((a, b))))
    if "source_checksum_sha256" in ct:   # same file annotated twice (e.g. a duplicate annotation set)
        for _, g in ct.dropna(subset=["source_checksum_sha256"]).groupby("source_checksum_sha256"):
            ids = [c for c in g.case_pseudonym if c in exp.cases]
            pairs.update(tuple(sorted(p)) for p in itertools.combinations(ids, 2))
    return sorted(pairs)


def icc_2_1(x: np.ndarray) -> float:
    """ICC(2,1), two-way random, absolute agreement, single rater. x: n_subjects x k_raters."""
    x = np.asarray(x, float)
    x = x[~np.isnan(x).any(axis=1)]
    n, k = x.shape
    if n < 2:
        return float("nan")
    gm = x.mean()
    msr = k * ((x.mean(1) - gm) ** 2).sum() / (n - 1)
    msc = n * ((x.mean(0) - gm) ** 2).sum() / (k - 1)
    sse = ((x - x.mean(1, keepdims=True) - x.mean(0, keepdims=True) + gm) ** 2).sum()
    mse = sse / ((n - 1) * (k - 1))
    return float((msr - mse) / (msr + (k - 1) * mse + k * (msc - mse) / n))


def agreement_table(exp: Export, measures: dict, pairs: list[tuple]) -> tuple[pd.DataFrame, pd.DataFrame]:
    keys = ["mcw_R_px", "mcw_L_px", "pmi_sup_height_R_px", "pmi_sup_height_L_px", "pmi_inf_height_R_px",
            "pmi_inf_height_L_px", "pmi_superior_R", "pmi_superior_L", "pmi_inferior_R", "pmi_inferior_L"]
    rows = []
    for a, b in pairs:
        ma, mb = measures.get(a) or recompute(exp.cases[a]), measures.get(b) or recompute(exp.cases[b])
        for k in keys:
            va, vb = ma.get(k, np.nan), mb.get(k, np.nan)
            rows.append(dict(pair=f"{a} / {b}", measure=k, first=va, second=vb, difference=vb - va,
                             percent=(vb - va) / np.mean([va, vb]) * 100 if va and vb else np.nan))
        for s in BILATERAL_SIDES:
            rows.append(dict(pair=f"{a} / {b}", measure=f"mci_{s}", first=ma.get(f"mci_{s}"), second=mb.get(f"mci_{s}"),
                             difference=None, percent=None))
    detail = pd.DataFrame(rows)
    summ = []
    if len(detail):
        num = detail[detail.measure.isin(keys)]
        for k, g in num.groupby("measure", sort=False):
            arr = g[["first", "second"]].to_numpy(float)
            summ.append(dict(measure=k, pairs=len(g), mean_difference=np.nanmean(g.difference),
                             mean_abs_percent=np.nanmean(np.abs(g.percent)),
                             icc_2_1=icc_2_1(arr) if len(g) >= 5 else np.nan))
    return detail, pd.DataFrame(summ)


# --------------------------------------------------------------------------------------
# Optional DICOM matching
# --------------------------------------------------------------------------------------
def normalise_name(name: str) -> str:
    """'abc (2).dcm' -> 'abc.dcm': re-imported copies get a ' (n)' suffix that the file on disk lacks."""
    import re
    return re.sub(r"\s*\(\d+\)(?=\.[^.]+$)", "", str(name)).strip().lower()


def find_dicom(idx: dict, source_filename, checksum=None):
    if not source_filename and not checksum:
        return None
    return idx.get(source_filename) or idx.get(normalise_name(source_filename or "")) or (idx.get(checksum) if checksum else None)


def index_dicoms(folder, with_hash: bool = False) -> dict:
    """Map the file name (and optionally the SHA-256) of every DICOM under folder to its path."""
    idx = {}
    for p in Path(folder).rglob("*"):
        if p.is_file() and p.suffix.lower() in (".dcm", ".dicom"):
            idx[p.name] = p
            idx.setdefault(normalise_name(p.name), p)
            if with_hash:
                try:
                    idx[hashlib.sha256(p.read_bytes()).hexdigest()] = p
                except OSError:
                    pass
    return idx


def dicom_demographics(path) -> dict:
    """Age (whole years) and sex from the DICOM header only. Name, ID and birth date are never read."""
    out = {"age": None, "sex": ""}
    try:
        import pydicom
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=True,
                             specific_tags=["PatientAge", "PatientSex"])
        a = str(ds.get("PatientAge", "") or "").strip().upper()
        if a.isdigit():                       # bare number: treat as years
            out["age"] = int(a)
        elif len(a) >= 2 and a[:-1].isdigit():
            n, unit = int(a[:-1]), a[-1]
            out["age"] = n if unit == "Y" else (n // 12 if unit == "M" else 0 if unit in "WD" else None)
        s = str(ds.get("PatientSex", "") or "").strip().upper()[:1]
        out["sex"] = s if s in ("M", "F", "O") else ""
    except Exception:  # noqa: BLE001
        pass
    return out


def subset_export(exp: "Export", keep) -> "Export":
    """A copy of the export restricted to the given case pseudonyms. The cached original is not changed."""
    import dataclasses
    keep = set(keep)
    ct = exp.case_table
    if "case_pseudonym" in ct:
        ct = ct[ct["case_pseudonym"].isin(keep)].reset_index(drop=True)
    tables = {}
    for k, v in exp.tables.items():
        tables[k] = v[v["case_pseudonym"].isin(keep)].reset_index(drop=True) if "case_pseudonym" in v.columns else v
    return dataclasses.replace(exp, cases={k: v for k, v in exp.cases.items() if k in keep},
                               case_table=ct, tables=tables)
