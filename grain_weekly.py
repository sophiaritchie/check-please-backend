"""Weekly grain run — the replacement for the Excel/VBA workbook. Two triggers:

  python grain_weekly.py dry-run [--week 52]
      Load the live sheets, build every customer's text + the two broker data sheets, and
      put the 3 files in the weekly Drive folder (and ./runs/<tag>/):
          TextSheet-YYYY-WeekNN.csv, Data-Delivered-YYYY-WeekNN.csv, Data-Origin-YYYY-WeekNN.csv
      Queues NOTHING, sends NOTHING. Safe to re-run: same-named files are replaced.

  python grain_weekly.py run --week 52 --confirm 2026-Week52
      The real run. Queues the EXACT TextSheet the dry run produced (read back from the
      Drive folder, so it's what brokers reviewed — no regeneration, prices can't drift)
      into Supabase `messages`; the existing process-queue edge function sends them.
      Same queue logic as weekly-texts-script.py. Refuses to run twice for a week.
      Add --check to see what it would queue without inserting anything.

Week-over-week " / +N" diff: last week's prices are read from last week's TextSheet (the
Drive folder, ./runs, or the legacy VBA export in ~/Documents/Grains/Text Messages), exactly
like the VBA compared against the previous sheet. No database tables needed.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    from dotenv import load_dotenv
    load_dotenv(HERE / ".env")
    # the Google service-account path lives in the sibling scripts repo's .env
    load_dotenv(HERE.parent / "check-please-python-scripts" / ".env", override=False)
except ImportError:  # Modal image may not have dotenv; env comes from the Secret there
    pass

DRIVE_FOLDER_ID = os.getenv("GRAIN_DRIVE_FOLDER_ID", "1KsSZ1SYmqlIyrOcRp6w4FHMHJ9ujS_a2")
LEGACY_TEXT_DIR = Path(os.getenv("GRAIN_LEGACY_TEXT_DIR",
                                 Path.home() / "Documents" / "Grains" / "Text Messages"))
RUNS_DIR = Path(os.getenv("GRAIN_RUNS_DIR", HERE / "runs"))
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]
MELB = ZoneInfo("Australia/Melbourne")

HEADER_TITLE = "Commodity Market Update"
SEPARATOR_MARK = "------"
_PRICE = re.compile(r"^\$(\d+)")


# --- week naming -----------------------------------------------------------------------

def melb_today() -> date:
    return datetime.now(MELB).date()


def week_tag(year: int, week: int) -> str:
    return f"{year}-Week{week}"          # matches the VBA: TextSheet-2026-Week51


def resolve_week(args) -> tuple[int, int]:
    y, w, _ = melb_today().isocalendar()
    return (args.year or y), (args.week or w)


def prev_week(year: int, week: int) -> tuple[int, int]:
    if week > 1:
        return year, week - 1
    return year - 1, date(year - 1, 12, 28).isocalendar()[1]


def week_folder_name(year: int, week: int) -> str:
    return f"Week {week} {year}"          # Drive subfolder per week, e.g. "Week 52 2026"


def names(tag: str) -> dict:
    return {"text": f"TextSheet-{tag}.csv",
            "delivered": f"Data-Delivered-{tag}.csv",
            "origin": f"Data-Origin-{tag}.csv",
            "sent": f"SENT-{tag}.txt"}


# --- Google Drive (service account) ----------------------------------------------------

def _creds():
    import json
    from google.oauth2 import service_account
    path = os.getenv("GOOGLE_SHEETS_CREDENTIALS_PATH")
    if path and os.path.exists(path):
        return service_account.Credentials.from_service_account_file(path, scopes=DRIVE_SCOPES)
    info = os.getenv("SERVICE_ACCOUNT_JSON")
    if info:
        return service_account.Credentials.from_service_account_info(json.loads(info), scopes=DRIVE_SCOPES)
    raise SystemExit("No service-account creds: set GOOGLE_SHEETS_CREDENTIALS_PATH or SERVICE_ACCOUNT_JSON")


class Drive:
    def __init__(self, folder_id: str):
        from googleapiclient.discovery import build
        self.creds = _creds()
        self.svc = build("drive", "v3", credentials=self.creds, cache_discovery=False)
        self.folder_id = folder_id
        self.root_id = folder_id

    def week_folder(self, year: int, week: int, create: bool = False):
        """Id of the "Week N YYYY" subfolder of the root folder (created if asked), else None."""
        name = week_folder_name(year, week)
        for nm in (name, f"Week {week}"):         # older folders: "Week 51" (no year)
            f = self.find(nm, parent=self.root_id, folder=True)
            if f:
                return f["id"]
        if not create:
            return None
        return self.svc.files().create(
            body={"name": name, "parents": [self.root_id],
                  "mimeType": "application/vnd.google-apps.folder"},
            fields="id", supportsAllDrives=True).execute()["id"]

    def use_week(self, year: int, week: int, create: bool = False) -> bool:
        """Point find/put/get_text at that week's subfolder. False if it doesn't exist."""
        wid = self.week_folder(year, week, create)
        if wid:
            self.folder_id = wid
        return bool(wid)

    def check_folder(self):
        from googleapiclient.errors import HttpError
        try:
            f = self.svc.files().get(fileId=self.folder_id, fields="id,name,capabilities(canAddChildren)",
                                     supportsAllDrives=True).execute()
        except HttpError as e:
            raise SystemExit(
                f"\nCan't open Drive folder {self.folder_id} as the service account "
                f"{self.creds.service_account_email}.\nShare the folder with that address as "
                f"Editor (or add it to the shared drive as Content manager), then re-run.\n({e.status_code})")
        if not f.get("capabilities", {}).get("canAddChildren"):
            raise SystemExit(f"Service account can see '{f['name']}' but can't add files — make it Editor.")
        return f["name"]

    def find(self, name: str, parent: str | None = None, folder: bool = False):
        q = f"'{parent or self.folder_id}' in parents and name = '{name}' and trashed = false"
        if folder:
            q += " and mimeType = 'application/vnd.google-apps.folder'"
        r = self.svc.files().list(q=q, fields="files(id,name,mimeType,webViewLink)", supportsAllDrives=True,
                                  includeItemsFromAllDrives=True).execute()
        files = r.get("files", [])
        return files[0] if files else None

    def put(self, name: str, text: str, mime: str = "text/csv") -> str:
        from googleapiclient.http import MediaInMemoryUpload
        media = MediaInMemoryUpload(text.encode("utf-8"), mimetype=mime, resumable=False)
        existing = self.find(name)
        if existing:
            f = self.svc.files().update(fileId=existing["id"], media_body=media,
                                        fields="id,webViewLink", supportsAllDrives=True).execute()
        else:
            f = self.svc.files().create(body={"name": name, "parents": [self.folder_id]},
                                        media_body=media, fields="id,webViewLink",
                                        supportsAllDrives=True).execute()
        return f.get("webViewLink") or f["id"]

    def get_text(self, name: str, parent: str | None = None):
        f = self.find(name, parent=parent)
        if not f:
            return None
        if f.get("mimeType") == "application/vnd.google-apps.spreadsheet":   # legacy weeks
            data = self.svc.files().export_media(fileId=f["id"], mimeType="text/csv").execute()
        else:
            data = self.svc.files().get_media(fileId=f["id"], supportsAllDrives=True).execute()
        return data.decode("utf-8-sig")


# --- last week's prices (for the / +N diff) ----------------------------------------------

def parse_text_sheet(rows) -> dict:
    """{sf_id -> {grade: price}} from text-sheet rows (same rule as scripts/seed_snapshot.py)."""
    rows = [list(r) for r in rows]
    out, sf_id = {}, None
    for i, r in enumerate(rows):
        c0 = (r[0] if r else "") or ""
        c0 = str(c0)
        if c0 == HEADER_TITLE:
            sf_id = (str(r[2]) if len(r) > 2 and r[2] is not None else "").strip()
            continue
        if not sf_id or SEPARATOR_MARK in c0:
            continue
        nxt = rows[i + 1][0] if i + 1 < len(rows) and rows[i + 1] else ""
        m = _PRICE.match(str(nxt or "").strip())
        if m and c0.strip():
            out.setdefault(sf_id, {})[c0.strip()] = int(m.group(1))
    return out


def _xlsx_rows(path: Path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    return [["" if v is None else v for v in row] for row in ws.iter_rows(values_only=True)]


def load_prev_prices(prev_yw: tuple, drive, explicit: str | None):
    """Find last week's TextSheet. Returns ({sf_id: {grade: price}}, source) or ({}, None)."""
    prev_tag = week_tag(*prev_yw)
    name = f"TextSheet-{prev_tag}"
    if explicit:
        p = Path(explicit)
        rows = _xlsx_rows(p) if p.suffix.lower() == ".xlsx" else list(csv.reader(open(p, newline="", encoding="utf-8-sig")))
        return parse_text_sheet(rows), str(p)
    if drive is not None:
        pid = drive.week_folder(*prev_yw)
        txt = None
        for parent in ([pid] if pid else []) + [drive.root_id]:
            for fn in (f"{name}.csv", name):        # ours (.csv) or a legacy Google Sheet
                txt = txt or drive.get_text(fn, parent=parent)
        if txt:
            return parse_text_sheet(csv.reader(io.StringIO(txt))), f"Drive:{name}.csv"
    local = RUNS_DIR / prev_tag / f"{name}.csv"
    if local.exists():
        return parse_text_sheet(csv.reader(open(local, newline="", encoding="utf-8-sig"))), str(local)
    for ext in (".csv", ".xlsx"):
        p = LEGACY_TEXT_DIR / f"{name}{ext}"
        if p.exists():
            rows = _xlsx_rows(p) if ext == ".xlsx" else list(csv.reader(open(p, newline="", encoding="utf-8-sig")))
            return parse_text_sheet(rows), str(p)
    return {}, None


