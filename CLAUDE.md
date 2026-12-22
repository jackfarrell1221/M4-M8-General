# VAIPER General

General version of the M4 to M8 bracket pipeline. Read `docs/general/HANDOFF.md` first. `docs/general/PLAN.md` is the proposed architecture and is not approved in full.

## Rules
- This folder started as a copy of `M4-M8-Pipeline-Revised` at `d461c45` (tag `starting-point`). Never change that repository or the `M4-M8` folder.
- Scope is M4 to M8. Another team owns M9 to M13. Change M9 only to read results by probe name.
- No pipeline code changes until Jack approves the phase 1 build plan.
- C5 must keep giving the results in `baseline/c5`. Do not edit those files.
- AI never supplies a result, a limit or an approval. A missing result is never a pass.
- LC1, LC2, LC4 and LC7 are screening only until there is approved plasticity data.
- Do not start CalculiX solves without asking.
- A changed shared schema needs a version bump in `schemas/versions.py` and `python -m scripts.export_schemas`.

## Commands (PowerShell, from this folder)
```powershell
uv sync --locked --python 3.12 --extra cad --extra cae --extra ui
uv run --no-sync python -m unittest discover -s tests                  # 53 tests, about 2 minutes
uv run --no-sync python -m scripts.run_c5_example --out runs/<name>    # M4 to M8 for C5, no solves
uv run --no-sync python -m scripts.compare_c5_baseline runs/<name>     # must report MATCH
uv run --no-sync python -m workbench.server                            # http://127.0.0.1:8876
```

`runs/` and `.tools/` are ignored by Git. Run commands from the repository root, because the modules read `inputs/` by relative path.
