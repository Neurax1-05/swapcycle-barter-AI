import argparse
import hashlib
import os
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import firebase_admin
import networkx as nx
from firebase_admin import credentials, firestore

from ai_preference import NeedsClarification, normalize_preference

from bgcc_prototype import (
    bounded_greedy_cycle_cover,
    cycle_weight,
    egalitarian_score,
    find_cycles,
)

from matching_config import (
    DEFAULT_RELIABILITY,
    DEFAULT_URGENCY,
    DEFAULT_WEIGHTS,
    engine_from_env,
    weights_from_env,
)
from reliability import (
    fetch_scores,
    make_cycle_ok,
    node_probabilities,
    process_match_outcomes,
)
from incremental_graph import (
    Hooks,
    code_fingerprint,
    config_signature,
    graphs_equal,
    incremental_edges,
    load_cache,
    save_cache,
)
from listing_value import fill_missing_values
from fairness import (
    imbalance_penalty,
    trusted_cycle_fairness,
    value_gate_ok,
)
from urgency import (
    apply_urgency,
    effective_levels,
    recent_high_users,
    record_high_use,
    urgency_levels,
)
from cycle_arbitration import (
    cycle_value,
    explain_cycles,
    edge_tiebreak,
    build_context,
    build_labels,
    make_anonymous_arbiter,
    select_cycles,
)


# ============================================================
# OPTIONAL AI CYCLE EVALUATOR
# ============================================================

try:
    from ai_cycle_evaluator import MODEL as AI_MODEL
    from ai_cycle_evaluator import evaluate_candidates

    AI_EVALUATOR_AVAILABLE = True

except Exception:
    AI_MODEL = ""
    AI_EVALUATOR_AVAILABLE = False


# ============================================================
# CONFIG
# ============================================================

SERVICE_ACCOUNT_PATH = os.getenv(
    "SERVICE_ACCOUNT_PATH",
    "serviceAccountKey.json",
)

CONDITION_RANK = {
    "poor": 0,
    "fair": 1,
    "good": 2,
    "like new": 3,
    "like_new": 3,
    "new": 4,
    "any": 0,
}

EDGE_WEIGHT_THRESHOLD = DEFAULT_WEIGHTS.threshold  # see matching_config.py

# Categories so wide that "same category" says almost nothing (a phone and
# a pair of headphones are both "electronics"). For these the listing must
# also hit the wanted item or one of the keywords to count as relevant.
BROAD_CATEGORIES = {
    "electronics",
    "clothing",
    "other",
    "misc",
    "general",
}

# Accessory / junk qualifiers (P1.6). A listing carrying one of these words
# does NOT satisfy a want for the main product unless the buyer explicitly
# asked for that word.
ACCESSORY_STOPLIST = {
    "pick", "picks", "case", "strap", "box", "charger", "cable", "cover",
    "sleeve", "manual", "parts", "broken", "damaged", "empty", "stand",
    "bag", "capo", "pouch",
}
JUNK_TITLE_WORDS = {
    "lint", "junk", "trash", "dirt", "dust", "rubbish", "garbage",
    "nothing", "asdf", "qwerty", "idk", "placeholder", "n/a",
}
STUFFED_TITLE_MAX_CHARS = 55
STUFFED_TITLE_MAX_TOKENS = 6

# A pending match nobody finishes confirming is released after this long.
MATCH_TTL_HOURS = float(os.getenv("MATCH_TTL_HOURS", "72"))
# A confirmed trade nobody finishes (no receipts) is released after this long.
CONFIRMED_TTL_DAYS = float(os.getenv("CONFIRMED_TTL_DAYS", "14"))


def listing_snapshot(listing):
    """Immutable snapshot of trade-critical listing fields (P0.3)."""
    return {
        "item": str(listing.get("item", "") or "").strip(),
        "category": str(listing.get("category", "") or "").strip().lower(),
        "brand": str(listing.get("brand", "") or "").strip(),
        "condition": str(listing.get("condition", "") or "").strip().lower(),
        "valueMin": listing.get("valueMin"),
        "valueMax": listing.get("valueMax"),
        "valueSource": str(listing.get("valueSource", "") or "").strip().lower(),
    }


def listing_hash(listing):
    """SHA-256 hash of a listing's canonical snapshot (P0.3)."""
    import hashlib as _hashlib
    import json as _json

    payload = _json.dumps(listing_snapshot(listing), sort_keys=True, separators=(",", ":"))
    return _hashlib.sha256(payload.encode("utf-8")).hexdigest()


def is_accessory_mismatch(preference, listing):
    """True if listing is an accessory/broken/empty item the buyer did not ask for."""
    listing_words = _tokens(listing.get("item", ""))
    bad = listing_words & ACCESSORY_STOPLIST
    if not bad:
        return False
    want_text = " ".join([
        str(preference.get("desired_item", "") or ""),
        " ".join(str(k) for k in (preference.get("keywords") or [])),
    ])
    want_words = _tokens(want_text)
    return not bool(bad & want_words)


def is_stuffed_title(listing):
    """Heuristic detector for keyword-stuffed multi-product titles."""
    raw = str(listing.get("item", "") or "").strip()
    if len(raw) > STUFFED_TITLE_MAX_CHARS:
        return True
    return len(_tokens(raw)) > STUFFED_TITLE_MAX_TOKENS


def validate_canonical_listing(listing, expected_category=None, require_photo=False):
    """Check canonical listing constraints (P1.6). Returns (ok, reason)."""
    title = str(listing.get("item", "") or "").strip()
    if not title:
        return False, "Listing title is required."
    if is_stuffed_title(listing):
        return False, "Listing title is too long or lists multiple products (one product per listing)."
    cat = str(listing.get("category", "") or "").strip().lower()
    if expected_category and cat and cat != str(expected_category).strip().lower():
        return False, f"Category '{cat}' does not match detected category '{expected_category}'."
    if require_photo:
        photos = listing.get("photoUrls") or []
        if not isinstance(photos, list) or not any(isinstance(p, str) and p.startswith("https://") for p in photos):
            return False, "At least one HTTPS photo is required."
    return True, ""


def _tokens(text):
    return set(re.findall(r"[a-z0-9]+", str(text).lower()))


def phrase_in_text(phrase, text):
    """Whole-word match ('phone' must not hit 'headphones'). A plain
    plural ('guitars') still matches."""

    phrase = str(phrase or "").strip().lower()

    if not phrase:
        return False

    pattern = (
        r"(?<![a-z0-9])"
        + re.escape(phrase)
        + r"(?:s|es)?(?![a-z0-9])"
    )

    return re.search(pattern, str(text).lower()) is not None


# ============================================================
# CONDITION CHECK
# ============================================================

def meets_min_condition(
    actual_condition,
    minimum_condition,
):
    actual = str(
        actual_condition or ""
    ).strip().lower()

    minimum = str(
        minimum_condition or ""
    ).strip().lower()

    return CONDITION_RANK.get(
        actual,
        0,
    ) >= CONDITION_RANK.get(
        minimum,
        0,
    )


# ============================================================
# EDGE WEIGHT
# ============================================================

