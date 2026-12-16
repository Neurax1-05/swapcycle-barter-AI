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

TERMINAL_STATUSES = ("completed", "declined", "expired")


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


def outcome_events(match, cfg=DEFAULT_RELIABILITY):
    """Score changes a finished match implies: [(uid, kind, delta), ...].
    Pure; unknown or open statuses return []. A declined match with no
    `declinedBy` (written before that field existed) blames nobody."""
    status = match.get("status")
    cycle = list(match.get("cycle") or [])
    confirmations = match.get("confirmations") or {}

    if status == "completed":
        return [(u, "completed", cfg.completion) for u in cycle]

    if status == "declined":
        decliner = match.get("declinedBy")
        if decliner not in cycle:
            return []
        if confirmations.get(decliner) is True:
            return [(decliner, "flake", cfg.flake)]
        return [(decliner, "early_decline", cfg.early_decline)]

    if status == "expired" and match.get("expiredFrom") == "confirmed":
        # Everyone confirmed; blame only those who never marked receipt.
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


def _apply_txn(transaction, db, match_ref, now, cfg):
    """Reads first, then writes (Firestore transaction rule)."""
    snap = match_ref.get(transaction=transaction)
    if not snap.exists:
        return None
    match = snap.to_dict() or {}
    if match.get("penaltiesApplied") is not False:
        return None  # already scored, or a pre-reliability match

    events = outcome_events(match, cfg)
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
