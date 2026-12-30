# Changes for the M9 to M13 team, 30 December 2026

Branch `review-fixes`, from `combined-m4-m13`. No solver result changes.

**M13 is changed, and it is your module. Please check it.**

- **Cause.** `bends_between` picks the bends that lie between two features by distance. On a folded box (C10, C10r) that finds the tab's bend instead of the side wall's.
- **Change.** `sheet_paths` in `modules/m13_tolerancing/stack.py` reads the bends from the sheet description. Parts without one still use `bends_between`.
- **Effect.** The C10 and C10r track hole, pierced before bending, is within 0.5 mm in 70.8% of samples instead of 56.9%. It still fails. C8 is unchanged.
- **New row.** The upper floor hole, `floor_tab_hole`, is now in `hole_positions`: 58.6%, fails if pierced before bending.
- **New field.** `layers_under_one_bolt` says how far the two floor holes miss each other. It is for information only.
- `m13_report.json` is now version 0.2.0. No field was removed. `studies/seat_riser_tolerancing.yaml` has two new lines for piercing the upper hole after bending.

**What else you will see**

- **M8 preflight is stricter.** It compares each solver file with the test plan. A file edited by hand, for example with another load or clamp size, now fails preflight, and its result is not accepted as current evidence.
- **M5 has five more checks** at the end of `gate_checks`: four in the thinnest sheet and the mass in the thickest. The format is the same.
- **M6 has two more risks for C10r**, DFMEA-16 and DFMEA-17. Their ratings are not reviewed yet.