def compute_edge_weight(
    preference,
    listing,
    weights=None,
):
    """
    Calculate how well a listing satisfies
    a user's preference.

    Exact desired-item matches receive strong
    priority over AI category classification.
    """

    w = weights or DEFAULT_WEIGHTS

    weight = w.base

    preference_category = str(
        preference.get(
            "item_category",
            "",
        )
    ).strip().lower()

    desired_item = str(
        preference.get(
            "desired_item",
            "",
        )
    ).strip().lower()

    listing_category = str(
        listing.get(
            "category",
            "",
        )
    ).strip().lower()

    listing_item = str(
        listing.get(
            "item",
            "",
        )
    ).strip().lower()

    listing_brand = str(
        listing.get(
            "brand",
            "",
        )
    ).strip().lower()

    # Broad categories ("electronics", "other") carry no signal, so they
    # are left out of the text a wanted item / keyword is matched against.
    broad = (
        preference_category in BROAD_CATEGORIES
        or listing_category in BROAD_CATEGORIES
    )

    item_text = (
        f"{listing_item} "
        f"{listing_brand} "
        f"{'' if listing_category in BROAD_CATEGORIES else listing_category}"
    ).strip().lower()

    # ========================================================
    # EXACT DESIRED ITEM MATCH
    # ========================================================

    exact_item_match = False

    if desired_item:

        if desired_item == listing_item:
            exact_item_match = True

        elif phrase_in_text(desired_item, item_text):
            exact_item_match = True

        else:
            desired_words = _tokens(
                desired_item
            )

            listing_words = _tokens(
                item_text
            )

            if (
                desired_words
                and desired_words.issubset(
                    listing_words
                )
            ):
                exact_item_match = True

    # P1.6 anti-spoofing guards: accessories, junk words, and keyword-stuffed
    # titles cannot claim exact-item, category, or keyword credit.
    accessory_blocked = is_accessory_mismatch(preference, listing)
    stuffed = is_stuffed_title(listing)
    title_words = _tokens(listing_item)
    junk_blocked = bool(title_words) and title_words <= JUNK_TITLE_WORDS
    blocked = accessory_blocked or stuffed or junk_blocked
    # Keywords must match the item/brand text itself, never just the category dropdown.
    keyword_text = f"{listing_item} {listing_brand}".strip().lower()

    if exact_item_match and not blocked:

        # Strong exact-item match.
        weight += w.exact_item

    # ========================================================
    # CATEGORY MATCH
    # ========================================================

    elif (
        preference_category
        and listing_category
        == preference_category
        and not broad
        and not blocked
    ):

        weight += w.category

    # ========================================================
    # KEYWORD MATCH
    # ========================================================

    else:

        keywords = preference.get(
            "keywords",
            [],
        )

        matched_keyword = False

        if not blocked:
            for keyword in keywords:

                keyword = str(
                    keyword
                ).strip().lower()

                if (
                    keyword
                    and phrase_in_text(
                        keyword,
                        keyword_text,
                    )
                ):
                    matched_keyword = True
                    break

        if matched_keyword:

            weight += w.keyword

        else:

            weight -= w.no_relevance_penalty

    # ========================================================
    # BRAND
    # ========================================================

    acceptable_brands = preference.get(
        "acceptable_brands",
        [],
    )

    if not isinstance(
        acceptable_brands,
        list,
    ):
        acceptable_brands = []

    acceptable_brands = [
        str(brand)
        .strip()
        .lower()
        for brand in acceptable_brands
    ]

    if (
        acceptable_brands
        and listing_brand
        in acceptable_brands
    ):

        weight += w.brand

    # ========================================================
    # CONDITION
    # ========================================================

    minimum_condition = str(
        preference.get(
            "minimum_condition",
            "any",
        )
    ).strip().lower()

    actual_condition = str(
        listing.get(
            "condition",
            "",
        )
    ).strip().lower()

    if meets_min_condition(
        actual_condition,
        minimum_condition,
    ):

        weight += w.condition_ok

    else:

        weight -= w.condition_fail_penalty

    # ========================================================
    # FLEXIBILITY
    # ========================================================

    flexibility = preference.get(
        "flexibility",
        0.0,
    )

    try:
        flexibility = float(
            flexibility
        )

    except (
        TypeError,
        ValueError,
    ):
        flexibility = 0.0

    weight += flexibility * w.flexibility_scale

    return max(
        0.0,
        min(
            1.0,
            round(
                weight,
                2,
            ),
        ),
    )


# ============================================================
# FIREBASE INITIALIZATION
# ============================================================

def initialize_firebase():

    print(
        "[0] Initializing Firebase..."
    )

    if not os.path.exists(
        SERVICE_ACCOUNT_PATH
    ):

        print(
            "ERROR: Service account file not found: "
            f"{SERVICE_ACCOUNT_PATH}"
        )

        sys.exit(1)

    if not firebase_admin._apps:

        cred = credentials.Certificate(
            SERVICE_ACCOUNT_PATH
        )

        firebase_admin.initialize_app(
            cred
        )

    db = firestore.client()

    print(
        "    Firebase initialized successfully."
    )

    return db


# ============================================================
# FETCH ACTIVE LISTINGS
# ============================================================

def fetch_active_listings(db):

    print(
        "[1] Fetching active listings..."
    )

    listings = []

    docs = (
        db.collection("listings")
        .where(
            "status",
            "==",
            "active",
        )
        .stream()
    )

    for doc in docs:

        data = doc.to_dict() or {}

        listing = {
            "id": doc.id,
            "ownerId": data.get(
                "ownerId",
                "",
            ),
            "item": data.get(
                "item",
                "",
            ),
            "category": data.get(
                "category",
                "",
            ),
            "brand": data.get(
                "brand",
                "",
            ),
            "condition": data.get(
                "condition",
                "",
            ),
            "status": data.get(
                "status",
                "active",
            ),
            "createdAt": data.get("createdAt"),
            # 'ai' | 'user' | '' (no value range yet; see listing_value.py)
            "valueSource": data.get(
                "valueSource",
                "",
            ),
        }

        listings.append(
            listing
        )

    print(
        f"    {len(listings)} active listing(s) found."
    )

    return listings


MAX_LISTINGS_PER_USER = int(os.getenv("SWAP_MAX_LISTINGS_PER_USER", "20"))


def cap_listings_per_owner(listings, cap=None):
    """Keep each owner's oldest `cap` active listings. Rules cannot count
    documents, so this bounds how much one account can stuff into the graph
    (and how many AI value estimates it can cost)."""
    cap = MAX_LISTINGS_PER_USER if cap is None else cap
    if cap <= 0:
        return listings
    def stamp(listing):
        t = timestamp_value(listing.get("createdAt"))
        return t if isinstance(t, (int, float)) else 0

    ordered = sorted(listings, key=lambda l: (stamp(l), str(l.get("id", ""))))
    seen = {}
    kept = []
    for listing in ordered:
        owner = listing.get("ownerId", "")
        seen[owner] = seen.get(owner, 0) + 1
        if seen[owner] <= cap:
            kept.append(listing)
    dropped = len(listings) - len(kept)
    if dropped:
        print(f"    {dropped} listing(s) over the per-user cap ignored.")
    return kept


# ============================================================
# FETCH PREFERENCES
# ============================================================

def fetch_preferences(db):

    print(
        "[2] Fetching preferences..."
    )

    pending = []
    processed = []

    try:

        docs = (
            db.collection("preferences")
            .where(
                "status",
                "in",
                [
                    "pending",
                    "processed",
                ],
            )
            .stream()
        )

        for doc in docs:

            data = doc.to_dict() or {}

            preference = {
                "id": doc.id,
                **data,
            }

            status = data.get(
                "status"
            )

            if status == "pending":

                pending.append(
                    preference
                )

            elif status == "processed":

                processed.append(
                    preference
                )

    except Exception as e:

        print(
            "    Combined preference query failed."
        )

        print(
            "    Falling back to all preferences."
        )

        print(
            f"    Reason: {e}"
        )

        pending = []
        processed = []

        docs = (
            db.collection(
                "preferences"
            )
            .stream()
        )

        for doc in docs:

            data = doc.to_dict() or {}

            preference = {
                "id": doc.id,
                **data,
            }

            status = data.get(
                "status"
            )

            if status == "pending":

                pending.append(
                    preference
                )

            elif status == "processed":

                processed.append(
                    preference
                )

    print(
        f"    {len(pending)} pending preference(s) found."
    )

    print(
        f"    {len(processed)} processed preference(s) found."
    )

    return (
        pending,
        processed,
    )


# ============================================================
# SUPERSEDE OLD PREFERENCES
# ============================================================

def supersede_old_preferences(db, processed, batch_size=400):
    """Mark every processed preference that a newer processed one of the same
    user replaces as status 'superseded'.

    Only the latest preference per user is ever matched, but the query for
    'processed' ones used to read every preference ever submitted, so each run
    got slower with history. Superseded ones drop out of that query. Nothing
    is deleted and the preference text stays readable. Returns how many were
    marked."""
    keep = {
        p["id"]: p for p in select_latest_preferences(processed) if p.get("id")
    }
    keep_ids = set(keep)
    old = [
        p for p in processed
        if p.get("userId") and p.get("id") and p["id"] not in keep_ids
    ]
    done = 0
    for i in range(0, len(old), batch_size):
        batch = db.batch()
        chunk = old[i:i + batch_size]
        for p in chunk:
            batch.update(
                db.collection("preferences").document(p["id"]),
                {"status": "superseded"},
            )
        batch.commit()
        done += len(chunk)
    if done:
        print(f"    {done} older preference(s) marked superseded.")
    return done


# ============================================================
# NORMALIZE PENDING PREFERENCES
# ============================================================

MAX_NORMALIZE_ATTEMPTS = 3          # then the preference is marked 'failed'
NORMALIZE_WORKERS = int(os.getenv("SWAP_LLM_WORKERS", "6"))
NORMALIZE_BUDGET_SECONDS = float(os.getenv("SWAP_NORMALIZE_BUDGET", "180"))


def _normalize_one(preference):
    """LLM call only (no Firestore) so it is safe to run in a thread."""
    normalized = normalize_preference(preference.get("rawText", ""))
    if normalized is None:
        raise ValueError("AI returned no normalized preference.")
    return normalized


