# Change log (FYP1 feedback: "algorithm not scalable, many flaws")

Python tests: 213 passing (was 151). New test files:
`test_enumeration.py`, `test_candidate_index.py`, `test_atomic_claim.py`,
`test_normalize_concurrency.py`, `test_calibrate_weights.py`,
`test_functions_in_sync.py`. The Firestore rules tests were extended
(`tests/rules/firestore.rules.test.js`) but **not run** (no emulator available).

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
