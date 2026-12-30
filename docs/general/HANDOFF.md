# VAIPER General: handoff

Written 22 December 2026 for the new project. It replaces the older `CLAUDE_HANDOFF.md`, which described commit `a4113a6`.

## 1. Goal and scope

Jack wants the pipeline to work for all similar stamped or sheet-metal parts, with an agentic AI workflow. Today it only works for one seat bracket, called C5.

| Item | Position | Source |
|---|---|---|
| Modules | M4 to M8. M9 only if strictly needed | Jack |
| M9 to M13 | Another team, working from the starting-point repository | Jack |
| Starting point | Stays as it is. The general version is a separate project | Jack |
| Build order | General core first, agents after it | Jack chose this on 22 December |
| Whole plan (`PLAN.md`) | Proposed, not approved | Jack has approved only the build order |
| Phase 1 build plan | Approved by Jack on 22 December and built on branch `phase1-build-plan` | See section 9 |

## 2. Starting point

- Repository: https://github.com/jackfarrell1221/M4-M8-Pipeline-Revised (public), branch `main`, commit `d461c45`.
- `d461c45` changes two documentation files only. The code is `8870b42`, which is the commit the tests and solves cover.
- The original published snapshot was `a4113a6`. Since then the work added the 50 mm C5 base, versioned schemas, the M9 case report, the CalculiX set-up script and two M8 fixes.
- The full solver outputs are on Jack's laptop only, not on GitHub.

## 3. What is verified

**Code**
- All 53 tests pass on Jack's laptop.
- A fresh clone of `d461c45` was installed and tested on Linux on 22 December. All 53 tests passed, C5 rebuilt, and 8 of 8 decks passed preflight.
- That Linux rebuild matched the laptop run. Seven decks were identical. The eighth, the working-load deck, differed only in mesh node numbers.
- Not tested: a fresh install on Windows.

**C5, run `c5-v3-20261222`** (`C5_gusseted_L_2p8`, 2.8 mm sheet, 50 mm base)

| Check | Result | Limit | Status |
|---|---|---|---|
| CAD mass | 263.6 g | 300 g or less | Pass |
| DFM rules | No violations | | Pass |
| Working-load stress, M8 | 59.2 MPa | below 355 MPa | Pass |
| Permanent set after working load | Not evaluated | 0.1 mm or less | **Open** |
| Vertical stiffness, M8 | 10.6 kN/mm | 5.0 or more | Pass |
| Fore-aft stiffness, M8 | 4.21 kN/mm | 2.0 or more | Pass |
| First mode, M8 | 22.4 Hz | 20 Hz or more | Pass, screening only |
| LC1, LC2, LC4, LC7 | Solver completed | None configured | **Screening only** |

- M5 agrees on stiffness and first mode: 10.4 kN/mm, 4.17 kN/mm and 22.3 Hz.
- M5 working stress is 19.2 MPa because M5 reports the 99.5th percentile and M8 reports the maximum. The two are not directly comparable.
- The run has 10 DFMEA modes, 8 CAE cases, 6 physical tests, 20 other planned activities and 94 linked requirements.
- Every result is marked `EXPLORATORY_UNVALIDATED_MATERIAL`. All five engineer gates in this run are still pending.

The reference files are in `baseline/c5`. `scripts/compare_c5_baseline.py` compares a new run with them.

## 4. Known limits

1. **Crash cases are screening only.** LC1, LC2, LC4 and LC7 solve, but the model has no plasticity data. LC4 peaks at about 13,000 MPa, which has no physical meaning. They need an approved elastic-plastic curve from coupon tests.
2. **Permanent set is not evaluated.** An elastic model always springs back to zero, so that reading proves nothing.
3. **Requirements have no wording.** `inputs/srb_req_001.json` has 94 IDs with section, priority and method, but no requirement sentences. The M6 and M7 agents need the full SRB-REQ-001 Rev B text.
4. **Floor contact is simplified.** Every deck clamps the floor bolt area. Only the working-load deck also supports the rest of the floor pad, because its load is purely downward. The other seven use the clamp alone, so fore-aft stiffness and first mode are conservative. Contact with bolt preload is not modelled. `docs/m9-m13-handoff.md` now says this correctly.
5. **C5's gussets are fused boxes with no bend.** C5 has no true flat pattern. This matters for M11, not for M4 to M8.
6. **Geometry uses nominal thickness.** Minimum-tolerance thickness, weld-nut mass, bend relief and vehicle interfaces are open.
7. **There is little AI today.** A model is called for dimension edits, the workbench assistant and mesh notes. `ai_log.jsonl` records ordinary code steps only. If the model is missing, these calls fall back to rules.

**CalculiX settings that work.** Use 8 threads, one per physical core. More was up to three times slower. PARDISO was fastest when timed on C6 on 22 December 2026: 38 seconds for a linear deck, against 66 to 109 for PaStiX, with the same displacements. The nonlinear decks need PARDISO, because PaStiX crashes after the first increment. `inputs/cae_sop.yaml` and `ccx_runner.py` already set this. As generated, linear decks take about 90 seconds, modal 1.5 to 3.5 minutes, and nonlinear 30 to 35 minutes each.

**Fast solves.** `run_project ... --solve all --fast` solves with PARDISO, and puts the whole load of an elastic deck without contact in one increment. The generated deck does not change. The run keeps a copy of the deck as solved, with its hash. On C5, LC4 took 3 minutes and gave the saved 13,048.68 MPa and 3.96557 mm, and the first mode gave the saved 22.426 Hz. The other C5 cases were not repeated. All 8 C6 decks took about 10 minutes, one at a time. A solve needs about 6 to 7 GB, so do not run two at once. Decks with plasticity or contact keep their increments.
 Install the solver with `uv run --no-sync python -m scripts.setup_calculix`.

**Cloud threads.** Gmsh needs a system library there: `sudo apt-get install -y libglu1-mesa libgl1 libxrender1 libxcursor1 libxft2 libxinerama1`. CalculiX set-up is Windows only.

## 5. What ties the code to C5

Read from the code at `d461c45`. Phase 1 removed these. The table is kept as the record of what changed.

| Place | What is fixed |
|---|---|
| `schemas/pipeline.py`, `ConceptParameters` | Four template names, four seat positions, 2.0 to 3.2 mm sheet, one floor hole and one track hole |
| `schemas/pipeline.py`, `AcceptanceCheck` | Six allowed metrics, including vertical and fore-aft stiffness |
| `orchestrator.py` | Requirements path, LC4 for the load path, assumption A17 for the envelope, five default concepts |
| `m4_concepts/templates.py` | L shapes put bolts at ±19 mm. Each builder writes its own tags |
| `m4_concepts/topo_opt.py` | Floor pads below, load at top centre |
| `m4_concepts/dfm_check.py` | Three named holes, limits looked up by assumption number (A17, A22, A23) |
| `m5_screening/coarse_fea.py` | `floor_mount_hole`, `track_mount_hole`, 12 mm clamp radius, a quarter of the seat mass, stiffness along X and Z |
| `m5_screening/screener.py` | Limits taken from `PER_STIFF`, `PER_MODAL` and A23 |
| `m6_dfmea/dfmea_generator.py`, `review.py` | Ten failure modes in code, with starting ratings keyed to those ten |
| `m7_dvp/dvp_generator.py` | Eight CAE cases and six tests in code. LC1 to LC7 must exist |
| `m8_cae_prep/mesher.py` | Two couplings, floor and track, with a 12 mm clamp radius |
| `m8_cae_prep/deck_builder.py` | Fixes the floor and loads the track. Refuses any other tag. Material name HSLA355 |
| `m8_cae_prep/preflight.py` | Requires floor and track couplings, and `NSET_SEAT_CG` for modal decks |
| `m8_cae_prep/ccx_runner.py`, `m9_results/assess.py` | Read displacement at the track node sets and stiffness along X and Z |
| `m7_dvp/evidence.py`, `m8_cae_prep/working_load.py` | DVP-04-WORK and SRB-PER-001 have their own rules |
| `workbench/` | Seat bracket labels, sliders and assistant prompt |

**Reusable as it is:** run manifests with file hashes, engineer gates, evidence that goes stale when inputs change, the solve queue, mesh quality checks, schema versioning, and M9's separate statuses.

**Watch for:** `AcceptanceCheck` is part of the `dvp_package` schema that the M9 to M13 team reads. Opening the metric list needs a version bump and a note to that team.

## 6. What to do next

### Phase 1, general core (built, see section 9)

| Step | Build | Done when |
|---|---|---|
| 1 | Project file and family pack loader. Move C5's data out of code into the first pack, formed bolted brackets | C5 matches the reference |
| 2 | Interface roles: fixed, loaded, datum, contact, keep-out. Any number of each | C5 matches. No floor or track names in the M5 and M8 core |
| 3 | Features that carry their own tags, so rules and mesh sets apply to any number of holes and bends | C5 matches. DFM checks every hole found |
| 4 | Failure modes, load cases and tests as pack data | C5 gives the same 10 modes, 8 cases and 94 links |
| 5 | Named result probes, with the small M9 reading change | The saved C5 `.dat` files in the `M4-M8` folder still give the values in the reference M9 report, with no new solves |
| 6 | Second bracket: two fixed bolts, one loaded face | Decks pass preflight and one linear solve is read correctly, with no core code change |
| 7 | A test that fails if a core module mentions a seat, a track, C5 or an `SRB-` ID | The test passes |

C5 keeps its current fused-gusset shape, so results can be compared like for like. New templates should be bent by construction.

### Later (proposed)
- **Phase 2:** agents for M6 and M7. The code is built, but no local model has passed the trial. See section 12.
- **Phase 3:** agents for M4, M5 and M8. A third bracket goes from project file to checked decks through five gates.

## 7. Open questions for Jack

| Question | Needed for | Until answered |
|---|---|---|
| Which real part is the second bracket? | Step 6 | Use a plain L-shaped equipment bracket, with invented values marked as assumptions |
| Where should the new code be stored on GitHub? | First push | Keep it local. Recommended: a new private repository, `M4-M8-General` |
| Who can supply the full SRB-REQ-001 Rev B text? | Phase 2 | Do not write requirement text |
| Which graphics card will run a local model? | Phase 2 | No model choice |
| Must all part data stay local, or only partner data? | Phase 2 | Treat all part data as local only |
| Who can supply coupon data for the steel? | Crash cases, permanent set | Keep both open |

## 8. Where things are

- `README.md`: how each stage works. `examples/c5/README.md`: how to rebuild C5.
- `docs/m9-m13-handoff.md`: the files that downstream modules read.
- `docs/general/PLAN.md`: proposed architecture, family packs, agents, gates and local model options.
- The project files also hold the pipeline modules PDF (M0 to M20), if Jack uploaded it.

## 9. Phase 1 as built

**Verified on 22 December 2026, on Jack's laptop**

- The seat riser runs M4 to M8 from `inputs/srb_req_001.json`. All 14 compared C5 files match `baseline/c5`, apart from the approved plan additions (`dvp_package` 1.1.0, interface list, named probes).
- The eight saved C5 solver outputs, read through the named probes, give the same values and outcomes as the reference M9 report. No C5 case was solved again.
- C1 to C5 match `baseline/general`, apart from one decision. Jack decided that locating holes count in the hole-to-bend check. C4 now fails it, 8.40 mm against 9.50 mm, and C2, which failed before, now reports 9.75 mm against 11.00 mm.
- The L-bracket in `projects/equipment_bracket` runs M4 to M8, passes its forming rules, and all three decks pass preflight.
- One L-bracket case was solved, `EQB-DVP-02-SHOCK-Z`, 584 N down with an 11.97 N m moment. The bolt reactions add up to 584.0 N. M9 reads the same values as a direct read of the output file.
- The workbench opens both projects, and starts a run of either.

**L-bracket result. Every input is an assumption, so this tests the software and not a design.**

| Quantity | Value | Limit | Reading |
|---|---|---|---|
| Peak von Mises stress, M8 | 878 MPa | below 355 MPa | FAIL, screening only |
| Highest stress 2 mm or more outside the clamp edge | about 270 MPa | | Not a check |
| Hand estimate, full base width in bending | 228 MPa | | Not a check |
| Coarse M5 stress, 99.5th percentile | 122 MPa | below 355 MPa | Pass |
| Loaded face movement | 0.71 mm | none stated | Reported |

The peak sits exactly at the edge of an 8 mm rigid bolt clamp. A rigid edge makes that stress depend on the mesh, so it is not a strength figure. It is not proof of strength either. The M5 pass and the M8 fail differ because M5 leaves out the top 0.5% of elements.

**Seat requirements.** All 94 are linked to a planned check, test or review. Only three have a numeric simulation limit: SRB-PER-001, SRB-PER-005 and SRB-PER-006. Ten more appear in screening cases with no configured limit. The rest rely on tests, system analyses, inspections and document reviews, which have not been done.

**Open, not changed in code**

- The Action Priority formula in M6 was a demonstration rule. Section 14 replaced it.
- C5's first mode may fall to about 19.7 Hz at the minimum sheet thickness of 2.57 mm, against 20 Hz. This is an estimate, not a solve.
- C5's 12 mm clamp radius was larger than standard hardware for its bolt. Section 14 changed it to 10 mm.
- The bend is meshed with about three elements across its arc. Refine it before quoting a bend stress.
- The old Streamlit page, `app.py`, still works on C5 only.

