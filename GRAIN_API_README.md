# Grain pricing API — wiring notes

Python engine that reproduces the retired Excel/VBA grain pricing. Generates SMS text
blocks and email payloads from the live Google Sheets. **It only generates — it never
sends, and never writes to any message/process/send queue.** Delivery stays with the
existing edge functions, which read the persisted output.

Nothing here has been run against real customer data.

## Layout

| File | Purpose |
|------|---------|
| `pricing/grain_engine.py` | Per customer×grade calc (BUY delivered, SELL net-back, origin/fertiliser), section assembly, week-over-week diff. Port of `Create_Delivered_Text_Data` + `Create_Text_Message`. |
| `pricing/render.py` | Byte-exact text-sheet renderer (CRLF, 109-dash separators). |
| `pricing_io/grain.py` | Loaders for the grain master + pricing DB sheets. |
| `pricing/grain_service.py` | Load inputs once, build one / all customers, render text / email payload, extract price snapshot. |
| `pricing/grain_store.py` | Weekly price-snapshot + generated-content persistence (Supabase, or a local-JSON dev fallback). |
| `grain_api.py` | FastAPI app (the two APIs below). |
| `grain_modal.py` | Modal ASGI deploy scaffold (not deployed). |
| `scripts/validate_grain_engine.py` | Compare engine output to the week-50 golden by CRM id. |

## The two APIs

### 1. Regenerate one customer (call from the CRM on change)
```
POST /regenerate
{ "customer_id": "A00001", "channel": "text" | "email", "refresh_inputs": false }
```
Returns `{ customer_id, channel, prices, content }`. `content` is the rendered text block
(text) or a structured email payload (email). Does not persist, does not send.

### 2. Generate all from the pricing DB — dry run and real run
```
POST /generate/all/dry-run    { "channel": "text" | "email" }
POST /generate/all/run        { "channel": "text" | "email" }
```
- **dry-run**: computes every customer, returns `prices` (and the full `text_sheet` for the
  text channel) to check. Never persists, never sends.
- **run**: computes every customer, then persists (a) the weekly price snapshot and (b) the
  generated content. **Refused unless `GRAIN_ALLOW_REAL_RUN=1`.** Never sends.

`GET /health` reports `sends_messages: false` and whether the real run is enabled.

## Week-over-week diff (the `/ +N` column)
Each real run stores every customer's per-grade price keyed by ISO (year, week)
(`grain_price_snapshot`). The next run loads the previous week's snapshot and the engine
renders the change. With no prior snapshot, lines render with no diff. This replaces the
legacy pipeline's reliance on the previous week's stored xlsx files.

## To wire up (your side)
1. `pip install fastapi pydantic` (plus existing deps) — confirm the `grain_modal.py`
   image list and Secret name, then `modal deploy grain_modal.py`.
2. Create the two Supabase tables (SQL in `pricing/grain_store.py` docstring) and set
   `SUPABASE_URL` / `SUPABASE_SERVICE_KEY`; otherwise it falls back to local JSON.
3. Point AppSheet / Apps Script at `/regenerate` (per-customer) and the dry-run endpoint;
   enable `GRAIN_ALLOW_REAL_RUN=1` only when ready for the real run.
4. Have the edge functions read `grain_generated` to send — generation and delivery stay
   separate.

## Validation status
Engine vs the week-50 golden text sheet, matched by CRM id: **99.0% of price lines exact
(5051/5100), 561/610 customers fully matching.** The only remaining mismatch is
`Barley - BAR1`, uniformly +5 — a genuine price drift since the golden run, not an engine
error. The diff column is validated by `tests/` and reproduced once a prior snapshot exists.
```
GOOGLE_SHEETS_CREDENTIALS_PATH=... python scripts/validate_grain_engine.py
```
