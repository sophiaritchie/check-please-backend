"""Persistence for grain generation: weekly price snapshots and generated output.

The price snapshot is the missing piece for the week-over-week diff column: each real run
stores every customer's per-grade price keyed by ISO (year, week); the next run loads the
previous week's snapshot and the engine renders the " / +N" change. Generated text/email
content is stored so the delivery step (edge functions) can pick it up.

Two backends:
  * SupabaseStore — the real store (needs SUPABASE_URL + SUPABASE_SERVICE_KEY and the
    `supabase` package). Tables (create once):

        create table grain_price_snapshot (
          iso_year int, iso_week int, customer_id text, grade text, price int,
          created_at timestamptz default now(),
          primary key (iso_year, iso_week, customer_id, grade));

        create table grain_generated (
          run_id text, channel text, customer_id text, sf_id text,
          content text, created_at timestamptz default now(),
          primary key (run_id, channel, customer_id));

  * LocalJsonStore — a dev fallback writing JSON under GRAIN_STORE_DIR (default
    ./.grain_store), so the service imports and runs with no cloud creds.

NEITHER backend ever writes to a messages / process / send queue. This module persists
generated content; it does not deliver it.
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PriceSnapshot = Dict[str, Dict[str, int]]

SNAPSHOT_TABLE = "grain_price_snapshot"
GENERATED_TABLE = "grain_generated"


def iso_year_week(d: Optional[date] = None) -> Tuple[int, int]:
    c = (d or date.today()).isocalendar()
    return c[0], c[1]


def prev_year_week(year: int, week: int) -> Tuple[int, int]:
    return (year - 1, 52) if week <= 1 else (year, week - 1)


class BaseStore:
    def load_snapshot(self, year: int, week: int) -> PriceSnapshot:  # pragma: no cover
        raise NotImplementedError

    def save_snapshot(self, year: int, week: int, snap: PriceSnapshot) -> int:  # pragma: no cover
        raise NotImplementedError

    def save_generated(self, run_id: str, channel: str,
                       items: List[dict]) -> int:  # pragma: no cover
        raise NotImplementedError

    def load_generated(self, run_id: str, channel: str) -> List[dict]:  # pragma: no cover
        """Read back a run's generated rows (for the separate delivery step). Read-only."""
        raise NotImplementedError

    def load_prev_snapshot(self, d: Optional[date] = None) -> PriceSnapshot:
        y, w = iso_year_week(d)
        return self.load_snapshot(*prev_year_week(y, w))


class LocalJsonStore(BaseStore):
    """Filesystem fallback — one JSON file per snapshot/run. For dev only."""

    def __init__(self, root: Optional[str] = None):
        self.root = Path(root or os.getenv("GRAIN_STORE_DIR", ".grain_store"))
        self.root.mkdir(parents=True, exist_ok=True)

    def _snap_path(self, year: int, week: int) -> Path:
        return self.root / f"snapshot_{year}_W{week:02d}.json"

    def load_snapshot(self, year: int, week: int) -> PriceSnapshot:
        p = self._snap_path(year, week)
        return json.loads(p.read_text()) if p.exists() else {}

    def save_snapshot(self, year: int, week: int, snap: PriceSnapshot) -> int:
        self._snap_path(year, week).write_text(json.dumps(snap, indent=0))
        return sum(len(v) for v in snap.values())

    def save_generated(self, run_id: str, channel: str, items: List[dict]) -> int:
        (self.root / f"generated_{run_id}_{channel}.json").write_text(json.dumps(items))
        return len(items)

    def load_generated(self, run_id: str, channel: str) -> List[dict]:
        p = self.root / f"generated_{run_id}_{channel}.json"
        return json.loads(p.read_text()) if p.exists() else []


class SupabaseStore(BaseStore):
    """Supabase-backed store. Lazily imports `supabase` so the module loads without it."""

    def __init__(self, url: Optional[str] = None, key: Optional[str] = None):
        from supabase import create_client  # lazy
        url = url or os.environ["SUPABASE_URL"]
        key = key or service_role_key()
        self.client = create_client(url, key)

    def load_snapshot(self, year: int, week: int) -> PriceSnapshot:
        rows = (self.client.table(SNAPSHOT_TABLE).select("customer_id,grade,price")
                .eq("iso_year", year).eq("iso_week", week).execute().data or [])
        out: PriceSnapshot = {}
        for r in rows:
            out.setdefault(r["customer_id"], {})[r["grade"]] = r["price"]
        return out

    def save_snapshot(self, year: int, week: int, snap: PriceSnapshot) -> int:
        rows = [{"iso_year": year, "iso_week": week, "customer_id": cid,
                 "grade": grade, "price": price}
                for cid, grades in snap.items() for grade, price in grades.items()]
        for i in range(0, len(rows), 500):
            self.client.table(SNAPSHOT_TABLE).upsert(rows[i:i + 500]).execute()
        return len(rows)

    def save_generated(self, run_id: str, channel: str, items: List[dict]) -> int:
        rows = [{"run_id": run_id, "channel": channel, **it} for it in items]
        for i in range(0, len(rows), 500):
            self.client.table(GENERATED_TABLE).upsert(rows[i:i + 500]).execute()
        return len(rows)

    def load_generated(self, run_id: str, channel: str) -> List[dict]:
        return (self.client.table(GENERATED_TABLE).select("*")
                .eq("run_id", run_id).eq("channel", channel).execute().data or [])


def service_role_key() -> Optional[str]:
    """The Supabase service-role key, under whichever name is set.

    The rest of this repo (and .env) uses SUPABASE_SERVICE_ROLE_KEY; accept that first,
    and the shorter SUPABASE_SERVICE_KEY as a fallback. Reading only the short name was a
    bug — with just the conventional name set, the store silently fell back to local JSON.
    """
    return os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY")


def get_store() -> BaseStore:
    """SupabaseStore when SUPABASE_URL + a service-role key are set, else local JSON."""
    if os.getenv("SUPABASE_URL") and service_role_key():
        return SupabaseStore()
    return LocalJsonStore()