**Final check:** all 108 tests pass. C5 was rebuilt without solving, and both comparisons match. The author reviewed the whole change. Nobody else has reviewed it.

**Choices made during the build, for Jack to overrule**

| Choice | Why | If it is wrong |
|---|---|---|
| Family pack loading is in its own file, `core/family.py` | Schemas can check a shape without loading a project | One extra file |
| L-bracket values come from the separate research thread, at 584 N | Jack asked for researched values | The L-bracket numbers change |
| A check with no measurement stays open, so 6 rules can be open instead of 4 | Bend radius and hole size are now read from the part | None, it is stricter |
| Permanent set from an elastic model is never judged, in any case | It always returns to zero | None, it is stricter |
| Bolt spacing uses 2.4 times the hole diameter in both directions | It is the larger EN 1993-1-8 value | Slightly strict along the load |
| Physical tests carry an empty probe list | Every case in the plan has the same shape | Six empty lists to remove |
| Step 6 changed two core files, although the plan said none: `core/project.py` for workbench text and `coarse_fea.py` for speed | The coarse screen was very slow on a large loaded face | M5 numbers move by about 0.0002% |
| M5 numbers of C1 to C5 are compared to 0.001%, before 0.0001% | The saved first mode repeats only to about 0.0002% | A smaller drift goes unseen |
| `scripts/run_project.py` was added to run any project | The C5 script could not | One extra script |
| The assumption label of the DFMEA files is in the file name | A label field would change C5's output | A renamed file loses its label |

**Small things left**

- Restart the workbench after editing a project file, because it keeps the loaded copy.
- The test sheet download is now called `working-load-test-draft.md`.

## 10. Shapes described as sheets (branch `sheet-description`)

Jack approved this on 22 December 2026 as the standard way to add brackets. `docs/general/ADD_A_BRACKET.md` explains how. C1 to C5 keep their own code.

`core/sheet.py` builds the solid, the measured features, the tagged faces and the flat pattern from one description in `family.yaml`. It covers flat panels with cut corners, bends of any angle below 180 degrees, round holes, slots, bend relief, welds between touching panels, ribs and round embosses on a flat panel, and ribs across a bend.

**Verified**

- `plain_L` is now a description. It is the same solid as the old code at three sets of dimensions, with the same features, tags and forming results. The old code is kept in `tests/coded_plain_l.py` for this check.
- Volumes of a Z bracket, of bends at 30, 45, 60 and 120 degrees, of slots and of relief notches agree with hand calculations.
- `angled_tab`, with a 40 degree tab, a slotted bolt hole and relief, runs M4 to M8 without solving, and its three decks pass preflight. The sizes and loads are invented for the test.

- `L_side_gussets`, an L with two bent, tapered gussets, was added as data only. It runs M4 to M8 without solving, and its three decks pass preflight.
- A bend too short for 3 elements at the normal size gets a finer mesh. In `angled_tab`, bends of 10, 20, 30, 45 and 60 degrees now get 3 or 4 elements across. Before, those below 60 got 1 or 2. C5's bends are long enough, so its mesh is unchanged.

- `L_welded_gussets` has the same gussets, reaching the upright and welded to it. It runs M4 to M8 without solving, and its three decks pass preflight.

**What the gussets do, from the M5 screen.** Invented sizes, 42 mm high and 28 mm long, 3 mm sheet. No solve.

| | Plain L | Bent gussets | Welded gussets |
|---|---|---|---|
| Mass, limit 400 g | 315.1 g | 359.5 g | 395.6 g |
| Vertical stiffness | 3.61 kN/mm | 3.83 kN/mm | 5.53 kN/mm |
| Fore-aft stiffness | 0.838 kN/mm | 0.830 kN/mm | 2.92 kN/mm |
| First mode | 120 Hz | 120 Hz | 196 Hz |

**What a rib in the base does, from the M5 screen.** `L_ribbed`: one rib 33 mm long and 18 mm wide between the bolts, 3 mm sheet. Invented sizes, no solve. Both depths run M4 to M8, and their three decks pass preflight.

| | Plain L | 3 mm rib | 5 mm rib |
|---|---|---|---|
| Mass | 315.1 g | 316.4 g | 317.4 g |
| Vertical stiffness | 3.61 kN/mm | 3.92 kN/mm | 4.02 kN/mm |
| Fore-aft stiffness | 0.838 kN/mm | 0.883 kN/mm | 0.896 kN/mm |
| First mode | 120 Hz | 124 Hz | 125 Hz |
| Average stretch of the sheet at the rib | - | 10.7% | 19.0% |

Supplier sheets give S355MC a minimum elongation of 23% (A5) at 3 mm and 19% (A80) below 3 mm. The average stretch of the 5 mm rib is close to that, and its walls stretch more, so it may split. The volumes of ribs and embosses agree with hand calculations.

**What a rib across the bend does, from the M5 screen.** `L_bend_rib`: one rib in the middle of the bend, reach 12 mm, 3 mm sheet. Invented sizes, no solve. Both widths run M4 to M8, and their three decks pass preflight.

| | Plain L | 24 mm wide | 36 mm wide |
|---|---|---|---|
| Mass | 315.1 g | 314.9 g | 313.3 g |
| Vertical stiffness | 3.61 kN/mm | 3.83 kN/mm | 3.82 kN/mm |
| Fore-aft stiffness | 0.838 kN/mm | 1.203 kN/mm | 1.196 kN/mm |
| First mode | 120 Hz | 138 Hz | 138 Hz |
| M5 stress, limit 355 MPa | 122 MPa | 128 MPa | 125 MPa |
| Growth of the sheet straight across the rib | - | 33% | 15% |

The wide rib gives the same stiffness for less than half the stretch. The volume agrees with a sum over sections worked out by hand, and the outline agrees with the solid for bends up and down, at 45, 90 and 120 degrees and on every edge.

**Choices to review**

| Choice | Why | If wrong |
|---|---|---|
| Reach of a rib across a bend at most 4t | Shop advice for the flat side of a 45 degree gusset, from search extracts. The wording is unclear, and it is read here as the reach from the end of the bend | Longer ribs, which are stiffer, are refused |
| 8t from such a rib to a hole, 8t + R to an edge | The same shop advice | Parts with closer holes are refused |
| A rib or emboss keeps the full sheet thickness | Real thinning needs a forming simulation or supplier data | Mass, stiffness and strength come out too high |
| Rib depth at most 3t; 3t to holes and edges, 3t + R to bends | Shop advice from search extracts, for steel in general. Edge advice runs from 2t upwards | A strong steel can split at less than 3t |
| 3t between two pressed shapes | Engineering judgement | Shapes that fit closer are refused |
| A tapered flange is measured at its shortest side | The press tool has to hold the whole bend | Pointed gussets fail the flange rule |
| A weld joins the full thickness over the whole contact | The simplest join. Every output lists it as an assumption | Stiffness is too high for a smaller weld |
| Weld length at least 30 mm | EN 1993-1-8 gives no load to a shorter fillet weld. Read as search extracts, not in the standard | Short welds fail that a shop would accept |
| Relief width at least 1.5t | Shop advice runs from 0.5t to 1.5t. Taken from search extracts, not from a standard | Good parts with a narrow notch fail |
| Relief depth at least t + R from the start of the bend | Shop advice gives t + R from the bend line, which asks for less | Notches slightly deeper than needed |
| A flange that needs relief and has none fails | A missing notch must not pass | None |
| A bolt in a slot is measured at the nearest end of its travel | It is the worst position | Slightly strict |
| The bolt edge rule of 1.2 d also applies to slotted bolt holes | The pack has no separate rule | It may be too low for a slot. Check it against the standard |
| The pack is now version 0.2.0 | It has new shapes and rules | None |

**Open**

- The flat size needs a K-factor for the sheet and press. None is stated, so the L-bracket blank is a range, 134.0 to 135.1 mm by 100 mm.
- Shallow bends make large models. `angled_tab` has 110,000 nodes at 60 degrees, 213,000 at 20 and 443,000 at 10. None of these has been solved.
- Tool access is not evaluated beside a bend of more than 90 degrees.
- Weld strength is not checked. Three failure modes and one inspection cover welds. Their ratings, the weld size, the ISO 5817 quality level and the sample count are open.
- Splitting and thinning at a rib or emboss are not checked. The depth tolerance, least thickness, sample count and ratings are open.
- A rib across a bend meets the flat sheet at a sharp corner in the model, so stress there is not reliable. A real tool leaves a radius.
- A hole inside an emboss, and hems, are not covered.
- The rule of 3 elements across a radius checks the straight sides of a rib, not its round ends or a round emboss.
- The loaded face of the control-unit bracket is modelled as rigid, so a rib on the upright would show no gain there.

## 11. The requirements document

SRB-REQ-001 Rev B was compared with the pipeline on 22 December 2026. `REQUIREMENTS_CHECK.md` has every requirement and the decisions left to Jack.

- **Verified:** 94 of 96 requirements match. The cost ones, SRB-CST-002 and SRB-CST-003, are absent.
- **Verified:** the document's wording and assumptions load from `projects/seat_riser/requirement_wording.json` and show in the workbench. They change no number.
- **Verified in the M5 screen only:** with the hole and slot that SRB-INT-008 asks for, C5 reaches 20.6 Hz, and 18.5 Hz at 2.57 mm, against 20 Hz.
- **Verified:** C6 (`C6_located_L_3p0`), approved by Jack, runs M4 to M8, and all 8 decks were solved and read by M9. Three cases pass, the working load stays incomplete because permanent set needs a plastic curve, and the four crash cases are screening only. `REQUIREMENTS_CHECK.md` has the numbers. The M5 screen gives 23.8 Hz, and 21.0 Hz at 2.72 mm. Run it with `python -m scripts.run_project seat_riser --concept C6_located_L_3p0 --out runs/<name>`.
- **Verified:** a seat concept without the locating hole and slot fails M4, by Jack's decision (`locators_required` in the project file). C3 and C5 fail it, so `run_project seat_riser` needs `--concept` or `--all-concepts`. The C5 rebuild and the C1 to C5 comparison turn this gate off, because their reference is older.
- **Verified, on an assumed thickness:** C6 at 2.72 mm passes the same checks. Its first mode is 20.97 Hz against 20 Hz. Repeat it with `python -m scripts.run_project seat_riser --concept C6_located_L_3p0 --assume-thickness 2.72 --solve all --fast --out runs/<name>`. The run records the assumption in `workbench_request.json`. It took 20 to 25 minutes.
- **Proposed, not approved:** minimum thickness as the rule for all decks, and the cost requirements.

## 12. Phase 2, AI drafts for M6 and M7

Jack approved `PHASE2_BUILD_PLAN.md` on 22 December 2026, with the AI running only on his laptop. It is built on branch `phase2-ai-drafts`. **No model has passed the trial, so there is no real AI draft yet.**

**Verified**

- One connection to the model (`modules/agents/model_client.py`). A `local_only` project refuses any address outside this computer.
- Code checks every drafted line: exact quotes, every figure, unit and standard, links, ratings and results. Each check was switched off in turn, and tests failed each time.
- The review page (`/drafts` in the workbench) approves, edits or rejects one line at a time. A refused line cannot be approved. An approval lapses if the line or its sources change.
- `run_project ... --with-approved <file>` adds approved lines to a run, unrated. In a C6 run with sample lines, all 8 decks were identical and the 10 existing rows unchanged. With the option off, C5 and C6 match their references. The M6 gate stays closed until a person rates the new rows.
- `knowledge/recalls.json` holds 247 public US recall records. None is accepted, so none can be cited. Accept one with `python -m scripts.fetch_recalls accept <number> --engineer <name> --note <why>`.

**The model trial (`scripts/try_models.py`)**

| Mark | Needed in every round | Qwen3.5 4B, 3 rounds | Qwen3.5 9B, 1 round |
|---|---|---|---|
| Replies that can be read | all | all | all |
| Existing failure modes found again | 8 of 10 | 5, 6, 6 | 5 |
| Requirements sorted correctly | 10 of 12 | 7, 8, 6 | 7 |
| Lines accepted first time | 70% | 83%, 68%, 75% | 20% |

- The marks and the answer key were committed before any model ran, and did not change. The ten modes are a comparison, not the truth: no expert has approved them.
- A first attempt was stopped after 2 of 19 groups and not scored, because the reply format allowed any number of lines. The 9B trial was stopped after round 1, because one failed round already decides it.
- The 4B often gave the wrong failure, such as yielding for the vibration requirements. The 9B often copied the right wording but quoted too few words to cover its figures.

- For diagnosis only, not a pass: with every refused line counted, the 9B's one round reaches 8 of 10 modes and 10 of 12 sorted. The 4B stays at 5 or 6 modes and 7 or 8 sorted.

**Proposed, not approved:** let code attach the quotes, keep the 9B on the laptop, write a new answer key first, and repeat the trial with the same marks.

**Open:** which model to use. The answer is Jack's. The answer key has now been seen, so a changed prompt or task needs a new key that is written before the next trial.

**Not run:** a real DFMEA or test-plan draft, and any new solve.

## 13. Where each input comes from

Jack asked on 22 December 2026 for every module to rest on engineering evidence and not on AI.

**Verified**

