"""DelayLens Team — local/dev entry point.

Run:  python run.py     then open http://127.0.0.1:8990
For team use over a network, set host to 0.0.0.0 (or use Docker) and serve behind HTTPS.
"""
import os
import uvicorn

if __name__ == "__main__":
    host = os.environ.get("DELAYLENS_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", os.environ.get("DELAYLENS_PORT", "8990")))
    if host == "127.0.0.1":
        os.environ.setdefault("DELAYLENS_SECURE_COOKIES", "0")  # allow http cookies locally
    uvicorn.run("app.main:app", host=host, port=port)
