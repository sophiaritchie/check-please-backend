"""Generate the 3 weekly broker artifacts as CSV and upload them to the Drive review folder.

Artifacts (same names the legacy workbook produced, as .csv):
  * TextSheet-YYYY-WeekNN.csv      — the SMS content (with the week-over-week diff)
  * Data-Delivered-YYYY-WeekNN.csv — per customer x grade: price + Selling Shire
  * Data-Origin-YYYY-WeekNN.csv    — per customer x origin commodity: price + Origin

Brokers review these before anything is sent. This only GENERATES + UPLOADS review files;
it never sends and never writes the send queue.

DRY RUN BY DEFAULT: writes the 3 CSVs to --out-dir and prints; uploads nothing. Pass
--commit to upload to Drive. The Google client is imported lazily, so the dry run works
without googleapiclient installed.

Drive upload runs as the SERVICE ACCOUNT (GOOGLE_SHEETS_CREDENTIALS_PATH file or the
SERVICE_ACCOUNT_JSON env var), not as you — so the target folder must be shared (writer)
with that service account. Needs `google-api-python-client` (in requirements.txt).

Usage:
  python scripts/upload_artifacts.py                                   # dry run -> ./artifacts
  python scripts/upload_artifacts.py --folder-id <id> --commit         # upload to Drive
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pricing import data_sheet          # noqa: E402
from pricing import grain_service as svc  # noqa: E402
from pricing import grain_store         # noqa: E402

# the folder the user named for broker review (override with --folder-id / GRAIN_DRIVE_FOLDER_ID)
DEFAULT_FOLDER_ID = os.getenv("GRAIN_DRIVE_FOLDER_ID", "1KsSZ1SYmqlIyrOcRp6w4FHMHJ9ujS_a2")
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]


def build_artifacts():
    """Return {filename: csv_text} for the 3 artifacts, plus the skipped-customer list."""
    inputs = svc.load_inputs()
    store = grain_store.get_store()
    prev = store.load_prev_snapshot()
    year, week = grain_store.iso_year_week()
    errs: list = []

    texts = svc.build_all(inputs, prev, svc.default_run_date(), errors=errs)
    text_csv = svc.render_text(texts)
    dd_csv = data_sheet.rows_to_csv(data_sheet.build_data_delivered(inputs, errors=errs))
    do_csv = data_sheet.rows_to_csv(data_sheet.build_data_origin(inputs, errors=errs))

    tag = f"{year}-Week{week}"
    return {
        f"TextSheet-{tag}.csv": text_csv,
        f"Data-Delivered-{tag}.csv": dd_csv,
        f"Data-Origin-{tag}.csv": do_csv,
    }, errs


def _credentials():
    from google.oauth2 import service_account   # lazy
    path = os.getenv("GOOGLE_SHEETS_CREDENTIALS_PATH")
    if path and os.path.exists(path):
        return service_account.Credentials.from_service_account_file(path, scopes=DRIVE_SCOPES)
    info = os.getenv("SERVICE_ACCOUNT_JSON")
    if info:
        return service_account.Credentials.from_service_account_info(json.loads(info), scopes=DRIVE_SCOPES)
    raise SystemExit("No service-account creds: set GOOGLE_SHEETS_CREDENTIALS_PATH or SERVICE_ACCOUNT_JSON")


def upload(folder_id, artifacts):
    from googleapiclient.discovery import build        # lazy
    from googleapiclient.http import MediaInMemoryUpload
    drive = build("drive", "v3", credentials=_credentials())
    for name, text in artifacts.items():
        media = MediaInMemoryUpload(text.encode("utf-8"), mimetype="text/csv", resumable=False)
        f = drive.files().create(
            body={"name": name, "parents": [folder_id]}, media_body=media,
            fields="id,webViewLink", supportsAllDrives=True,
        ).execute()
        print(f"  uploaded {name} -> {f.get('webViewLink') or f.get('id')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder-id", default=DEFAULT_FOLDER_ID, help="Drive folder to upload into")
    ap.add_argument("--out-dir", default="artifacts", help="local dir for the CSVs (dry run)")
    ap.add_argument("--commit", action="store_true", help="upload to Drive (default: local only)")
    args = ap.parse_args()

    artifacts, errs = build_artifacts()
    if errs:
        print(f"WARNING: {len(errs)} customers skipped (bad shire/distance/price): "
              + ", ".join(e["customer_id"] for e in errs[:10]) + (" ..." if len(errs) > 10 else ""))

    os.makedirs(args.out_dir, exist_ok=True)
    for name, text in artifacts.items():
        p = os.path.join(args.out_dir, name)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        print(f"wrote {p} ({len(text)} bytes)")

    if not args.commit:
        print(f"\nDRY RUN — nothing uploaded. Re-run with --commit to upload to folder {args.folder_id}.")
        print("(The folder must be shared as writer with the service account.)")
        return

    print(f"\nUploading {len(artifacts)} files to Drive folder {args.folder_id} ...")
    upload(args.folder_id, artifacts)
    print("Done.")


if __name__ == "__main__":
    main()
