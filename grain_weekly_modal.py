"""Run the weekly grain triggers on Modal — no dependency on any one computer.

    modal run grain_weekly_modal.py::dry_run --week 52 [--text-date 23-Dec-26] [--no-upload]
    modal run grain_weekly_modal.py::check   --week 52
    modal run grain_weekly_modal.py::real_run --week 52 --confirm 2026-Week52

Same code as `python grain_weekly.py ...` (see that file). In the cloud the run folder is
temporary, so the Drive folder is the record: last week's TextSheet is read from it and the
real run queues the TextSheet stored there.

Needs Modal secret `grain-weekly` with: SERVICE_ACCOUNT_JSON, SUPABASE_URL,
SUPABASE_SERVICE_ROLE_KEY, COUNTRY_CODE, DIALPAD_FROM_NUMBER, TEST_NUMBER
(optional GRAIN_DRIVE_FOLDER_ID).
"""
import modal

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("pygsheets", "google-auth", "google-api-python-client", "supabase",
                 "python-dotenv", "openpyxl", "pandas")
    .env({"GRAIN_RUNS_DIR": "/tmp/runs"})
    .add_local_python_source("pricing", "pricing_io")
    .add_local_file("grain_weekly.py", remote_path="/root/grain_weekly.py")
    .add_local_file("price_summary.py", remote_path="/root/price_summary.py")
    .add_local_file("scripts/promote_generated.py", remote_path="/root/scripts/promote_generated.py")
)

app = modal.App("grain-weekly")
secrets = [modal.Secret.from_name("grain-weekly")]


def _argv(cmd, week, year, extra=()):
    a = [cmd]
    if week:
        a += ["--week", str(week)]
    if year:
        a += ["--year", str(year)]
    return a + list(extra)


@app.function(image=image, secrets=secrets, timeout=1800)
def dry_run(week: int = 0, year: int = 0, text_date: str = "", upload: bool = True, note: str = ""):
    import grain_weekly
    extra = ((["--text-date", text_date] if text_date else []) + ([] if upload else ["--no-upload"])
             + (["--note", note] if note else []))
    grain_weekly.main(_argv("dry-run", week, year, extra))


@app.function(image=image, secrets=secrets, timeout=900)
def check(week: int = 0, year: int = 0):
    import grain_weekly
    grain_weekly.main(_argv("run", week, year, ["--check"]))


@app.function(image=image, secrets=secrets, timeout=900)
def real_run(week: int = 0, year: int = 0, confirm: str = ""):
    import grain_weekly
    grain_weekly.main(_argv("run", week, year, ["--confirm", confirm]))