def normalize_pending(
    db,
    pending,
):
    """
    Normalise pending preferences with bounded concurrency.

    * LLM calls run in a small thread pool (was: one blocking call at a time).
    * A wall-clock budget stops new work before the Cloud Function timeout;
      anything not reached stays 'pending' for the next run.
    * Each failure bumps `normalizeAttempts`; after MAX_NORMALIZE_ATTEMPTS the
      preference is marked 'failed' so one bad row stops costing an LLM call
      (and up to 60s) on every future run.
    """
    print(
        "[3] Normalizing pending preferences via AI..."
    )

    processed = []
    deadline = time.monotonic() + NORMALIZE_BUDGET_SECONDS

    # Cost guard: only each user's newest pending request is sent to the LLM;
    # older pending ones are superseded without a call.
    newest = {}
    for p in pending:
        uid = p.get("userId") or p.get("id")
        if uid not in newest or timestamp_value(p.get("submittedAt")) >= timestamp_value(newest[uid].get("submittedAt")):
            newest[uid] = p
    keep_ids = {p.get("id") for p in newest.values()}
    for p in pending:
        if p.get("id") not in keep_ids:
            try:
                db.collection("preferences").document(p["id"]).update({"status": "superseded"})
            except Exception as exc:
                print(f"    Could not supersede {p.get('id')}: {exc}")
    pending = [p for p in pending if p.get("id") in keep_ids]

    def work(preference):
        if time.monotonic() > deadline:
            return preference, None, "skipped: time budget used"
        try:
            return preference, _normalize_one(preference), None
        except Exception as e:
            return preference, None, e

    workers = max(1, min(NORMALIZE_WORKERS, len(pending) or 1))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, pending))

    for preference, normalized, error in results:

        doc_id = preference.get("id", "")
        ref = db.collection("preferences").document(doc_id)

        if error is None:
            ref.update({"normalized": normalized, "status": "processed"})
            preference["normalized"] = normalized
            preference["status"] = "processed"
            processed.append(preference)
            print(f"    Successfully normalized {doc_id}.")
            continue

        if isinstance(error, str):  # skipped, not a failure
            print(f"    {doc_id}: {error}")
            continue

        if isinstance(error, NeedsClarification):
            # Not a failure and not worth retrying: tell the user what to fix.
            # They submit a new, more specific request.
            try:
                ref.update(
                    {
                        "status": "needs_clarification",
                        "clarification": error.message,
                    }
                )
                # The user replaced their want, so the old one must not match.
                for old in (
                    db.collection("preferences")
                    .where("userId", "==", preference.get("userId"))
                    .where("status", "==", "processed")
                    .stream()
                ):
                    db.collection("preferences").document(old.id).update(
                        {"status": "superseded"}
                    )
            except Exception as exc:
                print(f"    Could not record clarification for {doc_id}: {exc}")
            print(f"    {doc_id}: needs clarification ({error.message})")
            continue

        attempts = int(preference.get("normalizeAttempts") or 0) + 1
        update = {"normalizeAttempts": attempts}
        if attempts >= MAX_NORMALIZE_ATTEMPTS:
            update["status"] = "failed"
        try:
            ref.update(update)
        except Exception as exc:
            print(f"    Could not record failure for {doc_id}: {exc}")
        print(
            f"    WARNING: Failed to normalize {doc_id} "
            f"(attempt {attempts}/{MAX_NORMALIZE_ATTEMPTS}): {error}"
        )

    print(
        f"    {len(processed)} new preference(s) normalized."
    )

    return processed


# ============================================================
# TIMESTAMP SORT VALUE
# ============================================================

def timestamp_value(value):

    if value is None:
        return 0

    try:
        return value.timestamp()

    except Exception:
        pass

    return str(value)


# ============================================================
# SELECT LATEST PREFERENCE PER USER
# ============================================================

def select_latest_preferences(
    preferences,
):

    latest_by_user = {}

    for preference in preferences:

        user_id = preference.get(
            "userId",
            "",
        )

        if not user_id:
            continue

        current = latest_by_user.get(
            user_id
        )

        if current is None:

            latest_by_user[
                user_id
            ] = preference

            continue

        current_time = timestamp_value(
            current.get(
                "submittedAt"
            )
        )

        new_time = timestamp_value(
            preference.get(
                "submittedAt"
            )
        )

        if new_time >= current_time:

            latest_by_user[
                user_id
            ] = preference

    return list(
        latest_by_user.values()
    )


# ============================================================
# PRINT NORMALIZED PREFERENCES
# ============================================================

def print_preferences(
    preferences,
):

    print()

    print(
        "    Active normalized preferences:"
    )

    for preference in preferences:

        print()

        print(
            f"      User: "
            f"{preference.get('userId', '')}"
        )

        print(
            f"      Wants: "
            f"{preference.get('normalized', {})}"
        )

    print()


# ============================================================
# CANDIDATE INDEX (avoids the O(preferences x listings) scan)
# ============================================================

def _listing_text_tokens(listing):
    return _tokens(
        f"{listing.get('item', '')} {listing.get('brand', '')} "
        f"{listing.get('category', '')}"
    )


def _build_listing_index(listings):
    by_token = {}
    by_category = {}
    for i, listing in enumerate(listings):
        for tok in _listing_text_tokens(listing):
            by_token.setdefault(tok, set()).add(i)
        cat = str(listing.get("category", "")).strip().lower()
        by_category.setdefault(cat, set()).add(i)
    return by_token, by_category


def _candidate_listing_ids(normalized, index, n_listings, w):
    """
    Indexes of listings that could possibly reach the edge threshold for this
    preference, or None meaning "scan everything".

    Without a relevance hit (wanted item / category / keyword) the best score
    a listing can reach is base - no_relevance_penalty + brand + condition_ok
    + flexibility term. When that is below the threshold, only listings with
    a relevance hit matter, and those are found through the inverted index.
    The result is identical to a full scan (tests/test_candidate_index.py).
    """
    keywords = normalized.get("keywords", [])
    if not isinstance(keywords, list):
        return None
    try:
        flex = float(normalized.get("flexibility", 0.0))
    except (TypeError, ValueError):
        flex = 0.0
    ceiling = (
        w.base - w.no_relevance_penalty + w.brand + w.condition_ok
        + flex * w.flexibility_scale
    )
    if ceiling >= w.threshold:
        return None

    by_token, by_category = index
    cands = set()

    category = str(normalized.get("item_category", "")).strip().lower()
    if category:
        cands |= by_category.get(category, set())

    phrases = [str(normalized.get("desired_item", ""))]
    phrases += [str(k) for k in keywords]
    for phrase in phrases:
        for tok in _tokens(phrase):
            for variant in (tok, tok + "s", tok + "es"):
                cands |= by_token.get(variant, set())
    return cands


# ============================================================
# BUILD GRAPH
# ============================================================

def _buyer_edges(preference, listings, index, w, use_index, max_edges):
    """Edges for ONE buyer as [(seller, weight, listing)], in the order they
    are added to the graph; None when the preference has no usable
    `normalized` data. Shared by the full build and the incremental build so
    both produce exactly the same edges."""

    normalized = preference.get("normalized", {})

    if not isinstance(normalized, dict):
        return None

    buyer = preference.get("userId", "")

    candidate_ids = (
        _candidate_listing_ids(normalized, index, len(listings), w)
        if use_index
        else None
    )

    scan = (
        listings
        if candidate_ids is None
        else [listings[i] for i in sorted(candidate_ids)]
    )

    best_by_seller = {}

    for listing in scan:

        seller = listing.get("ownerId", "")

        # User cannot receive their own listing.
        if not seller or seller == buyer:
            continue

        weight = compute_edge_weight(normalized, listing, w)

        if weight < w.threshold:
            continue

        # One edge per seller: the best listing wins (first on a tie).
        existing = best_by_seller.get(seller)

        if existing is None or weight > existing[0]:
            best_by_seller[seller] = (weight, listing)

    edge_items = best_by_seller.items()

    if max_edges:
        # Same ordering as cycle_arbitration.prune_graph, applied early
        # so the graph never holds more than K edges per buyer.
        edge_items = sorted(
            edge_items,
            key=lambda kv: (-kv[1][0], edge_tiebreak(buyer, kv[0])),
        )[:max_edges]

    return [
        (seller, weight, listing)
        for seller, (weight, listing) in edge_items
    ]


def assemble_graph(listings, preferences, edges_by_buyer):
    """Build the DiGraph from per-buyer edge lists. Node and edge insertion
    order is the same whether the edges were just computed or came from the
    incremental cache."""

    graph = nx.DiGraph()

    users = set()

    for listing in listings:
        owner = listing.get("ownerId", "")
        if owner:
            users.add(owner)

    for preference in preferences:
        user_id = preference.get("userId", "")
        if user_id:
            users.add(user_id)

    for user_id in users:
        graph.add_node(user_id)

    for preference in preferences:

        buyer = preference.get("userId", "")

        if not buyer or buyer not in edges_by_buyer:
            continue

        edges = edges_by_buyer[buyer]

        if not edges:
            print(f"    {buyer} -> no suitable listing")
            continue

        for seller, weight, listing in edges:

            graph.add_edge(
                buyer,
                seller,
                weight=weight,
                listingId=listing.get("id", ""),
                item=listing.get("item", ""),
                category=listing.get("category", ""),
                brand=listing.get("brand", ""),
            )

            if len(preferences) <= 50:
                print(
                    f"    {buyer} -> {seller} | "
                    f"{listing.get('item', '')} | "
                    f"weight={weight}"
                )

    return graph


def _print_graph_summary(graph, preferences):

    print()

    print(
        f"    Graph has "
        f"{graph.number_of_nodes()} nodes, "
        f"{graph.number_of_edges()} edges."
    )

    print()

    print("    Exchange edges:")

    for buyer, seller, data in (
        graph.edges(data=True) if len(preferences) <= 50 else []
    ):
        print(
            f"      {buyer} -> {seller} | "
            f"item={data.get('item', '')} | "
            f"weight={data.get('weight', 0)} | "
            f"listingId={data.get('listingId', '')}"
        )


