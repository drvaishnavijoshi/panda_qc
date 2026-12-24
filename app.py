"""PANDA-QC: review an ARIA annotation export, tune the checks, and record accept/return decisions.

Run with:  streamlit run app.py      (or double-click run_portal.bat on Windows)
Everything stays on this computer; nothing is uploaded anywhere.
"""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

import importlib

import qc_core
import viewer as _viewer

# Always use the latest qc_core.py / viewer.py on disk. Streamlit re-runs this script on every click but keeps
# imported modules in memory, so after an update a long-running portal could mix new and old code.
qc = importlib.reload(qc_core)
viewer = importlib.reload(_viewer)

APP_DIR = Path(__file__).parent
SETTINGS_FILE = APP_DIR / "qc_settings.json"
DECISION_CHOICES = ["Undecided", "Accept", "Check again", "Return"]
VERDICT_LABEL = {"RETURN": "Return", "CHECK": "Check", "ACCEPT": "Accept", "NOT SUBMITTED": "Not submitted",
                 "NO ANNOTATION FILE": "No annotation file"}
VERDICT_COLOUR = {"Return": "#B42318", "Check": "#B54708", "Accept": "#067647"}

st.set_page_config(page_title="PANDA-QC", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 1.4rem; padding-bottom: 2rem; max-width: 1640px;}
h1 {font-size: 1.3rem !important; font-weight: 600 !important; padding: 0 !important; margin: 0 !important;}
h2, h3 {font-size: 1rem !important; font-weight: 600 !important; margin-top: .6rem !important;}
h5 {font-size: .72rem !important; font-weight: 600 !important; text-transform: uppercase; letter-spacing: .06em;
    color: #5B6470; margin: .9rem 0 .4rem 0 !important; padding: 0 !important;}
[data-testid="stSidebar"] h2 {font-size: .95rem !important;}
[data-testid="stMetric"] {border: 1px solid #E4E7EB; border-radius: 6px; padding: .55rem .8rem; background: #FFFFFF;}
[data-testid="stMetricLabel"] p {font-size: .72rem !important; color: #5B6470; text-transform: uppercase; letter-spacing: .05em;}
[data-testid="stMetricValue"] {font-size: 1.45rem !important; font-weight: 600;}
[data-testid="stTabs"] button p {font-size: .9rem;}
[data-testid="stExpander"] summary p {font-size: .86rem;}
.tag {display: inline-block; font-size: .66rem; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
      padding: 1px 6px; border-radius: 3px; margin-right: 6px; vertical-align: 1px;}
.tag-RETURN {background: #FDECEC; color: #B42318;}
.tag-CHECK {background: #FEF3E2; color: #B54708;}
.tag-INFO {background: #EEF1F4; color: #475467;}
.tag-ACCEPT {background: #E7F4EC; color: #067647;}
.tag-OTHER {background: #EEF1F4; color: #475467;}
.issue {font-size: .85rem; line-height: 1.4; margin: 0 0 .4rem 0;}
.muted {color: #5B6470; font-size: .8rem; line-height: 1.5;}
.mono {font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: .76rem; color: #344054; word-break: break-all;}
#MainMenu, footer {visibility: hidden;}
input, textarea {caret-color: #1D2530 !important;}
.js-plotly-plot .nsewdrag, .js-plotly-plot .cursor-move, .js-plotly-plot .cursor-crosshair, .js-plotly-plot .cursor-pointer {
    cursor: url("data:image/svg+xml,%3Csvg%20xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27%20width%3D%2725%27%20height%3D%2725%27%3E%3Cpath%20d%3D%27M12.5%201v23M1%2012.5h23%27%20stroke%3D%27black%27%20stroke-width%3D%275%27%2F%3E%3Cpath%20d%3D%27M12.5%201v23M1%2012.5h23%27%20stroke%3D%27white%27%20stroke-width%3D%272%27%2F%3E%3C%2Fsvg%3E") 12 12, cell !important;
}
</style>
""", unsafe_allow_html=True)


def esc(s) -> str:
    import html
    return html.escape(str(s))


def tag(level: str, text: str | None = None) -> str:
    cls = level if level in ("RETURN", "CHECK", "INFO", "ACCEPT") else "OTHER"
    return f'<span class="tag tag-{cls}">{esc(text or level)}</span>'


# ----------------------------------------------------------------------------- settings
def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(d: dict):
    SETTINGS_FILE.write_text(json.dumps(d, indent=2), encoding="utf-8")


if "settings" not in st.session_state:
    s = load_settings()
    st.session_state.settings = s
    st.session_state.cfg = qc.merge_config(s.get("qc"))


def browse_folder(key):
    """Native folder picker (works when the portal runs on your own computer)."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk(); root.withdraw(); root.wm_attributes("-topmost", 1)
        path = filedialog.askdirectory(master=root)
        root.destroy()
        if path:
            st.session_state[key] = path
    except Exception as e:  # noqa: BLE001
        st.session_state["_browse_error"] = f"Folder picker unavailable ({e}); paste the path instead."


# ----------------------------------------------------------------------------- loading
@st.cache_resource(show_spinner="Reading export…")
def cached_export(path: str, stamp: float):
    return qc.load_export(path)


def folder_stamp(path: str) -> float:
    p = Path(path)
    try:
        return max((f.stat().st_mtime for f in p.rglob("*.json")), default=p.stat().st_mtime)
    except OSError:
        return 0.0


@st.cache_resource(show_spinner="Unpacking zip…")
def unzip(data_hash: str, data: bytes) -> str:
    d = Path(tempfile.mkdtemp(prefix="pandaqc_"))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(d)
    return str(d)


@st.cache_resource(show_spinner="Indexing DICOM folder…")
def cached_dicom_index(folder: str, with_hash: bool):
    return qc.index_dicoms(folder, with_hash)


@st.cache_data(max_entries=2000)
def dicom_demo(path: str) -> dict:
    return qc.dicom_demographics(path)


@st.cache_data(show_spinner="Loading radiograph…", max_entries=6)
def cached_dicom(path: str):
    return viewer.load_dicom_array(path)


@st.cache_data(max_entries=6)
def cached_background(case_key, width, height, dicom_path, mask_path, classmap_json, alpha, mode):
    dic = cached_dicom(dicom_path) if dicom_path else None
    cm = json.loads(classmap_json) if classmap_json else None
    return viewer.background(width, height, dic, mask_path, cm, alpha, mode)


# ----------------------------------------------------------------------------- decisions
def decisions_path(exp) -> Path:
    return Path(exp.root) / "qc_review" / "decisions.csv"


def load_decisions(exp) -> dict:
    p = decisions_path(exp)
    if p.exists():
        df = pd.read_csv(p, dtype=str).fillna("")
        return {r["case"]: r for r in df.to_dict("records")}
    return {}


def write_decisions(exp, dec: dict):
    p = decisions_path(exp)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(list(dec.values())).to_csv(p, index=False)
        return None
    except OSError as e:
        return str(e)


def sync_master_decision(cpn: str, d: dict):
    """If the case is already in the master file, update its review columns straight away."""
    mp = Path(str(st.session_state.get("master_path") or st.session_state.settings.get("master_file", "")).strip().strip('"'))
    if not mp.name or not mp.exists():
        return
    try:
        m = pd.read_csv(mp, dtype=str, keep_default_na=False)
        if "case_pseudonym" not in m or cpn not in set(m.case_pseudonym):
            return
        idx = m.case_pseudonym == cpn
        for col, key in (("review_decision", "decision"), ("review_comment", "comment"),
                         ("reviewed_by", "reviewer"), ("reviewed_at", "decided_at")):
            if col in m:
                m.loc[idx, col] = d.get(key, "")
        m.to_csv(mp, index=False)
    except (OSError, ValueError):
        pass  # file open in Excel etc.; the master tab still shows the live decision


# ============================================================================ sidebar
with st.sidebar:
    st.header("Settings")
    with st.expander("Upload export as .zip"):
        up = st.file_uploader("ARIA export (.zip)", type="zip", label_visibility="collapsed")
    match_hash = st.checkbox("Also match DICOMs by checksum", value=False,
                             help="Name matching is enough unless files were renamed after import.")
    only_found = st.checkbox("Only cases found in the DICOM folder", value=True, key="only_found",
                             help="Hides cases whose radiograph is not under the DICOM parent folder, for example older "
                                  "annotations that are in the export but were not part of this batch. Has no effect "
                                  "until a DICOM folder with matches is set.")

    reviewer = st.text_input("Reviewer name", value=st.session_state.settings.get("reviewer", ""),
                             help="Recorded with every decision.")

    cfg = st.session_state.cfg
    st.subheader("Checks")
    st.caption("A case is Return if any Return check fires, otherwise Check, otherwise Accept.")
    for c in qc.CHECKS:
        with st.expander(f"{c['label']} ({cfg['severity'][c['id']].lower()})"):
            st.caption(c["help"])
            cfg["severity"][c["id"]] = st.selectbox(
                "Severity", qc.SEVERITIES, index=qc.SEVERITIES.index(cfg["severity"][c["id"]]), key=f"sev_{c['id']}")
            for pname, (default, lo, hi, step) in c["params"].items():
                label = pname.replace("_", " ")
                val = float(cfg["params"][c["id"]][pname])
                cfg["params"][c["id"]][pname] = st.number_input(
                    label, min_value=float(lo), max_value=float(hi), value=val, step=float(step),
                    key=f"p_{c['id']}_{pname}", format="%.4f" if step < 0.01 else "%.2f" if step < 1 else "%.0f",
                    help=f"Default {default}" + (f"; {val * cfg['mm_per_px']:.1f} mm at detector scale" if pname.endswith("px") else ""))
    with st.expander("Required classes"):
        cfg["required_classes"] = st.multiselect(
            "Classes every submitted case should have", options=sorted(set(qc.DEFAULT_REQUIRED) | set(cfg["required_classes"]) |
                                                                     {"menton", "antegonial_index_line", "gonial_index_line",
                                                                      "posterior_ramus_border", "trabecular_roi", "crestal_roi",
                                                                      "symphysis_roi"}),
            default=cfg["required_classes"], key="req_classes")
        cfg["mm_per_px"] = st.number_input("Pixel spacing for mm hints (mm/px)", value=float(cfg["mm_per_px"]),
                                           format="%.6f", step=0.000001)

    b1, b2 = st.columns(2)
    if b1.button("Save", width="stretch"):
        st.session_state.settings.update(qc=cfg, export_folder=st.session_state.get("export_folder", ""),
                                         dicom_folder=st.session_state.get("dicom_folder", ""), reviewer=reviewer)
        save_settings(st.session_state.settings)
        st.toast("Settings saved")
    if b2.button("Reset to defaults", width="stretch"):
        st.session_state.cfg = qc.default_config()
        for k in list(st.session_state):
            if k.startswith(("sev_", "p_", "req_classes")):
                del st.session_state[k]
        st.rerun()
    st.download_button("Export settings", json.dumps({"qc": cfg}, indent=2), "qc_settings.json",
                       "application/json", width="stretch")
    upl = st.file_uploader("Import settings", type="json", key="settings_upl")
    if upl is not None and st.session_state.get("_settings_loaded") != upl.file_id:
        st.session_state.cfg = qc.merge_config(json.loads(upl.getvalue()).get("qc"))
        st.session_state._settings_loaded = upl.file_id
        for k in list(st.session_state):
            if k.startswith(("sev_", "p_", "req_classes")):
                del st.session_state[k]
        st.rerun()

# ============================================================================ main
def remember(key, value, limit=12):
    """Keep a short most-recent-first list of folders in the saved settings."""
    if not value:
        return
    lst = [v for v in st.session_state.settings.get(key, []) if v != value]
    st.session_state.settings[key] = [value] + lst[:limit - 1]


def pick_recent(target_key, recent_key):
    v = st.session_state.get(recent_key)
    if v:
        st.session_state[target_key] = v
        st.session_state[recent_key] = None


st.session_state.setdefault("export_folder", st.session_state.settings.get("export_folder", ""))
st.session_state.setdefault("dicom_folder", st.session_state.settings.get("dicom_folder", ""))

h_left, h_right = st.columns([1, 1.7], vertical_alignment="top")
with h_right:
    r1, r2, r3 = st.columns([6, 1.5, 2.6], vertical_alignment="bottom")
    r1.text_input("ARIA export folder", key="export_folder",
                  placeholder=r"C:\Users\you\Downloads\ARIA export batch 2",
                  help="The extracted folder ARIA exported (tables/, annotations/, masks/, coco/), or a folder above it.")
    r2.button("Browse", key="b_exp", on_click=browse_folder, args=("export_folder",), width="stretch")
    r3.selectbox("Recent", st.session_state.settings.get("recent_exports", []), index=None,
                 placeholder="Select", key="recent_exp", on_change=pick_recent, args=("export_folder", "recent_exp"))
    r1, r2, r3 = st.columns([6, 1.5, 2.6], vertical_alignment="bottom")
    r1.text_input("DICOM parent folder", key="dicom_folder",
                  placeholder=r"C:\...\RSNA Anonymizer\MY_PROJECT\public\batch 1",
                  help="Folder holding the original .dcm files; subfolders are searched too.")
    r2.button("Browse", key="b_dcm", on_click=browse_folder, args=("dicom_folder",), width="stretch")
    r3.selectbox("Recent", st.session_state.settings.get("recent_dicoms", []), index=None,
                 placeholder="Select", key="recent_dcm", on_change=pick_recent, args=("dicom_folder", "recent_dcm"))
if st.session_state.pop("_browse_error", None):
    h_right.warning("Folder picker unavailable here; paste the path instead.")

export_path = st.session_state.export_folder.strip().strip('"') or None
if up is not None:
    data = up.getvalue()
    export_path = unzip(hashlib.sha1(data).hexdigest(), data)
dicom_folder = st.session_state.dicom_folder.strip().strip('"')

with h_left:
    st.title("PANDA-QC")

if not export_path:
    h_left.markdown('<p class="muted">PANoramic ANnotation Data Audit. Set the extracted ARIA export folder and, '
                    'optionally, the folder of original DICOM files. Everything runs on this computer.</p>', unsafe_allow_html=True)
    st.stop()

try:
    exp = cached_export(export_path, folder_stamp(export_path))
except FileNotFoundError as e:
    st.error(str(e)); st.stop()
except Exception as e:  # noqa: BLE001
    st.error(f"Could not read this export: {e}"); st.stop()

changed = (st.session_state.settings.get("export_folder") != st.session_state.export_folder
           or st.session_state.settings.get("dicom_folder") != st.session_state.dicom_folder)
if up is None:
    remember("recent_exports", st.session_state.export_folder.strip().strip('"'))
if dicom_folder and Path(dicom_folder).is_dir():
    remember("recent_dicoms", dicom_folder)
if changed:
    st.session_state.settings.update(export_folder=st.session_state.export_folder, dicom_folder=st.session_state.dicom_folder)
    try:
        save_settings(st.session_state.settings)
    except OSError:
        pass

# DICOM matching for every case
dicom_idx = cached_dicom_index(dicom_folder, match_hash) if dicom_folder and Path(dicom_folder).is_dir() else {}


def dicom_for(cpn):
    c = exp.cases.get(cpn)
    meta = c.meta if c else {}
    if not meta.get("source_filename"):
        row_ = exp.case_table[exp.case_table.case_pseudonym == cpn] if "case_pseudonym" in exp.case_table else []
        meta = row_.iloc[0].to_dict() if len(row_) else {}
    return qc.find_dicom(dicom_idx, meta.get("source_filename"), meta.get("source_checksum_sha256")) if dicom_idx else None


n_total = len(exp.case_table) if len(exp.case_table) else len(exp.cases)
n_hidden = 0
if only_found and dicom_idx:
    _all = list(exp.case_table.case_pseudonym) if "case_pseudonym" in exp.case_table else list(exp.cases)
    _keep = {c for c in _all if dicom_for(c) is not None}
    if _keep:
        n_hidden = len(_all) - len(_keep)
        exp = qc.subset_export(exp, _keep)


def dicom_rel(p):
    if p is None:
        return "not found" if dicom_idx else ""
    try:
        return str(Path(p).relative_to(dicom_folder))
    except ValueError:
        return str(p)


issues, measures = qc.run_checks(exp, cfg)
vt = qc.verdicts(exp, issues)
issues_by_case = {}
for i in issues:
    issues_by_case.setdefault(i.case, []).append(i)

if st.session_state.get("_dec_root") != str(exp.root):
    st.session_state.decisions = load_decisions(exp)
    st.session_state._dec_root = str(exp.root)
dec = st.session_state.decisions

vt["decision"] = vt.case.map(lambda c: dec.get(c, {}).get("decision", "Undecided"))
vt["comment"] = vt.case.map(lambda c: dec.get(c, {}).get("comment", ""))
vt["dicom_path"] = vt.case.map(dicom_for)
vt["dicom_file"] = vt.dicom_path.map(dicom_rel)

n_found = int(vt.dicom_path.notna().sum())
dcm_status = (f"Radiographs matched: {n_found} of {len(vt)}" + (f" ({n_hidden} cases not in this folder hidden)" if n_hidden else "") if dicom_idx else
              "No DICOM folder set" if not dicom_folder else "DICOM folder not found")
h_left.markdown(f'<p class="muted">{esc(Path(exp.root).name)}<br>{esc(dcm_status)}</p>', unsafe_allow_html=True)
tab_over, tab_review, tab_agree, tab_export, tab_master = st.tabs(
    ["Overview", "Review", "Repeatability", "Decisions", "Master file"])

# ----------------------------------------------------------------------------- overview
with tab_over:
    summ = qc.batch_summary(exp)
    sub = vt[~vt.auto_verdict.isin(["NOT SUBMITTED"])]
    m = st.columns(6)
    m[0].metric("Cases", summ["n_cases"])
    m[1].metric("Submitted", summ["n_submitted"])
    m[2].metric("Accept", int((sub.auto_verdict == "ACCEPT").sum()))
    m[3].metric("Check", int((sub.auto_verdict == "CHECK").sum()))
    m[4].metric("Return", int((sub.auto_verdict == "RETURN").sum()))
    m[5].metric("Reviewed", int((sub.decision != "Undecided").sum()))
    for w in summ["warnings"]:
        st.warning(w)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Data completeness")
        n = summ["n_submitted"] or 1
        md = pd.DataFrame([dict(Item=k, Cases=v, Of=summ["n_submitted"], Complete=(v or 0) / n)
                           for k, v in summ["metadata"].items() if v is not None])
        st.dataframe(md, hide_index=True, width="stretch",
                     column_config={"Complete": st.column_config.ProgressColumn("Complete", format="percent", min_value=0, max_value=1)})
        st.markdown('<p class="muted">Status: ' + esc(", ".join(f"{k} {v}" for k, v in summ["status"].items()))
                    + "<br>Annotators: " + esc(", ".join(f"{k} ({v})" for k, v in summ["annotators"].items()))
                    + ("<br>Patients with more than one image: " + esc(", ".join(f"{k} ({v})" for k, v in summ["multi_image_patients"].items()))
                       if summ.get("multi_image_patients") else "") + "</p>", unsafe_allow_html=True)
    with c2:
        st.subheader("Issues by check")
        if issues:
            idf = pd.DataFrame([dict(Check=qc.CHECK_BY_ID[i.check_id]["label"], Severity=i.severity.capitalize(), case=i.case) for i in issues])
            agg = idf.groupby(["Check", "Severity"]).case.nunique().rename("Cases").reset_index().sort_values("Cases", ascending=False)
            st.dataframe(agg, hide_index=True, width="stretch")
        else:
            st.markdown('<p class="muted">No issues with the current settings.</p>', unsafe_allow_html=True)
    st.subheader("Objects marked absent")
    om = summ["omissions"]
    if len(om):
        om = om.assign(of=summ["n_submitted"]).rename(columns={"class_key": "Class", "state": "State", "cases": "Cases", "of": "Of"})
        st.dataframe(om, hide_index=True, width="stretch")

# ----------------------------------------------------------------------------- review
with tab_review:
    f1, f2, f3 = st.columns([2, 2, 3])
    vfilter = f1.multiselect("Verdict", list(VERDICT_LABEL), default=["RETURN", "CHECK", "ACCEPT", "NO ANNOTATION FILE"],
                             format_func=VERDICT_LABEL.get)
    dfilter = f2.multiselect("Decision", DECISION_CHOICES, default=DECISION_CHOICES)
    check_opts = sorted({qc.CHECK_BY_ID[i.check_id]["label"] for i in issues})
    cfilter = f3.multiselect("Has issue", check_opts)
    view_df = vt[vt.auto_verdict.isin(vfilter) & vt.decision.isin(dfilter)]
    if cfilter:
        keep = {i.case for i in issues if qc.CHECK_BY_ID[i.check_id]["label"] in cfilter}
        view_df = view_df[view_df.case.isin(keep)]
    mrows = pd.DataFrame([dict(case=k, **{kk: v for kk, v in mm.items() if not kk.startswith("mci")}) for k, mm in measures.items()])
    table = view_df.merge(mrows[["case", "pmi_inferior_R", "pmi_inferior_L", "mcw_R_px", "mcw_L_px"]] if len(mrows) else
                          pd.DataFrame(columns=["case"]), on="case", how="left")
    table.insert(1, "verdict", table.auto_verdict.map(VERDICT_LABEL))
    table["issues"] = table["issues"].str.replace(r"\[(RETURN|CHECK)\] ", "", regex=True)
    shown = table[["case", "verdict", "decision", "dicom_file", "n_return", "n_check", "pmi_inferior_R", "pmi_inferior_L",
                   "mcw_R_px", "mcw_L_px", "issues"]]
    styled = shown.style.map(lambda v: f"color: {VERDICT_COLOUR[v]}; font-weight: 600" if v in VERDICT_COLOUR else "color: #5B6470",
                             subset=["verdict"])
    event = st.dataframe(
        styled, hide_index=True, width="stretch", height=300, on_select="rerun", selection_mode="single-row", key="case_table",
        column_config={"case": st.column_config.TextColumn("Case"),
                       "verdict": st.column_config.TextColumn("Verdict"),
                       "decision": st.column_config.TextColumn("Decision"),
                       "pmi_inferior_R": st.column_config.NumberColumn("PMI inf R", format="%.3f"),
                       "pmi_inferior_L": st.column_config.NumberColumn("PMI inf L", format="%.3f"),
                       "mcw_R_px": st.column_config.NumberColumn("MCW R", format="%.1f", help="Pixels"),
                       "mcw_L_px": st.column_config.NumberColumn("MCW L", format="%.1f", help="Pixels"),
                       "n_return": st.column_config.NumberColumn("Return", width="small"),
                       "n_check": st.column_config.NumberColumn("Check", width="small"),
                       "dicom_file": st.column_config.TextColumn("DICOM file", width="medium"),
                       "issues": st.column_config.TextColumn("Issues", width="large")})
    case_list = list(shown.case)
    if not case_list:
        st.markdown('<p class="muted">No cases match the filters.</p>', unsafe_allow_html=True); st.stop()
    sel_rows = event.selection.rows if event and event.selection else []
    sel_key = tuple(sel_rows)
    if sel_rows and st.session_state.get("_last_sel") != sel_key:
        st.session_state.sel_case = case_list[sel_rows[0]]
    st.session_state._last_sel = sel_key
    if "_goto" in st.session_state:
        st.session_state.sel_case = st.session_state.pop("_goto")
    if st.session_state.get("sel_case") not in case_list:
        st.session_state.sel_case = case_list[0]

    def step(d):
        i = case_list.index(st.session_state.sel_case)
        st.session_state.sel_case = case_list[(i + d) % len(case_list)]

    n1, n2, n3, n4 = st.columns([1, 4, 1, 4], vertical_alignment="center")
    n1.button("Previous", on_click=step, args=(-1,), width="stretch")
    n2.selectbox("Case", case_list, key="sel_case", label_visibility="collapsed")
    n3.button("Next", on_click=step, args=(1,), width="stretch")
    cpn = st.session_state.sel_case
    row = vt[vt.case == cpn].iloc[0]
    n4.markdown(tag(row.auto_verdict, VERDICT_LABEL[row.auto_verdict])
                + f'<span class="muted">{case_list.index(cpn) + 1} of {len(case_list)}</span>'
                + (f'<br><span class="mono">{esc(row.dicom_file)}</span>' if row.dicom_file else ""),
                unsafe_allow_html=True)

    case = exp.cases.get(cpn)
    if case is None:
        st.markdown('<p class="muted">No annotations for this case in the export.</p>', unsafe_allow_html=True)
    else:
        left, right = st.columns([3, 1.35])
        with right:
            st.markdown("##### Issues")
            ci = issues_by_case.get(cpn, [])
            if not ci:
                st.markdown('<p class="muted">None</p>', unsafe_allow_html=True)
            st.markdown("".join(
                f'<p class="issue">{tag(i.severity, i.severity.capitalize())}'
                + (f"<b>{esc(i.side)}</b> " if i.side else "") + esc(i.message) + "</p>"
                for i in sorted(ci, key=lambda i: qc.SEVERITIES.index(i.severity))), unsafe_allow_html=True)
            st.markdown("##### Measurements")
            mm = measures.get(cpn, qc.recompute(case))
            mt = pd.DataFrame({
                "R": [mm.get("mcw_R_px"), mm.get("pmi_sup_height_R_px"), mm.get("pmi_inf_height_R_px"),
                      mm.get("pmi_superior_R"), mm.get("pmi_inferior_R"), mm.get("mci_R")],
                "L": [mm.get("mcw_L_px"), mm.get("pmi_sup_height_L_px"), mm.get("pmi_inf_height_L_px"),
                      mm.get("pmi_superior_L"), mm.get("pmi_inferior_L"), mm.get("mci_L")]},
                index=["MCW (px)", "Sup. height (px)", "Inf. height (px)", "PMI superior", "PMI inferior", "MCI"])
            st.dataframe(mt.map(lambda v: f"{v:.3f}" if isinstance(v, float) and v < 2 else f"{v:.1f}" if isinstance(v, float) else (v or "—")),
                         width="stretch")
            om = [f"{o.get('class_key')} {o.get('side')}: {o.get('state')}" for o in case.omissions if o.get("state") != "not_recorded"]
            if om:
                with st.expander(f"Marked absent ({len(om)})"):
                    st.write("\n".join(f"- {x}" for x in om))

            st.markdown("##### Decision")
            prev = dec.get(cpn, {})
            default_comment = prev.get("comment") or "; ".join(
                f"{i.side + ': ' if i.side else ''}{i.message}" for i in ci if i.severity in ("RETURN", "CHECK"))
            with st.form(f"dec_{cpn}", border=False):
                choice = st.radio("Decision", DECISION_CHOICES, horizontal=True, label_visibility="collapsed",
                                  index=DECISION_CHOICES.index(prev.get("decision", "Undecided")),
                                  format_func=lambda d: {"Undecided": "None", "Check again": "Recheck"}.get(d, d))
                comment = st.text_area("Comment", value=default_comment, height=110)
                save_next = st.checkbox("Move to next case after saving", value=True)
                if st.form_submit_button("Save decision", type="primary", width="stretch"):
                    dec[cpn] = dict(case=cpn, decision=choice, comment=comment, reviewer=reviewer,
                                    decided_at=datetime.now().isoformat(timespec="seconds"),
                                    auto_verdict=row.auto_verdict, n_return=str(row.n_return), n_check=str(row.n_check))
                    err = write_decisions(exp, dec)
                    sync_master_decision(cpn, dec[cpn])
                    if err:
                        st.error(f"Saved for this session only; could not write the file: {err}")
                    if save_next:
                        i = case_list.index(cpn)
                        st.session_state._goto = case_list[(i + 1) % len(case_list)]
                    st.rerun()

        with left:
            v1, v2, v3, v4 = st.columns([3.2, 2, 1.2, 1.6])
            view = v1.segmented_control("View", ["Right side", "Left side", "All annotations", "Full image"],
                                        default="Right side", label_visibility="collapsed", key="view_mode") or "Right side"
            p = row.dicom_path
            dicom_path = str(p) if p is not None and not (isinstance(p, float)) else None
            bg_opts = (["Radiograph", "Mask", "Blank"] if dicom_path else ["Mask", "Blank"])
            bg_mode = v2.segmented_control("Background", bg_opts, default=bg_opts[0], label_visibility="collapsed",
                                            key="bg_mode_" + str(bool(dicom_path))) or bg_opts[0]
            alpha = v3.slider("Mask", 0.0, 1.0, 0.3, 0.05, label_visibility="collapsed", help="Mask opacity over the radiograph",
                              disabled=bg_mode != "Radiograph")
            hide = v4.multiselect("Hide", sorted({o["class_key"] for o in case.objects}), placeholder="Hide objects",
                                  label_visibility="collapsed")
            W = int(case.meta.get("image_columns") or 2868)
            H = int(case.meta.get("image_rows") or 1504)
            mode = {"Radiograph": "dicom", "Mask": "mask", "Blank": "none"}[bg_mode]
            mask_arg = str(case.mask_path) if case.mask_path and mode != "none" else None
            cmap_arg = json.dumps(case.classmap) if case.classmap else None
            try:
                bg = cached_background(cpn, W, H, dicom_path if mode == "dicom" else None, mask_arg, cmap_arg, alpha, mode)
            except Exception as e:  # noqa: BLE001  unreadable DICOM or mask: fall back rather than crash
                left.warning(f"Could not read the {'radiograph' if mode == 'dicom' else 'mask'} ({type(e).__name__}: {e}). "
                             "Showing annotations on a blank background.")
                bg = viewer.background(W, H, None, None, None, 0, "none")
            if bg.shape[:2] != (H, W):
                left.warning(f"Image size {bg.shape[1]}x{bg.shape[0]} differs from ARIA's {W}x{H}; annotations may not line up.")
            flagged = {oid for i in issues_by_case.get(cpn, []) if i.severity in ("RETURN", "CHECK") for oid in i.object_ids}
            fig = viewer.figure(case, bg, flagged, view=view, hidden_classes=hide)
            st.plotly_chart(fig, width="stretch", config={"scrollZoom": True, "displaylogo": False})
            st.caption("Scroll to zoom, drag to pan, double-click to reset. Flagged objects are drawn in red."
                       + ("" if dicom_path else " No matching radiograph; showing the exported mask."))

# ----------------------------------------------------------------------------- agreement
with tab_agree:
    st.markdown('<p class="muted">Radiographs annotated more than once (same file or near-identical image hash). '
                'ICC(2,1) is shown from 5 pairs.</p>', unsafe_allow_html=True)
    pairs = qc.repeat_pairs(exp, cfg)
    if not pairs:
        st.markdown('<p class="muted">No repeated radiographs in this export.</p>', unsafe_allow_html=True)
    else:
        detail, summ_a = qc.agreement_table(exp, measures, pairs)
        st.markdown('<p class="muted">' + esc(f"{len(pairs)} pair(s): " + ", ".join(f"{a} / {b}" for a, b in pairs)) + "</p>",
                    unsafe_allow_html=True)
        st.dataframe(summ_a, hide_index=True, width="stretch",
                     column_config={"measure": st.column_config.TextColumn("Measure"),
                                    "pairs": st.column_config.NumberColumn("Pairs"),
                                    "mean_difference": st.column_config.NumberColumn("Mean difference", format="%.3f"),
                                    "mean_abs_percent": st.column_config.NumberColumn("Mean |difference| %", format="%.1f"),
                                    "icc_2_1": st.column_config.NumberColumn("ICC(2,1)", format="%.3f")})
        with st.expander("Per-pair values"):
            fmt = lambda v: f"{v:.3f}" if isinstance(v, (float, np.floating)) and not np.isnan(v) else ("" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
            st.dataframe(detail.map(fmt), hide_index=True, width="stretch")

# ----------------------------------------------------------------------------- export
with tab_export:
    st.markdown(f'<p class="muted">Saved to <span class="mono">{esc(decisions_path(exp))}</span></p>', unsafe_allow_html=True)
    sub = vt[~vt.auto_verdict.isin(["NOT SUBMITTED"])]
    c = st.columns(4)
    for col, lab in zip(c, DECISION_CHOICES):
        col.metric(lab, int((sub.decision == lab).sum()))
    full = vt.merge(mrows, on="case", how="left") if len(mrows) else vt
    d1, d2, d3 = st.columns(3)
    d1.download_button("QC report", full.to_csv(index=False), "pandaqc_report.csv", "text/csv", width="stretch",
                       help="All cases with checks and measurements")
    ret = vt[vt.decision.isin(["Return", "Check again"])][["case", "decision", "comment"]]
    d2.download_button(f"Return list ({len(ret)})", ret.to_csv(index=False), "pandaqc_return_list.csv", "text/csv",
                       disabled=ret.empty, width="stretch")
    acc = vt[vt.decision == "Accept"][["case"]]
    d3.download_button(f"Accepted list ({len(acc)})", acc.to_csv(index=False), "pandaqc_accepted_list.csv", "text/csv",
                       disabled=acc.empty, width="stretch")
    st.dataframe(vt[["case", "auto_verdict", "decision", "comment"]].assign(auto_verdict=lambda d: d.auto_verdict.map(VERDICT_LABEL)),
                 hide_index=True, width="stretch",
                 column_config={"case": "Case", "auto_verdict": "Verdict", "decision": "Decision", "comment": "Comment"})

# ----------------------------------------------------------------------------- master file
MASTER_KEY = ["case_pseudonym", "annotation_set_kind"]
MASTER_TEMPLATES = {
    "Full (all columns)": None,
    "Analysis": ["batch", "case_pseudonym", "patient_group", "patient_age_years", "patient_sex", "demographics_source", "reference_modality",
                 "reference_t_score", "review_decision", "mcw_R_px", "mcw_L_px", "mcw_mean_px", "pmi_superior_R",
                 "pmi_superior_L", "pmi_superior_mean", "pmi_inferior_R", "pmi_inferior_L", "pmi_inferior_mean",
                 "mci_R", "mci_L"],
    "Traceability": ["batch", "case_pseudonym", "case_id", "source_filename", "dicom_file", "dicom_path",
                     "source_checksum_sha256", "patient_group", "patient_age_years", "patient_sex", "annotator_pseudonym", "submitted_at",
                     "review_decision", "reviewed_by", "reviewed_at"],
    "Review summary": ["batch", "case_pseudonym", "auto_verdict", "n_return", "n_check", "qc_issues",
                       "review_decision", "review_comment", "reviewed_by", "reviewed_at"],
}


def master_rows() -> pd.DataFrame:
    ct = exp.case_table.copy()
    keep = ["case_pseudonym", "case_id", "project_name", "annotation_set_kind", "case_status", "annotator_pseudonym",
            "reviewer_pseudonym", "annotation_version", "submitted_at", "source_filename", "source_checksum_sha256",
            "patient_group", "acquisition_date", "manufacturer_model", "image_rows", "image_columns",
            "patient_age_years", "patient_sex", "reference_modality", "reference_t_score", "calibration_status"]
    ct = ct[[c for c in keep if c in ct.columns]]
    if "annotation_set_kind" not in ct:
        ct["annotation_set_kind"] = "primary"
    v = vt.rename(columns={"case": "case_pseudonym", "issues": "qc_issues", "comment": "review_comment",
                           "decision": "review_decision"})
    v = v[["case_pseudonym", "dicom_file", "dicom_path", "auto_verdict", "n_return", "n_check", "qc_issues",
           "review_decision", "review_comment"]]
    v["reviewed_by"] = v.case_pseudonym.map(lambda c: dec.get(c, {}).get("reviewer", ""))
    v["reviewed_at"] = v.case_pseudonym.map(lambda c: dec.get(c, {}).get("decided_at", ""))
    meas_cols = ["mcw_R_px", "mcw_L_px", "mcw_mean_px", "pmi_sup_height_R_px", "pmi_sup_height_L_px",
                 "pmi_inf_height_R_px", "pmi_inf_height_L_px", "pmi_superior_R", "pmi_superior_L", "pmi_superior_mean",
                 "pmi_inferior_R", "pmi_inferior_L", "pmi_inferior_mean", "mci_R", "mci_L"]
    mm = pd.DataFrame([dict(case_pseudonym=k, **{c: m_.get(c) for c in meas_cols}) for k, m_ in measures.items()])
    out = ct.merge(v, on="case_pseudonym", how="left")
    if len(mm):
        out = out.merge(mm, on="case_pseudonym", how="left")
    out["dicom_path"] = out["dicom_path"].map(lambda p: "" if p is None or isinstance(p, float) else str(p))
    # Age and sex: the ARIA export leaves them blank, so read them from the matched DICOM header
    for col in ("patient_age_years", "patient_sex"):
        out[col] = out[col].astype(object) if col in out else None
    out["demographics_source"] = ""
    for col in ("patient_age_years", "patient_sex"):
        if col not in out:
            out[col] = ""
    for i, row in out.iterrows():
        age_blank = pd.isna(row["patient_age_years"]) or str(row["patient_age_years"]).strip() in ("", "nan")
        sex_blank = pd.isna(row["patient_sex"]) or str(row["patient_sex"]).strip().lower() in ("", "nan", "unknown", "not_stated")
        if row["dicom_path"] and (age_blank or sex_blank):
            dd = dicom_demo(row["dicom_path"])
            if age_blank and dd["age"] is not None:
                out.at[i, "patient_age_years"] = dd["age"]
                out.at[i, "demographics_source"] = "DICOM header"
            if sex_blank and dd["sex"]:
                out.at[i, "patient_sex"] = dd["sex"]
                out.at[i, "demographics_source"] = "DICOM header"
    out.insert(0, "batch", Path(exp.root).name)
    out["export_folder"] = str(exp.root)
    out["dicom_parent_folder"] = dicom_folder
    out["master_updated_at"] = datetime.now().isoformat(timespec="seconds")
    return out


with tab_master:
    st.markdown('<p class="muted">One row per case across all batches: ARIA pseudonym, DICOM file, batch, QC verdict, '
                'review decision and measurements. Adding a batch again updates its rows.</p>', unsafe_allow_html=True)
    st.session_state.setdefault("master_path", st.session_state.settings.get("master_file", str(APP_DIR / "master_file.csv")))
    mp1, mp2 = st.columns([5, 2], vertical_alignment="bottom")
    mp1.text_input("Master file (.csv)", key="master_path", help="Close the file in Excel before updating.")
    master_path = Path(st.session_state.master_path.strip().strip('"'))
    existing = pd.DataFrame()
    if master_path.exists():
        try:
            existing = pd.read_csv(master_path, dtype=str, keep_default_na=False)
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not read the master file: {e}")
    if len(existing) and "case_pseudonym" in existing:
        # bring in decisions made since the batch was last added, so filters and exports are current
        live = {c: d for c, d in dec.items() if c in set(existing.case_pseudonym)}
        if live:
            existing = existing.copy()
            idx = existing.case_pseudonym.isin(list(live))
            for col, key in (("review_decision", "decision"), ("review_comment", "comment"),
                             ("reviewed_by", "reviewer"), ("reviewed_at", "decided_at")):
                if col in existing:
                    existing.loc[idx, col] = existing.loc[idx, "case_pseudonym"].map(lambda c: live[c].get(key, ""))
    new = master_rows()
    if n_hidden:
        st.caption(f"{n_hidden} cases in the export are not in the DICOM folder and are left out of this batch. "
                   "Untick 'Only cases found in the DICOM folder' in the sidebar to include them.")
    keys_new = set(map(tuple, new[MASTER_KEY].astype(str).values))
    keys_old = set(map(tuple, existing[MASTER_KEY].astype(str).values)) if len(existing) and all(k in existing for k in MASTER_KEY) else set()
    n_add, n_upd = len(keys_new - keys_old), len(keys_new & keys_old)
    if mp2.button(f"Add batch ({n_add} new, {n_upd} updated)", type="primary", width="stretch"):
        if len(existing) and all(k in existing for k in MASTER_KEY):
            mask = existing[MASTER_KEY].astype(str).apply(tuple, axis=1).isin(keys_new)
            merged = pd.concat([existing[~mask], new.astype(str).replace({"nan": "", "None": ""})], ignore_index=True)
        else:
            merged = new
        try:
            master_path.parent.mkdir(parents=True, exist_ok=True)
            merged.to_csv(master_path, index=False)
            st.session_state.settings["master_file"] = str(master_path)
            save_settings(st.session_state.settings)
            st.success(f"Master file updated: {len(merged)} cases in total.")
            existing = merged.astype(str)
        except PermissionError:
            st.error("Could not write the master file. Close it in Excel and try again.")
        except OSError as e:
            st.error(f"Could not write the master file: {e}")

    if len(existing):
        st.subheader(f"{len(existing)} cases in master file")
        f1, f2, f3 = st.columns(3)
        batches = sorted(existing["batch"].unique()) if "batch" in existing else []
        fb = f1.multiselect("Batch", batches, default=batches)
        present_v = set(existing["auto_verdict"].replace("", "NOT SUBMITTED")) if "auto_verdict" in existing else set()
        verdicts_ = list(VERDICT_LABEL) + sorted(present_v - set(VERDICT_LABEL))
        fv = f2.multiselect("Verdict", verdicts_, default=verdicts_, format_func=lambda v: VERDICT_LABEL.get(v, v),
                            key="master_fv")
        present_d = set(existing["review_decision"].replace("", "Undecided")) if "review_decision" in existing else set()
        decs = DECISION_CHOICES + sorted(present_d - set(DECISION_CHOICES))
        fd = f3.multiselect("Decision", decs, default=decs, key="master_fd",
                            format_func=lambda d: {"Undecided": "None", "Check again": "Recheck"}.get(d, d))
        g1, g2 = st.columns([5, 2], vertical_alignment="bottom")
        roots = sorted(existing["dicom_parent_folder"].replace("", "(not recorded)").unique()) if "dicom_parent_folder" in existing else []
        root_default = [dicom_folder] if only_found and dicom_folder in roots else roots
        fr = g1.multiselect("DICOM root folder", roots, default=root_default, key=f"master_fr_{only_found}_{len(roots)}",
                            help="Cases are listed under the DICOM parent folder that was set when they were added. "
                                 "Pick the folder you sent for anonymisation to leave out older cases.")
        only_dcm = g2.checkbox("Only cases with a DICOM file", value=only_found, key=f"master_od_{only_found}",
                               help="Leaves out cases whose radiograph was not found in the DICOM folder.")
        view = existing
        if roots:
            view = view[view.dicom_parent_folder.replace("", "(not recorded)").isin(fr)]
        if only_dcm and "dicom_file" in view:
            view = view[~view.dicom_file.isin(["", "not found"])]
        if batches:
            view = view[view.batch.isin(fb)]
        if "auto_verdict" in view:
            view = view[view.auto_verdict.replace("", "NOT SUBMITTED").isin(fv)]
        if "review_decision" in view:
            view = view[view.review_decision.replace("", "Undecided").isin(fd)]

        # ---------------- layout: template, columns, rows
        st.subheader("Export layout")
        saved_layouts = st.session_state.settings.get("master_layouts", {})
        layout_names = list(MASTER_TEMPLATES) + [f"Saved: {n}" for n in saved_layouts]
        l1, l2 = st.columns([2, 3])
        tpl = l1.selectbox("Start from", layout_names, key="master_tpl",
                           help="A ready-made template or one of your saved layouts. Edit the columns below.")
        all_cols = list(existing.columns)
        if tpl.startswith("Saved: "):
            spec = saved_layouts[tpl[7:]]
            chosen = [(d["column"], d.get("export_name") or d["column"]) for d in spec if d["column"] in all_cols]
        else:
            cols_ = MASTER_TEMPLATES[tpl] or all_cols
            chosen = [(c, c) for c in cols_ if c in all_cols]
        chosen_cols = [c for c, _ in chosen]
        editor_df = pd.DataFrame(
            [dict(Include=True, Order=i + 1, Column=c, **{"Export name": n}) for i, (c, n) in enumerate(chosen)]
            + [dict(Include=False, Order=len(chosen) + i + 1, Column=c, **{"Export name": c})
               for i, c in enumerate(c for c in all_cols if c not in chosen_cols)])
        l2.markdown('<p class="muted" style="margin-top:1.9rem">Tick the columns to keep, change Order to rearrange, '
                    'and type a new name under Export name to rename a column.</p>', unsafe_allow_html=True)
        edited = st.data_editor(
            editor_df, hide_index=True, width="stretch", height=300, key=f"layout_editor_{tpl}",
            column_config={"Include": st.column_config.CheckboxColumn(width="small"),
                           "Order": st.column_config.NumberColumn(width="small", min_value=1, step=1),
                           "Column": st.column_config.TextColumn(disabled=True),
                           "Export name": st.column_config.TextColumn()})
        layout = edited[edited.Include].sort_values("Order", kind="stable")
        out_cols = list(layout.Column)
        out_names = [n.strip() or c for c, n in zip(layout.Column, layout["Export name"].fillna(""))]

        r1_, r2_, r3_, r4_ = st.columns([2, 1.2, 2, 1.2])
        sort_col = r1_.selectbox("Sort by", ["(as in file)"] + out_cols, key="master_sort")
        sort_desc = r2_.toggle("Descending", key="master_desc")
        rows_mode = r3_.radio("Cases", ["All", "First N", "Choose cases"], horizontal=True, key="master_rows")
        rows = view
        if sort_col != "(as in file)":
            num = pd.to_numeric(rows[sort_col], errors="coerce")
            rows = rows.assign(_k=num if num.notna().any() else rows[sort_col]).sort_values(
                "_k", ascending=not sort_desc, kind="stable").drop(columns="_k")
        if rows_mode == "First N":
            n_rows = r4_.number_input("N", min_value=1, max_value=max(1, len(rows)), value=min(20, max(1, len(rows))), step=1)
            rows = rows.head(int(n_rows))
        elif rows_mode == "Choose cases":
            picks = st.multiselect("Cases to include", list(rows.case_pseudonym), key="master_pick")
            rows = rows[rows.case_pseudonym.isin(picks)]

        export_df = rows[out_cols].copy()
        export_df.columns = out_names
        s = st.columns(4)
        s[0].metric("Rows", len(export_df))
        s[1].metric("Columns", len(out_cols))
        s[2].metric("Batches", rows["batch"].nunique() if "batch" in rows else 0)
        s[3].metric("Accepted", int((rows.get("review_decision", pd.Series(dtype=str)) == "Accept").sum()))
        st.dataframe(export_df, hide_index=True, width="stretch", height=380)

        e1, e2, e3, e4 = st.columns([2.2, 1, 1, 2.6], vertical_alignment="bottom")
        fname = e1.text_input("File name", value="master_export", key="master_fname").strip() or "master_export"
        e2.download_button("CSV", export_df.to_csv(index=False), f"{fname}.csv", "text/csv", width="stretch",
                           disabled=export_df.empty)
        try:
            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as xw:
                export_df.to_excel(xw, index=False, sheet_name="master")
                ws = xw.sheets["master"]
                ws.freeze_panes = "A2"
                for i, col in enumerate(export_df.columns, start=1):
                    width = min(45, max(10, len(str(col)) + 2, *(len(str(v)) + 2 for v in export_df[col].head(200))))
                    ws.column_dimensions[ws.cell(1, i).column_letter].width = width
            e3.download_button("Excel", buf.getvalue(), f"{fname}.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch",
                               disabled=export_df.empty)
        except ImportError:
            e3.button("Excel", disabled=True, help="Excel export needs openpyxl; restart with run_portal.bat to install it.")

        with e4.popover("Save layout", width="stretch"):
            lname = st.text_input("Layout name", key="layout_name")
            if st.button("Save", key="save_layout", disabled=not lname.strip()):
                saved_layouts[lname.strip()] = [dict(column=c, export_name=n) for c, n in zip(out_cols, out_names)]
                st.session_state.settings["master_layouts"] = saved_layouts
                save_settings(st.session_state.settings)
                st.toast(f"Layout '{lname.strip()}' saved")
            if saved_layouts:
                dname = st.selectbox("Delete a saved layout", [""] + list(saved_layouts), key="del_layout")
                if dname and st.button("Delete", key="del_layout_btn"):
                    saved_layouts.pop(dname, None)
                    st.session_state.settings["master_layouts"] = saved_layouts
                    save_settings(st.session_state.settings)
                    st.rerun()
    else:
        st.markdown('<p class="muted">No master file at this path yet. Add this batch to create it.</p>', unsafe_allow_html=True)
