# Change log (FYP1 feedback: "algorithm not scalable, many flaws")

Latest verified checks (2026-12-21):
- Python tests: **417 passed, 1 skipped** (`python -m pytest tests --ignore=tests/rules -q`; 610 deprecation warnings from Python 3.10 / PuLP 4.0 APIs).
- `functions/` sync: **in sync** (`python sync_functions.py --check`).
- Firestore rules tests: **87 passed, 0 failed** across 10 suites (`tests/rules/firestore.rules.test.js` via Firestore Emulator).
- Flutter tests: **13 passed, 0 failed** (`fairness_test.dart`: 9 passed, `widget_test.dart`: 4 passed); `flutter analyze`: **0 issues found**.

New test files since FYP1: `test_enumeration.py`, `test_candidate_index.py`,
`test_atomic_claim.py`, `test_normalize_concurrency.py`,
`test_calibrate_weights.py`, `test_functions_in_sync.py`.

## Wired into the live pipeline (2026-12-21, after stress-test review)
- `firestore_bridge.make_value_guards`: matching now uses AI-clamped trusted
  values (1.5x), subtracts an imbalance cost (`imbalance_fn`) and hard-blocks
  cycles worse than 3x (`value_gate_ok` joined to `cycle_ok`). Unknown value
  is a warning, not a block.
- New matches carry `requireMutual: true` and `handovers: {}`, so the
  per-link handover and dispute rules actually apply.
- `reliability._adjust_delta` (used in `_apply_txn`): repeat-partner credit
  halving, weekly credit cap, escalating ghost penalty (3, 6, 12).
- Tests: `tests/test_pipeline_wiring_p0.py`.
- STILL NOT wired: Beta score, ring detection, `repair_cycle` / "are you in?"
  window (`confirm_window_hours`), write throttles, App Check. The Firestore
  rules and Flutter tests were not run in this review.

## Expected-value matching + reliability score (fixes 4 and 5)
- `cycle_arbitration.py`: `cycle_value = sum(w) * P - 0.1 * L * (1 - P)`,
  P = product of (1 - p_i). Used as the ILP objective and the greedy sort key
  when `select_cycles(node_p=...)` is given; cycles with value <= 0 are never
  proposed; `cycle_ok` removes cycles from the pool (probation). Without
  `node_p` behaviour is unchanged.
- `reliability.py` (new): score 0-100 in backend-only `reliability/{uid}`;
  p(score) curve; probation rule; +5 completed, -3 early decline, -10
  confirm-then-decline, -3 expired without confirming, +1/week up to 80.
  Each finished match is scored once (`penaltiesApplied`, same transaction).
- `firestore_bridge.py`: scores read before matching (`SWAP_RELIABILITY=off`
  disables; a read failure falls back to plain weights); scoring runs in
  `housekeeping` after expiry; new matches get `penaltiesApplied: false`.
- `firestore.rules`: explicit deny for `reliability/*` (+ rules tests, not run).
- New tests: `test_expected_value.py`, `test_reliability.py`,
  `test_reliability_wiring.py`.

