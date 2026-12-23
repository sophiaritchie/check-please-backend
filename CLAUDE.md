# check-please-backend

## Weekly grain run
See `WEEKLY_GRAIN_RUN.md`. Code: `grain_weekly.py`, `grain_weekly_modal.py`, `pricing/`,
`pricing_io/`. Deploys to Modal automatically via `.github/workflows/grain-weekly.yml`
when those files are pushed to `main` or `convert-lead-to-contact` — to update Modal from a
cloud session, edit, commit and push; no Modal token needed here.

## Hard rules
- **Never send or queue texts/emails to customers yourself.** Do not run `real-run`
  (`grain_weekly.py run` without `--check`, `grain_weekly_modal.py::real_run`, or the
  workflow with action `real-run`), `weekly-texts-script.py`, or `promote_generated.py
  --commit`. The user triggers those. `dry-run` and `check` are safe.
- Never commit `.env`, service-account JSON, or `runs/` / `TextSheet-*.csv` (customer PII).
- Grain text output must stay byte-compatible with the legacy VBA format
  (`tests/test_textsheet_golden.py`).
