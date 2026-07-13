# Deploying DelayLens Team Edition

The app is a single FastAPI service with a SQLite database in `./data`. Any host that
runs Python or Docker works. Three easy paths below — all give you an HTTPS URL you can
share with your team.

> After deployment, the **first person to register becomes admin** and gets a
> **team invite code** (shown in Settings). Colleagues need this code to create accounts.

---

## Option A — Render.com one-click (easiest)

This repo contains `render.yaml`, so once the code is in a GitHub repo the deploy is a
single click:

1. Put this folder in a GitHub repo (public or private).
2. Open:  `https://render.com/deploy?repo=<your-repo-URL>`
   e.g. `https://render.com/deploy?repo=https://github.com/yourname/delaylens-team`
3. Sign in to Render → click **Apply**. Done — you get `https://delaylens-team.onrender.com`
   to share with the team. The persistent disk is configured automatically.

### Option A (manual) — Render.com (~10 minutes)

1. Push the `delaylens-team` folder to a GitHub repo (private is fine).
2. On https://render.com → **New → Web Service** → connect the repo.
3. Settings:
   - Runtime: **Docker** (it detects the Dockerfile automatically)
   - Instance type: Starter is fine for testing
4. Add a **Persistent Disk** (Settings → Disks): mount path `/app/data`, 1 GB+.
   Without this the database resets on every deploy.
5. Deploy. Render gives you `https://your-app.onrender.com` — share it with the team.

## Option B — Railway.app / Fly.io (similar)

- **Railway**: New Project → Deploy from GitHub → add a Volume mounted at `/app/data`.
- **Fly.io**: `fly launch` in the folder, `fly volumes create data`, mount at `/app/data`
  in `fly.toml`, `fly deploy`.

## Option C — Your own server / AWS EC2 (full control)

```bash
# on Ubuntu server
git clone <your repo> && cd delaylens-team
docker compose up -d --build
```

Then put it behind HTTPS (required for secure cookies) with Caddy — two lines:

```bash
sudo apt install caddy
# /etc/caddy/Caddyfile:
#   delaylens.yourfirm.com {
#       reverse_proxy localhost:8990
#   }
sudo systemctl reload caddy
```

Point a DNS record at the server and Caddy issues the TLS certificate automatically.

To let the team import from a shared network drive, mount it into the container
(see the commented volume line in `docker-compose.yml`) and use
**Documents → Import → Server folder** with the container path (admin only).

---

## Plain-HTTP testing (no TLS)

If you're testing over plain http (e.g. an internal IP), set the environment variable
`DELAYLENS_SECURE_COOKIES=0` or sign-in cookies will be rejected by the browser.

## Data & privacy notes

- All state lives in `/app/data` (SQLite DB + uploaded files + extracted text). Back it up.
- Each user stores their **own** Claude/Gemini API key; keys are kept server-side in the
  DB and masked in the UI. S3 credentials used for imports are not stored.
- Document text is sent only to the AI provider the analyst selects for that run.
- This build is designed for **team testing**. Before offering it to external clients,
  add your firm's SSO, audit logging, and a hardened database (Postgres) as needed.
