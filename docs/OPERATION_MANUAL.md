# SwapCycle Operation Manual

> Deployment, configuration, monitoring, sample-data, and maintenance guide for **SwapCycle** administrators, supervisors, and FYP 2 moderators.

---

## 1. Architecture & Components

| Component | Path | Technology |
|---|---|---|
| Mobile / Web Client | `swapcycle_ui/` | Flutter (Material 3), Firebase Auth, Cloud Firestore, `flutter_map` |
| Backend Engine | Root `*.py` (mirrored to `functions/`) | Python, NetworkX, PuLP (CBC ILP solver), `requests`, `firebase-admin` |
| Serverless Triggers | `functions/main.py` | Cloud Functions (2nd gen, region `asia-southeast1`, `max_instances=1`) |
| Local Runner (dev/demo) | `local_listener.py`, `firestore_bridge.py` | Python + `serviceAccountKey.json` (gitignored) |
| Database & Security | `firestore.rules`, `firestore.indexes.json` | Cloud Firestore (`(default)`, `asia-southeast1`) |
| AI Provider | `ai_preference.py`, `ai_cycle_evaluator.py`, `listing_value.py` | OpenRouter API (`google/gemini-2.5-flash-lite` default) |

---

## 2. Prerequisites

- **Firebase project** with:
  - **Blaze plan** (required for Cloud Functions + Cloud Scheduler 5-minute sweep).
  - **Identity Platform** enabled (required for Auth blocking functions enforcing `@qiu.edu.my`).
  - **Cloud Firestore** created in `asia-southeast1`.
  - **App Check** enabled before public campus rollout.
- **Tools**: Python 3.11+ (CI uses `3.11`; `firebase.json` declares `python314` — align before final deploy), Flutter SDK, Node.js 20+ (tested on `v24.19.0`), Java JDK (for Firestore Emulator), Firebase CLI (`15.29.0`).

---

## 3. Environment Variables & Secrets

### Local `.env` (never commit!)
Copy `.env.example` to `.env`:
- `OPENROUTER_API_KEY` — OpenRouter API key for AI normalization, value estimation & explanations.
- `OPENROUTER_MODEL` — optional model override (default: `google/gemini-2.5-flash-lite`).

### Cloud Functions Secret Manager
```bash
firebase functions:secrets:set OPENROUTER_API_KEY
```

### Runtime Tunables (`matching_config.py` / `firestore_bridge.py`)
| Variable | Default | Description |
|---|---|---|
| `SWAP_SOLVER` | `auto` | `auto` (ILP when no arbiter) \| `ilp` \| `greedy` |
| `SWAP_MAX_CYCLE_LENGTH` | `4` | Max cycle length `L` |
| `SWAP_MAX_OUT_DEGREE` | `12` | Top-k outgoing edges retained per user |
| `SWAP_MAX_CYCLES` | `200000` | Enumeration hard stop |
| `SWAP_LLM_WORKERS` | — | Thread-pool concurrency for preference normalization |
| `SWAP_INCREMENTAL` | enabled (`off` disables) | Incremental per-buyer `graphCache` |
| `SWAP_VERIFY_INCREMENTAL` | unset (`1` enables) | Also runs full rebuild and repairs cache on mismatch |
| `SWAP_RELIABILITY` | enabled (`off` disables) | Reliability score EV weighting & probation |
| `SWAP_W_*` | see `matching_config.py` | Override any `EdgeWeights` field (e.g. `SWAP_W_THRESHOLD=0.55`) |
| `MATCH_TTL_HOURS` | `72` | Pending match expiry window |
| `CONFIRMED_TTL_DAYS` | `14` | Confirmed-but-unfinished match expiry |
| `CHAT_RETENTION_DAYS` | `30` | Chat message purge window |
| `SWAP_COMPLETED_LOOKBACK_DAYS` | `60` | Lookback window for completed matches |
| `SWAP_MAX_LISTINGS_PER_USER` | `20` | Active listings cap per user in matching (`0` = off) |

---

## 4. Syncing & Deploying Backend

Because `firebase deploy` uploads only `functions/`, engine modules live at the repo root and are copied into `functions/` by `sync_functions.py`.