def build_graph(
    listings,
    preferences,
    weights=None,
    use_index=True,
    max_edges_per_buyer=None,
):

    print(
        "[5] Building weighted exchange graph..."
    )

    w = weights or DEFAULT_WEIGHTS
    index = _build_listing_index(listings) if use_index else None

    edges_by_buyer = {}

    for preference in preferences:

        buyer = preference.get("userId", "")

        if not buyer:
            continue

        edges = _buyer_edges(
            preference, listings, index, w, use_index, max_edges_per_buyer
        )

        if edges is None:
            print(
                f"    WARNING: Preference for "
                f"{buyer} has invalid normalized data."
            )
            continue

        edges_by_buyer[buyer] = edges

    graph = assemble_graph(listings, preferences, edges_by_buyer)

    _print_graph_summary(graph, preferences)

    return graph


# ============================================================
# INCREMENTAL GRAPH (see incremental_graph.py)
# ============================================================

def _incremental_enabled():
    return os.getenv("SWAP_INCREMENTAL", "on").strip().lower() not in (
        "off", "0", "false", "no"
    )


def _graph_code_fingerprint():
    return code_fingerprint(
        compute_edge_weight,
        meets_min_condition,
        phrase_in_text,
        _tokens,
        _candidate_listing_ids,
        _buyer_edges,
        edge_tiebreak,
    )


def _incremental_hooks():
    return Hooks(
        buyer_edges=_buyer_edges,
        edge_weight=compute_edge_weight,
        build_index=_build_listing_index,
        candidate_ids=_candidate_listing_ids,
        tokens=_tokens,
        listing_tokens=_listing_text_tokens,
        tiebreak=edge_tiebreak,
    )


def build_graph_cached(
    db,
    listings,
    preferences,
    weights=None,
    max_edges_per_buyer=None,
    persist=True,
    cache=None,
    verify=None,
):
    """build_graph, but only buyers a change can affect are recomputed; the
    rest come from the cache in Firestore (graphCache/*). The graph is
    identical to build_graph's. Anything unusual (cache missing or unreadable,
    duplicate users, listings without ids, scoring code not inspectable) falls
    back to the full build; SWAP_INCREMENTAL=off forces it.

    SWAP_VERIFY_INCREMENTAL=1 also runs the full build and uses it (and
    rewrites the cache) if the two ever differ. `cache` can be passed in
    (tests, benchmarks) instead of being read from Firestore."""

    w = weights or DEFAULT_WEIGHTS
    fingerprint = _graph_code_fingerprint()
    users = [p.get("userId") for p in preferences]

    usable = (
        _incremental_enabled()
        and fingerprint is not None
        and all(l.get("id") for l in listings)
        and len({l["id"] for l in listings}) == len(listings)
        and all(users)
        and len(set(users)) == len(users)
    )

    if not usable:
        return build_graph(
            listings, preferences, weights,
            max_edges_per_buyer=max_edges_per_buyer,
        )

    print("[5] Building weighted exchange graph (incremental)...")

    config = config_signature(w, max_edges_per_buyer, fingerprint)

    if cache is None:
        try:
            cache = load_cache(db)
        except Exception as exc:
            print(f"    WARNING: graph cache unreadable ({exc}); full rebuild.")
            cache = None

    edges_by_buyer, new_cache, changed, stats = incremental_edges(
        listings, preferences, cache, w, max_edges_per_buyer,
        _incremental_hooks(), config,
    )

    graph = assemble_graph(listings, preferences, edges_by_buyer)

    print(
        f"    {stats['recomputed']} of {stats['buyers']} buyer(s) recomputed "
        f"({stats['reused']} reused from cache; "
        f"{stats['dirty_listings']} listing(s) changed"
        + ("; full rebuild" if stats["full_rebuild"] else "")
        + ")."
    )

    if verify is None:
        verify = os.getenv("SWAP_VERIFY_INCREMENTAL", "").strip().lower() in (
            "1", "on", "true", "yes"
        )
    if verify:
        reference = build_graph(
            listings, preferences, weights,
            max_edges_per_buyer=max_edges_per_buyer,
        )
        if not graphs_equal(graph, reference):
            print(
                "    WARNING: incremental graph differs from a full "
                "rebuild; using the full build and resetting the cache."
            )
            graph = reference
            changed = {"all": True, "buyers": set(), "listings": set()}
            # recompute everything so the cache matches the full build
            edges_by_buyer, new_cache, _, _ = incremental_edges(
                listings, preferences, None, w, max_edges_per_buyer,
                _incremental_hooks(), config,
            )

    if persist:
        try:
            writes = save_cache(db, new_cache, changed)
            print(f"    Graph cache updated ({writes} document write(s)).")
        except Exception as exc:
            print(f"    WARNING: could not save graph cache: {exc}")

    _print_graph_summary(graph, preferences)

    return graph


# ============================================================
# EXTRACT BGCC CYCLE
# ============================================================

def extract_cycle(result):

    """
    BGCC implementations may return:

        ["userA", "userB"]

    or:

        (["userA", "userB"], score)

    or:

        [[userA, userB], score]

    This function extracts only the actual
    list of user IDs.
    """

    # Plain list of strings
    if isinstance(
        result,
        list,
    ):

        if result and all(
            isinstance(
                item,
                str,
            )
            for item in result
        ):

            return list(
                result
            )

        if (
            len(result) >= 1
            and isinstance(
                result[0],
                (list, tuple),
            )
        ):

            first = result[0]

            if all(
                isinstance(
                    item,
                    str,
                )
                for item in first
            ):

                return list(
                    first
                )

    # Tuple
    if isinstance(
        result,
        tuple,
    ):

        if all(
            isinstance(
                item,
                str,
            )
            for item in result
        ):

            return list(
                result
            )

        if (
            len(result) >= 1
            and isinstance(
                result[0],
                (list, tuple),
            )
        ):

            first = result[0]

            if all(
                isinstance(
                    item,
                    str,
                )
                for item in first
            ):

                return list(
                    first
                )

    return []


# ============================================================
# NORMALIZE BGCC RESULTS
# ============================================================

def normalize_bgcc_cycles(
    raw_cycles,
):

    cycles = []

    for result in raw_cycles:

        cycle = extract_cycle(
            result
        )

        if len(cycle) >= 2:

            cycles.append(
                cycle
            )

    return cycles


# ============================================================
# CANONICAL CYCLE
# ============================================================

def canonical_cycle(
    cycle,
):

    cycle = list(
        cycle
    )

    if not cycle:
        return cycle

    rotations = [
        cycle[i:] + cycle[:i]
        for i in range(
            len(cycle)
        )
    ]

    return min(
        rotations
    )


# ============================================================
# DISPLAY NAMES (the AI needs readable names, not Firestore uids)
# ============================================================

def fetch_display_names(db, uids):
    names = {}

    for uid in uids:
        try:
            doc = db.collection("users").document(uid).get()

            if doc.exists:
                names[uid] = (doc.to_dict() or {}).get("displayName", "")

        except Exception as exc:
            print(
                f"    WARNING: could not read display name "
                f"for {uid}: {exc}"
            )

    return names


# ============================================================
# MATCH ID
# ============================================================

def review_pairs(cycle):
    """Ordered 'reviewer>reviewee' strings for every neighbouring pair."""
    n = len(cycle)
    pairs = []
    for i in range(n):
        a, b = cycle[i], cycle[(i + 1) % n]
        for pair in (f"{a}>{b}", f"{b}>{a}"):
            if pair not in pairs:
                pairs.append(pair)
    return pairs


def make_match_id(
    cycle,
    listing_ids,
):

    cycle = canonical_cycle(
        cycle
    )

    # Sort listing IDs only for deterministic
    # duplicate detection while retaining
    # the actual exchange order separately.
    raw = "|".join(
        cycle
        + ["LISTINGS"]
        + listing_ids
    )

    digest = hashlib.sha256(
        raw.encode(
            "utf-8"
        )
    ).hexdigest()[:20]

    return (
        f"match_{digest}"
    )


# ============================================================
# ATOMIC CLAIM + RUN LOCK
# ============================================================

USER_LOCKS = "userLocks"
RUN_LOCK_PATH = ("system", "matchingRun")
RUN_LEASE_SECONDS = 600