- `basis.yaml` in the family pack and in each project names the source of every rule, limit, score weight, failure mode, load case, test and simulation setting. `core/basis.py` lists the items from the project itself, so a new one without a record shows as "No record", and a test fails.
- The software works out the level. **Backed** needs a regulation, standard, steel-maker data, measured study, field record or handbook that was opened and covers this very item. A guide, a study of another part, a search extract or a value the requirements document calls assumed gives **Partly backed** at most. **Differs from source** means the pipeline does not do what its source says.
- The seat riser has 86 items since section 14: 18 backed, 40 partly backed, 24 with no source and 4 that differ. The second bracket has 69: 18, 29, 19 and 3.
- Every run now saves `engineering_basis.json` and `engineering_basis.md`. The workbench shows the same at `/basis`. No existing result changes.
- **M5:** in the C1 to C6 run with the old inputs only C6 passes the must-have checks, so the weights compared nothing. For passing concepts 56% of the score is always the same, and only mass and stress can separate them (`modules/m5_screening/scoring.py`).
- **M6:** the demonstration priority formula, used until section 14, disagreed with the published AIAG and VDA table for 276 of the 1,000 rating combinations. With the starting ratings, DFMEA-06 and DFMEA-08 would go from Low to Medium and DFMEA-04 from Medium to Low (`modules/m6_dfmea/priority_table.py`). Two copies of the table were read, not the handbook itself.
- **M7:** the largest sample in the plan is 5. If none fails, that shows 63% reliability at 90% confidence. 22 are needed for 90% (`modules/m7_dvp/samples.py`).

Jack approved the five changes proposed here on 22 December 2026. Section 14 has them.

**Open:** the sources that only Jack or the vehicle maker can give are the stiffness limits, the mass target, the fatigue forces, the 30 g of LC7, the 13 kN share of LC4, the bolt preload and the plastic curve.

## 14. The five changes and the research library

Jack asked for all five changes on 22 December 2026. They are built on `phase2-ai-drafts`.

| Change | Where | Effect on the seat riser |
|---|---|---|
| Published AIAG and VDA priority table | `modules/m6_dfmea/priority_table.py` | DFMEA-06 and DFMEA-08 go from Low to Medium, DFMEA-04 from Medium to Low. The engineer still enters the priority |
| Failure mode for a wrong or misplaced bracket | `DFMEA-11`, linked to DVP-18-FITUP and SRB-ASM-002 | 11 failure modes. No severity or starting ratings: the engineer sets them |
| Weld nut to edge, at least 3 mm | `weld_nut_to_edge` in `dfm_rules.yaml`, nut size under `dfm.weld_nuts` in the project file | C4 and C6 fail with 2.19 mm |
| Seat weight in LC4 | `force` of LC4 in `load_cases.yaml` | From 9,192 N forward and 9,192 N up to 9,928 N and 10,296 N. Still screening only |
| Clamp the size of an M10 washer | `clamp_radius_mm` in `project.yaml`, 12 to 10 mm | C6 falls from 23.8 Hz to 19.6 Hz against 20 Hz, so it fails |

**Verified, without solving**

- A rebuild with the old inputs (`with_saved_inputs`) gives the saved C5 and C6 results. Only the note about the priority table differs, and that is recorded in `decisions.json`.
- With today's inputs, C1 to C6 all fail M4 or M5. C7 (`C7_located_L_3p2`, made the main concept in section 15) passes: 290.8 g, first mode 22.8 Hz, stiffness 9.0 and 5.5 kN/mm. It is C6 in 3.2 mm sheet, 42 mm wide, with a longer top flange and the locators moved clear of the washer. At 2.92 mm the screen gives 20.03 Hz, which leaves no real margin.
- C7 runs M4 to M8. All 8 decks pass preflight.

**Correction:** section 13 used to give 2.94 kN as the seat's part of LC4. That is the whole seat. One foot's share is 736 N forward and 1,104 N up, with the rigid-body rule of assumption A5 that LC1 already uses.

**Assumptions behind these**

- The 10 mm clamp is an M10 washer. The requirements name the bolt but not its head or washer. A flange bolt seats on up to 10.9 mm, and C6 then reaches 21.5 Hz.
- The weld nut is 17 mm across flats (DIN 929, from supplier tables). It is measured from a corner, because its direction is not fixed. From a flat side, C6 has 3.5 mm.
- The 3 mm comes from one welding guide, not from a vehicle maker's standard.

**Checks:** `python -m scripts.run_c5_example` and `run_project seat_riser --all-concepts --saved-inputs` were rebuilt and compared with the references. The full suite has 288 tests.

**CalculiX:** only C7 has been solved with the new clamp and LC4. See section 15. The saved C5 and C6 results describe the old inputs.

**Research library:** `knowledge/library/` lists every source found so far, for seat brackets and other vehicle brackets. The papers and 1,433 US recalls are in `Desktop\VAIPER Research Library` on Jack's laptop. Search it with `python -m scripts.library find "<words>"`. Most sources are leads that nobody has read yet, and each one says so.

## 15. C7 is the main concept, solved in CalculiX (replaced by C7b, section 16)

Jack made C7 the main concept on 23 December 2026 and asked for its 8 load cases. `reference_concept` in the project file is now C7. The saved checks keep C5 (`saved_reference`). Run `c7-full`: all 8 decks completed on the current model.

| Check | C7 at 3.2 mm | Limit | Outcome |
|---|---|---|---|
| Vertical stiffness | 8.47 kN/mm | 5 or more | Pass |
| Fore-aft stiffness | 5.26 kN/mm | 2 or more | Pass |
| First mode | 22.36 Hz | 20 or more | Pass, single-foot screening |
| Working-load peak stress | 50.8 MPa | below 355 | Pass, but the number depends on the mesh |
| Permanent set | Not evaluated | 0.1 mm or less | **Open**, needs a plastic curve |
| LC1, LC2, LC4, LC7 | Completed | None | **Screening only**, not strength results |

**Mesh check** (`python -m scripts.mesh_check runs/<name> --size <mm>`, linear and modal cases only)

| Element size | Nodes | Vertical | Fore-aft | First mode | Working-load peak |
|---|---|---|---|---|---|
| 2.1 mm | 100,112 | 8.56 | 5.30 | 22.40 Hz | 44.6 MPa |
| 1.6 mm, the standard deck | 176,394 | 8.47 | 5.26 | 22.36 Hz | 50.8 MPa |
| 1.35 mm | 244,838 | 8.48 | 5.26 | 22.32 Hz | 55.6 MPa |

Stiffness and first mode change by about 1% at most, so they do not depend on the mesh. The peak stress still rises, so it is not a settled value. It stays about six times under the limit.

**Thin sheet: fails.** At an assumed minimum thickness of 2.92 mm the first mode is 19.71 Hz against 20 Hz (run `c7-thin`, this one case only). The coarse screen had given 20.03 Hz. By straight-line estimate the limit is reached at about 2.95 mm. The ordered tolerance is not known, and the 20 Hz applies to the whole seat, by assumption A15.

**Settings:** CalculiX 2.24 with PARDISO, 8 threads, and the whole load in one increment, because the model is elastic without contact. Bolt preload, slip and contact are not modelled.

## 16. C7 settled for real sheet thickness: C7b

On 23 December 2026 Jack said there is no supplier tolerance and asked to use the usual one and settle C7.

**Tolerance.** SRB-REQ-001 Rev B gives no number. SRB-MAT-008 asks for "minimum thickness within the steel standard's tolerance". IS 1852:1985, clause 8.2.2, for strip over 3 up to 5 mm thick:

| Coil width | Tolerance | Thinnest 3.2 mm sheet |
|---|---|---|
| Up to 1250 mm | 0.25 mm either way | 2.95 mm |
| Up to 1550 mm | 0.30 mm | 2.90 mm |
| Above 1550 mm | 0.35 mm | 2.85 mm |

EN 10051 as two mills' tables give it, for this strength: 0.25 to 0.31 mm. The coil width is not known, so 2.85 mm is used. It stays an **assumption** until a supplier confirms it. IS 5986:2011 sends sheet dimensions to IS 1730, which was not read, and flats to IS 1852. Only the 1985 edition of IS 1852 was read.

**Change.** C7 falls to about 19.3 Hz at 2.85 mm in the coarse screen. `C7b_sloped_L_3p2` is C7 with a 38.6 mm wide foot (was 42), 104 mm long (was 82.8), the locators 42 mm out and 8.7 mm to each side, and side walls 45 mm high at the web that slope to 12 mm. Picture: `c7-before-after.png`. C7 stays in the list as a record.

**Results.** All 8 decks completed at each thickness, on the current model, in runs `c7b-thin` and `c7b-full`.

| Check | 2.85 mm | 3.2 mm | Limit | Outcome |
|---|---|---|---|---|
| Mass, CAD | 231.4 g | 257.2 g | 300 g or less | Pass. About 283 g at 3.55 mm, before a nut of about 9 g and the coating |
| Vertical stiffness | 7.91 kN/mm | 10.75 kN/mm | 5 or more | Pass |
| Fore-aft stiffness | 5.12 kN/mm | 7.05 kN/mm | 2 or more | Pass |
| First mode | 20.64 Hz | 24.14 Hz | 20 or more | Pass, single-foot screening |
| Working-load peak stress | 50.8 MPa | 37.4 MPa | below 355 | Pass, but the number depends on the mesh |
| Permanent set | Not evaluated | Not evaluated | 0.1 mm or less | **Open**, needs a plastic curve |
| LC1, LC2, LC4, LC7 | Completed | Completed | None | **Screening only**, not strength results |

**Mesh check at 2.85 mm.** A 1.2 mm mesh (298,585 nodes) against the standard one (213,804 nodes) gives 20.62 against 20.64 Hz, 7.89 against 7.91 kN/mm and 5.12 kN/mm for both. The working-load peak stress rises from 50.8 to 54.4 MPa.

**Open**
- **Forming.** The side walls are fused blocks, as in C5 to C7, so there is no true flat pattern. Nobody has shown that C7b can be stamped from one sheet. A toolmaker, or a redraw as a sheet description, has to settle this.
- `gusseted_L_sloped` is a coded variant of the C6 and C7 builder, not a sheet description, which is the standard for new shapes.
- The locating hole and slot are 17.4 mm apart, was 21, so they hold the foot's angle less tightly.
- The first mode still rests on the 10 mm washer radius, and on 20 Hz being a whole-seat limit (A15).

**A mesh fault found on the way.** With walls 48.6 mm high, their top edge ran into the top bend and left a sliver, and the mesh failed the quality check. That run is not used. At 45 mm the mesh passes.

## 17. C8: C7b redrawn as a bent strip with two welded side plates

On 23 December 2026 Jack approved redrawing C7b as bent sheet with welded side walls and solving it again. **C8 is a candidate. C7b stays the main concept until he chooses.** Picture: `c8-welded-plates.png`.

**It departs from a requirement.** SRB-MFG-001 (a "must") sets the route: progressive die, projection welding of the nuts, e-coat. C8 needs two extra plates, six welds and a fixture. SRB-CST-002 also limits the price to ₹50 a foot, and no cost was worked out. Using C8 needs a change or a deviation that the customer agrees to. This was found after welding had been recommended to Jack.

**Shape.** `Z_side_plates` in `family.yaml` is a sheet description, not code. `stands_at` is new in `core/sheet.py`: a separate flat plate that is welded on.

| Piece | Blank |
|---|---|
| Strip with two bends | 32.2 mm wide, 150.4 to 152.7 mm long. A range, because no K-factor is stated |
| Side plates, two | Cut from 101 by 51.8 mm |

- The strip's 32.2 mm leaves the 32 mm bolt tool (A22) 0.1 mm on each side.
- The locating hole and slot are in line, 14 mm apart. Side by side, as in C7b, they are too close to the edge of the strip. It is a draft layout, as before.
- A plate overlaps half of the pad and top flange edges, a half-open corner joint. The welds are modelled as solid metal over that contact.

**Bent walls were tried first and dropped.** With the side walls bent up from the same blank and welded to the web, the hole-to-bend rule pushes the walls out to 46 mm overall. In the coarse screen that gave 18.2 to 18.8 Hz at 2.85 mm, for 274 to 314 g nominal.

**Results.** All 8 decks completed at each thickness, on the current model, in runs `c8-thin` and `c8-nominal`. The run `c8-full` was cut off and is not used.

| Check | 2.85 mm | 3.2 mm | Limit | Outcome |
|---|---|---|---|---|
| Mass, CAD | 230.8 g | 258.3 g | 300 g or less | Pass. 285.6 g at 3.55 mm, before a nut of about 9 g, the weld metal and the coating |
| Vertical stiffness | 7.76 kN/mm | 10.27 kN/mm | 5 or more | Pass |
| Fore-aft stiffness | 5.02 kN/mm | 6.71 kN/mm | 2 or more | Pass |
| First mode | 20.58 Hz | 23.72 Hz | 20 or more | Pass, single-foot screening |
| Working-load peak stress | 42.1 MPa | 37.1 MPa | below 355 | Pass, but the number depends on the mesh |
| Permanent set | Not evaluated | Not evaluated | 0.1 mm or less | **Open**, needs a plastic curve |
| LC1, LC2, LC4, LC7 | Completed | Completed | None | **Screening only**, not strength results |

