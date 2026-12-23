"""HTTP API for grain price generation — to be wired to AppSheet / Apps Script.

Two APIs, as requested:

  1. Regenerate ONE customer's text or email (call from the CRM when a customer changes):
        POST /regenerate            {customer_id, channel}

  2. Generate ALL customers from the pricing-DB sheet, with a dry run and a real run:
        POST /generate/all/dry-run  {channel}   -> compute + return prices to check
        POST /generate/all/run      {channel}   -> compute + persist (gated; see below)

SAFETY — read this before wiring:
  * This service GENERATES content only. It NEVER sends a text or email and never writes
    to any message / process / send queue. Delivery is a separate step (the edge
    functions) that reads the persisted output. Do not add a send call here.
  * The real run is refused unless the env var GRAIN_ALLOW_REAL_RUN == "1". The dry run is
    always safe (no writes). This lets you wire and smoke-test endpoints without any risk
    of touching stored state.
  * The dry run never persists. The real run persists a weekly price snapshot (which also
    powers next week's " / +N" diff) and the generated content — nothing else.

Nothing in this file has been run against real customer data.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from pricing import data_sheet
from pricing import grain_service as svc
from pricing import grain_store

app = FastAPI(title="Check Please — Grain Pricing API", version="1.0")

# This service never delivers. Generation only; sending is the edge functions' job.
SENDS_MESSAGES = False
REAL_RUN_ENV = "GRAIN_ALLOW_REAL_RUN"
API_KEY_ENV = "GRAIN_API_KEY"

CHANNELS = {"text", "email"}


def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Shared-secret gate on every endpoint. When GRAIN_API_KEY is set (always, once
    deployed — the Modal URL is public), callers must send a matching `X-API-Key` header;
    reuse the repo's Bearer-from-ScriptProperties pattern on the Apps Script side. When the
    env var is unset (local dev / tests) the gate is open. DEPLOY MUST SET GRAIN_API_KEY."""
    expected = os.getenv(API_KEY_ENV)
    if expected and x_api_key != expected:
        raise HTTPException(401, "missing or invalid X-API-Key")

# --- lazily-cached inputs (loading every sheet per request is expensive) ----
_INPUTS: Optional[svc.GrainInputs] = None


def get_inputs(refresh: bool = False) -> svc.GrainInputs:
    global _INPUTS
    if _INPUTS is None or refresh:
        _INPUTS = svc.load_inputs()
    return _INPUTS


def _check_channel(channel: str) -> None:
    if channel not in CHANNELS:
        raise HTTPException(422, f"channel must be one of {sorted(CHANNELS)}")


def _content(ct, channel: str):
    """One customer's content for the given channel (text block string / email payload)."""
    from pricing.render import render_text_sheet
    if channel == "text":
        return render_text_sheet([ct])
    return svc.email_payload(ct)


# --- request / response models ---------------------------------------------

class RegenerateRequest(BaseModel):
    customer_id: str
    channel: str = "text"
    refresh_inputs: bool = False     # re-read the sheets (use after a pricing-DB edit)


class RegenerateResponse(BaseModel):
    customer_id: str
    channel: str
    prices: dict
    content: object                  # str (text) or dict (email payload)


class GenerateRequest(BaseModel):
    channel: str = "text"
    refresh_inputs: bool = True


class DryRunResponse(BaseModel):
    dry_run: bool = True
    channel: str
    customer_count: int
    price_line_count: int
    prices: dict                     # {customer_id: {grade: price}}
    failed: list = []                # [{customer_id, name, error}] — customers skipped
    text_sheet: Optional[str] = None  # full rendered sheet (text channel only) to eyeball


class RunResponse(BaseModel):
    dry_run: bool = False
    channel: str
    run_id: str
    customer_count: int
    snapshot_rows_saved: int
    generated_rows_saved: int
    failed: list = []                # [{customer_id, name, error}] — customers skipped


class DataSheetsResponse(BaseModel):
    customer_count: int
    data_delivered_csv: str          # per customer x grade: price + Selling Shire
    data_origin_csv: str             # per customer x origin commodity: price + Origin
    failed: list = []


# --- endpoints --------------------------------------------------------------

