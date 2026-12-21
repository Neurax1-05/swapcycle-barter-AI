"""
SwapCycle - reliability score.

A score from 0 to 100 per user, kept in the backend-only collection
`reliability/{uid}` (firestore.rules gives clients no access to it, and the
`users` collection is client-writable, so it must not live there).

How it is used
--------------
* p_from_score(score)  -> no-show probability, fed to select_cycles(node_p=...)
  so a cycle's value is its expected value (see cycle_arbitration.cycle_value).
* make_cycle_ok(scores) -> probation rule: a user below `probation_below` can
  only be placed in a 2-cycle with a partner at or above
  `probation_partner_min`. Everyone else is weighted softly, never banned.

How it changes
--------------
Every match that reaches a final status (completed / declined / expired) is
scored exactly once (see process_match_outcomes):

    completed                      +completion   for every member
    declined, decliner never confirmed   early_decline for the decliner
    declined, decliner had confirmed     flake          for the decliner
    expired, member never confirmed      ghost          for that member

plus a passive +weekly_gain per full week while below weekly_cap. The
`penaltiesApplied` flag on the match, set in the same transaction as the
score updates, makes a re-run a no-op.

Matches created before this module existed have no `penaltiesApplied` field
and are never scored.
"""

from datetime import datetime, timedelta, timezone

from firebase_admin import firestore

from matching_config import DEFAULT_RELIABILITY

RELIABILITY = "reliability"
WEEK = timedelta(days=7)

TERMINAL_STATUSES = ("completed", "declined", "expired", "disputed")


# ------------------------------------------------------------------
# Reputation v2 helpers (P1.4 & P1.5: Beta score, anti-farming, rings)
# ------------------------------------------------------------------

def beta_score(successes, failures, prior_alpha=2.0, prior_beta=1.0):
    """Bayesian Beta reputation mapped to 0..100.

    Returns 100 * (successes + prior_alpha) / (successes + failures + prior_alpha + prior_beta).
    New accounts (0, 0) start at 66.7, avoiding inflated 100s after a single swap.
    """
    s = max(0.0, float(successes))
    f = max(0.0, float(failures))
    total = s + f + prior_alpha + prior_beta
    if total <= 0:
        return 0.0
    return 100.0 * (s + prior_alpha) / total


def beta_no_show_prob(successes, failures, prior_alpha=2.0, prior_beta=1.0):
    """Estimated no-show probability from Beta posterior mean."""
    return max(0.04, min(0.95, 1.0 - beta_score(successes, failures, prior_alpha, prior_beta) / 100.0))


def partner_credit(base_gain, prior_swaps_with_partner):
    """Halve completion credit for each repeat swap with the same partner.

    0 prior swaps -> full credit; 1 -> 50%; 2 -> 25%; 3 -> 12.5%, etc.
    """
    repeats = max(0, int(prior_swaps_with_partner))
    return float(base_gain) / (2.0 ** repeats)


def cap_weekly_gain(requested_gain, gained_this_week, weekly_cap=DEFAULT_RELIABILITY.weekly_completion_cap):
    """Cap total completion reputation gained within a rolling 7-day window."""
    if requested_gain <= 0:
        return 0.0
    remaining = max(0.0, float(weekly_cap) - max(0.0, float(gained_this_week)))
    return min(float(requested_gain), remaining)


def streak_ghost_penalty(streak, base_penalty=None, cap=None):
    """Escalating ghost penalty: 3 -> 6 -> 12 (capped) for consecutive ghosts."""
    base = abs(DEFAULT_RELIABILITY.ghost if base_penalty is None else float(base_penalty))
    limit = abs(DEFAULT_RELIABILITY.ghost_streak_cap if cap is None else float(cap))
    s = max(1, int(streak))
    return -min(limit, base * (2 ** (s - 1)))


def trust_tier(score, distinct_partners=0, cfg=DEFAULT_RELIABILITY):
    """Coarse trust tier shown to users on the confirm screen."""
    if score >= cfg.established_min_score and distinct_partners >= cfg.established_min_partners:
        return "Established"
    return "New"