**Mesh check at 2.85 mm.** A 1.2 mm mesh (231,467 nodes) against the standard one (160,229) gives 20.49 against 20.58 Hz, 7.70 against 7.76 kN/mm and 4.99 against 5.02 kN/mm. The working-load peak stress rises from 42.1 to 51.4 MPa.

**Open**
- Weld strength, weld size, heat distortion and access for the weld gun are not checked. The web welds sit inside a 32 mm channel.
- DFMEA-12 to 14 (weld crack, bad fusion, distortion) and test DVP-20-WELD appear only for a concept with structural welds. They have no ratings, and the test limits are assumptions.
- The thin-sheet margin on the first mode is about 0.5 Hz, on a 20 Hz limit that applies to the whole seat (A15).

## 18. Run folders removed on 23 December 2026

Jack approved removing old results to free space. The C6 and C7 solver runs (`c6-full`, `c6-thin`, `c7-full`, `c7-thin`), the old test runs and the 4B AI model are gone. Their numbers stay in this document and in `baseline/`, but their stress fields need a new solve. `c7b-thin`, `c7b-full`, `c8-thin` and `c8-nominal` are kept, with Windows file compression on. The 9B model is kept.

## 19. Workbench panels and the priority table page, 23 December 2026

- The workbench side panels were blank for C7b and C8, because some of their dimensions had no slider range. Both are fixed, and a test checks every shape.
- `DFMEA_PRIORITY_TABLE.md` shows the priority table for review (`python -m scripts.export_priority_table`). A third copy, on fmearatings.com, differs in 14 of 100 cells and would make DFMEA-05 to 10 High instead of Medium. **Open:** check the table against the licensed handbook.
- `ENGINEERING_BASIS_SEAT_RISER.md` is a copy of the 91 inputs and their sources, from the run `all-concepts` (no solves). Refreshed on 29 December 2026 (section 23).
- The workbench now names each saved run, shows the CalculiX results beside their limits on the first screen and in **Physics**, and explains the empty Drafts page.
- `examples/seat_riser/` holds three saved runs without the raw solver output. `python -m scripts.example_runs` unpacks them. The README is the set-up guide.

## 20. New workbench screens, 23 December 2026

Jack asked for a review of the workbench screens and approved the new version. Only `workbench/static/` and the documents changed, not the pipeline, the server or any result.

- M4 to M8 are in one bar under the header, each with its state in words. The names Design, Physics, Basis and Drafts are gone: use the stage names, **Sources** and **AI drafts**.
- The green dots on the stages are gone, because they meant only that output existed.
- Exploratory and screening-only warnings sit beside the results. **Still open in this run** lists unfinished work.
- **Checked:** all 297 tests, and one gated run of the equipment bracket through every approval in the browser. **Not checked:** the buttons that start a CalculiX solve.
- **Fixed the same day:** the M5 ranking note could read "31% to -0%". A failed report for a whole activity now shows Failed on each criterion row that has no report of its own. A pass for a whole activity still does not pass a criterion.
- **Fixed the same day:** `run_c5_example` and `run_project --saved-inputs` crashed while writing the sources page, the last file of a run, because the saved inputs leave out DFMEA-11 to 14. The page now lists only the modes those inputs kept. The full tests had missed it, because none wrote that page with saved inputs. One does now.

## 21. Whole-part checks and the concept search, 23 December 2026 (branch `m4-fixes-and-search`)

Jack asked to fix what the M9 to M13 report showed. The branch is not merged. No CalculiX solve was run.

**New checks in M4 (`modules/m4_concepts/production_check.py`).** A project turns them on with a `production` block. They decide in M5 beside the structural limits, and the results are in `m4_concepts/<concept>_production.json`.

| Check | C7b | C8 |
|---|---|---|
| One sheet with no structural welds (`SRB-MFG-001`) | **Fail.** Three walls meet, so it has no flat blank | **Fail.** 3 pieces, 6 structural welds |
| Wrong side cannot be fitted (`SRB-ASM-002`) | **Fail.** The mirror-image foot fits the same bolts and pins | Pass, because left and right are one part (`SRB-PKG-007`). The customer has to agree |
| Forming rules met with less than 0.25 mm to spare (a note) | 4 | 4 |
| Track hole inside its 0.5 mm zone, if pierced before bending (a note, an estimate) | 73% | 73% |

- M5 now recommends no concept of the seat project. C7b stays the main concept until Jack decides.
- A run without a reviewer still goes on with a concept that fails only these checks. M5 is recorded as failed and the run as exploratory. A gated run needs an engineer with a reason.
- The two stiffness cases now state that their peak stress at the clamp edge (590 and 652 MPa on C7b at 3.2 mm) has no limit and is not a strength result.
- **Open:** front and rear feet are not compared, because there is no front foot. The price limit (`SRB-CST-002` and `003`) is not worked out. The pierce order is a question for the customer.
- The pack is now version 0.3.0, with six one-sheet shapes (`Z_strip` and the shapes with walls after it). The saved C5 and C1 to C5 results still match.

**The search (`scripts/search_concepts.py`, ranges in `projects/seat_riser/search.yaml`).** It draws sizes, checks them with M4, and screens those that pass with M5 in 2.85 mm sheet. The mass is checked at 3.55 mm. The first run drew 1,300 candidates and screened 333. These are coarse M5 numbers for one foot.

| Shape | Screened | Best vertical stiffness (5 kN/mm or more) | Its first mode (20 Hz or more) |
|---|---|---|---|
| Bent strip | 63 | 0.67 kN/mm | 5.7 Hz |
| Walls up from the pad | 30 | 0.49 | 4.9 |
| Walls down from the top | 30 | 0.53 | 4.9 |
| Walls on both | 27 | 0.41 | 4.3 |
| Both sides of the web forward | 39 | 0.60 | 5.4 |
| One side forward, one back | 75 | 0.63 | 5.4 |
| C8 shape, with welded plates | 69 | 7.69 | 20.8 |

**No one-sheet shape that was searched comes near the limits.** The best has about an eighth of the vertical stiffness. A wall bent from one panel does not hold the corner between the pad and the web, so the bends still flex. That reason is a reading of the results, not a separate check.

- Two throwaway trials, not in the repository, also fell short: two ribs across each bend on an 80 mm wide strip gave 8.7 Hz and 1.57 kN/mm, at 310 g and against the rib spacing rules. C7b with walls only in front of the web, only behind it, or split between both gave 8.1, 6.9 and 11.0 Hz. In those three the walls stay joined to both the web and the pad or the top. A bent sheet cannot do that without a weld or a drawn corner, so they are rough estimates for a foot with drawn corners and not one-sheet bent shapes.
- A 75 mm wide strip gave 6.0 Hz and 0.78 kN/mm in an early try. It is a real bent shape, but it is over 300 g in 3.55 mm sheet, so the search drops it.
- **Not searched:** drawn corners, which are outside the pack, two or more separate parts, and other bolt positions than those in the file. This does not prove that no one-sheet foot exists.

**C8 with more forming margin.** A second run searched only the C8 shape, with every forming rule met by at least 0.25 mm (220 candidates, 77 screened). 29 passed M5, and all of them sit on the first-mode limit.

| Foot, in 2.85 mm sheet | Mass at 3.2 / 3.55 mm | Rules with little room | First mode, 10 mm clamp | First mode, 9.8 mm clamp |
|---|---|---|---|---|
| C8 | 258.3 / 285.8 g | 4 | 20.55 Hz | 20.18 Hz |
| Lightest found | 259.5 / 287.1 g | 0 | 20.07 Hz | **19.83 Hz, fails** |
| Stiffest found | 271.0 / 299.8 g | 0 | 20.24 Hz | **19.80 Hz, fails** |

Room for the press takes away the room on the first mode, so none of them is clearly better than C8. The one-foot 20 Hz check is the limit that decides. `SRB-PER-006` sets 20 Hz for the seat on its brackets, so whether it applies to one foot is a question for the customer.

**C9 (`C9_side_plates_roomy_3p2`) is the lightest of these.** Jack asked for it on 23 December 2026 as a second option beside C8. It replaces nothing, and C7b stays the main concept.

| Coarse M5 result for one foot | C8, 3.2 mm | C9, 3.2 mm | C8, 2.85 mm | C9, 2.85 mm | Limit |
|---|---|---|---|---|---|
| Mass | 258.3 g | 259.5 g | 230.8 g | 231.9 g | at most 300 |
| First mode | 23.9 Hz | 23.3 Hz | 20.5 Hz | 20.1 Hz | at least 20 |
| Vertical stiffness | 10.1 kN/mm | 9.0 kN/mm | 7.3 kN/mm | 6.7 kN/mm | at least 5 |
| Fore-aft stiffness | 6.6 kN/mm | 6.4 kN/mm | 4.8 kN/mm | 4.8 kN/mm | at least 2 |
| Score | 50.6 | 47.7 | 40.2 | 33.5 | |

- C8 and C9 were both prepared through M8 at both thicknesses. All 8 decks of each run pass the preflight check, and the runs are exploratory, because both feet fail the one-sheet check.
- The C8 decks are the same as the ones already solved in section 17, apart from comment lines, so those CalculiX results still hold.
- **No C9 case has been solved.** Its weld sizes and strength are not checked either.

**M5 scoring changed for the seat project.** The old weights were typed in with no recorded reason, and 56% of the score was the same for every passing concept.

- Points now run from 0 on a limit to 100 at 50% inside it, the same way for mass, stress, stiffness and first mode. 50% is the scale the mass points already had. Passing the forming rules earns nothing, because every ranked concept passes them.
- The weights come from an order of importance in `project.yaml` (`screening.scoring`), by comparing every pair. Jack set the order on 23 December 2026: first mode 44%, mass 31%, stiffness 19%, stress 6%. A project without a named engineer is marked provisional.
- C7b scores 51.3 at 3.2 mm and 41.1 at 2.85 mm. The old method gave 77.7 and 83.0, so it preferred the riskier thin sheet. C8 scores 50.6 and 40.2.
- C7b leads C8 and C7 in all 24 strict orders of the four factors, but C8 is within 4%. These scores leave out the failed M4 checks.
- The equipment bracket and the saved C5 inputs keep the old method.

**Checked:** the full test suite, and C5 rebuilt without solving. **Not checked:** the workbench screens with these new checks, CalculiX on any new shape, weld strength, and cracking of the sheet.

## 22. C10, a foot folded from one sheet, 23 December 2026 (branch `m4-fixes-and-search`)

Jack asked for new shapes that can pass M4 and M5. No CalculiX solve was run.

**C10 (`C10_folded_box_3p2`, shape `folded_box`)** has no upright. Two walls bend down from the top. One carries the floor pad, and the other a tab that lies on the pad. The floor bolt clamps both layers, which closes the box without a weld. It replaces nothing, and C7b stays the main concept. Picture: `docs/general/c10-folded-box.png`.

**It fails M4 on one rule.** (Section 24 corrects the locating holes.) Its bolt and locating holes are 6.7 to 7.6 mm from the side bends, and `SRB-MFG-003` asks for 2.5t + R = 11.45 mm. It passes every other M4 check, including one sheet and wrong side. `--assume-pierced-after-forming` sets that rule aside as a recorded assumption, and the project file keeps the rule. **Open:** whether the holes can be pierced last. `SRB-MFG-004` asks for holes near bends to be pierced before forming.

| Coarse M5 result, with that assumption | C10, 3.2 mm | C10, 2.85 mm | Limit |
|---|---|---|---|
| Mass | 260.8 g (289 g in 3.55 mm) | 233.1 g | at most 300 |
| First mode | 24.7 Hz | 21.4 Hz | at least 20 |
| Vertical stiffness | 9.3 kN/mm | 7.1 kN/mm | at least 5 |
| Fore-aft stiffness | 5.6 kN/mm | 4.1 kN/mm | at least 2 |
| Working stress | 21 MPa | 25 MPa | below 355 |
| Score | 53.9 | 41.9 | |

What the first mode at 2.85 mm depends on:

| Change | First mode |
|---|---|
| Finer mesh, 3.0 and 2.4 mm | 21.3 and 21.3 Hz |
| Clamp radius 9.8 and 10.9 mm | 20.7 and 22.9 Hz |
| **The bolt does not hold the tab** | **4.5 Hz, fails** |
| 40.8 mm between the walls, close to what the hole rule needs | 17.2 Hz, fails, at 323 g in 3.55 mm sheet |

- Each layer is held rigidly in its hole and under the washer. Slip between the layers, bolt preload and flatness are not checked. No failure mode for a slipping lap is in the DFMEA.
- Folding the pad and the tab under a closed box may need side cams, which `SRB-MFG-004` asks to avoid where possible. The die, cracking and springback are not checked.
- Throwaway trials, not in the repository: cut-outs in the bends beside the bolt holes gave 15.6 Hz. The best width that met the hole rule gave about 17 to 19 Hz, and the ones near 19 Hz were over 300 g.
- **C7b has the same weakness, and M4 does not see it.** Its side walls stand 16.1 mm from the bolt axis, but its builder measures holes only to the floor and top bends. The C1 to C6 builders were not checked for this.
- The pack is now version 0.4.0. Regions named `<hole>__layer2` carry the second layer to M5 and M8.

**Checked:** the full test suite, C5 rebuilt without solving, and all 8 decks of C10 at both thicknesses pass the preflight check.