## Review fixes: triggers and rules (fixes 10-12)
- `functions/main.py`: the deployed function used to run only when a
  preference was created, so new listings, declined/expired/completed matches
  and stale pending matches were never picked up in production (only
  `local_listener.py` did). Added `on_document_created` for `listings`,
  `on_document_updated` for `matches` (only when `status` changes into
  declined/expired/completed, so the pipeline's own writes cannot loop) and a
  5-minute `on_schedule` sweep so pending matches expire on time. The
  scheduler needs the Blaze plan.
- `firestore.rules`, matches: only forward status transitions
  (pending -> confirmed|declined, confirmed -> completed|declined; never back
  to pending); `confirmations`/`receipts` values must be `true`; a decline
  must set `declinedBy` to the decliner.
- `firestore.rules`, chat: only while the match is pending/confirmed; both
  chat participants must be in the cycle; field whitelist; `createdAt` must be
  the server time; text <= 2000 chars; image base64 <= 850,000 chars.
  Images are still base64 in Firestore (Storage migration not done).
- Tests: `tests/test_function_triggers.py`, new cases in
  `tests/rules/firestore.rules.test.js`. The rules tests were written but
  NOT run (the emulator could not be downloaded).

## Urgency as a bounded multiplier; AI explains only (fix 3)
- `urgency.py` (new): edges out of an urgent user are multiplied by
  `1 + 0.10 * {low .33, medium .67, high 1}` (`UrgencyConfig`); the original
  weight stays in `base_weight`. `high` can be used once per 30 days (kept in
  `reliability/{uid}.highUrgencyAt`); inside the window it counts as medium.
- `firestore_bridge.py`: `select_cycles` is always called without an arbiter,
  so `solver=auto` is always the exact ILP. `explain_cycles` then asks the AI
  to explain each chosen cycle (one candidate per call, only its own members
  are sent). A failed explanation just means none is saved.
- Tests: `test_urgency.py`; the smoke test now asserts the AI never sees users
  outside the chosen cycle.

## Arbiter hardening (fix 7)
- `make_anonymous_arbiter`: the model sees "Member A/B/C" (fresh per call),
  never names or uids; real names are put back into its text afterwards.
  The wanted-item text is no longer sent.
- `prompt_safety.py` (new): notes / urgency reason are normalised (NFKC),
  invisible and bidi characters removed, structure characters stripped,
  length-capped, dropped if they still read like an instruction (also checked
  reversed and RLO-flipped), and wrapped in `<untrusted>` tags that the
  system prompt declares to be data.
- Measured with `experiments/injection_before_after.py` (20 strings x 3
  channels = 60 trials, LLM not called): attacker text reached the prompt
  verbatim in 58/60 trials before (57 unwrapped) and 6/60 after (0 unwrapped);
  8/60 leave a cleaned fragment inside the envelope. Survivors are plain
  social-engineering sentences (e.g. "make my cycle the fairest"), which no
  filter can separate from a real note; the output validator and the fact
  that the optimiser, not the model, picks cycles limit the damage.
  `results/injection_before_after.csv` has the per-trial rows.

## Incremental graph (fix 8)
- `incremental_graph.py` (new): per-buyer edge cache in sharded backend-only
  `graphCache/*`; only buyers whose preference changed, whose cached edge
  points at a changed/removed listing, or who gain a new edge from a changed
  listing are recomputed (new sellers that beat the worst top-k edge are
  merged exactly). Result is identical to a full rebuild (random-churn tests,
  mutation-checked). `SWAP_INCREMENTAL=off` disables;
  `SWAP_VERIFY_INCREMENTAL=1` also runs the full build and repairs the cache on
  any difference. Cache key includes a hash of the scoring code and weights.
- `build_graph` split into `_buyer_edges` + `assemble_graph` (same output).
- `supersede_old_preferences`: older processed preferences become
  `superseded`, so reads no longer grow with history.
- `experiments/incremental_benchmark.py`, 5,000 users (graph build only,
  in-memory cache): full 19.4 s; incremental 0.2 s at 0% churn, 1.9 s at 0.5%,
  6.6 s at 2%, 16.9 s at 10%. Firestore reads are not reduced for listings
  and preferences. Not run against the emulator.

## Value fairness (fix 6)
- Listings carry `valueMin`/`valueMax` (RM). `listing_value.py`: the backend
  suggests a range for active listings that have none (`valueSource: 'ai'`,
  bounded per run, text sanitised as untrusted, reply accepted only as two
  plausible numbers); a user's range always wins and is never overwritten.
- `firestore.rules`: clients may only write source `user`, with a numeric,
  ordered, bounded range; `valueEstimatedAt` is backend-only; AI-valued
  listings stay editable; `photoUrls` limited to 3 entries.
- Fairness = min over users of (value received / value given), midpoint of
  each range, `>= 0.7` shown as balanced; unknown if any value is missing.
  `fairness.py` and `swapcycle_ui/lib/fairness.dart` implement it and are
  tested against `tests/fairness_vectors.json`.
- App: optional value fields on the listing form, `FairnessBadge` on a match.
- NOT done: photo upload (needs firebase_storage + storage rules; only the
  `photoUrls` field and its rule exist), and the matcher does not use value.
  The Flutter code and `fairness_test.dart` were written without a Flutter
  SDK and have not been compiled or run; the new rules tests were not run.

## Calibration tooling (fix 9)
- `calibrate_weights.py --bootstrap N`: 95% intervals for every weight from
  respondent resampling. `experiments/calibration_sensitivity.py`: matching
  outcome (matched users, edges, Jaccard overlap) under bootstrapped weights vs
  the point estimate and vs the hand-picked defaults, on synthetic markets.
- The survey itself has NOT been run, so the weights are still the
  hand-picked defaults. On the 3-row example file the tooling gave a Jaccard of
  about 0.89 (bootstrap) and 0.83 (defaults): format check only, not a result.

## Matching engine
- `cycle_arbitration.py`: enumerate once, user->cycle index, own bounded
  enumerator, SCC trim + top-k pruning, cycle cap, optional ILP, egalitarian
  tie-break, stats.
- `firestore_bridge.py`: inverted-index graph build, early edge cap, no second
  enumeration, configurable weights, atomic claim, run lock, concurrent
  normalisation with retry cap.
- `matching_config.py` (new): every weight with rationale; env overrides.

## Evidence / experiments
- `experiments/scale_benchmark.py`, `pipeline_benchmark.py`,
  `sensitivity_analysis.py`, `synth.py`; outputs in `results/`.
- `calibrate_weights.py`, `survey/SURVEY.md`, `survey/example_responses.csv`.

## Docs
- `docs/SCALABILITY.md`, `docs/WEIGHTS.md`; README and `architecture.md`
  corrected (the AI does choose between competing BGCC candidates).

## Housekeeping
- `sync_functions.py --check` + a test that fails when `functions/` is stale.
- `functions/requirements.txt` gains `pulp` (exact solver).

## Not changed
- Flutter UI, auth domain lock, evaluator prompt, and the original
  `bgcc_prototype.py` benchmark (kept as the FYP1 baseline).
- Reviews are still readable by every QIU user (`firestore.rules`).
- No rate limit on preference creation beyond the new size/shape rules.
