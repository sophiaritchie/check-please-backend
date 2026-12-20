# Weekly grain run (replaces the Excel/VBA workbook)

Runs on **Modal** (app `grain-weekly`), so it doesn't depend on any one computer.

## Each week
1. **Dry run** — builds the 3 files from the live sheets and puts them in Drive
   `Weekly Texts and Data / Week N YYYY` (e.g. `Week 52 2026`):
   `TextSheet-YYYY-WeekN.csv`, `Data-Delivered-…csv`, `Data-Origin-…csv`.
   Queues nothing, sends nothing. Re-run as often as you like (files are replaced).
   Set **text date = the SEND day** (e.g. `23-Dec-26`): market tasters go 12pm Melbourne the day after it.
2. **Brokers check** the 3 files.
3. **Check** (optional) — shows how many texts the real run would queue; inserts nothing.
4. **Real run** — queues the exact TextSheet in that week's Drive folder into Supabase
   `messages`; the `process-queue` edge function sends. Needs `confirm` = the week tag
   (`2026-Week52`). Refuses if that week was already queued (`SENT-…txt` in the folder, or
   >50 grain texts queued in the last 3 days).

## Three ways to trigger (all identical)
- **GitHub (phone-friendly):** repo → Actions → `grain-weekly` → Run workflow → pick
  `dry-run` / `check` / `real-run` / `deploy`, fill week (+ text_date / confirm).
- **Modal CLI** (any machine with `pip install modal` + a token), from the repo root:
  ```
  modal run grain_weekly_modal.py::dry_run  --week 52 --text-date 23-Dec-26
  modal run grain_weekly_modal.py::check    --week 52
  modal run grain_weekly_modal.py::real_run --week 52 --confirm 2026-Week52
  ```
- **Local:** `python grain_weekly.py dry-run --week 52` / `run --week 52 --confirm 2026-Week52`
  (needs `.env` + the service-account file).

## Updating the code (e.g. from a Claude cloud session)
Push to `main` or `convert-lead-to-contact` touching `grain_weekly*.py`, `pricing/`,
`pricing_io/` or the workflow → GitHub Actions redeploys Modal automatically. Or run the
workflow with action `deploy`. No Modal token is needed in the editing environment.

## Where things live
| What | Where |
|---|---|
| Trigger logic | `grain_weekly.py` (dry-run / run) |
| Modal wrapper | `grain_weekly_modal.py` |
| CI deploy + buttons | `.github/workflows/grain-weekly.yml` (repo secrets `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`) |
| App credentials | Modal secret `grain-weekly`: `SERVICE_ACCOUNT_JSON`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `COUNTRY_CODE`, `DIALPAD_FROM_NUMBER`, `TEST_NUMBER` (optional `GRAIN_DRIVE_FOLDER_ID`) |
| Drive folder | `Weekly Texts and Data` id `1KsSZ1SYmqlIyrOcRp6w4FHMHJ9ujS_a2`, shared (Editor) with `gsheets@check-please-vba-project.iam.gserviceaccount.com` |
| Pricing engine | `pricing/`, loaders `pricing_io/grain.py` (see `GRAIN_API_README.md`) |

Week-over-week `/ +N` diff = last week's TextSheet in Drive (our CSV, or a legacy Google
Sheet in an older `Week N` / `Week N YYYY` folder). No database tables needed.

Queue logic is identical to `weekly-texts-script.py` (verified 570/570 messages on Week 51).
Week 52 dry run matched Excel's Week 51 output on all 5,026 shared price lines.