## 23. Assumed values, 29 December 2026 (branch `assumed-values`)

Jack approved a list of values for what `SRB-REQ-001` leaves out. Each one is an **assumption**, marked "Not from the RFQ" with its source on the Sources page. The RFQ file is unchanged.

**Values that change what the pipeline does**

| Value | Was | Now | Where |
|---|---|---|---|
| LC4 belt direction | 45° above horizontal | 60° | `pull` in `load_cases.yaml` |
| LC4 load on the foot, with the seat's share | 9,928 N forward, 10,296 N up | 7,236 N forward, 12,362 N up | Worked out from the line above |
| Weld nut limits | "OEM limits, pending" | Push-out at least 6.0 kN, torque-out at least 90 N·m | DVP-09-WELDNUT |
| Welds, only for C8 and C9 | Open | Throat 2.2 mm, ISO 5817 level C, 5 samples per position | DVP-20-WELD |
| Starting ratings (S/O/D) | None | DFMEA-11 10/6/5 High (now 10/4/5, section 26), 12 8/4/6 Medium, 13 10/4/6 High, 14 6/5/4 Low | `failure_modes.yaml` |

**Recorded only, nothing uses them yet:** the S355MC curve, 2.85 mm as the thinnest sheet, the 10 mm clamp radius, hole-to-bend from the start of the bend, 30 kN preload (24.5 to 40 kN) with joint friction 0.15, the fatigue data and the 1,000,000 cycle target, the loads of LC3 and the misuse cases on one rear foot, and the 220 MPa weld strength. The weld values do not mean that welding is allowed: `SRB-MFG-001` still flags C8 and C9.

**The steel curve is not approved plasticity data.** It is in `project.yaml` as `assumed_curve`, and the decks stay elastic. LC1, LC2, LC4 and LC7 stay screening only, and `SRB-MAT-003` stays open. Plastic strain above 0.0973 is "not shown to survive", never a pass. It was not made an option for the decks, because the present code judges permanent set as soon as a deck holds a plastic curve, so an unapproved curve could give a pass. To use it, the software first needs a separate "assumed" material status that M8 writes and M7 and M9 read, with no pass allowed. The M9 to M13 team has to know about that change.

**Verified, without solving**
- C5 and the C1 to C5 references still match. `saved_reference` keeps the old LC4 load and the old weld nut wording.
- C7b (3.2 mm) was prepared through M8. All 8 decks pass preflight, and the LC4 deck holds 7,235.75 N forward and 12,361.96 N up. Its other 7 decks, the mesh and the node sets are the same as the solved ones in `c7b-full` apart from comments, so those results still hold. The same is true of C8 and `c8-nominal`.
- All 324 tests pass, run in parallel parts.

**The saved LC4 results of C7b and C8, at both thicknesses, describe the old load.** They were screening only and stay so.

**Open**
- The 60° is the angle between the anchorage and the seat reference point. Using it as the pull direction is a simplification. Cases at 50° and 70° would cover the permitted range.
- `SRB-INT-004`: the BIS draft of IS 8856 gives M10x1.25 nuts 31.6 to 50.6 kN proof load, below the class 10.9 bolt's breaking load of about 64 kN. A standard nut needs the test route.
- The sources were read as text extracts. Check the exact clause before quoting one.
- `ENGINEERING_BASIS_SEAT_RISER.md` was refreshed on 29 December 2026 from the run `all-concepts-basis` (no solves). It now lists 94 inputs.

**Not run:** any CalculiX solve, and C7b and C8 at 2.85 mm.

## 24. C10 is the main concept, 29 December 2026 (branch `assumed-values`)

Jack chose C10, the one-sheet folded foot, on 29 December 2026. It replaces C7b as `reference_concept`. **C8 is the fallback.** C5 stays only for the saved checks. The branches `assumed-values` and `m4-fixes-and-search` are merged (`bfbf8fa`). Nothing is pushed.

**Three open design questions now have assumed answers.** They were chosen from research at Jack's request. No customer, professor or toolmaker has confirmed them.

| Question | Assumed answer | What it does |
|---|---|---|
| Can holes be pierced after bending? | Yes, for the two bolt positions of C10 only (three holes) | An **open deviation** in M4 and M5, never a plain pass. It departs from `SRB-MFG-004`, a "should". `SRB-MFG-003` accepts a deviation only when the toolmaker agrees, and nobody has asked yet |
| Are welded side plates allowed? | No | C8 and C9 stay flagged under `SRB-MFG-001` |
| Is 20 Hz for one foot or the seat? | The seat on its four feet | The check on one foot stays as our own screen, with the same limit. Passing it never closes `SRB-PER-006`. DVP-06-SEAT stays open |

**How the deviation works.** `dfm.deviations` in `project.yaml` names the rule, the concept, the holes and the shortest distance it covers, 7.3 mm. A hole closer than that fails again. Every other hole and concept keeps the rule. The rule reports `DEVIATION` in `<concept>_features.json`, and the text is in the M4 warnings and the M5 notes. The shared M4 and M5 files keep their shape, so `dfm.passed` is true for C10: read the warnings with it.

**Hole-to-bend measurement fixed for described sheets.** M4 measured to the line of a bend as if it never ended. A hole beside the end of a bend is now measured to that end. In C10 the locating hole goes from 10.9 to 15.3 mm and the slot from 6.7 to 23.4 mm, so both meet the rule. No value of C8, C9 or the equipment bracket moved, at the drawn thickness or at 2.85 mm. C1 to C7b have their own code and did not change. So section 22 overstates the problem: only the bolt holes miss the rule. The bolt tool check still measures to the full line, which is the strict side.

**New failure mode DFMEA-15:** the two layers under the floor bolt slip or open. It appears only for a concept with a lap, and had no ratings then (now 10/4/7, section 26). It points to the joint test DVP-11.

**The model.** `runs/c10-main` (3.2 mm) and `runs/c10-main-thin` (2.85 mm) hold all 8 decks each, and all pass preflight. Each deck fixes the floor bolt to both layers: the wall of both holes, the underside of the pad and the top of the tab, within 10 mm of the axis. The layers are 0.1 mm apart with no contact between them, so the bolt is the only thing that holds the tab. If the real joint does not hold it, the first mode falls to 4.5 Hz (section 22).

**Results.** The four linear cases completed in CalculiX at each thickness, on the current model and the standard mesh (150,339 and 178,344 nodes). M5 values are in brackets.

| Check | 2.85 mm | 3.2 mm | Limit | Outcome |
|---|---|---|---|---|
| Mass, CAD | 233.1 g | 260.8 g | 300 g or less | Pass. About 289 g at 3.55 mm, before the nut and the coating |
| Vertical stiffness | 6.89 kN/mm (7.07) | 9.06 kN/mm (9.27) | 5 or more | Pass |
| Fore-aft stiffness | 4.04 kN/mm (4.14) | 5.42 kN/mm (5.56) | 2 or more | Pass |
| First mode | 21.12 Hz (21.41) | 24.28 Hz (24.73) | 20 or more | Pass, our own single-foot screen. `SRB-PER-006` stays open |
| Working-load peak stress | 101.9 MPa (24.7) | 95.2 MPa (20.7) | below 355 | Pass, but the peak is at the edge of the rigid clamp and depends on the mesh |
| Permanent set | Not evaluated | Not evaluated | 0.1 mm or less | **Open**, needs a plastic curve |
| LC1, LC2, LC4, LC7 | Not run | Not run | None | Screening only |

- The first two modes are close together, 21.12 and 21.61 Hz at 2.85 mm, and 24.28 and 24.82 Hz at 3.2 mm. Each mixes sideways and fore-aft movement.
- M5 gives the 99.5th percentile of the stress and CalculiX the single highest value, so they are not the same measure. The highest value is on top of the tab, 10 mm from the floor bolt axis. Outside 12 mm of both bolts it is 59 MPa at 2.85 mm and 48 MPa at 3.2 mm. It is about twice the peak of C7b (50.8 and 37.4 MPa).
- (Since run: section 29.) No mesh check was run on C10. On C7b a finer mesh moved the first mode by 0.02 Hz and raised the peak stress by 7%.

The pack is now version 0.5.0. No shared schema changed.

**Open**
- The toolmaker's agreement to pierce the bolt holes last, and whether the die can do it.
- The Sources page lists the one-sheet check, but not the wrong-side or hole-position checks.

**Not run:** LC1, LC2, LC4 and LC7 on C10. The finer mesh was run later, see section 29.

## 25. Contact simulation of C10's floor bolt, and its 20 mm seat, 29 December 2026 (branch `assumed-values`)

**Information only.** This is not an approved joint model or a strength result, and it closes no requirement. No pipeline code, clamp radius, load or deck changed. The files are in `runs/c10-contact`, which Git ignores. `NOTES.md` there has the full set-up.

**The question.** C10's folded tab lies on the pad under the floor bolt. Does the bolt grip a wide enough area? In 2.85 mm sheet the quick model needs a grip radius of about 8.4 mm to keep the first mode at 20 Hz.

**Set-up, all assumed.** Elastic steel, layers in contact with friction 0.15, a preload of 24.5 kN, an M10 bolt with a washer 20 mm wide, and a perfectly rigid floor. The 0.1 mm gap in the model counts as closed.

**Results at 2.85 mm**

| Check | Contact simulation | Rigid clamp (section 24) | Limit |
|---|---|---|---|
| First mode, CalculiX frequency step | 20.7 Hz, unconfirmed | 21.12 Hz | 20 or more |
| First mode, from 1 g pushes at the seat mass | 22.4 and 23.8 Hz | 21.12 Hz | 20 or more |
| Vertical stiffness | 9.3 kN/mm | 6.89 kN/mm | 5 or more |
| Fore-aft stiffness | 7.5 kN/mm | 4.04 kN/mm | 2 or more |

- **20.7 Hz is the cautious figure.** The output of the frequency step shows no pressure between the pad and the floor. This is unexplained.
- With the pad held as widely as the contact run shows, the grip on the tab acts like a clamp of about 10 mm radius.
- The higher stiffness comes mostly from the pad bearing on the rigid floor. A real floor would give less.
- The contact pressure at the hole edge peaks at about 590 MPa, above the 355 MPa yield strength. The steel was elastic, so local yielding is not shown.

**Did not solve:** the misuse load. The first try lost the bolt preload and is not valid. The second did not settle and was stopped, so there is no contact result for it.

**Added for C10 only.** The floor-bolt seat (washer or flange) is 20 mm wide nominal: an M10 washer to ISO 7089 or an M10 flange bolt to DIN 6921. ASSUMPTION, agreed by Jack Farrell 29 December 2026. Not from the RFQ. It is not a hard minimum, because standard parts can be slightly under 20 mm. It is in the note beside C10 in `project.yaml`, on the Sources page and in the prevention wording of DFMEA-15. No software check enforces it.

**Open:** the unexplained frequency step, real friction and preload, flatness, paint creep, floor stiffness, loosening over many cycles and a finer mesh.

## 26. Ratings of DFMEA-11 and DFMEA-15, 29 December 2026 (branch `assumed-values`)

Agreed by Jack Farrell. They are judgement, not measured rates. Only these two were agreed: DFMEA-12 to 14 are not reviewed, and there is no gate approval for M6.

| Failure mode | S/O/D | Priority | Why |
|---|---|---|---|
| DFMEA-11, wrong foot or wrong position | 10/4/5 (was 10/6/5) | High | The mirror image of C10 does not fit the same floor pins. The front feet are not designed, so a front and rear mix-up is still possible. No fit-up trial has been done |
| DFMEA-15, the two layers under the floor bolt slip or open | 10/4/7 | High | The tab carries about half the load. The lowest hand-calculated slip factor in normal use and misuse is 3.5. No real joint has been tested |

All concepts share one set of ratings. The occurrence of 4 for DFMEA-11 holds for C10. A concept whose mirror image fits the same pins, such as C7b, keeps 6. No code does this, so check it by hand for any other concept.

## 27. Seat-only version, 23 December 2026 (merged from `main` on 29 December 2026)

Jack asked for the work to rest only on the RFQ they received, and confirmed that it is `SRB-REQ-001` Rev B. Jack checked this version and approved it for `main` the same day. No input value, limit or saved result changed, and nothing was solved.

- **Checked:** `inputs/srb_req_001.json` is the same file as at the starting point, and the wording file matches the document. The replacement RFQ drafted on 22 December 2026 was never used.
- **Test bracket:** `projects/equipment_bracket` has `test_only: true`. The workbench does not offer it. The software tests and the command line still use it.
- **Sources:** `not_from_document` in the seat's `basis.yaml` lists each item whose value the RFQ does not give. Sources, `engineering_basis.md` and `ENGINEERING_BASIS_SEAT_RISER.md` show it as "Not from the RFQ".
- **Example:** `c7b-thin`, the run at 2.85 mm, is now in `examples/seat_riser/`.
- **Open:** SRB-CST-002 and SRB-CST-003 are not in the pipeline. The document says it was written from a 2-page customer RFQ, and tags 13 of its 96 requirements to it. Those 2 pages are not on file.
- **Run:** all 303 tests pass. The C5 rebuild reports MATCH in both comparisons, without solving.

## 28. M9 to M13 added, 29 December 2026 (branch `combined-m4-m13`)