def detect_collusion_rings(completed_matches, min_swaps=3, min_internal_ratio=0.75):
    """Flag dense user clusters that mostly trade with each other.

    Examines completed match pairs; returns a list of dicts:
    [{"members": [...], "internal_swaps": int, "external_swaps": int, "internal_ratio": float}].
    """
    from collections import Counter, defaultdict

    adj = defaultdict(Counter)
    for m in completed_matches:
        if m.get("status") != "completed":
            continue
        cycle = sorted({str(u) for u in (m.get("cycle") or [])})
        if len(cycle) < 2:
            continue
        for i in range(len(cycle)):
            for j in range(i + 1, len(cycle)):
                a, b = cycle[i], cycle[j]
                adj[a][b] += 1
                adj[b][a] += 1

    # Connected components of edges with repeated swaps (>= 2)
    repeat_adj = {
        u: {v for v, c in nbrs.items() if c >= 2}
        for u, nbrs in adj.items()
    }
    visited, rings = set(), []
    for start in sorted(repeat_adj.keys()):
        if start in visited or not repeat_adj[start]:
            continue
        comp, stack = set(), [start]
        while stack:
            u = stack.pop()
            if u in visited:
                continue
            visited.add(u)
            comp.add(u)
            stack.extend(v for v in repeat_adj[u] if v not in visited)
        if len(comp) < 2:
            continue
        internal, external = 0, 0
        for u in comp:
            for v, c in adj[u].items():
                if v in comp:
                    internal += c
                else:
                    external += c
        internal //= 2  # undirected pairs counted twice
        total = internal + external
        if internal >= min_swaps and total > 0:
            ratio = internal / total
            if ratio >= min_internal_ratio:
                rings.append({
                    "members": sorted(comp),
                    "internal_swaps": internal,
                    "external_swaps": external,
                    "internal_ratio": round(ratio, 3),
                })
    return rings


# ------------------------------------------------------------------
# Pure helpers
# ------------------------------------------------------------------

def clamp_score(score, cfg=DEFAULT_RELIABILITY):
    return max(cfg.min_score, min(cfg.max_score, float(score)))


def p_from_score(score, cfg=DEFAULT_RELIABILITY):
    """No-show probability: floor + span * ((100 - s) / 100) ** exponent."""
    s = clamp_score(score, cfg)
    frac = (cfg.max_score - s) / (cfg.max_score - cfg.min_score)
    return cfg.p_floor + cfg.p_span * frac ** cfg.p_exponent


def node_probabilities(scores, cfg=DEFAULT_RELIABILITY):
    return {u: p_from_score(s, cfg) for u, s in scores.items()}


def in_probation(score, cfg=DEFAULT_RELIABILITY):
    return score < cfg.probation_below


def make_cycle_ok(scores, cfg=DEFAULT_RELIABILITY):
    """Probation rule as a predicate for select_cycles(cycle_ok=...).
    Users missing from `scores` count as new accounts (start_score)."""

    def score_of(u):
        return scores.get(u, cfg.start_score)

    def ok(cycle):
        flagged = [u for u in cycle if in_probation(score_of(u), cfg)]
        if not flagged:
            return True
        if len(cycle) != 2 or len(flagged) != 1:
            return False
        partner = cycle[0] if cycle[1] == flagged[0] else cycle[1]
        return score_of(partner) >= cfg.probation_partner_min

    return ok


