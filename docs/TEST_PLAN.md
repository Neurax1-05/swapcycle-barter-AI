# SwapCycle Test Plan & Verified Results

> Structured test record for **BCS3204 Thesis Chapter 5 (Testing, Results and Discussion)** and **Form BCS_BIT-FYP-018**.  
> Last verified run: **2026-12-21**.

---

## 1. Test Strategy

SwapCycle is tested across five layers:
1. **Unit & Algorithmic Testing (Python `pytest`)** — cycle enumeration, ILP vs BGCC optimality, edge weights, reliability EV, urgency cooldown, prompt-injection safety, fairness parity, calibration tooling.
2. **Integration & Concurrency Testing (Python `pytest` with fakes)** — Firestore bridge end-to-end smoke, atomic per-user claim locking, run-lock single-flight, incremental graph equivalence under random churn, Cloud Function trigger guards, `functions/` sync check.
3. **Security Rules Testing (Firestore Emulator + Node test runner)** — Auth domain/verification enforcement, listing/preference immutability, match state machine transitions, chat validation, value-range tampering, `reliability` and `graphCache` lockouts.
4. **Client & Cross-Language Parity Testing (Flutter)** — `fairness.dart` vs shared `tests/fairness_vectors.json` parity with Python, static analysis (`flutter analyze`), widget tests for `ListingFeedScreen` and `FairnessBadge`.
5. **User Acceptance Testing (UAT — Planned / Template Below)** — Real QIU student testing of the full end-to-end swap flow on campus.

---

## 2. Automated Test Results Summary (Verified 2026-12-21)

| Layer | Command | Result | Notes |
|---|---|---|---|
| `functions/` sync check | `python sync_functions.py --check` | **PASS** (`functions/ is in sync.`) | Prevents stale Cloud Function deployments |
| Python unit & integration suite | `python -m pytest tests --ignore=tests/rules -q` | **435 passed, 1 skipped, 0 failed** (22.79 s) | Includes 18 new P0–P2 adversarial regression tests (`tests/test_adversarial_fixes.py`); 618 warnings (Python 3.10 / PuLP deprecation) |
| Firestore security rules | `firebase emulators:exec --only firestore "node --test tests/rules/firestore.rules.test.js"` | **90 passed, 0 failed** (10 suites, 15.61 s) | Includes mutual handover, dispute freeze & QIU Admin impersonation rules (port `8089`) |
| Adversarial benchmark | `python experiments/adversarial_benchmark.py` | **7 / 7 PASS** | Outputs `results/adversarial_benchmark.csv` (before vs after across 7 attacks) |
| Flutter fairness parity | `flutter test test/fairness_test.dart` | **9 passed, 0 failed** | Matches `tests/fairness_vectors.json` (`1e-9` tolerance) |
| Flutter widget tests | `flutter test test/widget_test.dart` | **4 passed, 0 failed** | Tests `ListingFeedScreen` and `FairnessBadge` states (replaces broken `MyApp` counter template) |
| Flutter static analysis | `flutter analyze` | **0 issues found** | Clean across `swapcycle_ui/` |

---

## 3. Automated Test Coverage Map

### 3.1 Python Test Suites (`tests/`)
| Area | Test Files | What is Verified (incl. Unusual / Edge Cases) |
|---|---|---|
| Core BGCC & Enumeration | `test_bgcc.py`, `test_enumeration.py`, `test_candidate_index.py`, `test_edge_weight.py` | Bounded DFS equals NetworkX on 72 random cases; SCC trimming; inverted index equals full O(P×L) scan; cycle cap truncation; hash tie-breaking avoids hub bias |
| Arbitration, EV & Urgency | `test_arbitration.py`, `test_expected_value.py`, `test_reliability.py`, `test_reliability_wiring.py`, `test_urgency.py` | Expected value formula `sum(w)*P - 0.1*L*(1-P)`; negative-EV cycles dropped; probation `<40` allows only 2-cycles with partners `>=80`; `+5/-3/-10/-3` score events & `+1/week` cap at `80`; `high` urgency 30-day cooldown |
| Fairness & Value Estimation | `test_fairness_and_value.py` | Shared vectors with Dart (`fairness_vectors.json`); missing/bad/zero ranges produce unknown fairness; user range overrides AI range |
| AI Normalization & Prompt Safety | `test_preference_normalizer.py`, `test_evaluator_validation.py`, `test_prompt_injection.py`, `test_fixes_decline_and_grounding.py`, `test_normalize_concurrency.py` | Malformed LLM JSON fallback; keyword grounding; vague wants rejected; declined/expired cycles excluded; invisible/bidi/RLO/reversed injection stripping & `<untrusted>` envelope; retry caps & concurrent normalization |
| Incremental Graph & Scaling | `test_incremental_graph.py` | Per-buyer cache produces **identical** edges to full rebuild across random churn (`0%–10%`); config fingerprint hash forces rebuild on weight/code change |
| Concurrency, Locking & Triggers | `test_atomic_claim.py`, `test_locking.py`, `test_bridge_integration.py`, `test_bridge_main_smoke.py`, `test_expiry_and_listing_status.py`, `test_listener_triggers.py`, `test_function_triggers.py`, `test_functions_in_sync.py`, `test_review_fixes.py`, `test_hardening.py` | Overlapping runs cannot double-match a user; `penaltiesApplied` scored once atomically; match update trigger ignores backend-only edits to prevent infinite loops; AI explanation never sees non-participants |
| Calibration Tooling | `test_calibrate_weights.py` | Point allocation, Saaty AHP consistency ratio filtering (`CR > 0.2`), bootstrap CIs |