# --- dry run -----------------------------------------------------------------------------

def dry_run(args):
    from pricing import data_sheet
    from pricing import grain_service as svc

    year, week = resolve_week(args)
    tag = week_tag(year, week)
    prev_tag = week_tag(*prev_week(year, week))
    n = names(tag)
    print(f"== Grain DRY RUN {tag} — builds files only, queues/sends nothing ==")

    drive = Drive(args.folder_id)           # always read Drive (last week's prices)
    root_name = drive.check_folder()
    drive.use_week(year, week, create=not args.no_upload)
    print(f"Drive folder: {root_name} / {week_folder_name(year, week)}")
    if drive.find(n["sent"]):
        print(f"NOTE: {n['sent']} exists — {tag} was already sent. Re-generating review files anyway.")

    print("Loading live sheets ...")
    inputs = svc.load_inputs()
    print(f"  {len(inputs.customers)} customers")

    prev_by_sf, src = load_prev_prices(prev_week(year, week), drive, args.prev_textsheet)
    sf_to_cid = {c.sf_id: c.customer_id for c in inputs.customers}
    prev = {sf_to_cid[s]: g for s, g in prev_by_sf.items() if s in sf_to_cid}
    if src:
        print(f"  last week's prices: {len(prev)} customers from {src}")
    else:
        print(f"  WARNING: no TextSheet-{prev_tag} found — texts will show bare $N with no / +N diff.")

    errs: list = []
    run_date = args.text_date or svc.default_run_date(melb_today())
    texts = svc.build_all(inputs, prev, run_date, errors=errs)
    files = {
        n["text"]: svc.render_text(texts, args.note or None),
        n["delivered"]: data_sheet.rows_to_csv(data_sheet.build_data_delivered(inputs, errors=errs)),
        n["origin"]: data_sheet.rows_to_csv(data_sheet.build_data_origin(inputs, errors=errs)),
    }

    out = RUNS_DIR / tag
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="")

    # summary for the brokers / you
    lines = sum(1 for ct in texts for g in ct.groups for s in g.subs for l in s.lines)
    poa = sum(1 for ct in texts for g in ct.groups for s in g.subs for l in s.lines if l.price is None)
    tasters = sum(1 for ct in texts if ct.taster)
    if args.note:
        print(f"Special note added to every text: {args.note}")
    print(f"\nBuilt {len(texts)} texts ({tasters} market tasters), {lines} price lines, {poa} POA, date {run_date}")
    if errs:
        seen = {}
        for e in errs:
            seen.setdefault(e["customer_id"], e)
        print(f"SKIPPED {len(seen)} customers (fix in the CRM/sheets and re-run dry-run):")
        for e in list(seen.values())[:25]:
            print(f"  - {e['customer_id']} {e.get('name','')}: {e['error']}")
    print(f"Saved locally: {out}")

    from price_summary import print_summary
    print_summary(files[n["text"]], f"{tag} dry run")

    if args.no_upload:
        print("\n--no-upload: nothing put in Drive.")
        return
    print("\nUploading to Drive ...")
    for name, text in files.items():
        print(f"  {name}: {drive.put(name, text)}")
    print(f"\nDone. Brokers check the 3 files, then: python grain_weekly.py run --week {week} --confirm {tag}")


