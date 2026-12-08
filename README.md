# 🔎 Lost & Found Detective

**An AI-powered, multi-agent Lost & Found platform for campuses and events.**
It connects lost-item reports with found-item submissions by analysing **photos, descriptions, timestamps and locations**, verifies ownership with **private questions only the real owner can answer**, notifies both sides, and coordinates a **code-confirmed hand-over**, with a full audit trail of every agent decision.

> PS 01 · Campus Life | Automation | Image Intelligence | Multi-Agent Collaboration

---

## ✨ What it does (mapped to the problem statement)

| Problem statement asks for… | How the platform delivers it |
|---|---|
| Analyse **images** | `VisionAgent` sanitises every upload, computes a perceptual hash (dHash), a 64-bin colour histogram and the dominant colour names. With a Claude API key it also captions the photo and infers the category. |
| Analyse **descriptions** | `IntakeAgent` infers category & colours; `MatchingAgent` compares descriptions with TF-IDF cosine + character-trigram similarity (handles typos, synonyms such as *mobile → phone*). |
| Analyse **timestamps** | Found-before-lost is treated as impossible (with 6 h slack for fuzzy memory); similarity decays with the time gap. |
| Analyse **locations** | A campus map with coordinates. Similarity decays with walking distance, so "Library" vs. "Admin Building" scores higher than "Library" vs. "Hostels". |
| **Autonomously identify matches** | Every new report triggers matching in both directions (lost→found and found→lost). There is no manual search step. |
| **Verify ownership through questions** | Finders record *private* details that are never shown publicly. `VerificationAgent` turns them into questions that don't reveal the answer, grades the claimant's answers (fuzzy for words, exact for numbers), and allows at most 3 attempts. |
| **Notify users** | `NotificationAgent` alerts the owner and the finder at each stage: match, verification result, hand-over and return. |
| **Facilitate recovery (agentic workflow)** | `RecoveryCoordinator` runs the lifecycle: match → claim → verify → one-time pickup code → finder confirms → case closed, and competing matches are dismissed automatically. |
| **Explainability** | Each match shows a per-signal score breakdown, plain-English reasons and an **agent activity timeline**. Admins get a live **Agent Console**. |

---

## 🧠 Multi-agent architecture

```
                         ┌────────────────────────── RecoveryCoordinator ──────────────────────────┐
 new report ──▶ VisionAgent ──▶ IntakeAgent ──▶ MatchingAgent ──▶ NotificationAgent
 (photo + text)  sanitise,       category,       SQL pre-filter      "possible match"
                 fingerprint,    colours,        + 5-signal score    to owner & finder
                 (Claude caption) tokens         + explanations
                                                       │
 owner: "this is mine" ──▶ VerificationAgent ──▶ pass ──▶ pickup code ──▶ NotificationAgent
                           questions from the          (HMAC-hashed)
                           finder's private notes  └ fail ×3 ──▶ rejected
 finder enters code ──▶ Coordinator: returned, competing matches dismissed ──▶ NotificationAgent
                         └─────────── every step written to the agent_events audit trail ───────────┘
```

| Agent | Single responsibility | File |
|---|---|---|
| VisionAgent | Image validation, EXIF stripping, perceptual hash, colour histogram, dominant colours, optional Claude caption | `app/agents/vision.py` |
| IntakeAgent | Normalise a report: category, colours, tokens, UTC timestamps | `app/agents/intake.py` |
| MatchingAgent | Candidate retrieval + weighted multi-signal scoring + explanations | `app/agents/matching.py` |
| VerificationAgent | Ownership questions, answer grading, attempt limits | `app/agents/verification.py` |
| NotificationAgent | Privacy-aware notifications to each party | `app/agents/notification.py` |
| RecoveryCoordinator | Orchestrates the agents and owns the workflow state machine | `app/agents/coordinator.py` |

The agents never call each other. The coordinator sequences them, so each one can be unit-tested on its own.

### Match score

```
score = Σ wᵢ·signalᵢ / Σ wᵢ      (over the signals that are present)
weights: text 0.30 · image 0.20 · category 0.20 · location 0.15 · time 0.15
```
* When a signal is missing (e.g. no photo), it is **dropped and the weights are renormalised** instead of being counted as zero.
* Hard contradictions (an unrelated category, or found before lost) multiply the score by 0.3.
* Shared colours raise the text signal.
* Matches at or above `MATCH_THRESHOLD` (default 0.50) are saved. At or above `HIGH_CONFIDENCE` (0.75) the notification says "Strong match".

### AI: works offline, better with Claude
Everything runs **locally with no API key**, using Pillow, NumPy and the standard library, so a demo never depends on network access. If `ANTHROPIC_API_KEY` is set, the agents also use Claude (`claude-opus-5-5`, structured JSON outputs):
* **Vision:** category, colours and a factual caption from the photo. The prompt tells it never to transcribe names or ID numbers.
* **Verification:** better-phrased questions, and semantic grading of answers. Answers are wrapped as untrusted data to resist prompt injection.

If a Claude call fails or is declined, the agent falls back to the local logic, so the workflow never breaks.

---

## 🔐 Security & privacy

