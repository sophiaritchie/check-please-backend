# Grain pricing API — wiring notes

Python engine that reproduces the retired Excel/VBA grain pricing. Generates the SMS text
block, two broker QA data sheets, and an email payload from the live Google Sheets. **It
only generates — it never sends, and never writes to any message/process/send queue.**
Delivery stays with the existing edge functions / the promoter script, which read the
persisted output.

Nothing here has been run against real customer data.

## The 3 weekly artifacts (how brokers check)
The legacy workbook produced three files each week, uploaded to Drive for brokers to review
before anything is sent. The engine reproduces all three:
1. **TextSheet** — the SMS content. `render.py`, byte-exact to the golden. ✅
2. **Data-Delivered** — per customer × delivered grade: price + the winning **Selling Shire**
   (SELL) / delivered BUY price / blank. `data_sheet.build_data_delivered`.
3. **Data-Origin** — per customer × origin commodity: cheapest delivered-in price + the
   winning **Origin** (or POA). `data_sheet.build_data_origin`, on the *live* Fixed Grade
   Origin Prices (not the VBA's retired hand-copied origin sheet).

Data-Delivered is validated against the week-50 golden xlsx (`Data-Delivered-2026-Week50`,
in `~/Documents/Grains/Text Data`): **100% of priced cells match**, aligned by grade name,
including the Selling Shire column. Data-Origin matches the VBA layout (leading `Customer
ID` only; unrounded delivered-in values) but draws on the *live* Fixed Grade Origin Prices,
so its numbers/commodity order intentionally differ from the legacy xlsx. Output is CSV.

### Upload to Drive
`scripts/upload_artifacts.py` writes the 3 CSVs and uploads them to the broker review folder:
```
python scripts/upload_artifacts.py                              # dry run -> ./artifacts, no upload
python scripts/upload_artifacts.py --folder-id <id> --commit    # upload to Drive
```
Upload runs as the **service account** (not you), so the target folder must be **shared as
writer with that service account**. Default folder id is baked in (override with
`--folder-id` or `GRAIN_DRIVE_FOLDER_ID`). The Google client is lazy-imported, so the dry
run works without `google-api-python-client`.

## Layout

| File | Purpose |
|------|---------|
| `pricing/grain_engine.py` | Per customer×grade calc + `*_detail` (winning shire/origin) + week-over-week diff. Port of `Create_Delivered_Text_Data` + `Create_Text_Message`. |
| `pricing/render.py` | Byte-exact text-sheet renderer (CRLF, 109-dash separators). |
| `pricing/data_sheet.py` | Data-Delivered + Data-Origin CSV renderers (broker QA). |
| `pricing_io/grain.py` | Loaders for the grain master + pricing DB sheets. |
| `pricing/grain_service.py` | Load inputs once, build one / all, render, extract snapshot, per-customer error isolation. |
| `pricing/grain_store.py` | Price-snapshot + generated-content persistence (Supabase, or local-JSON dev fallback). |
| `grain_api.py` | FastAPI app (endpoints below), shared-secret auth. |
| `grain_modal.py` | Modal ASGI deploy scaffold (not deployed). |
| `scripts/upload_artifacts.py` | Generate the 3 CSV artifacts and upload them to the Drive review folder (dry-run default). |
| `scripts/seed_snapshot.py` | Seed last week's prices from a text sheet so the first run shows diffs (dry-run default). |
| `scripts/promote_generated.py` | The one bridge: `grain_generated` → `messages` (dry-run default). |
| `scripts/validate_grain_engine.py` | Compare engine output to the week-50 golden by CRM id. |

## Auth
Every endpoint is behind a shared secret. When `GRAIN_API_KEY` is set (required once
deployed — the Modal URL is public), callers must send a matching `X-API-Key` header; the
Apps Script side already has the `Bearer`-from-ScriptProperties pattern (`dialpad-*.gs`).
Unset (local/dev) → open. **A deploy MUST set `GRAIN_API_KEY`.**

## Endpoints
```
POST /regenerate            { customer_id, channel: text|email, refresh_inputs }   # one customer
POST /generate/all/dry-run  { channel }                                            # compute, no writes
POST /generate/all/run      { channel }                                            # compute + persist (gated)
POST /generate/data-sheets  { }                                                    # Data-Delivered + Data-Origin CSV
GET  /health
```
- **/regenerate**: returns `{ customer_id, channel, prices, content }`. Does not persist/send.
- **/generate/all/dry-run**: returns `prices`, `failed` (skipped customers), and the full
  `text_sheet` (text channel). Never persists, never sends.
- **/generate/all/run**: persists the weekly price snapshot + generated content, returns
  `run_id` + counts + `failed`. **Refused unless `GRAIN_ALLOW_REAL_RUN=1`.** Never sends.
- **/generate/data-sheets**: returns `data_delivered_csv` + `data_origin_csv` + `failed` for
  broker review / Drive upload. Never persists, never sends.

A bad customer (missing shire/distance, zero price) is **skipped** and listed in `failed`,
not a 500 — one bad record can't abort a run.

## Week-over-week diff (the `/ +N` column)
Each real run stores every customer's per-grade price keyed by ISO (year, week)
(`grain_price_snapshot`); the next run loads the previous week's and renders the change. No
prior snapshot → no diff. Before the first real run, seed it from last week's text sheet:
```
python scripts/seed_snapshot.py "<TextSheet CSV>" --year 2026 --week 50          # dry run
python scripts/seed_snapshot.py "<TextSheet CSV>" --year 2026 --week 50 --commit
```

## Delivery (separate from this API, by design)
`grain_api` stops at `grain_generated`. Promotion to the send queue is a separate,
human-triggered step (run it only **after** broker review of the 3 artifacts):
```
python scripts/promote_generated.py --run-id <run_id>                              # dry run
python scripts/promote_generated.py --run-id <run_id> --exclude-file optouts.txt --commit
```
It re-applies the `weekly-texts-script.py` logic (phone normalization, priority 2/1/0,
market-taster `send_after`+date bump, `from_number`, `sf_id`/`sf_type`) and inserts into
`messages`; the existing `process-queue` edge function sends. **Caveats:** pass
`--exclude-file` to drop opt-outs (the engine renders everyone); promote a run only once
(re-running double-texts); confirm the out-of-repo `process-queue` drain runs and that
promotion lands inside its 24h window. Email delivery is still greenfield (no provider,
queue columns, renderer, or recipient addresses).

## To wire up (your side)
1. `pip install -r requirements.txt` (now includes fastapi + pydantic).
2. Apply `supabase/migrations/20261214000000_create_grain_tables.sql`; set `SUPABASE_URL`
   + `SUPABASE_SERVICE_ROLE_KEY` (the store accepts `SUPABASE_SERVICE_KEY` too). Without
   these it silently uses local JSON.
3. Confirm `grain_modal.py`'s Secret (`grain-pricing`) carries `SERVICE_ACCOUNT_JSON`,
   `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GRAIN_API_KEY`, and `GRAIN_ALLOW_REAL_RUN`
   when ready; `modal deploy grain_modal.py`.
4. Per-customer `/regenerate`: AppSheet flag column + a time-driven Apps Script poll
   (the `convert-lead.gs` pattern), sending the `X-API-Key`. **Pass the `CustomerID`
   (A00001), not the AppSheet row `Id` (FA-00045)** — `build_one` keys on `customer_id`.
5. Weekly: a button/menu calls `/generate/all/dry-run` and `/generate/data-sheets`, uploads
   the 3 artifacts to Drive for review, then calls `/generate/all/run`, then runs the
   promoter after sign-off.

## Validation status
Engine vs the week-50 golden text sheet, matched by CRM id: **99.0% of price lines exact
(5051/5100), 561/610 customers fully matching.** The only residual mismatch is
`Barley - BAR1`, uniformly +5 — genuine price drift since the golden run, not an engine
error. Offline suite (byte-parity golden + synthetic service/data-sheet tests): 61 passing.
```
GOOGLE_SHEETS_CREDENTIALS_PATH=... python scripts/validate_grain_engine.py
```
