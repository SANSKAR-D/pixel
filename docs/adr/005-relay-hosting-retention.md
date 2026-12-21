# ADR-005: Relay Hosting Choice and Data Retention Policy

- **Status:** Accepted
- **Date:** 2026-12-21

## Context

Phase 6A requires an always-accessible HTTPS/WSS relay server (`relay/`) so the phone web app can reach the laptop (`127.0.0.1` only) without opening inbound ports on the user's home network. The deployment must cost **$0/month** with zero credit card requirement, provide automatic TLS, and preserve paired device credentials and queued jobs across container restarts.

## Decision

1. **Hosting (`Render Free Web Service`):** Deploy `relay/Dockerfile` on Render's free web tier (`relay/render.yaml`), which provides automatic TLS/WSS on `*.onrender.com` and requires no credit card.
   - Because Render's free tier spins down after ~15 minutes of inactivity, the laptop relay client (`6B`) handles automatic reconnect with exponential backoff, and the phone resumes missed events via `last_event_id`.
2. **Database (`Neon Free Postgres` for cloud, `SQLite` for local dev/tests):** Render's free container filesystem is ephemeral, so cloud deployments use Neon free Postgres (`RELAY_DB_URL`), while local development and tests use SQLite (`sqlite:///...`).
   - Cloud deployments set `RELAY_SWEEP_INTERVAL_SECONDS=300` (5 min) or higher so background TTL sweeps do not exhaust Neon free compute hours.
3. **Data Retention Policy (Broker-Only, Minimal Retention):**
   - **Pairing codes:** 5 minutes (`RELAY_PAIR_TTL_SECONDS=300`), single-use, purged on expiry.
   - **Jobs:** 24 hours (`RELAY_JOB_TTL_SECONDS=86400`), transitioned to `expired` by `sweep_expired()`.
   - **Media blobs (photos/audio):** 1 hour (`RELAY_BLOB_TTL_SECONDS=3600`), **deleted immediately from disk and DB** upon `POST /blob/{blob_id}/ack` from the laptop, or upon TTL expiry. Max size capped at `20 MB`.
   - **Logging & Auth:** No message/photo payload content in relay logs; per-device keys stored as SHA-256 hashes; short-lived HS256 JWTs (`3600 s`) + immediate revocation via `POST /devices/{device_id}/revoke`.

## Alternatives Considered

- **Oracle Cloud Always Free VM + SQLite:** True 24/7 uptime without cold starts, but requires credit/debit card verification.
- **Hostinger KVM VPS / Hugging Face Docker SDK:** Paid plans (~$4–$10/month or $9/month HF PRO); out of scope for $0 budget.

## Consequences

- First request after >15 min idle on Render incurs a ~30–50 s cold start while the container wakes.
- `relay/db.py` supports both SQLite and Postgres (`psycopg[binary]>=3.2.0` in `relay/requirements.txt`) so the same code runs locally and on Neon.

## Revisit When

Cold-start latency becomes disruptive for daily phone use or if upgrading to an always-on VPS.