# --- real run ----------------------------------------------------------------------------

def blocks_to_messages(csv_text: str):
    """The TextSheet -> `messages` rows. Line-for-line the loop in weekly-texts-script.py."""
    sys.path.insert(0, str(HERE / "scripts"))
    from promote_generated import to_message
    msgs, errors = [], []
    text, phone, sf_id, sf_type = "", "", "", ""
    for row in csv.reader(io.StringIO(csv_text)):
        if not row:
            row = [""]
        if phone == "" and len(row) >= 4:
            phone, sf_id, sf_type = row[1], row[2], row[3]
        if SEPARATOR_MARK not in row[0]:
            text += row[0] + "\n"
            continue
        if text and text[0] == "\n":
            text = text[1:len(text) - 1]
        msg, reason = to_message(phone, sf_id, sf_type, text)
        if msg is None:
            errors.append(f"{sf_id or phone}: {reason}")
        else:
            msgs.append(msg)
        text, phone, sf_id, sf_type = "", "", "", ""
    if text.strip():
        errors.append("trailing block with no separator ignored")
    return msgs, errors


def real_run(args):
    year, week = resolve_week(args)
    tag = week_tag(year, week)
    n = names(tag)
    live = not args.check
    print(f"== Grain {'REAL RUN' if live else 'CHECK (no insert)'} {tag} ==")
    if live and args.confirm != tag:
        raise SystemExit(f"Refusing: pass --confirm {tag} to queue real texts for {tag}.")

    drive = None
    if args.textsheet:
        with open(args.textsheet, encoding="utf-8-sig", newline="") as fh:   # keep \r\n in addresses
            csv_text = fh.read()
        src = args.textsheet
    else:
        drive = Drive(args.folder_id)
        drive.check_folder()
        if not drive.use_week(year, week):
            raise SystemExit(f"No '{week_folder_name(year, week)}' folder in Drive — run dry-run first.")
        csv_text = drive.get_text(n["text"])
        src = f"Drive:{n['text']}"
        if csv_text is None:
            raise SystemExit(f"{n['text']} isn't in the Drive folder — run dry-run first.")
        if drive.find(n["sent"]) and live and not args.force:
            raise SystemExit(f"{n['sent']} is in the Drive folder: {tag} was already queued. "
                             "Not queuing again (would double-text).")

    msgs, errors = blocks_to_messages(csv_text)
    p = {k: sum(1 for m in msgs if m["priority"] == k) for k in (2, 1, 0)}
    print(f"From {src}: {len(msgs)} texts to queue (contacts {p[2]}, leads {p[1]}, market tasters {p[0]} "
          f"-> tasters go tomorrow 12pm Melbourne)")
    for e in errors[:20]:
        print(f"  skipped {e}")

    from price_summary import print_summary
    print_summary(csv_text, f"{tag} {'real run' if live else 'check'}")

    from supabase import create_client
    sb = create_client(os.environ["SUPABASE_URL"],
                       os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_SERVICE_KEY"])

    # second guard (works even without Drive): a big grain batch already queued in the last 3 days?
    since = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = (sb.table("messages").select("id", count="exact")
              .ilike("text", f"%{HEADER_TITLE}%").gte("created_date", since).limit(1).execute().count or 0)
    print(f"Grain texts already in `messages` from the last 3 days: {recent}")

    if not live:
        if msgs:
            m = msgs[0]
            print(f"CHECK only — nothing inserted. e.g. to={m['to_numbers']} priority={m['priority']} "
                  f"send_after={m['send_after']}\n{m['text'][:300]}")
        return
    if recent > 50 and not args.force:
        raise SystemExit("Looks like this week's grain texts are already queued. Not queuing again. "
                         "(--force overrides, only if you're sure.)")

    for i in range(0, len(msgs), 500):
        sb.table("messages").insert(msgs[i:i + 500]).execute()
    print(f"QUEUED {len(msgs)} texts in `messages`. process-queue will send them.")
    stamp = f"{tag} queued {len(msgs)} texts at {datetime.now(MELB):%Y-%m-%d %H:%M} Melbourne\n"
    if drive is None:
        try:
            drive = Drive(args.folder_id)
            drive.use_week(year, week, create=True)
        except SystemExit:
            drive = None
    if drive is not None:
        drive.put(n["sent"], stamp, mime="text/plain")
    (RUNS_DIR / tag).mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / tag / n["sent"]).write_text(stamp)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("dry-run", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--week", type=int, help="ISO week (default: this week, Melbourne time)")
        sp.add_argument("--year", type=int, help="ISO year (default: this year)")
        sp.add_argument("--folder-id", default=DRIVE_FOLDER_ID, help="weekly Drive folder")
    d = sub.choices["dry-run"]
    d.add_argument("--no-upload", action="store_true", help="write ./runs only, skip Drive")
    d.add_argument("--text-date", help="date printed in the texts, e.g. 23-Dec-26 (default today). "
                   "Set it to the SEND day if you dry-run earlier: tasters go the day after it")
    d.add_argument("--note", help="one-off line added above the opt-out in every text, "
                   "e.g. a Christmas message (no commas)")
    d.add_argument("--prev-textsheet", help="last week's TextSheet (.csv/.xlsx) if not auto-found")
    r = sub.choices["run"]
    r.add_argument("--confirm", help="must equal the week tag, e.g. 2026-Week52")
    r.add_argument("--check", action="store_true", help="show what would be queued; insert nothing")
    r.add_argument("--textsheet", help="queue this local TextSheet CSV instead of the Drive one")
    r.add_argument("--force", action="store_true", help="skip the already-sent guards")
    args = ap.parse_args(argv)
    (dry_run if args.cmd == "dry-run" else real_run)(args)


if __name__ == "__main__":
    main()
