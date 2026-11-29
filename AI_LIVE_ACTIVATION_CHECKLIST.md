# AI Live Activation Checklist (Step 1 Readiness)

**Generated:** 2026-11-29  
**Repository:** `mk070/Algo-trading` (`d:\web development\saas-projects\Algo-trading`)  
**Branch:** `main` (HEAD `4404bb0`)

---

## 1. Verified Prerequisites

| Area | Status | Details |
|---|---|---|
| Repository & Phase 2.1 Code | `VERIFIED` | All 6 AI agents, `GeminiAdapter`, `QuotaGuard`, `orchestrator.py`, `routes_ai.py`, and frontend `AiResearchCard` integrations present and passing (`34/34` unit tests, `npm run build` exit `0`). |
| Local `.env` Credentials | `VERIFIED` | `GEMINI_API_KEY`, `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `APP_TOKEN`, `ANGELONE_*`, `KITE_*`, `ALPACA_*`, `TELEGRAM_*`, `NVIDIA_API_KEY` present. |
| Gemini `gemini-3.1-flash-lite` | `VERIFIED` | Authenticated `generateContent` with `responseMimeType: application/json` + `responseSchema` returned `HTTP 200` (`serviceTier: standard`, 12 prompt / 20 output tokens). |
| Neon PostgreSQL Backup | `VERIFIED` | Manual snapshot `snap-cool-cake-bd5uhio7` (`pre-mig-011-ai-agents`) created on production branch `br-royal-breeze-bdfqjauu` (`Swing-trading-v2`, PostgreSQL 18). |
| PostgreSQL Migration 011 Rehearsal | `VERIFIED` | Made `011_ai_research_agents.py` idempotent (`insp.has_table` / `_ensure_index`), then rehearsed `upgrade head` → `downgrade 010_lab_paper_connect` → `upgrade head` cleanly on disposable Neon branch `br-red-dawn-bdakjygw` (`rehearsal-mig-011`). All 11 indexes and 3 tables verified via `pg_indexes`. |
| Scheduled News & Scan Jobs | `VERIFIED` | `backend/app/scheduler/jobs.py` runs `job_poll_news_p0` (15 min), `job_poll_news_p1` (30 min), `job_eod_scan_in`, `job_eod_scan_us`. |

---

## 2. Gemini Free-Tier Limits & Terms

- **Model ID:** `gemini-3.1-flash-lite`
- **Token Limits (metadata verified):** `1,048,576` input / `65,536` output.
- **API Free-Tier Policy:** `AI_ZERO_COST_ONLY=True` enforced; no paid billing or Google Search grounding enabled. Public market data and exchange filings only (no credentials, broker data, or confidential user data sent to Gemini).
- **Rate Headers:** Gemini REST API did not return `x-ratelimit-*` headers in the probe response; conservative local caps (`AI_MAX_DAILY_REQUESTS=80`, `AI_MAX_REQUESTS_PER_MINUTE=8`) will be enforced in `QuotaGuard` with atomic DB persistence.

---

## 3. Hosting & Deployment Findings (Blocker Identified for Remote Deploy)

| Component | URL / Target | Current Status | Finding |
|---|---|---|---|
| Frontend (Vercel) | `https://algo-trading-xi-opal.vercel.app` | `HTTP 200` | Live. `vercel.json` rewrites `/api/:path*` → `https://algo-trading-g9j5.onrender.com/api/:path*`. |
| Backend (Render) | `https://algo-trading-g9j5.onrender.com/api/health` | `HTTP 503` (**Service Suspended**) | Render free-tier web service `algo-trading-backend` is currently **suspended** in Render. Also, no Render API key, Vercel CLI, or `gh` CLI is configured locally, and pushing to `origin/main` requires owner authorization / Render reactivation. |
| Local Backend + Neon Prod DB | `http://127.0.0.1:8000` + Neon `br-royal-breeze-bdfqjauu` | `READY` | Local backend and production Neon PostgreSQL 18 are directly accessible and ready for Step 2 activation, DB migration, and live end-to-end verification. |

---

## 4. Step 1 Conclusion

All local, provider, and database prerequisites for **Step 2** are satisfied. We will proceed immediately with **Step 2**:
1. Enable all six AI agents and safe conservative limits in `.env`.
2. Connect scheduled material-news & shortlisted-stock AI research to `backend/app/scheduler/jobs.py` (prioritized, cached, non-blocking).
3. Apply `011_ai_research_agents` to production Neon PostgreSQL (`br-royal-breeze-bdfqjauu`).
4. Run live end-to-end verification against real public `NewsEvent`, `FundamentalSnapshot`, `Scan`, and `Signal` records on the local FastAPI backend + production Neon DB + frontend build.
5. Document the exact Render reactivation / Vercel redeploy action required from the owner for remote cloud hosting.
