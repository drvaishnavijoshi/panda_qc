# PANDA-QC

**PAN**oramic **A**nnotation **D**ata **A**udit — **QC** for ARIA bone-density annotations.

A local tool for checking ARIA annotation exports before you accept them. It reads an export folder,
runs geometry checks on every submitted case, shows each case's annotations, and records your
Accept / Return decision with a comment. Nothing is uploaded anywhere; it runs on your computer.

## Start it

**Windows:** double-click `run_portal.bat`. The first run sets up Python packages (about a minute,
needs internet once); after that it opens straight in your browser.

**Mac / Linux:**
```
cd panda-qc
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```
Needs Python 3.10 or newer (python.org).

## Use it

1. At the top right, paste or browse to the **extracted ARIA export folder** (the one containing `tables/`,
   `annotations/`, `masks/`, `coco/`, or the folder above it), and the **DICOM parent folder** holding the
   original .dcm files (subfolders are searched). Switch batches any time; recent folders are remembered.
   A .zip export can also be uploaded from the sidebar.
2. ARIA exports do not include the images, so without a DICOM folder the viewer draws annotations over
   the exported mask. The review table shows each case's matching DICOM file.
3. **Batch overview** shows data completeness (age, sex, reference standard, calibration), issues by
   check, and objects that were marked absent across the batch.
4. **Review cases**: click a row, look at the drawing (scroll to zoom, drag to pan; flagged objects are
   red), then record Accept / Check again / Return with a comment. Decisions are saved to
   `qc_review/decisions.csv` inside the export folder, so you can stop and continue later.
5. **Repeat agreement** pairs up any radiograph annotated more than once and shows the differences;
   ICC(2,1) appears once there are 5 or more pairs.
6. **Master file** keeps one CSV with every case from every batch: ARIA pseudonym, DICOM file, batch,
   QC verdict, your decision and the measurements. Click "Add / update this batch" after each review;
   re-adding a batch updates its rows. Close the file in Excel before updating.
7. **Decisions & export** downloads the full QC report, the return list for the annotator, and the
   accepted list. Accept/return still has to be done in ARIA itself; this list tells you which ones.

## Tuning the checks

Every check in the sidebar has a severity (RETURN, CHECK, INFO or OFF) and, where relevant, a
threshold in image pixels (the mm hint uses the detector pixel spacing and is approximate).
A case is RETURN if any RETURN check fires, otherwise CHECK if any CHECK fires, otherwise ACCEPT.

- **Save settings** stores them in `qc_settings.json` next to the app.
- **Share settings** downloads the JSON so a colleague can load the same rules.
- **Required classes** sets which objects every submitted case must have.

| Check | What it catches |
|---|---|
| Required object missing / marked absent | Missing landmarks or lines |
| Empty object, duplicate object | Objects with no points; the same class drawn twice |
| Left/right swapped, object on the wrong side | Side labels that don't match the image half (patient right = image left) |
| Cortex border stops short of foramen | Periosteal/endosteal tracing ends before the mental foramen |
| Foramen points out of order, foramen very small | Superior/centre/inferior margin placement |
| MCW line away from / far from foramen | Cortical width measured at the wrong site |
| MCW ends not on cortex borders | MCW endpoints not on the periosteal and endosteal borders |
| PMI line not starting at foramen margin / not reaching border | PMI heights drawn from the wrong point |
| PMI inferior height >= superior height | Inferior line drawn from the superior margin |
| Line not perpendicular to border | MCW/PMI lines more than N° off the normal to the lower border |
| Antegonial point behind gonion | Antegonial notch placed on the ramus |
| Left/right height asymmetry, PMI outside range | Implausible values worth a second look |
| ARIA value differs from recomputed | ARIA's exported PMI disagrees with the geometry (software check) |
| MCI differs by side, MCI not linked, same radiograph | Information only by default |

## Files

- `app.py`: the Streamlit interface
- `qc_core.py`: loading and checks, with no interface code; add new checks to `CHECKS` and `run_checks`
- `viewer.py`: draws a case (DICOM, mask or blank background plus annotations)
- `requirements.txt`, `run_portal.bat`, `.streamlit/config.toml`
- `qc_settings.json`: your saved folders and check settings (delete it before sharing the portal)

Built for ARIA export bundle format 1.0.0. If a later ARIA version changes the export layout,
`load_export` in `qc_core.py` is the place to adapt.