def weekly_accrual(score, last, now, cfg=DEFAULT_RELIABILITY):
    """Passive recovery. Returns (new_score, new_last).

    +weekly_gain per FULL week since `last`, but only up to weekly_cap: a
    user already at or above the cap gains nothing passively, and the cap is
    never exceeded. `last` advances by whole weeks so partial weeks are not
    lost."""
    if last is None:
        return score, now
    weeks = int((now - last) // WEEK)
    if weeks <= 0:
        return score, last
    new_last = last + weeks * WEEK
    if score >= cfg.weekly_cap:
        return score, new_last
    return min(cfg.weekly_cap, score + weeks * cfg.weekly_gain), new_last


def _mutual_link_incomplete(match):
    """Return givers whose handover was NOT confirmed on a link where
    the receiver didn't get their item (or the giver never tapped handed over).
    """
    exchanges = match.get("exchanges") or []
    handovers = match.get("handovers")
    if not isinstance(handovers, dict) or not exchanges:
        return None
    missing_givers = []
    for e in exchanges:
        if not isinstance(e, dict):
            continue
        giver = e.get("toUser")
        if giver and handovers.get(giver) is not True and giver not in missing_givers:
            missing_givers.append(giver)
    return missing_givers


def outcome_events(match, cfg=DEFAULT_RELIABILITY):
    """Score changes a finished match implies: [(uid, kind, delta), ...].
    Pure; unknown or open statuses return [].

    P0.1 mutual handover & dispute protections:
      * status == 'disputed': blames accused upstream giver(s) with
        `misrepresentation` (-15), never the victim/reporter.
      * status == 'declined' with a dispute active on another member:
        does NOT penalize the victim who leaves the compromised match.
      * status == 'completed': if `handovers` is tracked, credits a user only
        when every link involving them has both handover AND receipt.
      * status == 'expired' from 'confirmed': when `handovers` is tracked,
        blames the giver who never handed over instead of blaming the victim
        who never received!
    """
    status = match.get("status")
    cycle = list(match.get("cycle") or [])
    confirmations = match.get("confirmations") or {}

    if status == "disputed":
        disputes = match.get("disputes") or {}
        accused = set()
        if isinstance(disputes, dict):
            for info in disputes.values():
                if isinstance(info, dict) and info.get("accusedUid") in cycle:
                    accused.add(info["accusedUid"])
        if not accused:
            # Fallback: inspect exchanges where handover is missing.
            missing = _mutual_link_incomplete(match) or []
            accused.update(u for u in missing if u in cycle)
        return [(u, "misrepresentation", cfg.misrepresentation) for u in sorted(accused)]

    if status == "completed":
        handovers = match.get("handovers")
        receipts = match.get("receipts") or {}
        if isinstance(handovers, dict) and match.get("requireMutual"):
            ok = [u for u in cycle if handovers.get(u) is True and receipts.get(u) is True]
            if len(ok) != len(cycle):
                return []
        return [(u, "completed", cfg.completion) for u in cycle]

    if status == "declined":
        decliner = match.get("declinedBy")
        if decliner not in cycle:
            return []
        # P1.5: do not penalize a member who leaves because another member was reported.
        disputes = match.get("disputes") or {}
        if isinstance(disputes, dict) and any(
            isinstance(info, dict) and info.get("accusedUid") not in (None, decliner)
            for info in disputes.values()
        ):
            return []
        if confirmations.get(decliner) is True:
            return [(decliner, "flake", cfg.flake)]
        return [(decliner, "early_decline", cfg.early_decline)]

    if status == "expired" and match.get("expiredFrom") == "confirmed":
        # P0.1: when per-link handovers are tracked, blame givers who never
        # handed over (defectors), NOT victims waiting for an item.
        missing_givers = _mutual_link_incomplete(match)
        if missing_givers is not None:
            if missing_givers:
                return [(u, "flake", cfg.flake) for u in missing_givers if u in cycle]
            receipts = match.get("receipts") or {}
            return [
                (u, "ghost", cfg.ghost)
                for u in cycle
                if receipts.get(u) is not True
            ]
        # Legacy matches without `handovers`: keep prior behaviour.
        receipts = match.get("receipts") or {}
        return [
            (u, "ghost", cfg.ghost)
            for u in cycle
            if receipts.get(u) is not True
        ]

    if status == "expired":
        return [
            (u, "ghost", cfg.ghost)
            for u in cycle
            if confirmations.get(u) is not True
        ]

    return []


_COUNTER = {
    "completed": "completed",
    "early_decline": "earlyDeclines",
    "flake": "flakes",
    "ghost": "ghosts",
    "misrepresentation": "misrepresentations",
}


# ------------------------------------------------------------------
# Firestore side
# ------------------------------------------------------------------

def _now(now):
    return now or datetime.now(timezone.utc)


def _as_aware(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _new_doc(now, cfg):
    return {
        "score": cfg.start_score,
        "createdAt": now,
        "lastWeeklyAt": now,
        "updatedAt": now,
        "completed": 0,
        "earlyDeclines": 0,
        "flakes": 0,
        "ghosts": 0,
    }


def fetch_scores(db, uids, now=None, cfg=DEFAULT_RELIABILITY, persist=True):
    """{uid: score} for every uid, with passive recovery applied.

    Users with no document yet are new accounts: they get start_score and,
    when `persist`, a document is created so their weekly recovery clock
    starts. With persist=False (dry runs) nothing is written."""
    now = _now(now)
    coll = db.collection(RELIABILITY)
    scores = {}
    for uid in uids:
        ref = coll.document(uid)
        snap = ref.get()
        if not snap.exists:
            scores[uid] = cfg.start_score
            if persist:
                ref.set(_new_doc(now, cfg))
            continue
        data = snap.to_dict() or {}
        score = clamp_score(data.get("score", cfg.start_score), cfg)
        last = _as_aware(data.get("lastWeeklyAt")) or now
        new_score, new_last = weekly_accrual(score, last, now, cfg)
        scores[uid] = new_score
        if persist and (new_score != score or new_last != last):
            ref.update(
                {"score": new_score, "lastWeeklyAt": new_last, "updatedAt": now}
            )
    return scores


def _adjust_delta(doc, kind, delta, uid, cycle_members, now):
    """Anti-farming and escalation, applied to one user's score change.

    completed: credit halves per earlier swap with the same partner (worst
      partner in the cycle counts), and total credit per rolling week is
      capped. Mutates `doc` (partnerSwaps, weekStart, weekGain, ghostStreak).
    ghost: penalty escalates 3, 6, 12 with consecutive ghosts; any completed
      swap resets the streak.
    """
    if kind == "completed":
        partners = doc.get("partnerSwaps")
        partners = dict(partners) if isinstance(partners, dict) else {}
        others = [m for m in cycle_members if m != uid]
        repeats = max((int(partners.get(m, 0)) for m in others), default=0)
        gain = partner_credit(delta, repeats)
        start = _as_aware(doc.get("weekStart"))
        if start is None or (now - start).total_seconds() >= 7 * 86400:
            start, week_gain = now, 0.0
        else:
            week_gain = float(doc.get("weekGain", 0.0))
        gain = cap_weekly_gain(gain, week_gain)
        for m in others:
            partners[m] = int(partners.get(m, 0)) + 1
        doc.update(
            partnerSwaps=partners,
            weekStart=start,
            weekGain=week_gain + gain,
            ghostStreak=0,
        )
        return gain
    if kind == "ghost":
        streak = int(doc.get("ghostStreak", 0)) + 1
        doc["ghostStreak"] = streak
        return streak_ghost_penalty(streak, base_penalty=delta)
    return delta


def _apply_txn(transaction, db, match_ref, now, cfg):
    """Reads first, then writes (Firestore transaction rule)."""
    snap = match_ref.get(transaction=transaction)
    if not snap.exists:
        return None
    match = snap.to_dict() or {}
    if match.get("penaltiesApplied") is not False:
        return None  # already scored, or a pre-reliability match

    events = outcome_events(match, cfg)
    cycle_members = list(match.get("cycle") or [])
    refs = {u: db.collection(RELIABILITY).document(u) for u, _, _ in events}
    current = {
        u: ref.get(transaction=transaction) for u, ref in refs.items()
    }

    for uid, kind, delta in events:
        snap_u = current[uid]
        doc = (snap_u.to_dict() or {}) if snap_u.exists else _new_doc(now, cfg)
        score = clamp_score(doc.get("score", cfg.start_score), cfg)
        last = _as_aware(doc.get("lastWeeklyAt")) or now
        # Credit passive recovery up to now first, so it is not counted
        # again on top of this event later.
        score, last = weekly_accrual(score, last, now, cfg)
        delta = _adjust_delta(doc, kind, delta, uid, cycle_members, now)
        score = clamp_score(score + delta, cfg)
        doc.update({"score": score, "lastWeeklyAt": last, "updatedAt": now})
        counter = _COUNTER[kind]
        doc[counter] = int(doc.get(counter, 0)) + 1
        transaction.set(refs[uid], doc)

    transaction.update(
        match_ref,
        {"penaltiesApplied": True, "penaltiesAppliedAt": now},
    )
    return len(events)


def apply_match_outcome(db, match_id, now=None, cfg=DEFAULT_RELIABILITY):
    """Score one finished match, atomically and at most once. Returns the
    number of score changes made (0 when the outcome blames and credits
    nobody), or None if the match was already scored / not eligible."""
    now = _now(now)
    match_ref = db.collection("matches").document(match_id)
    transaction = db.transaction()
    return firestore.transactional(_apply_txn)(
        transaction, db, match_ref, now, cfg
    )


def retire_fulfilled_preferences(db, uids, completed_at):
    """A completed trade fulfils the members' earlier wants: mark their
    processed preferences submitted before it as 'fulfilled', so they never
    match again (this replaces re-reading every completed match forever).
    Returns how many were retired."""
    completed_at = _as_aware(completed_at)
    if completed_at is None:
        return 0
    retired = 0
    for uid in uids:
        docs = (
            db.collection("preferences")
            .where("userId", "==", uid)
            .where("status", "==", "processed")
            .stream()
        )
        for p in docs:
            submitted = _as_aware((p.to_dict() or {}).get("submittedAt"))
            if submitted is not None and submitted <= completed_at:
                db.collection("preferences").document(p.id).update(
                    {"status": "fulfilled"}
                )
                retired += 1
    return retired


def process_match_outcomes(db, now=None, cfg=DEFAULT_RELIABILITY):
    """Housekeeping step: score every finished match not yet scored.

    Only matches carrying `penaltiesApplied: False` are looked at (save_matches
    writes it on creation), so the query stays small and old matches are
    never scored retroactively. One bad match never blocks the others.
    Returns the number of matches scored."""
    now = _now(now)
    scored = 0
    docs = (
        db.collection("matches")
        .where("penaltiesApplied", "==", False)
        .stream()
    )
    for doc in docs:
        data = doc.to_dict() or {}
        if data.get("status") not in TERMINAL_STATUSES:
            continue
        try:
            if apply_match_outcome(db, doc.id, now, cfg) is not None:
                scored += 1
                if data.get("status") == "completed":
                    try:
                        retire_fulfilled_preferences(
                            db,
                            data.get("cycle") or [],
                            getattr(doc, "update_time", None),
                        )
                    except Exception as exc:
                        print(f"    WARNING: could not retire wants: {exc}")
        except Exception as exc:
            print(f"    WARNING: could not score match {doc.id}: {exc}")
    if scored:
        print(f"    {scored} finished match(es) scored for reliability.")
    return scored