### 3.2 Firestore Security Rules Suites (`tests/rules/firestore.rules.test.js` — 87 tests, 10 suites)
- `authentication`: rejects signed-out, non-QIU, unverified QIU, and look-alike domains (e.g. `evil-qiu.edu.my`).
- `listings` + `listing value range and photos`: owner-only CRUD while `active`; blocks editing `in_trade`/`traded`; blocks spoofing `valueSource: 'ai'`, invalid/negative/unordered RM ranges, `valueEstimatedAt`, and `>3` photo URLs.
- `preferences`: user-only read; create restricted to `pending` status and `rawText <= 500` chars (prevents bypassing AI by submitting `status: processed`).
- `matches`: cycle-member read only; forward-only status transitions (`pending -> confirmed|declined`, `confirmed -> completed|declined`); `confirmations`/`receipts` must be `true`; `declinedBy` enforced; blocks client tampering of `penaltiesApplied`.
- `chats`: restricted to adjacent cycle participants while match is `pending`/`confirmed`; enforces server timestamp, `text <= 2000`, `imageBase64 <= 850,000`.
- `reviews`: created only after match `completed` with deterministic ID `matchId_reviewerUid_revieweeUid`.
- `users`: self-write only; profile read one doc at a time (blocks collection enumeration); Google-hosted HTTPS `photoUrl` check; `displayName <= 100`.
- `graphCache` & `reliability`: explicit deny for all client reads/writes.

---

## 4. Benchmark Summary (`results/`)

| Experiment | Key Measured Finding | Source File |
|---|---|---|
| Selection scaling (L=4, avg deg 6) | Original: `15.19 s` at 500 users (timed out >60 s at 1,000); New: `0.023 s` at 500 users, `0.04 s` at 1,000, `0.2 s` at 5,000 | `results/scale_benchmark.csv` *(re-run recommended post-SCC trimming)* |
| End-to-end pipeline (clustered, `k=12`) | 1,000 users: `0.98 s` build / `0.19 s` select (573 matched); 5,000 users: `26.2 s` build / `0.98 s` select (2,461 matched) | `results/pipeline_benchmark.csv` |
| Incremental graph cache (5,000 users) | Full rebuild: `19.08–20.60 s`; Incremental: `0.18 s` (0% churn, 117× speedup), `2.16 s` (0.5%, 9.3×), `6.37 s` (2%, 3.1×), `16.9 s` (10%, 1.1×); **identical=True** on all rows | `results/incremental_benchmark.csv` |
| Prompt-injection hardening (60 trials) | Verbatim attacker text reaching prompt: `58/60` before (`57` unwrapped) -> `6/60` after (`0` unwrapped); remaining are plain social-engineering strings mitigated by deterministic selection | `results/injection_before_after.csv` |
| Sensitivity & ablation (300 users, 6 seeds) | Dominated by `threshold` (±20.2 users), `condition_fail_penalty` (±17.3), and `base` (±15.0); removing condition terms increases matches by `+19.5` (quality vs match-rate trade-off) | `results/sensitivity.csv`, `results/ablation.csv` |

---

## 5. User Acceptance Testing (UAT) Checklist — To Execute With QIU Students

> Complete with 10–20 QIU students (with signed consent, anonymised IDs `U01..U20`, no real names/emails in report) before final thesis submission.

| ID | Scenario | Expected Result | Status |
|---|---|---|---|
| UAT-01 | Sign in with personal Gmail vs verified `@qiu.edu.my` | Personal Gmail rejected; QIU email enters consent screen | Pending |
| UAT-02 | Read & accept PDPA consent screen (`v2`) | Proceeds to Home menu; not shown again on relaunch | Pending |
| UAT-03 | Add listing with empty RM value range | Saved as `active`; backend suggests `valueSource: 'ai'` range | Pending |
| UAT-04 | Add listing with user-supplied RM range | User range preserved; never overwritten by backend | Pending |
| UAT-05 | Submit natural-language preference | Saved as `pending`, normalized to structured JSON | Pending |
| UAT-06 | Form a 3-way swap cycle (A→B→C→A) | Match appears to all 3 users with fairness badge & countdown | Pending |
| UAT-07 | Coordinate meetup in 1-to-1 chat + map picker | Text, photo & campus meetup spot delivered only to adjacent pair | Pending |
| UAT-08 | One user declines a pending match | Status becomes `declined`; all 3 listings return to `active` | Pending |
| UAT-09 | All 3 users confirm & mark receipt | Status moves `pending -> confirmed -> completed`; reviews unlocked | Pending |
| UAT-10 | Submit post-swap review | Review saved and reflected on partner's profile | Pending |
| UAT-11 | Collect SUS usability score (10-item survey) | Report mean SUS score & qualitative feedback in Thesis Ch. 5 | Pending |

*(Note: Calibration survey `survey/SURVEY.md` must also be completed with N = 20–30 students to replace heuristic defaults in `matching_config.py`.)*