def _claim_txn(transaction, db, match_ref, match_data, cycle):
    """
    Body of the claim transaction (reads first, then writes).

    A user is "locked" by userLocks/{uid} -> matchId, but only while that
    match is still open, so locks release themselves when a match is
    declined / expired / completed (no separate cleanup job to forget).
    """
    if match_ref.get(transaction=transaction).exists:
        return "exists"

    lock_refs = [db.collection(USER_LOCKS).document(u) for u in cycle]
    locks = [ref.get(transaction=transaction) for ref in lock_refs]

    for lock in locks:
        if not lock.exists:
            continue
        other_id = (lock.to_dict() or {}).get("matchId")
        if not other_id or other_id == match_ref.id:
            continue
        other = (
            db.collection("matches")
            .document(other_id)
            .get(transaction=transaction)
        )
        if other.exists and (other.to_dict() or {}).get(
            "status"
        ) in OPEN_MATCH_STATUSES:
            return "locked"

    # Listings must still be active, and (P0.3) unchanged since matching when
    # `listingHashes` is supplied. Flip to 'in_trade' and store an immutable
    # snapshot in the SAME transaction to prevent bait-and-switch edits.
    expected_hashes = match_data.get("listingHashes") or {}
    listing_ids = [str(i) for i in (match_data.get("listingIds") or []) if i]
    listing_refs = [db.collection("listings").document(i) for i in listing_ids]
    listing_snaps = [ref.get(transaction=transaction) for ref in listing_refs]
    snapshots = {}
    for lid, snap in zip(listing_ids, listing_snaps):
        data = (snap.to_dict() or {}) if snap.exists else {}
        if not snap.exists or data.get("status", "active") != "active":
            return "stale"
        exp_h = expected_hashes.get(lid)
        if exp_h and listing_hash(data) != exp_h:
            return "stale"
        snapshots[lid] = listing_snapshot(data)

    payload = dict(match_data)
    if snapshots and "listingSnapshots" not in payload:
        payload["listingSnapshots"] = snapshots
    if snapshots and "listingHashes" not in payload:
        payload["listingHashes"] = {lid: listing_hash(s) for lid, s in snapshots.items()}

    transaction.set(match_ref, payload)
    for ref in listing_refs:
        transaction.update(ref, {"status": "in_trade"})
    for ref in lock_refs:
        transaction.set(
            ref,
            {"matchId": match_ref.id, "updatedAt": firestore.SERVER_TIMESTAMP},
        )
    return "saved"


def claim_and_write_match(db, match_ref, match_data, cycle):
    """Returns "saved", "exists", "locked" or "stale" (a listing in the
    cycle was deleted or is no longer active)."""
    transaction = db.transaction()
    result = firestore.transactional(_claim_txn)(
        transaction, db, match_ref, match_data, cycle
    )
    if result == "saved" and match_data.get("exchanges"):
        try:
            import handover_qr

            handover_qr.write_handover_codes_for_match(
                db, match_ref.id, match_data["exchanges"]
            )
        except Exception as exc:
            print(f"    WARNING: could not write handover QR codes for {match_ref.id}: {exc}")
    return result


def _run_lock_ref(db):
    return db.collection(RUN_LOCK_PATH[0]).document(RUN_LOCK_PATH[1])


def _acquire_txn(transaction, ref, owner, now, lease):
    snap = ref.get(transaction=transaction)
    data = snap.to_dict() or {} if snap.exists else {}
    until = _as_datetime(data.get("leaseUntil")) if data.get("leaseUntil") else None
    if until and until > now and data.get("owner") != owner:
        # Someone else is running: ask them to go round once more so this
        # trigger's new data is not lost, then back off.
        transaction.update(ref, {"rerunRequested": True})
        return False
    transaction.set(
        ref,
        {"owner": owner, "leaseUntil": now + lease, "rerunRequested": False},
    )
    return True


def acquire_run_lock(db, owner, now=None, lease_seconds=RUN_LEASE_SECONDS):
    """Single-flight guard: only one matching run at a time across the Cloud
    Function and local_listener. Leases expire so a crashed run cannot block
    forever."""
    now = now or datetime.now(timezone.utc)
    transaction = db.transaction()
    return firestore.transactional(_acquire_txn)(
        transaction,
        _run_lock_ref(db),
        owner,
        now,
        timedelta(seconds=lease_seconds),
    )


def _release_txn(transaction, ref, owner, keep_request):
    snap = ref.get(transaction=transaction)
    data = snap.to_dict() or {} if snap.exists else {}
    if data.get("owner") != owner:
        return False
    requested = bool(data.get("rerunRequested"))
    transaction.set(
        ref,
        {
            "owner": None,
            "leaseUntil": None,
            # A request we could not serve (re-run budget used up) stays
            # visible so the next sweep runs instead of dropping it.
            "rerunRequested": bool(keep_request and requested),
        },
    )
    return requested


def release_run_lock(db, owner, keep_request=False):
    """Release (atomically); returns True if another trigger asked for a
    re-run while we held the lock."""
    if not hasattr(db, "transaction"):
        ref = _run_lock_ref(db)
        snap = ref.get()
        data = snap.to_dict() or {} if snap.exists else {}
        if data.get("owner") != owner:
            return False
        ref.set({"owner": None, "leaseUntil": None, "rerunRequested": False})
        return bool(data.get("rerunRequested"))
    return firestore.transactional(_release_txn)(
        db.transaction(), _run_lock_ref(db), owner, keep_request
    )


# ============================================================
# SAVE MATCHES
# ============================================================

def save_matches(
    db,
    graph,
    cycles,
    ai_decisions=None,
):

    print(
        "[8] Saving matches to Firestore..."
    )

    if not cycles:

        print(
            "    No matches to save."
        )

        return 0

    matches_ref = db.collection(
        "matches"
    )

    saved = 0

    for (
        cycle_number,
        original_cycle,
    ) in enumerate(
        cycles,
        start=1,
    ):

        cycle = extract_cycle(
            original_cycle
        )

        if len(cycle) < 2:

            print(
                f"    WARNING: Invalid cycle "
                f"{cycle_number}; skipping."
            )

            continue

        # ====================================================
        # GET CYCLE EDGES
        # ====================================================

        edges = []

        valid_cycle = True

        for i in range(
            len(cycle)
        ):

            buyer = cycle[i]

            seller = cycle[
                (
                    i + 1
                )
                % len(cycle)
            ]

            if not graph.has_edge(
                buyer,
                seller,
            ):

                valid_cycle = False

                break

            edge = graph[
                buyer
            ][
                seller
            ]

            edges.append(
                edge
            )

        if not valid_cycle:

            print(
                f"    WARNING: Skipping invalid "
                f"cycle {cycle_number}."
            )

            continue

        # ====================================================
        # LISTING IDS
        # ====================================================

        listing_ids = [
            edge.get(
                "listingId",
                "",
            )
            for edge in edges
        ]

        listing_ids = [
            listing_id
            for listing_id in listing_ids
            if listing_id
        ]

        # ====================================================
        # UTILITY
        # ====================================================

        try:

            total_utility = float(
                cycle_weight(
                    graph,
                    cycle,
                )
            )

        except Exception:

            total_utility = sum(
                float(
                    edge.get(
                        "weight",
                        0,
                    )
                )
                for edge in edges
            )

        # ====================================================
        # FAIRNESS
        # ====================================================

        try:

            fairness = float(
                egalitarian_score(
                    graph,
                    cycle,
                )
            )

        except Exception:

            weights = [
                float(
                    edge.get(
                        "weight",
                        0,
                    )
                )
                for edge in edges
            ]

            fairness = (
                min(weights)
                if weights
                else 0.0
            )

        # ====================================================
        # MATCH ID
        # ====================================================

        match_id = make_match_id(
            cycle,
            listing_ids,
        )

        # ====================================================
        # MATCH DATA
        # ====================================================

        match_data = {

            "cycle": cycle,

            "listingIds": listing_ids,

            "totalUtility": round(
                total_utility,
                2,
            ),

            "egalitarianScore": round(
                fairness,
                2,
            ),

            "status": "pending",

            # Per-link handover: a link counts only when the giver taps
            # "handed over" AND the receiver taps "received".
            "requireMutual": True,
            "handovers": {},

            # Who may review whom: each member and their two neighbours in
            # the cycle (read by firestore.rules; clients cannot edit it).
            "reviewPairs": review_pairs(cycle),

            # Chat messages are purged some days after the trade closes.
            "chatPurged": False,

            # Backend-only (rules stop clients from touching it): lets
            # reliability.process_match_outcomes score this match once.
            "penaltiesApplied": False,

            "exchanges": [
                {
                    "fromUser": cycle[i],

                    "toUser": cycle[
                        (
                            i + 1
                        )
                        % len(cycle)
                    ],

                    "listingId": edges[i].get(
                        "listingId",
                        "",
                    ),

                    "item": edges[i].get(
                        "item",
                        "",
                    ),

                    "weight": edges[i].get(
                        "weight",
                        0,
                    ),
                }
                for i in range(
                    len(edges)
                )
            ],

            "createdAt":
                firestore.SERVER_TIMESTAMP,

            "expiresAt": (
                datetime.now(timezone.utc)
                + timedelta(
                    hours=MATCH_TTL_HOURS
                )
            ),
        }

        # ----------------------------------------------------
        # AI ARBITRATION RESULT (advisory explanation only)
        # ----------------------------------------------------
        decision = (ai_decisions or {}).get(frozenset(cycle))

        if decision:
            match_data["aiEvaluation"] = {
                "reason": decision.get("reason", ""),
                "qualitative_factors_considered": decision.get(
                    "qualitative_factors_considered", []
                ),
                "limitations": decision.get("limitations", []),
                "suggested_adjustment": decision.get(
                    "suggested_adjustment"
                ),
                "confidence": decision.get("confidence"),
                "alternatives_considered": decision.get(
                    "alternatives_considered", 0
                ),
                "model": AI_MODEL,
            }

        # ====================================================
        # CHECK EXISTING MATCH
        # ====================================================

        existing_ref = (
            matches_ref
            .document(
                match_id
            )
        )

        # ====================================================
        # SAVE (atomic: lock check + match write in ONE transaction)
        # ====================================================

        if hasattr(db, "transaction"):

            outcome = claim_and_write_match(
                db,
                existing_ref,
                match_data,
                cycle,
            )

        else:  # minimal fakes / legacy clients without transactions

            outcome = (
                "exists"
                if existing_ref.get().exists
                else "saved"
            )

            if outcome == "saved":
                existing_ref.set(match_data)

        if outcome == "exists":

            print(
                f"    Match already exists: "
                f"{match_id}"
            )

            continue

        if outcome == "stale":

            print(
                f"    Skipped {match_id}: a listing in the cycle is no "
                f"longer active."
            )

            continue

        if outcome == "locked":

            print(
                f"    Skipped {match_id}: a participant is already "
                f"in another open match (concurrent run)."
            )

            continue

        saved += 1

        print()

        print(
            f"    Saved match {cycle_number}:"
        )

        print(
            f"      Cycle: "
            f"{' -> '.join(cycle)}"
        )

        print(
            f"      Match ID: "
            f"{match_id}"
        )

        print(
            f"      Listings: "
            f"{listing_ids}"
        )

        print(
            f"      Total utility: "
            f"{total_utility:.2f}"
        )

        print(
            f"      Fairness: "
            f"{fairness:.2f}"
        )

    print()

    print(
        f"    {saved} new match(es) saved "
        f"to Firestore."
    )

    return saved


