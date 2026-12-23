"""Modal deployment wrapper for the grain pricing API (grain_api.app).

NOT deployed yet — this is the scaffold to `modal deploy grain_modal.py` when ready.
Confirm the secret name and local-source paths against your Modal setup first.

The Modal Secret should carry:
  * SERVICE_ACCOUNT_JSON     — the Google service-account JSON (pricing_io.grain reads it)
  * SUPABASE_URL / SUPABASE_SERVICE_KEY — for the price-snapshot + generated-content store
  * GRAIN_ALLOW_REAL_RUN     — set to "1" only when you want /generate/all/run to persist

The API never sends; delivery stays with the edge functions.
"""
import modal

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("fastapi", "pydantic", "pygsheets", "google-auth", "supabase")
    # ship the pricing engine + API source
    .add_local_python_source("pricing", "pricing_io")
    .add_local_file("grain_api.py", remote_path="/root/grain_api.py")
)

app = modal.App("grain-pricing-api")


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("grain-pricing")],   # confirm this name
    timeout=900,
)
@modal.asgi_app()
def fastapi_app():
    from grain_api import app as web_app
    return web_app