Jack asked for one version that holds our newest M4 to M8 and the M9 to M13 modules. The M9 to M13 team's combined repository, https://github.com/LokeshDandumahanti/M4-M13 at commit `4612f8e`, was built on our `main` (`529f07e`), so it has none of the C10 work. This branch starts from `assumed-values`, merges `main`, and adds their files. Nothing was solved and nothing was pushed.

**Added:** `modules/m10_optimisation` to `modules/m13_tolerancing`, `modules/downstream`, `modules/ai_layer.py`, `modules/ai_summary.py`, `studies/`, the `/downstream` and `/verify` pages and the simulation viewer. Their changes to M4 to M8 came too: a slot offset parameter, a gmsh thread fix, a tolerance on the clamp radius, an optional clamp-imprinted mesh, and rejection of a solver run that ends with empty, non-finite or all-zero results.

**Left out on purpose:** the replacement of Jack Farrell's name by "upstream" in the approval records and documents, their C7b demonstration launcher, and their slides and saved deliverables. From their examples only the M4 files that two tests read were copied.

**Changed after adding**

- Local AI stays on by default, as before. Set `VAIPER_DISABLE_LOCAL_AI=1` to pause it.
- M12 starts the tool on the top layer where two layers share a bolt. Before, it started inside C10's folded tab.
- M10 uses a study file written for the concept, when there is one, before the project's general file. It stops with the reason when no shape passes the forming rules.
- The sources that had been removed from the M11 and M13 methods are named again (branch `m10-m13`, commit `4aa683a`).
- New dependencies, agreed by Jack: matplotlib, reportlab, scikit-learn and shapely.

**C10 in these modules**

| Module | Result |
|---|---|
| M9 | Same results as before |
| M10 | (Changed in section 29.) Runs, but gives no optimum. The deviation for the hole-to-bend distance covers C10 as drawn, not new shapes, so every variant fails that rule. Extending it is Jack's decision |
| M11 | 31 checks pass and 3 fail. All 3 are the known hole-to-bend deviation |
| M12 | The mirror image does not fit. The 32 mm tool space at the floor bolt fails (see below) |
| M13 | (Corrected in section 38: 70.8%, not 56.9%.) 56.9% of track holes are within 0.5 mm if the holes are pierced before bending. Section 29 adds piercing after bending |

**Open: tool space at C10's floor bolt (`SRB-ASM-003`).** The 32 mm by 100 mm tool cylinder is an assumed value in the RFQ (A22). It overlaps the bend beside the bolt by 14.9 cubic mm, up to 2.2 mm above the tab. The largest clear diameter at the tab is 26.8 mm. M4 does not find this, because it measures to the flat wall and not to the curve of the bend. No change to C10 is approved.

## 29. M9 does its own checks, and C10 goes through M10 to M13, 30 December 2026 (branch `combined-m4-m13`)

Jack asked for M9 to do more than pass on our results, and approved a five-step plan on 29 December 2026. He approved the finer-mesh solves on C10 separately the same day. No other CalculiX solve was run, nothing was pushed, and C10's shape did not change. Every value below that is not in the RFQ is on the Sources page as "Not from the RFQ".

**M9, `modules/m9_results`**

- **Force balance (`checks.py`).** M9 reads the stresses in the saved `.dat` file and adds up the internal forces. The loaded clamp, the supports and the nodes between them must each agree with the applied force within 1%. A case that does not is `NOT_EVALUATED`. ECSS-E-ST-32-03C clause 5.5 asks for the comparison. The 1% is ours.
- The four large-movement cases (LC1, LC2, LC4, LC7) are `NOT_CHECKED` and keep their outcome. So is any case without its `.dat` file.
- **Highest stress**, anywhere and away from the bolts. Information only, defined as in section 24.
- **Worst thickness (`thickness.py`).** `python -m modules.m9_results.thickness runs/<run> runs/<other thickness>` takes the worse value of two runs of one concept. It keeps the hash of every file used and says when it is out of date. The M9 page does it alone when there is only one other run.
- **Mesh check.** It shows the change of each value when `mesh_check/*.json` exists, or "Finer mesh not run". Each value is shown against its limit, and the finer mesh is held to the same force balance. It never changes a pass or a fail.
- **Approval.** An M9 approval covers all of this. A changed file in either run, or a new mesh check, voids it.

C10 at the worse of 3.2 mm (`c10-main`) and 2.85 mm (`c10-main-thin`):

| Value | Worst | At sheet | Limit | Result |
|---|---|---|---|---|
| Working stress | 101.9 MPa | 2.85 mm | below 355 MPa | Pass |
| Permanent set | No value | | 0.1 mm or less | **Not evaluated** |
| Vertical stiffness | 6.89 kN/mm | 2.85 mm | 5.0 or more | Pass |
| Fore-aft stiffness | 4.04 kN/mm | 2.85 mm | 2.0 or more | Pass |
| First mode | 21.12 Hz | 2.85 mm | 20 Hz or more | Pass, screening only |
| Mass from CAD | 260.8 g | 3.2 mm | 300 g or less | Pass |

All six static cases of C10 balance, with a difference of 0.0000%. The saved runs of C5, C7b and C8 were read again before the finer-mesh change without writing. All of them still had their `.dat` files, their static linear cases balance too, and no value or outcome changed.

**Finer mesh on C10.** 1.2 mm elements instead of 1.43 mm (2.85 mm sheet) and 1.6 mm (3.2 mm sheet), 8 solves (`scripts.mesh_check`). All eight finished, and the six static ones balance.

| Value | 2.85 mm, normal | 2.85 mm, finer | 3.2 mm, normal | 3.2 mm, finer | Limit |
|---|---|---|---|---|---|
| Nodes | 178,344 | 261,336 | 150,339 | 285,485 | |
| Working stress, highest | 101.9 MPa | 119.0 MPa | 95.2 MPa | 105.2 MPa | below 355 MPa |
| Working stress, away from the bolts | 58.9 MPa | 62.8 MPa | 48.0 MPa | 61.9 MPa | None, information |
| Vertical stiffness | 6.890 kN/mm | 6.898 kN/mm | 9.058 kN/mm | 9.015 kN/mm | 5.0 or more |
| Fore-aft stiffness | 4.043 kN/mm | 4.042 kN/mm | 5.423 kN/mm | 5.398 kN/mm | 2.0 or more |
| First mode | 21.12 Hz | 21.12 Hz | 24.28 Hz | 24.21 Hz | 20 Hz or more |

- Stiffness and first mode change by less than 0.5%, so they do not depend on the mesh.
- The stress still rises, by 17% and 10% at the highest point, and by up to 29% away from the bolts. It is not a settled value. The highest one stays about three times under the limit.
- The normal mesh stays the result. M9 shows the finer value beside it.
- The solves took 4 min 41 s and 5 min 19 s with meshing. The first-mode case left only 0.3 GB of memory free, so close other programs first.

**M10 on C10.** The hole-to-bend deviation has a new field, `optimisation_variants`, off by default and on for C10. It lets M10 shapes use the deviation when the template and both bolt positions are unchanged and no hole comes closer than 7.3 mm. Every shape keeps the OPEN DEVIATION warning, and SRB-MFG-003 stays `OPEN`. The top flange length now stops at 49 mm, because the slot comes too close to the edge above that.

| From M4 and M5 only | C10 as drawn | Lightest shape found |
|---|---|---|
| Sheet, top flange, wall edge flat | 3.2, 46.5, 13.1 mm | 3.09, 43.53, 12.41 mm |
| Mass | 260.8 g | 246.2 g |
| First mode in the thinnest sheet (0.35 mm less) | 21.41 Hz | 20.17 Hz |

This is information only. CalculiX gave C10 about 0.3 Hz less than M5 does. With the same difference, the lighter shape would fall just under 20 Hz. C10 stays as drawn.

**M12 on C10.** SRB-ASM-003 still fails at the floor bolt: 32 mm is needed and 26.8 mm is clear. The page now also lists the widest M10 DIN 6921 flange, 21.8 mm, and one 15 mm deep impact socket, 21.4 mm, for information. Jack decided on 29 December 2026 to keep the shape and to check the real tool.

**M13 on C10.** Piercing after bending is a new operation, `pierce_after_forming`. The hole does not exist before forming, so a bend cannot move it. The target is 99.97%.

| Track bolt hole within 0.5 mm | Share | Status |
|---|---|---|
| Pierced before bending | 70.8% (corrected in section 38, was 56.9%) | Fail |
| Pierced after bending, locating and piercing ±0.10 mm | 100.00% | PROPOSED, meets the target |
| Pierced after bending, piercing ±0.25 mm | 99.90% | PROPOSED, just misses the target |

The floor bolt hole gives the same two figures for piercing after bending. No source was found for the locating error of ±0.10 mm. The toolmaker has to confirm both errors. Until then SRB-INT-010 stays failed.

**M11 on C10.** 31 checks pass and 3 fail, as in section 28. All 3 are the open hole-to-bend deviation. The K-factor range and the springback formula are now on the Sources page as assumptions. The formula is said to hold for an inside radius above 2 times the thickness, and C10 bends at 1 times, so the tool angles are a first guess only.

**Assistant.** Without a model, it called a concept passed when only the forming rules had passed. It now uses the words of the M4 page and the M5 must-have checks. It also crashed on older runs that lack a newer dimension, which is fixed.

**Open**

- The toolmaker has not agreed to piercing after bending (SRB-MFG-003), so C10 is not a plain pass anywhere.
- The real nutrunner at C10's floor bolt.
- The working stress of C10 has not settled with the mesh. It is far under the limit, but do not quote it as an exact value.
- An M9 page cannot be approved until all planned cases are solved. C10 has 4 of 8. LC1, LC2, LC4 and LC7 were not run.
- The force balance does not cover large-movement cases, and the `.dat` files are not tied to their records by hash. M9 only checks that both hold the same peak stress.
- The springback formula was read only in a search summary. The two MIT documents that carry it could not be read.
- Two supplier values were not read again by us: the socket page and NASA CR-4675 could not be opened on 30 December 2026.

## 30. C10's crash cases with a published steel test, 30 December 2026 (branch `combined-m4-m13`)

Jack approved one published tensile test of S355MC for C10's crash cases, labelled, on 30 December 2026. It shows where C10 bends for good. **It can never give a pass**, and SRB-MAT-003 stays open until our own coupon is tested. C10's shape, the limits and the ratings did not change, and nothing was pushed.

**The steel curve.** Tekyalcin, Bogrekci and Demircioglu 2025, Eng 6(2) 40, Table 5, 2.5 mm sheet. It is scaled from the measured yield of 379 MPa down to the 355 MPa minimum, and runs from 355 MPa to 493.8 MPa at a plastic strain of 0.1211. What was assumed is in `published_curve` in `project.yaml`. Beyond the last point CalculiX holds the stress flat, which is not test data.

**How it is kept apart.** The curve is off unless a run is made with `--published-steel`. Every such deck, record and M9 case carries "Published test data, not our coupon". A value inside its limit reads `INDICATIVE`, never `PASS`. M9 has a "Steel yielding" table for these cases.

**Results**, run `c10-published-steel`, 3.2 mm sheet, the same mesh as `c10-main`. Values are at full load, except for LC4.

| Case | Load solved | Highest stress | Largest plastic strain | Part yielded | Movement | Stays bent | Time |
|---|---|---|---|---|---|---|---|
| Working load | 100% | 95.2 MPa | 0 | 0% | 0.019 mm | 0 mm | 70 s |
| LC1 | 100% | 357.8 MPa | 0.0066 | 0.065% | 0.362 mm | 0.009 mm | 300 s |
| LC2 | 100% | 357.8 MPa | 0.0066 | 0.066% | 0.364 mm | 0.009 mm | 278 s |
| LC7 | 100% | 370.9 MPa | 0.0165 | 0.57% | 0.582 mm | 0.048 mm | 306 s |
| LC4 (belt), at 40% | 61%, then stopped | 493.8 MPa, end of the curve | 0.66 | 32.5% | 16.3 mm | No value | 90 min |

- LC1, LC2 and LC7 yield only in a small area at the edge of the floor-bolt clamp, about 10.3 mm from the bolt axis. The clamp is modelled as rigid, so the exact strain there depends on that and on the mesh.
- **LC4 is not shown to carry the belt load.** The plastic strain passes the end of the curve between 26% and 28% of the load (about 3.7 to 4.0 kN of 14.3 kN). At 26% the loaded point has moved 2.9 mm, at 40% it has moved 16.3 mm. At 40% 845 elements are past the end of the curve.
- The 90-minute limit stopped LC4 while it was still finding answers in small steps. It was not run again: everything above 28% rests on the assumed flat stress, so more time would not show that C10 holds.
- Passing the end of the curve is not proof of a fracture. It means the test data no longer covers what the steel would do.

**Also changed.** A case that is stopped by its time limit now keeps the load it reached, and M9 reads its last complete load level. In a worktree the workbench finds CalculiX in the main folder's `.tools`, and its queue uses the fast equation solver.

**Open**

- Our own coupon test (SRB-MAT-003). Until then no crash case can pass.
- LC4 needs a design or load decision from Jack: the belt share, the belt angle and the clamp are all assumptions.
- The force balance is `NOT_CHECKED` for LC1, LC2, LC4 and LC7, because the part moves too much for that check.
- Not run: 2.85 mm sheet and a finer mesh with this steel. Strain at the bolt edge has not been shown to settle.
- No fracture, weld, bolt preload or loading-speed effect is in these cases.