1. Edit engine code in the **root directory only** (never edit copies inside `functions/` directly).
2. Sync and verify:
   ```bash
   python sync_functions.py
   python sync_functions.py --check
   ```
3. Run all test suites before deploying:
   ```bash
   python -m pytest tests --ignore=tests/rules -q
   firebase emulators:exec --only firestore "node --test tests/rules/firestore.rules.test.js"
   cd swapcycle_ui && flutter analyze && flutter test
   ```
4. Deploy **indexes first**, then rules and functions (from repo root):
   ```bash
   firebase deploy --only firestore:indexes
   # Wait until indexes show "Enabled" in Firebase Console
   firebase deploy --only firestore:rules,functions
   ```

### Trigger Inventory (`functions/main.py`)
| Function | Trigger | Purpose |
|---|---|---|
| `restrict_sign_up_domain` | Auth `before_user_created` | Blocks non-QIU / unverified accounts |
| `restrict_sign_in_domain` | Auth `before_user_signed_in` | Blocks returning non-QIU / unverified accounts |
| `run_matching_on_preference_create` | `preferences/{prefId}` created | Runs full matching pipeline |
| `run_matching_on_listing_create` | `listings/{listingId}` created | Runs full matching pipeline |
| `run_matching_on_match_change` | `matches/{matchId}` updated to `declined`/`expired`/`completed` | Frees users/items and re-matches |
| `run_matching_scheduled` | Cloud Scheduler (`every 5 minutes`) | Sweep: expires stale matches, scores reliability, purges old chats |

---

## 5. Offline Demo & Synthetic Sample Data (No Real Personal Data)

For examiner demos and reproducible testing without real student PII:

- **Offline full pipeline demo (no API calls, no Firebase needed):**
  ```bash
  py end_to_end_demo.py --offline
  ```
- **Seed synthetic 3-way Firestore demo cycle** (`seed_demo.py` creates fake accounts `demo_alex` and `demo_bella` with all document IDs prefixed `demo_` — **zero real personal data**):
  ```bash
  py seed_demo.py --uid <YOUR_TEST_UID>
  py firestore_bridge.py --no-ai
  py seed_demo.py confirm
  py seed_demo.py reply "hi, library at 3?"
  py seed_demo.py reply "ok!" --from bella
  py seed_demo.py clean   # removes ALL demo_* docs
  ```
- **Re-running experiments / benchmarks:**
  ```bash
  python experiments/scale_benchmark.py
  python experiments/pipeline_benchmark.py --big
  python experiments/incremental_benchmark.py
  python experiments/sensitivity_analysis.py
  python experiments/injection_before_after.py
  ```

---

## 6. Routine Maintenance & PDPA Requests

- **Resetting the incremental graph cache:** Deleting `graphCache/*` in Firestore is always safe; the next run rebuilds it cleanly.
- **Handling a PDPA deletion request:** Remove or anonymise the user's documents in `users/{uid}`, `preferences` (`userId == uid`), `listings` (`ownerId == uid`), `reliability/{uid}`, and Auth user record (retaining or anonymising `reviews` per published policy).
- **Cost protection:** Set billing budget alerts in Google Cloud Console and usage caps on `OPENROUTER_API_KEY`.
- **Android release build:** Follow [DEPLOY_CHECKLIST.md](../DEPLOY_CHECKLIST.md) (change `applicationId` from `com.example.swapcycle_ui`, configure `android/key.properties` release keystore, re-run `flutterfire configure`, and run `flutter build apk --release`).

---

## 7. Troubleshooting

| Symptom | Cause / Resolution |
|---|---|
| `functions/ is out of sync` | Run `python sync_functions.py` and commit the updated copies. |
| Firestore Emulator fails with `port 8080 taken` | Free port 8080 or pass `--config` with an alternate `emulators.firestore.port` (e.g. `8089`). |
| Matches not expiring on schedule | Confirm Blaze plan + Cloud Scheduler API are enabled and `run_matching_scheduled` deployed cleanly. |
| AI errors / timeouts | Pipeline safely falls back (`aiEvaluation` omitted; preference retried up to cap then marked `failed`). Check Secret Manager `OPENROUTER_API_KEY` and Cloud Functions logs. |
| Overlapping match runs suspected | Check Firestore run-lock doc and confirm `max_instances=1` is preserved in `functions/main.py`. |
