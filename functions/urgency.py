"""Urgency as a bounded edge-weight multiplier (fix 3, flaws F01/F02/F19).

Before: any urgency/notes text switched the matcher from the exact ILP to
greedy and let an LLM pick among cycles, so self-reported text steered who
got matched. Now urgency only scales the weight of the edges leading INTO an
urgent user's wanted item by at most `max_boost` (10%), the ILP always runs,
and the LLM only explains the result afterwards.

Edge u -> v means "u receives v's listing", so the urgent user is the edge's
tail (u).

'high' is rate limited: a user who got a high boost in the last
`high_cooldown_days` is treated as medium. The last use is kept in the
backend-only reliability/{uid} document (field highUrgencyAt), which clients
cannot write.
"""
from datetime import datetime, timedelta, timezone

from matching_config import DEFAULT_URGENCY

LEVELS = ("low", "medium", "high")
RELIABILITY = "reliability"
FIELD = "highUrgencyAt"


def urgency_levels(preferences):
    """{uid: 'low'|'medium'|'high'} from normalised preferences; users with
    no (or an unrecognised) urgency are left out."""
    out = {}
    for pref in preferences:
        uid = pref.get("userId")
        norm = pref.get("normalized") or {}
        if not uid or not isinstance(norm, dict):
            continue
        level = str(norm.get("urgency", "none")).strip().lower()
        if level in LEVELS:
            out[uid] = level
    return out


def _now(now):
    return now or datetime.now(timezone.utc)


def _as_aware(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def recent_high_users(db, levels, now=None, cfg=DEFAULT_URGENCY):
    """Users asking for 'high' who already used it inside the cooldown.
    Reads one document per high-urgency user, nobody else."""
    now = _now(now)
    window = timedelta(days=cfg.high_cooldown_days)
    limited = set()
    for uid, level in levels.items():
        if level != "high":
            continue
        snap = db.collection(RELIABILITY).document(uid).get()
        if not snap.exists:
            continue
        used = _as_aware((snap.to_dict() or {}).get(FIELD))
        if used is not None and now - used < window:
            limited.add(uid)
    return limited


def effective_levels(levels, limited):
    """Apply the rate limit: a limited 'high' counts as 'medium'."""
    return {
        u: ("medium" if lv == "high" and u in limited else lv)
        for u, lv in levels.items()
    }


def apply_urgency(G, levels, cfg=DEFAULT_URGENCY):
    """Multiply each outgoing edge of an urgent user by 1 + boost, in place.
    The original weight is kept as edge attribute `base_weight`. Returns
    {uid: boost} for the users that were actually boosted."""
    applied = {}
    for uid, level in levels.items():
        boost = cfg.max_boost * cfg.fraction(level)
        if boost <= 0 or uid not in G:
            continue
        touched = False
        for _, _, data in G.out_edges(uid, data=True):
            base = data.get("base_weight", data.get("weight", 0.0))
            data["base_weight"] = base
            data["weight"] = base * (1.0 + boost)
            touched = True
        if touched:
            applied[uid] = boost
    return applied


def record_high_use(db, uids, now=None):
    """Remember that these users just used their 'high' allowance."""
    now = _now(now)
    for uid in uids:
        db.collection(RELIABILITY).document(uid).set(
            {FIELD: now}, merge=True
        )
