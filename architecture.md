# SwapCycle Architecture

## Pipeline

```text
Flutter UI (swapcycle_ui)
  -> Cloud Firestore (asia-southeast1, @qiu.edu.my rules)
  -> Cloud Functions triggers (functions/main.py) / local_listener.py
  -> AI preference normalization (Gemini 2.5 Flash Lite via OpenRouter)
  -> Weighted directed exchange graph (inverted index + incremental graphCache)
  -> Deterministic cycle matching (BGCC / exact ILP + reliability EV + bounded urgency)
  -> Optional AI advisory explanation (anonymized Member A/B/C)
  -> Atomic Firestore transaction (per-user locks, match creation, listing status update)
```

## AI boundary

| Component | Responsibility | Does NOT |
|---|---|---|
| AI (preference normalization, `ai_preference.py`) | Free text -> validated structured JSON preference | Create, select, or modify exchange cycles or users |
| AI (value estimation, `listing_value.py`) | Suggests optional RM value range when user leaves it empty (`valueSource: 'ai'`) | Override a user-supplied range (`valueSource: 'user'`) |
| Exchange-graph builder + BGCC / ILP (`cycle_arbitration.py`, `firestore_bridge.py`) | Build weighted graph, apply bounded urgency (`<= +10%`) and reliability EV, enumerate bounded cycles, select vertex-disjoint set | Call an LLM |
| AI (explanation, `ai_cycle_evaluator.py`) | Generates a human-readable, anonymized advisory explanation (`aiEvaluation`) for an **already-selected** cycle in the live pipeline | Invent cycles/users/items, see non-participants, or override optimizer selection |

> **Note:** `cycle_arbitration.select_cycles` also supports an optional `arbiter` callback for experimental/conflict-arbitration mode (greedy only, bounded by `top_k` and `min_weight_ratio`). In the production Firestore pipeline (`firestore_bridge.py`), `select_cycles` is always called **without** an arbiter, so `solver="auto"` uses the exact ILP solver and the LLM only explains selected cycles. Prompt-safety sanitization (`prompt_safety.py`) wraps user-supplied text in `<untrusted>` tags and strips invisible/bidi/instruction patterns.

## Cloud triggers & single-flight safety

`functions/main.py` deploys (region `asia-southeast1`, `max_instances=1`):
- **Auth blocking functions** (`restrict_sign_up_domain`, `restrict_sign_in_domain`): enforce verified `@qiu.edu.my` accounts via Identity Platform.
- **Firestore triggers**: `preferences/{prefId}` created, `listings/{listingId}` created, `matches/{matchId}` updated into `declined`/`expired`/`completed`.
- **Scheduled sweep**: `every 5 minutes` (`run_matching_scheduled`) expires stale matches, scores reliability, purges expired chats (`CHAT_RETENTION_DAYS`), and triggers matching if needed.

## Scalability design (see `docs/SCALABILITY.md`)

```text
preferences x listings
   -> supersede older processed preferences
   -> incremental per-buyer cache (graphCache/*, config fingerprint hash)
   -> candidate index (inverted index on tokens/category)   avoids O(P x L)
   -> top-k edges per buyer (max_out_degree = 12)           bounds d in d^L
   -> SCC trim + bounded DFS cycle enumeration, ONCE (L<=4) O(n * d^(L-1))
   -> selection: exact ILP (PuLP/CBC) | greedy fallback (>20k cycles)
   -> atomic write: per-user locks inside a Firestore transaction
   -> single-flight run lock (Cloud Function and local_listener never overlap)
```

Edge weights, reliability curves, and urgency boosts are configurable heuristics in [matching_config.py](matching_config.py) (documented in [docs/WEIGHTS.md](docs/WEIGHTS.md)), designed to be calibrated from QIU student survey responses.
