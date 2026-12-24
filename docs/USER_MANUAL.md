# PANDA-QC User Manual

PANDA-QC (PANoramic ANnotation Data Audit) checks a batch of ARIA annotations before you accept
it: it re-measures every case from the drawn points, flags anything that looks wrong, lets you look
at each radiograph with its annotations drawn on it, and records your Accept / Return decision.
Everything runs on your own computer. Nothing is uploaded anywhere.

This manual is for using the portal. For installing it or changing the code, see `README.md`.

## Contents

1. [Starting the portal](#1-starting-the-portal)
2. [Loading a batch](#2-loading-a-batch)
3. [Overview tab](#3-overview-tab)
4. [Review tab](#4-review-tab)
5. [Repeatability tab](#5-repeatability-tab)
6. [Decisions tab](#6-decisions-tab)
7. [Master file tab](#7-master-file-tab)
8. [Settings and checks (sidebar)](#8-settings-and-checks-sidebar)
9. [Glossary](#9-glossary)
10. [Troubleshooting](#10-troubleshooting)
11. [Briefing your annotators](#11-briefing-your-annotators)

---

## 1. Starting the portal

**Windows:** double-click `run_portal.bat` inside the `panda_qc` folder.

- The first time, it sets up everything it needs. This needs an internet connection and takes
  about a minute; you'll see a black command window with progress messages.
- After that, it opens straight in your web browser at `http://localhost:8501`.
- A black window stays open while the portal runs. Closing that window stops the portal.
- If your browser ever asks for an email address when starting up, just press Enter — it's a
  one-time Streamlit prompt and nothing is sent anywhere.

To stop the portal, close the black command window, or press `Ctrl+C` inside it.

## 2. Loading a batch

At the top right of the page are two boxes:

- **ARIA export folder** — the folder you extracted from the .zip that ARIA gives you when you
  export a batch (it contains subfolders named `tables`, `annotations`, `masks`, `coco`). You can
  also point at the folder just above it; the portal finds the right one. A **Recent** dropdown
  remembers folders you've used before, and a **Browse** button opens a folder picker.
- **DICOM parent folder** — the folder containing the original radiograph files for this batch
  (for example the RSNA Anonymizer output folder). The portal searches its subfolders too. Without
  this, the viewer draws annotations on a blank background or the exported mask instead of the
  real X-ray.

You can also upload the ARIA export as a .zip file instead, from **Upload export as .zip** in the
sidebar.

**Only cases found in the DICOM folder** (sidebar checkbox, on by default): hides any case whose
radiograph isn't in the DICOM folder you've set. Use this when your DICOM folder only holds some
of the cases in the export — for example when an export mixes a new batch with older annotations
that already went through this process. The header under the title says how many cases are
hidden, e.g. "Radiographs matched: 50 of 50 (50 cases not in this folder hidden)". Turn it off to
see every case in the export, including ones with no matching radiograph.

## 3. Overview tab

A snapshot of the whole batch:

- **Cases / Submitted / Accept / Check / Return / Review** counts at the top.
- **Data completeness**: how many submitted cases have age, sex, menopausal status, a reference
  standard (e.g. DXA), validated calibration, confirmed laterality, an assigned reviewer, and a
  split assignment. Use this to see what's missing before you rely on the batch for analysis.
- **Issues by check**: how many cases triggered each check, so you can see at a glance which
  problems are most common in this batch (for example, if everyone's MCW line is in the wrong
  place, that's an annotator training issue, not 30 separate mistakes).
- **Objects marked absent**: which landmarks or lines were marked "not visible" or "not
  assessable", and on how many cases.

## 4. Review tab

This is where you go case by case.

1. Pick a case from the table (or use **Previous** / **Next**).
2. The radiograph (or mask, if no DICOM folder is set) is drawn with every annotation on it.
   Scroll to zoom, drag to pan, double-click to reset the view. **Flagged objects are drawn in
   red.** Use the view buttons to look at the right side, left side, or the whole image.
3. The panel beside it lists every issue this case triggered, with its severity and a plain-English
   explanation.
4. Record a decision: **Accept**, **Check again**, or **Return**, with an optional comment (for
   example, telling the annotator what to fix). Click **Save decision**.
5. Decisions are saved as you go, to `qc_review/decisions.csv` inside the export folder — so you
   can close the portal and pick up again later without losing anything.

A case is automatically marked **RETURN** if any RETURN-severity check fires on it, **CHECK** if
any CHECK-severity check fires (and no RETURN), otherwise **ACCEPT**. This automatic verdict is a
starting point — your own Accept / Check again / Return decision is what's recorded and used
everywhere else in the portal.

## 5. Repeatability tab

If the same radiograph was annotated more than once (for example, as a repeatability check), this
tab pairs those annotations up and shows how much they disagree on each measurement. Once there
are 5 or more such pairs, it also shows the ICC(2,1) intraclass correlation coefficient, a standard
measure of how consistent repeated measurements are.

## 6. Decisions tab

Download buttons for:

- **QC report** — every case with its automatic verdict, your decision and comment.
- **Return list** — just the cases you marked Return, to send back to the annotator.
- **Accepted list** — just the cases you marked Accept.

Accepting or returning a case in ARIA itself is a separate step you still do in ARIA — these lists
tell you which case IDs to act on there.

## 7. Master file tab

The master file is one CSV that accumulates every batch you've reviewed, one row per case, so you
have a single file to hand off for analysis instead of a separate export per batch.

- **Master file (.csv)** — where it's saved. Close it in Excel before clicking Add batch, or the
  save will fail.
- **Add batch (N new, M updated)** — adds cases from the batch currently loaded. Running it again
  after reviewing more cases updates their rows rather than duplicating them. If **Only cases found
  in the DICOM folder** is on, only matched cases are added, and a note says how many were left out.
- Once there are rows, you can filter by **Batch**, **Verdict**, **Decision**, and **DICOM root
  folder** (which folder of radiographs each case's row came from — useful for excluding an older
  batch that's still sitting in the master file). **Only cases with a DICOM file** hides rows with
  no matched radiograph.
- **Age and sex**: when the ARIA export doesn't record these (as of this export format, it never
  does), the master file reads them from the matching DICOM file's header instead. A
  `demographics_source` column says "DICOM header" for any row filled in this way. If a case has
  no matching DICOM, or the DICOM itself has no age or sex recorded, these stay blank.
- **Export layout**: start from a template (Full, Analysis, Traceability, Review summary) or your
  own saved layout, then tick columns in or out, reorder them, and rename them for the export.
  Choose all cases, the first N, or pick specific ones. Download as CSV or Excel. **Save layout**
  remembers your column choices under a name you give it, for next time.

## 8. Settings and checks (sidebar)

- **Reviewer name**: recorded with every decision you save.
- **Also match DICOMs by checksum**: turn this on only if files were renamed after being imported
  into ARIA; matching by file name is enough otherwise, and checksum matching is slower.
- **Checks**: each one has a severity — **RETURN** (serious, drives the auto-verdict to Return),
  **CHECK** (worth a look), **INFO** (shown but doesn't affect the verdict), or **OFF** (ignored).
  Most also have a threshold in image pixels, with an approximate millimetre hint based on the
  detector's pixel spacing.
- **Save settings** stores your severities and thresholds in `qc_settings.json`, so they're there
  next time you open the portal. **Reset to defaults** undoes any changes. **Export settings** /
  **Import settings** let you share your exact rules with someone else, or move them to another
  computer.

See the check table in `README.md` for what each check catches.

## 9. Glossary

| Term | Meaning |
|---|---|
| ARIA | The annotation tool your team draws landmarks in. PANDA-QC reads what ARIA exports; it does not change anything in ARIA. |
| Export / export folder | The set of CSV and JSON files ARIA produces for a batch, after extracting its .zip. |
| Case pseudonym | ARIA's anonymous ID for one annotated radiograph (e.g. `ARIA-870C243DAC0D`). Never a patient identifier. |
| DICOM | The original radiograph image file (`.dcm`). Carries some header information (like age, sex, acquisition date) separately from ARIA's export. |
| Verdict | The portal's automatic Accept / Check / Return rating, from the checks that fired. |
| Decision | Your own Accept / Check again / Return choice, which is what gets saved and exported. |
| Master file | The one CSV that accumulates every case you've added from every batch. |
| MCW | Mandibular cortical width, measured at the mental foramen. |
| PMI | Panoramic mandibular index: MCW divided by the foramen-to-border height (superior or inferior variant). |
| MCI | Mental index / Klemetti grade (C1, C2, C3) describing the cortex's appearance. |

## 10. Troubleshooting

**"No module named streamlit" or the window closes immediately** — delete the `.venv` folder
inside `panda_qc` and run `run_portal.bat` again so it can reinstall from scratch.

**Browser asks for an email** — press Enter; this is a one-time local prompt, nothing is sent.

**"Radiographs matched: 0 of N" / images don't show** — check the DICOM parent folder path is
correct and contains the `.dcm` files for this batch (subfolders are fine).

**Age / sex still blank in the master file** — this is expected for any case with no matching
DICOM file, or a DICOM whose header doesn't record age or sex. Setting the right DICOM folder and
clicking **Add batch** again refreshes these values for matched cases.

**Can't save the master file / "Close it in Excel"** — the file is open in another program. Close
it there first.

**Settings not sticking between sessions** — make sure you clicked **Save settings** in the
sidebar; otherwise changes only apply for the current session.

## 11. Briefing your annotators

- **MCW** must be measured at the mental foramen and perpendicular to the lower cortical border —
  not at the gonial region.
- Continue both the periosteal and endosteal borders past the foramen rather than stopping short.
- Double-check side labels: patient right appears on the **left** side of the image.
- Decide on one convention for perpendicular vs. vertical measurement lines, and set the
  "Line not perpendicular to border" check's threshold to match it.
- A case sent back for correction should be revisited and resubmitted in ARIA itself. Export the
  **full bundle** again afterwards (not just a CSV), since exact coordinates are only recorded in
  each case's `annotations.json`.
