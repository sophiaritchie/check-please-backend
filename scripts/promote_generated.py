"""Promoter: the one sanctioned bridge from generated grain content to the send queue.

Reads a run's rows from grain_generated (channel='text') and inserts them into the
`messages` table, applying the queue-prep logic that lives in weekly-texts-script.py and is
NOT in the engine (phone normalization, TEST_NUMBER swap, priority 2/1/0, market-taster
send_after + date bump, from_number, sf_id/sf_type). The existing process-queue edge
function then sends from `messages` — this script never calls Dialpad or process-queue.

This replaces step 2 of the legacy weekly flow (running weekly-texts-script.py on a VBA CSV):
instead it sources the already-generated, broker-reviewed content from grain_generated.

SAFETY:
  * DRY RUN BY DEFAULT — prints what it would queue and inserts nothing. --commit to insert.
  * Run this only AFTER the broker review of the 3 Drive artifacts. It queues real customer
    texts; process-queue will send them. It is the step the never-send rule keeps OUT of the
    engine/API, kept here as a separate, human-triggered component.
  * OPT-OUT: the engine renders every customer. Pass --exclude-file (one sf_id or phone per
    line) to drop opted-out / non-text recipients. If you don't, this warns loudly — queuing
    without that filter can text people who opted out.
  * IDEMPOTENCY: re-running for the same run_id re-queues and DOUBLE-TEXTS. Promote a run once.

Usage:
  python scripts/promote_generated.py --run-id 20261214T0300Z
  python scripts/promote_generated.py --run-id 20261214T0300Z --exclude-file optouts.txt --commit
"""
import argparse
import csv
import io
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pricing import grain_store   # noqa: E402

load_dotenv()

DATE_PATTERN = r'\b(\d{1,2}-[A-Za-z]{3}-\d{2})\b'
MELB_TZ = ZoneInfo("Australia/Melbourne")
SEPARATOR_MARK = "------"


# --- helpers copied verbatim from weekly-texts-script.py (kept identical on purpose) ------

def advance_date_in_text(text):
    m = re.search(DATE_PATTERN, text)
    if not m:
        return text
    original = m.group(1)
    try:
        nd = datetime.strptime(original, "%d-%b-%y") + timedelta(days=1)
        return text.replace(original, f"{nd.day}-{nd.strftime('%b-%y')}", 1)
    except ValueError:
        return text


def mt_send_after(text):
    m = re.search(DATE_PATTERN, text)
    if not m:
        return None
    try:
        nd = datetime.strptime(m.group(1), "%d-%b-%y") + timedelta(days=1)
        melb_noon = datetime(nd.year, nd.month, nd.day, 12, 0, 0, tzinfo=MELB_TZ)
        return melb_noon.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def determine_priority(sf_type, text):
    if sf_type.strip().lower() == "contact":
        return 2
    if "market taster" in text.lower():
        return 0
    return 1


def normalize_phone(phone_number):
    """Digits only, drop a leading 0 / 61, add COUNTRY_CODE. None = no usable number:
    "0" (how Farms are stored), blank, all zeros, or nothing left after the prefix."""
    phone_number = re.sub("[^0-9]", "", phone_number or "")
    if not phone_number.strip("0"):          # "", "0", "00", ...
        return None
    if phone_number.startswith("0"):
        phone_number = phone_number[1:]
    if phone_number.startswith("61"):
        phone_number = phone_number[2:]
    if not phone_number:                     # was just "61"
        return None
    return os.getenv("COUNTRY_CODE", "") + phone_number


# --- promoter ----------------------------------------------------------------------------

def parse_block(content):
    """One generated text block (render_text_sheet([ct])) -> (phone, sf_id, sf_type, text)."""
    rows = list(csv.reader(io.StringIO(content)))
    phone = sf_id = sf_type = ""
    text = ""
    for r in rows:
        if not r:
            continue
        if phone == "" and len(r) >= 4:        # header row: [title, phone, sf_id, record_type]
            phone, sf_id, sf_type = r[1], r[2], r[3]
            continue
        if SEPARATOR_MARK in r[0]:
            break
        text += r[0] + "\n"
    if text.startswith("\n"):
        text = text[1:]
    return phone, sf_id, sf_type, text.rstrip("\n")


def to_message(phone, sf_id, sf_type, text):
    normalized = normalize_phone(phone)
    if normalized is None:
        return None, "null phone"
    if normalized == os.getenv("COUNTRY_CODE", "") + "11123123123":
        normalized = os.getenv("TEST_NUMBER", "")
    if text.count("Commodity Market Update") > 1:
        return None, "multiple texts in one block"
    is_mt = sf_type.strip().lower() == "lead" and "market taster" in text.lower()
    if is_mt:
        send_after = mt_send_after(text) or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        text = advance_date_in_text(text)
    else:
        send_after = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "from_number": os.getenv("DIALPAD_FROM_NUMBER", ""),
        "to_numbers": [normalized],
        "text": text,
        "message_status": "queued",
        "sf_id": sf_id.strip(),
        "sf_type": sf_type.strip(),
        "priority": determine_priority(sf_type, text),
        "send_after": send_after,
    }, None


def load_excludes(path):
    if not path:
        return set()
    with open(path, encoding="utf-8") as fh:
        return {line.strip() for line in fh if line.strip()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True, help="run_id from /generate/all/run")
    ap.add_argument("--exclude-file", help="file of sf_ids/phones to skip (opt-outs)")
    ap.add_argument("--commit", action="store_true", help="insert into messages (default: dry run)")
    args = ap.parse_args()

    excludes = load_excludes(args.exclude_file)
    if not excludes:
        print("WARNING: no --exclude-file given. Opted-out / non-text recipients will NOT be "
              "filtered here. Make sure the upstream data already excludes them.")

    store = grain_store.get_store()
    rows = store.load_generated(args.run_id, "text")
    print(f"Loaded {len(rows)} generated rows for run {args.run_id} from {type(store).__name__}.")
    if not rows:
        print("Nothing to promote. (Was the real run executed and persisted to Supabase?)")
        return

    to_insert, skipped = [], []
    for row in rows:
        phone, sf_id, sf_type, text = parse_block(row.get("content", ""))
        if sf_id in excludes or re.sub("[^0-9]", "", phone) in excludes:
            skipped.append((sf_id, "excluded")); continue
        msg, reason = to_message(phone, sf_id, sf_type, text)
        if msg is None:
            skipped.append((sf_id, reason)); continue
        to_insert.append(msg)

    print(f"Would queue {len(to_insert)} messages; skipped {len(skipped)}.")
    for sf_id, reason in skipped[:20]:
        print(f"  skip {sf_id}: {reason}")

    if not args.commit:
        if to_insert:
            s = to_insert[0]
            print("DRY RUN — nothing queued. Re-run with --commit to insert into `messages`.")
            print(f"  example -> to={s['to_numbers']} priority={s['priority']} "
                  f"sf_type={s['sf_type']} send_after={s['send_after']}")
        return

    print("\n!!! Promote a run only ONCE — re-running double-texts customers. !!!")
    from supabase import create_client
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    client.table("messages").insert(to_insert).execute()
    print(f"Queued {len(to_insert)} messages. process-queue will send them.")


if __name__ == "__main__":
    main()