| Threat | Mitigation |
|---|---|
| Account takeover | PBKDF2-SHA256 (600k iterations, per-user salt) · constant-time comparisons · rate-limited login · identical errors and timing for unknown emails (no user enumeration) |
| Session theft / XSS | HMAC-signed, expiring tokens in an **HttpOnly, SameSite=Strict** cookie · strict **CSP** (`script-src 'self'`, no inline) · the front-end only uses `textContent` (never `innerHTML`) |
| CSRF | SameSite=Strict plus a required `X-Requested-With` header on every mutating API call |
| SQL injection | Every query uses bound parameters (`app/db.py`) |
| Malicious uploads | Size cap · magic-byte verification · decompression-bomb guard · **re-encoded to JPEG** (kills polyglots) · random file names · `nosniff` |
| Location leakage via photos | EXIF/GPS metadata is stripped from every image |
| False ownership claims | Questions come from the finder's private notes, which are never sent to any client · 3 attempts max · identical questions on retry · rate limited |
| Hand-over fraud | One-time 6-digit code shown only to the verified owner · stored as an HMAC · only the finder can redeem it · brute-force rate limited · the audit trail logs *that* a notification was sent, never its content |
| Data over-exposure | Response serialisers are **allow-lists** (`app/schemas.py`) · lost reports are private to their owner · outsiders get `404`, not `403` |
| Clickjacking etc. | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on the API |

## ⚡ Efficiency
* **Features are computed once at intake** (hash, histogram, tokens). Matching is then cheap vector arithmetic, with no image re-processing.
* **An index-backed SQL pre-filter** (`kind, status, category, occurred_at`) narrows candidates to compatible categories inside a ±30-day window before any scoring. The cost scales with *plausible* candidates, not the whole database.
* IDF is built only over the candidate pool. Images are downscaled to 64×64 for fingerprinting and capped at 1024 px for storage.
* CPU-bound image work runs in FastAPI's worker pool, not on the event loop. SQLite runs in WAL mode.

## ♿ Accessibility
Semantic landmarks · skip link · every input has a `<label>` with `aria-describedby` hints · `aria-invalid` on validation errors with focus moved to the first problem · `aria-live` announcements on navigation and results · accessible `<meter>` elements for the score breakdown · alt text on photos · 44 px touch targets · visible focus ring · WCAG AA contrast in **light and dark mode** · `prefers-reduced-motion` respected · fully keyboard-operable · responsive down to mobile.

## ✅ Testing
```bash
python -m pytest -q          # 47 tests
```
* `tests/test_features.py`: text/image/domain functions (tokeniser, classifier, TF-IDF, dHash, EXIF re-encode, distance decay).
* `tests/test_agents.py`: scoring decisions (true match high, unrelated low, found-before-lost penalised) and verification (questions don't leak answers, owner passes, guesser fails).
* `tests/test_security.py`: hashing, token tampering and expiry, rate limiting, CSP/headers, CSRF, cookie flags, enumeration resistance.
* `tests/test_workflow.py`: the full end-to-end recovery flow over HTTP, plus authorisation boundaries, upload validation, attempt limits and pickup-code secrecy.

---

## 🚀 Run it

Requires Python 3.11+.

```bash
pip install -r requirements.txt
cp .env.example .env              # then set SECRET_KEY (optional for a quick demo)
python -m scripts.seed_demo       # optional: demo users + reports that match live
python -m uvicorn app.main:app --reload
```
Open **http://localhost:8000**. The API docs are at `/api/docs`.

**Demo accounts** (created by the seed script, password `Demo@1234`):
| Email | Role | Try this |
|---|---|---|
| `aarav@campus.edu` | member | Has 2 lost reports with AI matches → open one → *Yes, this is mine* → answer questions |
| `meera@campus.edu` | member | Finder of the backpack → after Aarav verifies, enter his pickup code |
| `kabir@campus.edu` | member | Finder of the phone, owner of a still-unmatched wallet |
| `desk@campus.edu` | admin | **Agent Console**: live audit trail of every autonomous decision |

*Backpack answers:* "a physics notebook" / "cat sticker on the front pocket". *Phone answers:* "golden retriever" / "crack in the top right corner".

Optional AI upgrade: `pip install anthropic` and set `ANTHROPIC_API_KEY` (or run `ant auth login`).

## ☁️ Deploy

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Likhithagandham/LOST-FOUND)

`render.yaml` sets up a free web service: it generates a random `SECRET_KEY`, uses secure cookies, has a health check, and seeds the demo accounts on startup. A `Dockerfile` is also included (it runs as a non-root user) for Railway, Fly.io, Cloud Run and similar hosts.

> On Render's free plan the disk is temporary. Reports made by users are cleared when the service restarts or redeploys, and the demo data is seeded again. For lasting data, add a persistent disk and point `DATABASE_PATH` and `UPLOAD_DIR` at it.

## 🗂 Project structure
```
app/
  agents/        vision · intake · matching · verification · notification · coordinator · llm
  features/      text.py (NLP) · image.py (image intelligence)
  config.py      all settings from env
  db.py          SQLite schema + repository (parameterised SQL only)
  domain.py      categories, colours, campus map, status enums
  schemas.py     validation + allow-list serialisers
  security.py    hashing, tokens, rate limiting
  main.py        FastAPI routes, middleware, static hosting
static/          accessible vanilla-JS SPA (index.html, app.js, styles.css)
scripts/         seed_demo.py
tests/           47 pytest tests
```

## 🛣 Roadmap
Email/SMS/push delivery adapters for `NotificationAgent` · CLIP embeddings with a vector index for large deployments · campus SSO · QR-code hand-over · multilingual reports.