# ============================================================
# AI CYCLE EVALUATION
# ============================================================

def run_ai_cycle_evaluation(
    graph,
    cycles,
):

    print(
        "[9] Running AI cycle evaluation..."
    )

    if not AI_EVALUATOR_AVAILABLE:

        print(
            "    AI cycle evaluator unavailable."
        )

        return

    if not cycles:

        print(
            "    No cycles to evaluate."
        )

        return

    try:

        graph_data = {

            "nodes": list(
                graph.nodes()
            ),

            "edges": [
                {
                    "fromUser": source,

                    "toUser": target,

                    "weight": data.get(
                        "weight",
                        0,
                    ),

                    "listingId": data.get(
                        "listingId",
                        "",
                    ),

                    "item": data.get(
                        "item",
                        "",
                    ),
                }

                for (
                    source,
                    target,
                    data,
                )
                in graph.edges(
                    data=True
                )
            ],
        }

        result = evaluate_candidates(
            graph_data,
            cycles,
        )

        print(
            "    AI evaluation completed."
        )

        print(
            f"    Result: {result}"
        )

    except Exception as e:

        print(
            "    WARNING: AI cycle evaluation "
            f"failed: {e}"
        )


# ============================================================
# MAIN
# ============================================================

# ============================================================
# LOCK USERS / LISTINGS ALREADY IN A TRADE
# ============================================================
#
# Nothing in the app marks a listing as used once it is matched, and
# preferences stay "processed" forever. Without this step every run rebuilds
# the graph from ALL active listings and preferences, so anyone already in an
# open match gets pulled into a new, differently-shaped cycle and receives
# duplicate matches (several confirm/decline cards).
#
#   pending / confirmed  -> those users and their listings are locked
#   completed            -> those listings are gone, and the members' older
#                           preferences are used up (newer ones still count)
#   declined             -> free again (the exact same cycle is never
#                           re-proposed, because its match id already exists)

OPEN_MATCH_STATUSES = ("pending", "confirmed")
LOCKING_LISTING_STATUSES = ("pending", "confirmed", "completed")

# Matching only needs RECENT history. Reading every match ever made on every
# run (and the scheduler runs every 5 minutes) makes cost grow forever, so
# queries are bounded by createdAt (needs the composite index on
# status + createdAt in firestore.indexes.json). The window must outlive any
# open match, so it is never shorter than the confirmed-trade timeout.
COMPLETED_LOOKBACK_DAYS = max(
    float(os.getenv("SWAP_COMPLETED_LOOKBACK_DAYS", "60")),
    CONFIRMED_TTL_DAYS + 7,
)
FORBIDDEN_LOOKBACK_DAYS = float(os.getenv("SWAP_FORBIDDEN_LOOKBACK_DAYS", "90"))


def _since(days, now=None):
    return (now or datetime.now(timezone.utc)) - timedelta(days=days)


def fetch_locked_state(db):
    """Read matches and return (locked_users, locked_listing_ids,
    completed_cutoffs). completed_cutoffs maps uid -> timestamp of that
    user's latest completed match."""

    locked_users = set()
    locked_listings = set()
    completed_cutoffs = {}

    docs = (
        db.collection("matches")
        .where("status", "in", list(LOCKING_LISTING_STATUSES))
        .where("createdAt", ">", _since(COMPLETED_LOOKBACK_DAYS))
        .stream()
    )

    for doc in docs:
        data = doc.to_dict() or {}
        status = data.get("status")
        cycle = data.get("cycle") or []

        locked_listings.update(
            str(x) for x in (data.get("listingIds") or []) if x
        )

        if status in OPEN_MATCH_STATUSES:
            locked_users.update(cycle)

        elif status == "completed":
            stamp = timestamp_value(data.get("createdAt"))
            for uid in cycle:
                if not isinstance(stamp, (int, float)):
                    stamp = 0
                completed_cutoffs[uid] = max(
                    completed_cutoffs.get(uid, 0), stamp
                )

    return locked_users, locked_listings, completed_cutoffs


FAILED_MATCH_STATUSES = ("declined", "expired")


def fetch_forbidden_cycles(db):
    """Member sets of declined / expired matches.

    These exact groups must not be proposed again. Only the GROUP is banned:
    the members who did nothing wrong stay in the pool and can be matched into
    other cycles (before this, the same cycle was re-selected every run, its
    save was skipped because the match id already existed, and its innocent
    members were consumed by that doomed pick).
    """
    banned = set()
    docs = (
        db.collection("matches")
        .where("status", "in", list(FAILED_MATCH_STATUSES))
        .where("createdAt", ">", _since(FORBIDDEN_LOOKBACK_DAYS))
        .stream()
    )
    for doc in docs:
        cycle = (doc.to_dict() or {}).get("cycle") or []
        if len(cycle) >= 2:
            banned.add(frozenset(cycle))
    return banned


def apply_locks(
    listings,
    preferences,
    locked_users,
    locked_listings,
    completed_cutoffs,
):
    """Drop listings/preferences that belong to a trade already underway."""

    free_listings = [
        listing
        for listing in listings
        if listing.get("id") not in locked_listings
        and listing.get("ownerId") not in locked_users
    ]

    free_preferences = []

    for preference in preferences:

        uid = preference.get("userId")

        if uid in locked_users:
            continue

        cutoff = completed_cutoffs.get(uid)

        if cutoff is not None:
            submitted = timestamp_value(preference.get("submittedAt"))
            if (
                isinstance(submitted, (int, float))
                and submitted <= cutoff
            ):
                continue

        free_preferences.append(preference)

    return free_listings, free_preferences


# ============================================================
# EXPIRY + LISTING STATUS HOUSEKEEPING
# ============================================================

def _as_datetime(value):
    """Firestore timestamps arrive as datetimes; treat naive ones as UTC."""

    if not isinstance(value, datetime):
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value


def _guarded_update(db, doc, data):
    """Update `doc` only if it has not changed since it was read (a client
    may have confirmed it in the meantime). Returns False if it changed."""
    ref = db.collection("matches").document(doc.id)
    update_time = getattr(doc, "update_time", None)
    if update_time is None or not hasattr(db, "write_option"):
        ref.update(data)
        return True
    try:
        ref.update(data, option=db.write_option(last_update_time=update_time))
        return True
    except Exception as exc:  # FailedPrecondition: changed under us
        if "precondition" in type(exc).__name__.lower() or "FAILED_PRECONDITION" in str(exc):
            print(f"    {doc.id} changed while expiring; left alone.")
            return False
        raise


def expire_stale_matches(db, now=None):
    """Pending matches past their expiresAt become 'expired', which frees
    every member for the next run. Matches written before expiresAt existed
    fall back to createdAt + MATCH_TTL_HOURS. Returns how many expired."""

    now = now or datetime.now(timezone.utc)
    ttl = timedelta(hours=MATCH_TTL_HOURS)
    expired = 0

    docs = (
        db.collection("matches")
        .where("status", "==", "pending")
        .stream()
    )

    for doc in docs:
        data = doc.to_dict() or {}

        deadline = _as_datetime(data.get("expiresAt"))

        if deadline is None:
            created = _as_datetime(data.get("createdAt"))

            if created is None:
                continue

            deadline = created + ttl

        if deadline <= now:
            if _guarded_update(
                db,
                doc,
                {
                    "status": "expired",
                    "expiredAt": firestore.SERVER_TIMESTAMP,
                },
            ):
                expired += 1

    # Confirmed trades that never complete would lock everyone forever.
    confirmed_ttl = timedelta(days=CONFIRMED_TTL_DAYS)
    for doc in (
        db.collection("matches").where("status", "==", "confirmed").stream()
    ):
        data = doc.to_dict() or {}
        created = _as_datetime(data.get("createdAt"))
        if created is None or created + confirmed_ttl > now:
            continue
        if _guarded_update(
            db,
            doc,
            {
                "status": "expired",
                "expiredFrom": "confirmed",
                "expiredAt": firestore.SERVER_TIMESTAMP,
            },
        ):
            expired += 1

    if expired:
        print(f"    {expired} stale match(es) expired.")

    return expired


