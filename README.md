# SwapCycle

AI + graph-based multi-way bartering system for Quest International University (**QIU**) students — matches exchanges between 3+ people (`n > 2`), not just simple 1-to-1 swaps.

Uses a two-stage pipeline with an optional advisory explanation layer:
1. **AI (Gemini 2.5 Flash Lite via OpenRouter)** normalizes natural-language preferences into structured JSON and optionally estimates RM listing value ranges
2. **Deterministic graph matching engine (`cycle_arbitration.py`)** builds the weighted directed exchange graph (with inverted index + incremental `graphCache`), trims strongly connected components, applies reliability expected-value scoring and bounded urgency, and selects vertex-disjoint cycles (up to length 4) using **exact ILP** (`pulp`/CBC) or greedy **BGCC**
3. **AI (explanation only, optional)** generates an anonymized (`Member A/B/C`) advisory explanation for each already-selected cycle

The AI never creates a user, item, or cycle. In the live Firestore pipeline (`firestore_bridge.py`), `select_cycles` runs without an AI arbiter so the deterministic optimizer makes the final selection. See [architecture.md](architecture.md).

> **BCS3204 Final Year Project 2 (Project 2)** — Quest International University (QIU). FYP 1 midsem checkpoint complete; actively preparing for FYP 2 submission.

## Setup

Install Python dependencies:
```bash
py -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add your OpenRouter API key (`OPENROUTER_API_KEY`).

**Never commit `.env`, `serviceAccountKey.json`, or real API keys to source control.**

For the Flutter client (`swapcycle_ui/`):
```bash
cd swapcycle_ui
flutter pub get
flutter run
```

## Usage & Verification

| Command | What it does |
|---|---|
| `py bgcc_prototype.py` | Run matching + visualizations + FYP1 baseline benchmark |
| `py ai_preference.py` | Run live AI preference normalization |
| `py end_to_end_demo.py --offline` | Full pipeline demo, no API calls (deterministic fallback) |
| `py end_to_end_demo.py` | Full pipeline demo with live AI |
| `py seed_demo.py` | Seed **synthetic** demo data (Alex & Bella, no real PII) for 3-way testing |
| `python -m pytest tests --ignore=tests/rules -q` | Python unit & integration tests (417 passed, 1 skipped) |
| `python sync_functions.py --check` | Fail if `functions/` module copies are out of sync |
| `firebase emulators:exec --only firestore "node --test tests/rules/firestore.rules.test.js"` | Firestore security rules tests (87 passed across 10 suites) |
| `cd swapcycle_ui && flutter analyze && flutter test` | Flutter static analysis, fairness vectors & widget tests |

## Scalability, Weights & Experiments

| Command | What it does |
|---|---|
| `python experiments/scale_benchmark.py` | Runtime and optimality gap vs users (`results/scale_benchmark.csv/png`) |
| `python experiments/pipeline_benchmark.py` | Realistic clustered marketplace build + selection benchmark |
| `python experiments/incremental_benchmark.py` | Incremental graph cache speedup vs full rebuild |
| `python experiments/sensitivity_analysis.py` | Edge-weight sensitivity and ablation studies |
| `python experiments/injection_before_after.py` | Prompt-injection hardening trial measurement |
| `python calibrate_weights.py survey/responses.csv --bootstrap 1000` | Derive calibrated weights + 95% CIs from the QIU survey ([survey/SURVEY.md](survey/SURVEY.md)) |

Tunables live in [matching_config.py](matching_config.py) (`SWAP_W_*`, `SWAP_MAX_OUT_DEGREE`, `SWAP_MAX_CYCLES`, `SWAP_SOLVER`, `SWAP_LLM_WORKERS`).

## Documentation

### System & Architecture
- [architecture.md](architecture.md) — pipeline design, AI boundary, scalability overview
- [firestore_schema.md](firestore_schema.md) — Firestore collections, fields, security notes
- [docs/SCALABILITY.md](docs/SCALABILITY.md) — bottlenecks, fixes, benchmark results & honest limits
- [docs/WEIGHTS.md](docs/WEIGHTS.md) — edge-weight rationale, sensitivity, calibration plan
- [survey/SURVEY.md](survey/SURVEY.md) — QIU student weight-calibration survey instrument

### FYP 2 (BCS3204) Submission Docs & Manuals
- [docs/USER_MANUAL.md](docs/USER_MANUAL.md) — end-user guide for QIU students
- [docs/OPERATION_MANUAL.md](docs/OPERATION_MANUAL.md) — setup, deployment, monitoring, synthetic seed & PDPA operations
- [docs/TEST_PLAN.md](docs/TEST_PLAN.md) — unit, integration, security-rules, edge-case & UAT plan/results
- [docs/ETHICS_IMPACT_MARKET.md](docs/ETHICS_IMPACT_MARKET.md) — BCS3204 market value, alternative-solutions comparison, PDPA, AI transparency & SDG 12
- [DEPLOY_CHECKLIST.md](DEPLOY_CHECKLIST.md) — pre-production Firebase, Android release & PDPA checklist
- [academic_wording.md](academic_wording.md) — precise wording guidelines for thesis & viva
- [checkpoint_evidence.md](checkpoint_evidence.md) — FYP 1 midsem checkpoint record (historical)
- [CHANGES.md](CHANGES.md) — changelog of algorithmic, security & scalability improvements