@app.get("/health")
def health():
    return {"ok": True, "sends_messages": SENDS_MESSAGES,
            "real_run_enabled": os.getenv(REAL_RUN_ENV) == "1"}


@app.post("/regenerate", response_model=RegenerateResponse, dependencies=[Depends(require_api_key)])
def regenerate(req: RegenerateRequest):
    """Regenerate one customer's text/email content. Returns the content; does not send."""
    _check_channel(req.channel)
    inputs = get_inputs(refresh=req.refresh_inputs)
    store = grain_store.get_store()
    prev = store.load_prev_snapshot()
    try:
        ct = svc.build_one(inputs, req.customer_id, prev, svc.default_run_date())
    except KeyError:
        raise HTTPException(404, f"unknown customer_id {req.customer_id!r}")
    return RegenerateResponse(customer_id=req.customer_id, channel=req.channel,
                              prices=svc.prices_of(ct), content=_content(ct, req.channel))


@app.post("/generate/all/dry-run", response_model=DryRunResponse, dependencies=[Depends(require_api_key)])
def generate_all_dry_run(req: GenerateRequest):
    """Compute every customer's prices from the pricing DB and return them to check.
    Never persists, never sends."""
    _check_channel(req.channel)
    inputs = get_inputs(refresh=req.refresh_inputs)
    prev = grain_store.get_store().load_prev_snapshot()
    errors: list = []
    texts = svc.build_all(inputs, prev, svc.default_run_date(), errors=errors)
    prices = svc.snapshot(texts, inputs)
    line_count = sum(len(v) for v in prices.values())
    return DryRunResponse(
        channel=req.channel, customer_count=len(texts), price_line_count=line_count,
        prices=prices, failed=errors,
        text_sheet=svc.render_text(texts) if req.channel == "text" else None,
    )


@app.post("/generate/data-sheets", response_model=DataSheetsResponse, dependencies=[Depends(require_api_key)])
def generate_data_sheets(req: GenerateRequest):
    """Broker QA artifacts — Data-Delivered + Data-Origin as CSV, the two review sheets (plus
    the text sheet) uploaded to Drive each week. Computes only; never persists, never sends."""
    inputs = get_inputs(refresh=req.refresh_inputs)
    errs: list = []
    dd = data_sheet.build_data_delivered(inputs, errors=errs)
    do = data_sheet.build_data_origin(inputs, errors=errs)
    return DataSheetsResponse(
        customer_count=len(inputs.customers),
        data_delivered_csv=data_sheet.rows_to_csv(dd),
        data_origin_csv=data_sheet.rows_to_csv(do),
        failed=errs,
    )


@app.post("/generate/all/run", response_model=RunResponse, dependencies=[Depends(require_api_key)])
def generate_all_run(req: GenerateRequest):
    """Real run: compute every customer, persist the weekly price snapshot and generated
    content. GATED by env %s == "1". Never sends.""" % REAL_RUN_ENV
    _check_channel(req.channel)
    if os.getenv(REAL_RUN_ENV) != "1":
        raise HTTPException(403, f"real run disabled; set {REAL_RUN_ENV}=1 to enable")

    inputs = get_inputs(refresh=req.refresh_inputs)
    store = grain_store.get_store()
    prev = store.load_prev_snapshot()
    errors: list = []
    texts = svc.build_all(inputs, prev, svc.default_run_date(), errors=errors)

    prices = svc.snapshot(texts, inputs)
    year, week = grain_store.iso_year_week()
    snap_rows = store.save_snapshot(year, week, prices)

    run_id = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    by_sf = {c.sf_id: c.customer_id for c in inputs.customers}
    items = [{"customer_id": by_sf.get(ct.sf_id, ct.sf_id), "sf_id": ct.sf_id,
              "content": _content(ct, req.channel) if req.channel == "text"
              else __import__("json").dumps(_content(ct, req.channel))}
             for ct in texts]
    gen_rows = store.save_generated(run_id, req.channel, items)

    return RunResponse(channel=req.channel, run_id=run_id, customer_count=len(texts),
                       snapshot_rows_saved=snap_rows, generated_rows_saved=gen_rows,
                       failed=errors)