## 31. Two what-if solves of C10's belt case, 30 December 2026 (branch `combined-m4-m13`)

Jack approved two more LC4 solves on 30 December 2026. **Both are screening only, on published test data, and never a pass.** The approved LC4, C10's shape, the limits and the ratings did not change. `scripts/what_if_crash_case.py` makes them from the saved LC4 deck of `c10-published-steel` and writes no evidence record. Each changes one thing.

| | As drawn (section 30) | Rail stops tipping about Y | C10 turned round, top free |
|---|---|---|---|
| Folder in `runs/` | `c10-published-steel` | `c10-lc4-rail` | `c10-lc4-turned` |
| Strain passes the curve's end (0.1211) | between 26% and 28% | between 44% and 46% | not reached at 100% |
| Values below are at | 40% | 46% | 100% |
| Highest stress | 493.8 MPa | 493.8 MPa | 464.9 MPa |
| Largest plastic strain | 0.66 | 0.122 | 0.078 (0.098 after unloading) |
| Part yielded | 32.5% | 17.7% | 5.4% |
| Movement | 16.3 mm | 2.61 mm | 0.84 mm |
| Stays bent | No value | No value | 0.36 mm |
| Moment about Y at the floor bolt | | 196 N·m, and 172 N·m in the rail | 53 N·m |
| Solve time | 90 min, stopped | 8 min 42 s, stopped by the strain rule | 18 min 39 s |

- **Why turning helps.** The belt pulls forward and up. As drawn, both parts of the pull tip the foot the same way, about 814 N·m at full load. Turned round, they work against each other and leave about 64 N·m.
- **It depends on the belt angle.** By hand, turned round, the moment is about 78 N·m at 50 degrees, 64 at 60 (the other way round) and 204 at 70. As drawn, the strain passed the curve's end at about 220 N·m. So 70 degrees may be close to the edge. Section 32 has it solved in the thinner sheet.
- The peak strain of both is on the lapped tab, 10.4 mm from the floor-bolt axis, at the edge of the rigid 10 mm clamp. Turned round it is local: 0.4 mm³ is above 0.05. With the rail, yielding is general.
- A perfectly stiff rail is the most help a rail could give, and it is not enough on its own.
- The solver's reaction forces match the applied load within 0.01 N in both. M9's own force balance was not run on them.

**Open**

- Whether the turned foot fits the floor bolts, the rail and the space in the car. The track bolt would sit 35.5 mm ahead of the floor bolt, not behind it.
- Turned round: LC1, LC2 and LC7, the belt at 50 degrees and a finer mesh were not solved. Section 32 covers 60 and 70 degrees in 2.85 mm sheet.

## 32. C10 turned round in 2.85 mm sheet, 30 December 2026 (branch `combined-m4-m13`)

Jack approved four more LC4 solves on 30 December 2026. **All are what-ifs: screening only, on published test data, and never a pass.** The approved LC4, C10's shape, the 10 mm clamp in `project.yaml`, the limits and the ratings did not change. `scripts/what_if_crash_case.py` makes them from the unsolved deck of `c10-published-steel-thin`. The foot is turned round and its top is free to tip.

The full load is 1.2 times the 13,000 N belt share at the angle plus this foot's share of the seat. So 83.3% of it is the normal load, 1.0x. The belt angle and the 1.2 are assumptions.

| | 60 degrees | 70 degrees | 70 degrees, 24 mm washer |
|---|---|---|---|
| Folder in `runs/` | `c10-lc4-turned-thin-60` | `c10-lc4-turned-thin-70` | `c10-lc4-turned-thin-70-w24` |
| Floor clamp radius | 10 mm | 10 mm | 12 mm |
| Reached 1.0x inside the steel data | Yes | No | No |
| Strain passes the curve's end (0.1211) | not by 1.06x | between 0.67x and 0.70x | between 0.79x and 0.82x |
| Stopped by | 90 minute limit, at 1.08x | the strain rule | the strain rule |
| Solve time | 5,403 s | 2,106 s | 1,163 s |

Values at the same loads:

| | 60 degrees, 1.0x | 60 degrees, 1.06x | 70 degrees, 0.67x | 70 degrees with the washer, 0.67x | 70 degrees with the washer, 0.79x |
|---|---|---|---|---|---|
| Highest stress | 475 MPa | 488 MPa | 486 MPa | 447 MPa | 489 MPa |
| Largest plastic strain | 0.092 | 0.112 | 0.108 | 0.059 | 0.114 |
| Part yielded | 12.5% | 16.1% | 10.4% | 5.7% | 10.6% |
| Movement | 1.54 mm | 1.87 mm | 2.48 mm | 1.22 mm | 2.12 mm |
| Moment about Y at the floor bolt | 42 N·m | 40 N·m | 114 N·m | 126 N·m | 139 N·m |

- **At 60 degrees** the thin foot reaches 1.0x inside the steel data. 1.2x is not shown. The result at 1.08x was cut off while being written, so 1.06x is the last one that can be read. The strain was rising about 0.01 for each 2% of load.
- **At 70 degrees** it does not reach 1.0x. The wider washer raises the load at which the steel data runs out by about 16%, from about 0.70x to about 0.80x. It is not enough on its own.
- In the first three the highest strain is local and at the edge of the rigid floor clamp, on the lapped tab or under the pad. Stress at the edge of a rigid clamp is not reliable.
- The first three have no lasting bend. The unloading step needs the full load first.
- The washer is taken as perfectly stiff, and the car floor as holding the foot over the same 24 mm. Neither comes from the RFQ. The 12 mm ring stays on flat sheet, with 12.8 mm of flat on the pad and 12.2 mm on the tab. The mesh is the same file.
- The reaction forces match the applied load within 0.01 N in all four.
- **Solver speed.** Windows was probably saving power on CalculiX as a background program. In a slow spell it used about 0.8 of a processor core, and about 5 right after that saving was turned off for the process. This was one trial. Both washer solves ran with it off, set by hand. The pipeline's own runner is not changed.

**The fourth solve: 60 degrees with the 24 mm washer** (`runs/c10-lc4-turned-thin-60-w24`, 1,797 s). The solver reached all of the 1.2x load and unloaded. The plastic strain passed the curve's end (0.1211) between 1.18x and 1.20x, in one element. So 1.0x is reached inside the steel data, and 1.2x is just outside it.

| 60 degrees | 1.0x, 10 mm clamp | 1.0x, washer | 1.06x, 10 mm clamp | 1.06x, washer | 1.18x, washer | 1.20x, washer |
|---|---|---|---|---|---|---|
| Highest stress | 475 MPa | 455 MPa | 488 MPa | 465 MPa | 489 MPa | 494 MPa |
| Largest plastic strain | 0.092 | 0.066 | 0.112 | 0.078 | 0.114 | 0.123 |
| Part yielded | 12.5% | 7.2% | 16.1% | 9.6% | 16.6% | 18.2% |
| Movement | 1.54 mm | 0.86 mm | 1.87 mm | 0.99 mm | 1.40 mm | 1.51 mm |
| Moment about Y at the floor bolt | 42 N·m | 51 N·m | 40 N·m | 52 N·m | 52 N·m | 52 N·m |

- With the washer, the highest strain is no longer at the floor bolt. It is in the top flange, 10.2 mm from the rail bolt's axis, at the edge of that bolt's 10 mm clamp. It is still local: 15 mm³ of 29,700 mm³ is above 0.05 at 1.18x.
- After unloading from 1.20x, 1.02 mm stays bent and the largest strain is 0.143. Both come after the steel data ran out, so they are an indication only.

**Open**

- Everything open in section 31 that is not solved here, above all whether the turned foot fits the car.
- The belt angle decides the result. It needs a source, not an assumption.

## 33. C10r, the turned foot, is the main concept, 30 December 2026 (branch `combined-m4-m13`)

Jack chose to assume the missing answers, so the turned foot of sections 31 and 32 is now a concept of its own, `C10r_folded_box_3p2`, and the reference concept. It is the same sheet as C10 with the same sizes and holes, turned half round about the floor bolt. The track bolt sits 35.5 mm ahead of the floor bolt. The part is turned in the model, the load is not. C10 and its saved runs are unchanged.

**Assumptions, chosen by Jack Farrell 30 December 2026, not from the RFQ**

| Assumption | Open risk |
|---|---|
| The car's floor bolts allow the foot to be turned round. The floor bolt moves 71 mm relative to the track bolt | The fit in the car is not confirmed. Front and rear feet must not be swapped or fitted the wrong way round (`SRB-ASM-002`) |
| The belt pulls at 60 degrees | In the what-if runs at 2.85 mm, the steel data ran out at about 0.8x at 70 degrees, and at 1.18x at 60 degrees, so 1.2x is not shown. The weakest spot is the edge of the track-bolt clamp. `SRB-SAF-007` is not closed |
| A stiff 24 mm washer at the floor bolt, with the car floor holding the foot over the same 24 mm. The clamp radius is 12 mm there and stays 10 mm at the track bolt | No washer is picked and no floor stiffness is known |

They are in `concept_assumptions` in `project.yaml`, and are shown in M4's notes and on Sources. The open hole-to-bend deviation of C10 is carried over with the same wording, because the holes are the same. Jack was not asked about that separately, and the toolmaker has not agreed.

**M5 quick screen, no CalculiX.** Everything passes, on the open deviation.

| | C10r, 2.85 mm | C10r, 3.2 mm | C10r, 2.85 mm, 10 mm clamp | C10 as drawn, 2.85 mm | Limit |
|---|---|---|---|---|---|
| Mass | 233.1 g | 260.8 g | 233.1 g | 233.1 g | at most 300 |
| Vertical stiffness | 10.03 kN/mm | 13.03 kN/mm | 6.60 kN/mm | 7.07 kN/mm | at least 5 |
| Fore-aft stiffness | 6.04 kN/mm | 7.96 kN/mm | 3.85 kN/mm | 4.14 kN/mm | at least 2 |
| First mode, one foot | 23.72 Hz | 27.21 Hz | 20.88 Hz | 21.41 Hz | at least 20 |
| Working stress | 19.5 MPa | 15.9 MPa | 25.5 MPa | 24.7 MPa | below 355 |

**The gain in stiffness comes from the washer, not from the turn.** With the 10 mm clamp, the turned foot is slightly less stiff than C10 as drawn.

**M9 to M13, before any solve** (`runs/c10r-main` at 3.2 mm, `runs/c10r-main-thin` at 2.85 mm). Section 34 has the solves.

- M9 showed all 8 cases as not run. No result of C10 was carried over.
- M11: 31 rule checks pass and 3 fail. The 3 are the open deviation.
- M12: the 32 mm tool does not fit at the floor bolt, where 26.8 mm is clear (`SRB-ASM-003`). A 24 mm washer leaves 1.4 mm on each side. The locator pattern does not fit turned or mirrored.
- M13: the floor hole passes. The track hole fails if it is pierced before bending. Piercing after bending is proposed, and not validated.
- M10: all 40 trial shapes were built. The lightest checked shape is 227.1 g at 2.85 mm sheet, and passes the quick screen also 0.35 mm thinner. It is a proposal on the same assumptions, not solved, and C10r stays as drawn.

**How it is built.** `turned: true` in a sheet description turns the whole part. `Project.for_concept` gives one concept its own clamp radius, in M5, M7, M8, M9 and the later pages. No shared schema changed.

## 34. C10r solved in CalculiX, 30 December 2026 (branch `combined-m4-m13`)

Jack approved 12 solves on 30 December 2026. All 12 finished, one after another, in 42 minutes. None failed or reached a limit. Power saving was off for the solver only. Runs: `c10r-main` (3.2 mm), `c10r-main-thin` (2.85 mm) and `c10r-published-steel-thin` (2.85 mm, the published steel test of section 30). Everything rests on the three assumptions of section 33.

**Basic cases.** The status is the numeric check only. The bolt holes are still an open deviation.

| | C10r, 2.85 mm | C10 as drawn, 2.85 mm | C10r, 3.2 mm | C10 as drawn, 3.2 mm | Limit | C10r status |
|---|---|---|---|---|---|---|
| First mode, one foot | 23.72 Hz | 21.12 Hz | 27.02 Hz | 24.28 Hz | at least 20 | Pass |
| Vertical stiffness | 10.00 kN/mm | 6.89 kN/mm | 12.76 kN/mm | 9.06 kN/mm | at least 5 | Pass |
| Fore-aft stiffness | 6.06 kN/mm | 4.04 kN/mm | 7.91 kN/mm | 5.42 kN/mm | at least 2 | Pass |
| Highest working stress | 79.8 MPa | 101.9 MPa | 68.0 MPa | 95.2 MPa | below 355 | Pass |
| Lasting bend after the working load | Not evaluated | Not evaluated | Not evaluated | Not evaluated | at most 0.1 mm | Open, elastic model |

M9's force balance is inside its 1% limit for the six static cases.

**Crash and belt cases, 2.85 mm, full load. INDICATIVE, screening only, never a pass.** They have no approved limit. The nearest C10 results are in thicker sheet, so the two columns are not a like-for-like comparison.