def sync_listing_statuses(db):
    """Keep listings.status in step with the matches (backend only; the
    rules stop owners from setting it):

      listing in a pending/confirmed match -> 'in_trade'
      listing in a completed match         -> 'traded'
      'in_trade' but no open match any more -> back to 'active'

    Reads recent matches once and the not-yet-final listings once (no
    per-listing reads). Returns the number of listings changed."""

    in_trade = set()
    traded = set()

    docs = (
        db.collection("matches")
        .where("status", "in", list(LOCKING_LISTING_STATUSES))
        .where("createdAt", ">", _since(COMPLETED_LOOKBACK_DAYS))
        .stream()
    )

    for doc in docs:
        data = doc.to_dict() or {}
        ids = {str(x) for x in (data.get("listingIds") or []) if x}

        if data.get("status") == "completed":
            traded |= ids
        else:
            in_trade |= ids

    in_trade -= traded
    changed = 0
    listings = db.collection("listings")

    for doc in listings.where("status", "in", ["active", "in_trade"]).stream():
        current = (doc.to_dict() or {}).get("status")
        if doc.id in traded:
            target = "traded"
        elif doc.id in in_trade:
            target = "in_trade"
        elif current == "in_trade":
            target = "active"      # no open match any more
        else:
            continue
        if current != target:
            listings.document(doc.id).update({"status": target})
            changed += 1

    if changed:
        print(f"    {changed} listing status(es) updated.")

    return changed


CHAT_RETENTION_DAYS = float(os.getenv("CHAT_RETENTION_DAYS", "30"))
PURGE_MATCHES_PER_RUN = 20


def purge_old_chats(db, now=None):
    """Delete chat messages of closed matches older than CHAT_RETENTION_DAYS
    (counted from match creation; every match is closed well before that).
    Limits stored personal data and the base64 photos. Reviews and the match
    itself are kept. Returns the number of messages deleted."""

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=CHAT_RETENTION_DAYS)
    deleted = 0

    docs = (
        db.collection("matches")
        .where("chatPurged", "==", False)
        .where("createdAt", "<", cutoff)
        .limit(PURGE_MATCHES_PER_RUN)
        .stream()
    )

    for doc in docs:
        data = doc.to_dict() or {}
        if data.get("status") not in ("completed", "declined", "expired"):
            continue
        match_ref = db.collection("matches").document(doc.id)
        for chat_ref in match_ref.collection("chats").list_documents():
            for msg in chat_ref.collection("messages").stream():
                msg.reference.delete()
                deleted += 1
        match_ref.update(
            {"chatPurged": True, "chatPurgedAt": firestore.SERVER_TIMESTAMP}
        )

    if deleted:
        print(f"    {deleted} old chat message(s) purged.")

    return deleted



def make_value_guards(graph, listings):
    """Return (imbalance_fn, gate_ok) built from AI-clamped trusted values.

    Declared values are clamped to 1.5x the AI estimate, lopsided cycles pay
    an imbalance cost, and cycles worse than 3x are blocked. Unknown value is
    a small penalty, not a block."""
    by_id = {str(l.get("id", "")): l for l in listings}

    def exchanges(cycle):
        out = []
        for i, buyer in enumerate(cycle):
            seller = cycle[(i + 1) % len(cycle)]
            data = graph.get_edge_data(buyer, seller) or {}
            out.append({
                "fromUser": buyer,
                "toUser": seller,
                "listingId": str(data.get("listingId", "")),
            })
        return out

    def imbalance_fn(cycle):
        return imbalance_penalty(trusted_cycle_fairness(exchanges(cycle), by_id))

    def gate_ok(cycle):
        return value_gate_ok(exchanges(cycle), by_id)

    return imbalance_fn, gate_ok


def housekeeping(db):
    """Run before every matching pass. Never blocks matching."""

    # Order matters: expire first, so the matches that just expired are
    # scored for reliability in the same pass.
    freed = 0
    for step in (
        expire_stale_matches,
        process_match_outcomes,
        sync_listing_statuses,
        purge_old_chats,
    ):
        try:
            result = step(db)
            if step in (expire_stale_matches, process_match_outcomes):
                freed += int(result or 0)
        except Exception as exc:
            print(f"    WARNING: {step.__name__} failed: {exc}")
    return freed


