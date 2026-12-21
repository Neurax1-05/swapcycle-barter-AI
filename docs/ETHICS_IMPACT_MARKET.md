# BCS3204 Notes: Market Value, Alternative Solutions, Ethics & SDG Alignment

> Reference material supporting **BCS3204** marking rubrics:
> - **Technical Achievement — Market Value & Innovation (5 marks)**
> - **Technical Achievement — Sustainability & Compatibility (6 marks)**
> - **Presentation — Alternative Solutions & Field Knowledge (2 + 3 marks)**
> - **Thesis — Contribution, Limitations & Recommended Social Impact/Ethics/SDG**

---

## 1. Alternative Solutions Comparison (for Thesis Ch. 2 & Viva Q&A)

| Approach | Multi-way (`n > 2`)? | Natural-language input? | Optimality & Determinism | Scalability | Prompt-injection safety | Why chosen / rejected |
|---|---|---|---|---|---|---|
| **Bilateral swaps only** (e.g., Carousell, Facebook Marketplace barter posts) | No (`n = 2`) | Manual search/chat | N/A | High | N/A | Misses closed 3+ person demand cycles ("coincidence of wants" problem) |
| **Pure LLM matching** (ask Gemini/GPT to match all users directly) | Unreliable | Yes | Non-deterministic; can hallucinate users/items or violate constraints | Poor (token limit $O(n)$ context + high cost) | **Weak** (text can directly hijack cycle selection) | Rejected: violates safety, auditability, and cost constraints |
| **Brute-force DFS + greedy re-enumeration** (FYP1 baseline) | Yes | With AI normalizer | Heuristic only (4–23% below exact on tested random graphs) | Poor (`15.19 s` at 500 users, `>60 s` timeout at 1,000) | Strong | Superseded by FYP2 optimizations |
| **SwapCycle (AI normalization + Incremental Graph + Exact ILP / BGCC + Reliability EV)** | **Yes (L ≤ 4)** | **Yes (bounded)** | **Deterministic**; exact ILP over pruned pool when no arbiter is used | **High** (`0.98 s` selection at 5,000 users; `0.18 s` incremental rebuild at 0% churn) | **Strong** (`<untrusted>` + sanitiser + anonymisation + optimizer owns choice) | **Selected**: combines UX friendliness of LLMs with mathematical guarantees of graph optimization |

---

## 2. Market Value & Innovation (BCS3204 — Entrepreneurial Mindset)

- **Problem solved:** University students accumulate textbooks, gadgets, musical instruments, and sports gear they stop using, yet direct 1-to-1 bartering fails due to the classic **double coincidence of wants**, and peer-to-peer selling involves cash friction, scam risk, and platform fees.
- **Target beachhead market:** Closed, high-trust campus communities starting with **QIU (`@qiu.edu.my`)**, expandable as a white-label campus circular-economy platform for other Malaysian universities (UTM, UM, Sunway, UTAR, etc.) via configurable allowed email domains.
- **Novelty vs existing marketplaces:**
  1. **Multi-way cycle matching (`n = 2..4`)** instead of bilateral negotiation.
  2. **Bounded AI architecture** — LLM handles messy human language and plain-English explanations, while exact ILP/BGCC guarantees valid, auditable trades.
  3. **Trust & reliability engineering** — expected-value cycle scoring (`sum(w) * P - 0.1 * L * (1 - P)`) reduces multi-party flake cascades.
  4. **RM Value fairness indicator** — surfaces uneven swaps transparently before users commit.
- **Sustainability / viability model (zero cash handling in app):**
  - Low serverless operating cost (Firebase Spark/Blaze free tier covers early campus scale; `google/gemini-2.5-flash-lite` keeps per-preference normalization cost minimal; incremental graph cache cuts compute).
  - Potential future sustainability paths: university student-affairs / green-campus sponsorship, optional campus club event hosting ("Swap Day"), or freemium verified org listings.

---

## 3. Social Impact, Ethics & PDPA 2010 Compliance

### Personal Data Protection Act 2010 (Malaysia)
- **Data minimisation:** Email addresses are used strictly for Firebase Authentication (`@qiu.edu.my` verification) and are **not** stored inside public `users/{uid}` documents.
- **Consent & transparency:** `consent_gate.dart` (`kConsentVersion = 2`) presents an explicit notice before app access covering stored data, 30-day chat retention, anonymised AI processing, and deletion request instructions.
- **Access control:** Enforced server-side via `firestore.rules` (verified by **87 passing emulator tests**) — blocking collection enumeration of `users`, restricting `matches` to cycle participants, restricting `chats` to adjacent pairs, and denying all client access to `reliability` and `graphCache`.
- **Safe sample data:** `seed_demo.py` and `experiments/synth.py` use exclusively synthetic accounts and items (zero real student PII).
- **Survey ethics:** `survey/SURVEY.md` collects anonymous responses only (no names or student IDs).

### AI Transparency & Safety-by-Design
- **Bounded AI role:** Disclosed in-app and in documentation — AI never invents users/items or forces matches.
- **Privacy in prompts:** `ai_cycle_evaluator.py` replaces real names/UIDs with `Member A/B/C` per call and never exposes non-participants' details.
- **Prompt-injection mitigation:** `prompt_safety.py` normalises text (NFKC), strips invisible/bidi/control characters, filters instruction-like strings, and wraps user text in `<untrusted>` tags (reducing verbatim attacker text reaching the prompt from `58/60` to `6/60` trials, `0` unwrapped).
- **Physical safety:** Zero in-app payment/escrow (eliminates advance-fee scams), public campus meetup picker, safety tips bottom sheet, and decline-anytime controls.

### Known Ethical & Technical Limitations (be honest in Ch. 6)
- Weights are currently heuristic estimates pending QIU student survey calibration (`N = 20–30`).
- Account deletion is currently handled as a documented administrator request rather than a self-service button.
- Reviews remain readable to all verified QIU users for trust transparency.
- Chat images are currently stored as compressed base64 inside Firestore rather than Firebase Storage.

---

## 4. UN Sustainable Development Goals (SDG) Alignment

| SDG | Relevance to SwapCycle |
|---|---|
| **SDG 12 — Responsible Consumption and Production** *(Primary)* | Extends the useful lifecycle of student items (textbooks, electronics, bikes, instruments) via cashless multi-way reuse, reducing e-waste and landfill waste on campus. |
| **SDG 11 — Sustainable Cities and Communities** *(Secondary)* | Promotes localised campus circular exchange with public, walkable handover spots. |
| **SDG 10 — Reduced Inequalities** *(Secondary)* | Enables students with limited disposable income to acquire needed study/hobby items without cash outlay. |