| Case | C10r, 2.85 mm: highest stress | Largest plastic strain | Movement | Stays bent | C10 as drawn, 3.2 mm: stress, strain, stays bent |
|---|---|---|---|---|---|
| LC1 | 232 MPa | 0 | 0.026 mm | 0 mm | 358 MPa, 0.0066, 0.009 mm |
| LC2 | 233 MPa | 0 | 0.026 mm | 0 mm | 358 MPa, 0.0066, 0.009 mm |
| LC7 | 348 MPa | 0 | 0.039 mm | 0 mm | 371 MPa, 0.0165, 0.048 mm |
| LC4, belt at 60 degrees, 1.0x | 459 MPa | 0.071 | 0.85 mm | 0.41 mm | steel data ran out at 26 to 28% of the load |

- **LC4** stays inside the steel data, which ends at 0.1211. 7.1% of the part yields. The peak is in the top flange at the edge of the rigid track-bolt clamp, where stress is not reliable. The largest strain rises to 0.090 while it unloads. The what-if of section 32 gave 455 MPa, 0.066 and 0.86 mm, so the two agree.
- **LC1, LC2 and LC7 look good partly because of the load direction.** By hand for LC1, the forward force tips the foot by about 38 N·m and the upward force by about 39 N·m the other way, so they nearly cancel. Another direction would load the foot more.
- **LC7 has 7 MPa to spare** before the 355 MPa where the steel starts to yield. A small change could make it yield.
- M9 does not check the force balance of these four, because the part moves too much for that check.

**Reports.** M9 to M13 of `c10r-main` are made again from its own results and are current. M10 to M13 give the results of section 33. M9 is made for all three runs.

**Open:** the three assumptions, the belt at 70 degrees, 1.2x at 60 degrees, a finer mesh of C10r, our own coupon test, the tool space at the floor bolt, and the toolmaker's agreement on the holes.

## 35. Room for the tool at C10r's floor bolt, 30 December 2026 (branch `combined-m4-m13`)

Jack asked for the tight tool space at the floor bolt to be solved. The assumed 24 mm washer now has a thickness: 4 mm, in hardened steel. **ASSUMPTION, 30 December 2026, from the tool space fix Jack asked for, not from the RFQ.** The shape of the foot and the 32 mm limit of `SRB-ASM-003` did not change.

The 32 mm tool touches the bend beside the bolt only in the lowest 2.2 mm above the tab. A washer lifts the tool over it. The numbers are the same in 3.2 mm and 2.85 mm sheet:

| Washer under the bolt head | Widest tool that fits | 32 mm tool |
|---|---|---|
| None | 26.8 mm | Fails |
| 1 mm | 30.6 mm | Fails |
| 2 mm | 31.9 mm | Fails |
| 2.5 mm | 32.3 mm | Fits |
| 4 mm | 32.5 mm | Fits, with 0.25 mm to each wall when centred |

- M12 starts the tool on top of the washer, and checks that the washer itself does not touch the part beside the bolt. A concept without a washer is checked as before, so C10 as drawn still fails.
- `SRB-ASM-003` now passes for C10r in M12. **That pass rests on the assumed washer**, and the report and the page say so. It is a check of the shape only.
- The solver files of all three C10r runs were built again and are identical, so the solves of section 34 stay valid. They clamp 24 mm and do not hold the washer itself.
- The washer is in `concept_assumptions` in `project.yaml`. No shared schema changed.

**Open**

- No stock washer of this size was found. DIN 7349 for M10 is 25 x 4 mm, which is slightly wider than the flat sheet on the tab (12.2 mm from the bolt axis). The 24 mm BS 4320 Form C washer is 2.2 mm thick or less, which is too thin.
- The bolt has to be 4 mm longer.
- 0.25 mm to each wall leaves almost nothing for a tool that is off centre or for scatter in the bends.
- The real nutrunner, and whether the washer is stiff enough for the clamp that is assumed.

## 36. Researched assumptions for C10r, 30 December 2026 (branch `combined-m4-m13`)

Jack asked for the open questions to be researched and then assumed, and agreed to record the answers on 30 December 2026. **Each one is an ASSUMPTION, researched at Jack Farrell's request, agreed 30 December 2026, not from the RFQ.** They hold for `C10r_folded_box_3p2` only. They are text in `concept_assumptions` in `project.yaml`, with their sources in `basis.yaml`. No limit, load, shape, solver file or shared schema changed, and nothing was solved. The longer reasons are in [the research note](https://claude.ai/artifact/TH3pnugEavDhbJP5WYaw7k).

**Assumed**

| Question | Assumed | Open risk |
|---|---|---|
| Turned foot | Kept | No source was found that shows it fits the car, or that rules it out |
| Belt angle | 60 degrees kept, 70 still reported | At 70 degrees the steel data ran out at about 0.8x |
| Belt load, LC4 | 13 kN and the seat's share on one foot, 1.2 margin kept | Only a seat analysis gives the real share |
| Buckle and rail, for the seat designer | Buckle bolt at least 25 mm ahead of the foot's rail bolt in every seat position and at most 50 mm above the rail face. Rail bending I at least 100,000 mm4 | Our own quick elastic model of a rail on two feet, not CalculiX, reduced by 15% to match the two solves with the 24 mm washer. With a soft rail of 20,000 mm4 it may hold only about 0.8x in some positions |
| Plastic strain guide | 0.145, **record only** | See below |
| Steel | 355 MPa and the scaled published curve kept. Real sheet: 369 to 392 MPa | Our own coupon test, SRB-MAT-003 |
| Bolt holes | Pierced after bending within +/-0.13 mm | The toolmaker has not agreed. Locating +/-0.10 mm has no source |
| Car floor | Steel plate at least 75 x 75 mm and 4 mm thick under it, on the car maker's side (SRB-INT-012). It was 50 mm wide and 3 mm thick at first, see section 37 | The body engineer has not agreed |
| Floor bolt | DIN 6921 flange bolt on the 24 x 4 mm washer. By hand at 30 degrees, a plain hex head reaches only about 19 mm | No bolt is picked |
| Price | 47 rupees, range 37 to 70 | No Indian quote. SRB-CST-002 stays open |

The two bolt-hole records already existed, so they were extended (`m13.piercing` and C10r's hole-to-bend deviation in `basis.yaml`) and not repeated in `concept_assumptions`.

- **The strain guide feeds nothing.** It is 0.7 x ln(1.23), from the 23% least stretch in EN 10149-2 for 3 mm and thicker. At 60 degrees and 1.2x the what-if run gave 0.123 under load and 0.143 after unloading, partly past the test data at 0.1211. With the 19% that holds below 3 mm it would be 0.122, and those runs are in 2.85 mm sheet. SRB-SAF-007 stays open.

**Verified**

- M13 has a third piercing case for C10r, in `studies/seat_riser_tolerancing.yaml`. It is still PROPOSED, and SRB-INT-010 stays failed.

| C10r, bolt hole within 0.5 mm, pierced after bending | Share inside, floor and track hole |
|---|---|
| Piercing +/-0.10 mm | 100.00%, meets the 99.97% target |
| Piercing +/-0.13 mm | 100.00%, meets the target |
| Piercing +/-0.25 mm | 99.90%, just misses the target |

- The solver files of `c10r-main`, `c10r-main-thin` and `c10r-published-steel-thin` were built again in new folders and are identical, so the solves of section 34 stay valid. C5 still matches its reference.
- The figures of these sources were read again: the Tata sheet (23% and 19%), the belt-anchorage study (70 to 80% of the breaking strain), the SSG guide, the UK guide, the 30 degree cone and the steel price. The table of measured S355MC was read through a summary only.
- M9 to M13 of `c10r-main` and M11 to M13 of `c10r-main-thin` were made again without solving. Their M4 pages are from before this section and do not list the new assumptions. `c10r-assumptions` does.

**Open**

- **Material use is short of its limit.** A simple strip layout uses 63.6% of the sheet, and SRB-CST-004 asks for at least 65%. The figure comes from the research note and was not worked out again here.
- The rail model, the price and the washer spread are hand work outside the repository. Nobody has checked them.
- Reports of the older runs of C10 now show as stale, because the study file changed. They were not made again.
- Everything open in sections 34 and 35.

## 37. Larger plate under the floor for C10r, 30 December 2026 (branch `combined-m4-m13`)

Jack approved a larger plate and the changes that follow from it. The plate under the car floor is now steel, at least 75 x 75 mm and 4 mm thick. **ASSUMPTION, not from the RFQ.** The UK guide asks for this size where a single seat with its own belt anchorages is bolted straight to the floor. Its 50 x 50 x 3 mm plate is for heavy-duty seat tracking.

**Verified**

- No model, solver file, check or price uses the plate. The floor is held rigid over 24 mm. The solver files of the three C10r runs were built again and are identical. C5 still matches.
- The plates of one seat do not meet. The feet are 400 mm apart, so 325 mm is left between 75 mm plates. If turned feet bring two floor bolts 71 mm closer, 254 mm is left.
- The tool space above the floor is unchanged, because the plate is below it.

**What follows from it**

- **The plate runs across locating pin B.** Centred on the bolt, its edge is 37.5 mm away, and the 8 mm pin sits 32.2 to 40.2 mm behind the bolt. A 50 mm plate missed it. Pin C starts at 46.2 mm and stays clear. The plate needs a hole, a notch or another place. The guide lets a plate be folded near a chassis member, but not cropped.
- **The bolt gets longer.** What it clamps is the 4 mm washer, two layers of the foot, the floor and the 4 mm plate. That is 14.4 mm plus the floor in 3.2 mm sheet, and 13.7 mm plus the floor in 2.85 mm, if the nut sits under the plate. The nut then sits on the plate and not on the bare floor. `SRB-ASM-001` and M12 only say that the bolt goes into a nut in the floor.
- The plate weighs about 0.18 kg. It is a car body part, so it is not in the 300 g limit or the 50 rupees.

**Open, for the body engineer**

- How the plate clears pin B, and what holds the pins.
- The floor thickness, the nut and the bolt length. Without them the 10 mm below the bolt tail and the limit of 3 threads (KOZ-08) cannot be checked.
- Whether a flat 75 x 75 mm area exists there, next to ribs, the tunnel and the other seat's plate. The distance between the two front seats is not known.

## 38. Fixes from the pipeline review, 30 December 2026 (branch `review-fixes`)

The review of M4 to M13 found checks that were wrong or missing. Jack asked for the first batch of changes. No CalculiX solve was run, and no solved result changes.

**Verified**

- **M13 follows the right bends.** It used to pick the bends nearest to datum B. On a folded box that is the wrong side: it took the tab's bend instead of the side wall's. It now reads the bends from the sheet description. The track hole of C10 and C10r pierced before bending lands within 0.5 mm in 70.8% of samples, not 56.9%. It still fails. C8, whose bends were right, keeps its figures.
- **M13 also checks the upper floor hole.** Pierced before bending, 58.6% land within 0.5 mm, which fails. The bolt would still pass both layers in 99.9% of samples (offset up to 0.79 mm in 99% of samples, with 1.03 mm of room). That figure is for information and does not include the floor nut.
- **M8 compares each solver file with the test plan.** Load, direction, unloading, steel stiffness, density, yielding curve, carried mass and clamp size are read back from the file. A file with 25 N instead of 250 N used to pass, and now fails. All files of C10r (both thicknesses), C5, C7b, C8 and the equipment bracket pass.
- **M5 checks both ends of the sheet tolerance by itself.** C10r at 2.85 mm: 23.8 Hz, 10.1 and 6.1 kN/mm, inside the limits. At 3.55 mm with a 9 g nut: 298.4 g against 300 g, before coating.
- 638 tests, 0 failed, 4 skipped, 16 of them new. The small test deck shared by three older test files is now a complete one, because the stricter check refused it.
- C5 matches its reference. The solver files of C10r are identical to before, so its solves stay valid.

**ASSUMPTION, not from the RFQ**

- 3.2 mm sheet varies by 0.35 mm (IS 1852:1985, widest coils), as in section 16. Other thicknesses have no agreed value, so a concept in them is not evaluated and does not pass.
- The weld nut weighs 9 g, a stainless catalogue weight.

**For information only, never a pass**

- **Fatigue.** The repeated load of SRB-PER-002 swings the stress of C10r in 2.85 mm sheet by about +/-71 MPa at the worst spot of the coarse mesh, or +/-18 MPa if the fore-aft force pairs the other way with the vertical one. "In phase" does not say which. The review quoted only the 18 MPa. A 3 mm mesh gives +/-81 MPa for the worse case, so the figure is not settled. Cut edges, bends and clamp edges are not resolved.

**Proposed, for Jack to review**

| New risk, C10r only | Severity | Occurrence | Detection |
|---|---|---|---|
| DFMEA-16: the 24 x 4 mm floor washer is missing or a wrong one is fitted | 10 | 6 | 7 |
| DFMEA-17: the floor bolt is too short or too long for the parts it clamps | 10 | 5 | 6 |

DFMEA-03 no longer names gussets, DFMEA-08 names the tool check in M4 and M12, and DFMEA-15 gives the figures of both C10 and C10r. Their ratings are unchanged. The saved C5 reference keeps the old words.

**Open**

- Runs made before this section keep their old M5, M6 and M13 pages until they are made again. That needs no solve.
- Not built from the review: the joint calculation, the misuse loads, and a real fatigue analysis.
- The M9 to M13 team has not been told yet. The note is `docs/m9-m13-review-changes.md`.