def _run_matching_once(
    db,
    *,
    dry_run=False,
    no_ai=False,
    max_cycle_length=4,
    skip_housekeeping=False,
):
    """Run the whole matching pipeline against an already-initialised
    Firestore client `db`.

    Shared by the command-line entry point (main) and the Cloud Function
    trigger in functions/main.py, so both run exactly the same code.
    Returns a small summary dict.
    """


    # Expire stale pending matches and sync listing statuses first, so
    # freed people and items are part of this run.
    if not dry_run and not skip_housekeeping:
        housekeeping(db)

    # ========================================================
    # LISTINGS
    # ========================================================

    listings = cap_listings_per_owner(
        fetch_active_listings(
            db
        )
    )

    if not dry_run and not no_ai and AI_EVALUATOR_AVAILABLE:
        try:
            fill_missing_values(db, listings)
        except Exception as exc:
            print(f"    WARNING: listing value suggestions failed: {exc}")

    (
        locked_users,
        locked_listings,
        completed_cutoffs,
    ) = fetch_locked_state(db)

    if locked_users or locked_listings:
        print(
            f"    {len(locked_users)} user(s) and "
            f"{len(locked_listings)} listing(s) are already in a "
            "trade; excluded from matching."
        )

    # ========================================================
    # PREFERENCES
    # ========================================================

    (
        pending,
        processed,
    ) = fetch_preferences(
        db
    )

    if not dry_run:
        try:
            superseded = supersede_old_preferences(db, processed)
            if superseded:
                keep = {
                    p["id"] for p in select_latest_preferences(processed)
                }
                processed = [p for p in processed if p.get("id") in keep]
        except Exception as exc:
            print(f"    WARNING: could not supersede old preferences: {exc}")

    # ========================================================
    # NORMALIZE
    # ========================================================

    newly_processed = normalize_pending(
        db,
        pending,
    )

    all_processed = (
        processed
        + newly_processed
    )

    print()

    print(
        f"    {len(all_processed)} total processed "
        "preference(s) available."
    )

    if not all_processed:

        print()

        print(
            "Nothing to process."
        )

        print()

        return {"status": "nothing_to_process", "matched_cycles": 0}

    # ========================================================
    # LATEST PER USER
    # ========================================================

    print(
        "[4] Selecting latest preference per user..."
    )

    preferences = select_latest_preferences(
        all_processed
    )

    print(
        f"    {len(preferences)} unique user "
        "preference(s) after deduplication."
    )

    listings, preferences = apply_locks(
        listings,
        preferences,
        locked_users,
        locked_listings,
        completed_cutoffs,
    )

    print(
        f"    {len(preferences)} preference(s) and "
        f"{len(listings)} listing(s) available after excluding "
        "trades already underway."
    )

    if not preferences:

        print()

        print(
            "Nothing new to match."
        )

        print()

        return {"status": "nothing_to_process", "matched_cycles": 0}

    # ========================================================
    # DEBUG PREFERENCES
    # ========================================================

    print_preferences(
        preferences
    )

    # ========================================================
    # BUILD GRAPH
    # ========================================================

    listings = sorted(listings, key=lambda l: str(l.get("id", "")))

    graph = build_graph_cached(
        db,
        listings,
        preferences,
        weights_from_env(),
        max_edges_per_buyer=engine_from_env().max_out_degree,
        persist=not dry_run,
    )

    # ========================================================
    # BGCC
    # ========================================================

    print(
        "[6] Running BGCC matching..."
    )

    # Selection is always the exact optimiser. Self-reported urgency only
    # nudges edge weights (bounded, rate limited); the AI never chooses, it
    # only explains the cycles that were chosen (see explain_cycles below).
    context = build_context(preferences)

    boosted = {}
    high_used = set()
    levels = urgency_levels(preferences)
    if levels:
        limited = set()
        try:
            limited = recent_high_users(db, levels)
        except Exception as exc:
            print(
                f"    WARNING: urgency rate-limit lookup failed ({exc}); "
                "treating 'high' as medium for everyone this run."
            )
            limited = {u for u, lv in levels.items() if lv == "high"}
        applied_levels = effective_levels(levels, limited)
        boosted = apply_urgency(graph, applied_levels, DEFAULT_URGENCY)
        high_used = {
            u for u in boosted
            if applied_levels.get(u) == "high"
        }
        print(
            f"    Urgency nudged {len(boosted)} user(s) "
            f"(max +{DEFAULT_URGENCY.max_boost:.0%} on their edges)."
        )

    explain_known_items = None

    if no_ai:
        print("    AI arbitration disabled (--no-ai).")

    elif not AI_EVALUATOR_AVAILABLE:
        print("    AI evaluator unavailable; using plain BGCC.")

    elif not context:
        print(
            "    No urgency/notes context from any user; "
            "using plain BGCC."
        )

    else:
        known_items = {
            str(value)
            for listing in listings
            for value in (listing.get("item"), listing.get("brand"))
            if value
        }

        explain_known_items = known_items

    engine = engine_from_env()
    match_stats = {}

    # Reliability: score every user in the graph, turn it into a no-show
    # probability, and let select_cycles maximise EXPECTED value. Set
    # SWAP_RELIABILITY=off to go back to plain weight sums. If the score
    # read fails we also fall back, rather than guess.
    node_p = None
    cycle_ok = None
    if os.getenv("SWAP_RELIABILITY", "on").strip().lower() not in (
        "off", "0", "false", "no"
    ):
        try:
            scores = fetch_scores(
                db, list(graph.nodes()), persist=not dry_run
            )
            node_p = node_probabilities(scores)
            cycle_ok = make_cycle_ok(scores)
            on_probation = sum(
                1 for sc in scores.values()
                if sc < DEFAULT_RELIABILITY.probation_below
            )
            print(
                f"    Reliability scores loaded for {len(scores)} user(s); "
                f"{on_probation} on probation."
            )
        except Exception as exc:
            print(
                f"    WARNING: reliability scores unavailable ({exc}); "
                "using plain weights."
            )
    imbalance_fn, value_gate = make_value_guards(graph, listings)
    base_ok = cycle_ok
    cycle_ok = (lambda c: value_gate(c)) if base_ok is None else (
        lambda c: base_ok(c) and value_gate(c)
    )
    try:
        forbidden = fetch_forbidden_cycles(db)
    except Exception as exc:  # never block matching; degrade to old behaviour
        print(f"    WARNING: could not read declined/expired matches: {exc}")
        forbidden = set()
    if forbidden:
        print(f"    {len(forbidden)} declined/expired group(s) excluded from selection.")

    matched_cycles, _unmatched_users, ai_decisions = select_cycles(
        graph,
        max_len=max_cycle_length,
        context=context,
        arbiter=None,
        max_out_degree=engine.max_out_degree,
        max_cycles=engine.max_cycles,
        solver=engine.solver,
        stats=match_stats,
        node_p=node_p,
        length_penalty=DEFAULT_RELIABILITY.length_penalty,
        cycle_ok=cycle_ok,
        forbidden=forbidden,
        imbalance_fn=imbalance_fn,
    )

    if explain_known_items is not None and matched_cycles:
        members = sorted({u for c in matched_cycles for u in c})
        try:
            names = fetch_display_names(db, members)
        except Exception as exc:
            print(f"    WARNING: display names unavailable ({exc}).")
            names = {}
        explainer = make_anonymous_arbiter(
            evaluate_candidates, names, explain_known_items
        )
        ai_decisions = explain_cycles(
            graph, matched_cycles, context, explainer
        )

    # Cycles are enumerated once, inside select_cycles; reuse its count
    # instead of enumerating the whole graph a second time for logging.
    cycles_found = match_stats.get("cycles_enumerated", 0)

    print(
        f"    {cycles_found} candidate cycle(s) enumerated "
        f"({match_stats.get('edges_used', 0)} edges used)."
    )

    print(
        f"    BGCC matched "
        f"{len(matched_cycles)} cycle(s)."
    )

    print()

    print(
        "[7] Selected cycle details..."
    )

    if matched_cycles:

        for index, cycle in enumerate(matched_cycles, start=1):

            print()

            print(f"    Cycle {index}: {' -> '.join(cycle)}")

            print(
                f"      Weight: {cycle_weight(graph, cycle):.2f} | "
                f"Egalitarian: {egalitarian_score(graph, cycle):.2f}"
                + (
                    f" | Expected value: "
                    f"{cycle_value(graph, cycle, node_p, 0.0, DEFAULT_RELIABILITY.length_penalty):.2f}"
                    if node_p else ""
                )
            )

    else:

        print(
            "    No cycles found."
        )

    # ========================================================
    # SAVE
    # ========================================================

    if dry_run:

        print()

        print(
            "[8] DRY RUN: matches will NOT "
            "be written to Firestore."
        )

    else:

        save_matches(
            db,
            graph,
            matched_cycles,
            ai_decisions,
        )

        try:
            sync_listing_statuses(db)
        except Exception as exc:
            print(f"    WARNING: listing status sync failed: {exc}")

        matched_users = {u for c in matched_cycles for u in c}
        try:
            record_high_use(db, sorted(high_used & matched_users))
        except Exception as exc:
            print(f"    WARNING: could not record high-urgency use: {exc}")

    # (The old stand-alone run_ai_cycle_evaluation step was replaced by
    # the arbitration inside select_cycles above.)

    # ========================================================
    # SUMMARY
    # ========================================================

    print()

    print(
        "=" * 60
    )

    print(
        "SUMMARY"
    )

    print(
        "=" * 60
    )

    print(
        f"Listings: "
        f"{len(listings)}"
    )

    print(
        f"Pending prefs: "
        f"{len(pending)}"
    )

    print(
        f"Processed prefs: "
        f"{len(all_processed)}"
    )

    print(
        f"Unique users: "
        f"{len(preferences)}"
    )

    print(
        f"Graph nodes: "
        f"{graph.number_of_nodes()}"
    )

    print(
        f"Graph edges: "
        f"{graph.number_of_edges()}"
    )

    print(
        f"Cycles found: "
        f"{cycles_found}"
    )

    print(
        f"BGCC matched: "
        f"{len(matched_cycles)}"
    )

    print(
        "=" * 60
    )

    print()

    return {
        "status": "ok",
        "listings": len(listings),
        "pending_preferences": len(pending),
        "users": len(preferences),
        "cycles_found": cycles_found,
        "matched_cycles": len(matched_cycles),
        "dry_run": dry_run,
    }



def run_matching(
    db,
    *,
    dry_run=False,
    no_ai=False,
    max_cycle_length=4,
    max_reruns=2,
):
    """
    Single-flight wrapper around one matching pass.

    Only one run proceeds at a time (lease lock in Firestore). If another
    trigger arrived meanwhile, the holder runs again (up to max_reruns), so no
    new preference is lost and no two runs overlap.
    """
    if dry_run or not hasattr(db, "transaction"):
        return _run_matching_once(
            db,
            dry_run=dry_run,
            no_ai=no_ai,
            max_cycle_length=max_cycle_length,
        )

    owner = uuid.uuid4().hex

    if not acquire_run_lock(db, owner):
        print("Another matching run is in progress; it will re-run for us.")
        return {"status": "skipped_locked", "matched_cycles": 0}

    summary = {"status": "nothing_to_process", "matched_cycles": 0}
    try:
        for attempt in range(max_reruns + 1):
            summary = _run_matching_once(
                db,
                dry_run=dry_run,
                no_ai=no_ai,
                max_cycle_length=max_cycle_length,
            )
            last = attempt == max_reruns
            if not release_run_lock(db, owner, keep_request=last):
                owner = None
                break
            if last:           # request stays flagged for the next sweep
                owner = None
                break
            # A trigger arrived while we ran: take the lock again and re-run.
            if not acquire_run_lock(db, owner):
                owner = None
                break
    finally:
        if owner:
            release_run_lock(db, owner)
    return summary


def _has_pending_work(db):
    """Cheap check used by the scheduled sweep: any request waiting for the
    AI, or a re-run request that was not served?"""
    try:
        snap = _run_lock_ref(db).get()
        if snap.exists and (snap.to_dict() or {}).get("rerunRequested"):
            return True
        for _ in (
            db.collection("preferences")
            .where("status", "==", "pending")
            .limit(1)
            .stream()
        ):
            return True
    except Exception as exc:
        print(f"    WARNING: pending-work check failed ({exc}); running anyway.")
        return True
    return False


def run_sweep(db, *, no_ai=False, max_cycle_length=4):
    """Scheduled every few minutes. Does the cheap housekeeping (expiry,
    scoring, listing sync) and only runs the full pipeline when something
    needs it: a match just expired, a request is waiting, or a re-run was
    requested. Idle sweeps therefore read almost nothing."""
    owner = uuid.uuid4().hex
    carried = _has_pending_work(db)
    if not acquire_run_lock(db, owner):
        return {"status": "skipped_locked", "matched_cycles": 0}
    try:
        freed = housekeeping(db)
        if not freed and not carried:
            return {"status": "idle", "matched_cycles": 0}
        return _run_matching_once(
            db, no_ai=no_ai, max_cycle_length=max_cycle_length,
            skip_housekeeping=True,
        )
    finally:
        release_run_lock(db, owner)


def main():

    parser = argparse.ArgumentParser(
        description=(
            "SwapCycle Firestore matching bridge"
        )
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Run matching without writing "
            "matches to Firestore."
        ),
    )

    parser.add_argument(
        "--no-ai",
        action="store_true",
        help=(
            "Plain BGCC only: do not use the AI to arbitrate "
            "between conflicting cycles."
        ),
    )

    parser.add_argument(
        "--max-cycle-length",
        type=int,
        default=4,
        help=(
            "Maximum exchange cycle length "
            "(default: 4)."
        ),
    )

    args = parser.parse_args()

    print()
    print("=" * 60)
    print("SWAPCYCLE FIRESTORE MATCHING BRIDGE")
    print("=" * 60)

    db = initialize_firebase()

    run_matching(
        db,
        dry_run=args.dry_run,
        no_ai=args.no_ai,
        max_cycle_length=args.max_cycle_length,
    )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()