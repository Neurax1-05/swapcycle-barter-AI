"""SwapCycle Cloud Functions.

1. Domain lock (Auth blocking functions): only @qiu.edu.my accounts may
   sign up or sign in. Needs Identity Platform enabled on the project.
2. Matching trigger: when a new preference document is created, run the
   same matching pipeline as `python firestore_bridge.py`
   (Gemini #1 normalisation -> BGCC -> Gemini #2 arbitration -> matches).

The engine modules (firestore_bridge.py, bgcc_prototype.py, ...) are copies
kept in this folder by `python sync_functions.py`, because `firebase deploy`
only uploads the functions/ folder.
"""

import os
import traceback

import firebase_admin
from firebase_admin import firestore
from firebase_functions import firestore_fn, identity_fn, options, scheduler_fn
from firebase_functions.https_fn import HttpsError
from firebase_functions.identity_fn import (
    AuthBlockingEvent,
    BeforeCreateResponse,
    BeforeSignInResponse,
)

firebase_admin.initialize_app()

ALLOWED_DOMAIN = "qiu.edu.my"


# ------------------------------------------------------------------
# 1. Domain lock
# ------------------------------------------------------------------

def _assert_allowed_domain(
    email: str | None, email_verified: bool | None = True
) -> None:
    # Firestore rules also require a verified email, so an unverified account
    # could never use the app anyway; refuse it up front (also stops someone
    # pre-registering a classmate's address with a password).
    if email_verified is False:
        raise HttpsError(
            code="permission-denied",
            message="Please use a verified @" + ALLOWED_DOMAIN + " account.",
        )
    if not email or not email.lower().endswith(f"@{ALLOWED_DOMAIN}"):
        # Raising here blocks the sign-up/sign-in entirely, before any
        # user record is created. This is the real enforcement boundary --
        # everything on the Flutter side is just a nicer error message.
        raise HttpsError(
            code="permission-denied",
            message=f"Only @{ALLOWED_DOMAIN} accounts may use SwapCycle.",
        )


# Fires on every new account creation (email/password sign-up, first
# Google sign-in, etc.)
@identity_fn.before_user_created()
def restrict_sign_up_domain(event: AuthBlockingEvent) -> BeforeCreateResponse | None:
    _assert_allowed_domain(
        event.data.email, getattr(event.data, "email_verified", True)
    )
    return None


# Fires on every sign-in, including returning users -- covers the case
# where an account somehow already exists with a non-QIU email.
@identity_fn.before_user_signed_in()
def restrict_sign_in_domain(event: AuthBlockingEvent) -> BeforeSignInResponse | None:
    _assert_allowed_domain(
        event.data.email, getattr(event.data, "email_verified", True)
    )
    return None


# ------------------------------------------------------------------
# 2. Matching triggers
# ------------------------------------------------------------------
#
# Every trigger runs the same pipeline (firestore_bridge.run_matching).
# The pipeline's own housekeeping expires stale matches, scores
# reliability and syncs listing statuses, so *anything* that can change who
# should be matched has to start a run, otherwise it is never picked up:
#
#   * new preference          -> someone wants something
#   * new listing             -> something new is on offer
#   * match declined/expired/completed -> people and items are freed
#   * every 5 minutes         -> pending matches past `expiresAt` expire
#                                even when nobody does anything
#
# max_instances=1 keeps runs one at a time on top of the Firestore run lock,
# so simultaneous triggers cannot produce overlapping matching runs.

REGION = "asia-southeast1"  # same region as the Firestore database

# Match statuses that free people up again or finish a trade.
TRIGGER_STATUSES = ("declined", "expired", "completed")

_RUN_OPTIONS = dict(
    region=REGION,
    secrets=["OPENROUTER_API_KEY"],
    timeout_sec=300,
    memory=options.MemoryOption.MB_512,
    max_instances=1,
)


# Set SWAP_MATCH_ON_WRITE=false in production to prevent write-amplification
# cost abuse (P2.8): matching then runs strictly on the 5-minute schedule.
MATCH_ON_WRITE = os.getenv("SWAP_MATCH_ON_WRITE", "true").strip().lower() not in (
    "0", "false", "no", "off",
)


def _run_matching(reason: str, sweep: bool = False) -> None:
    print(f"{reason}: running matching pipeline")
    try:
        # Imported here so a problem in the engine shows up in this
        # function's logs instead of breaking every function at load time.
        import firestore_bridge

        db = firestore.client()
        # The scheduled sweep only does cheap housekeeping unless something
        # actually needs matching (see firestore_bridge.run_sweep).
        summary = (
            firestore_bridge.run_sweep(db)
            if sweep
            else firestore_bridge.run_matching(db)
        )
        print(f"Matching finished: {summary}")
    except Exception:
        print("Matching run failed:")
        print(traceback.format_exc())
        raise


# Trigger on CREATE only, never on write: the pipeline itself updates
# preference documents (pending -> processed), and a write trigger would
# fire again on its own updates. Clients cannot edit preferences (see
# firestore.rules), so "created" covers every new request.
@firestore_fn.on_document_created(document="preferences/{prefId}", **_RUN_OPTIONS)
def run_matching_on_preference_create(
    event: firestore_fn.Event[firestore_fn.DocumentSnapshot | None],
) -> None:
    if not MATCH_ON_WRITE:
        return
    _run_matching(f"New preference {event.params.get('prefId')}")


# Listings are only ever created by clients; the pipeline edits them
# (status, value estimate) but never creates them, so this cannot loop.
@firestore_fn.on_document_created(document="listings/{listingId}", **_RUN_OPTIONS)
def run_matching_on_listing_create(
    event: firestore_fn.Event[firestore_fn.DocumentSnapshot | None],
) -> None:
    if not MATCH_ON_WRITE:
        return
    _run_matching(f"New listing {event.params.get('listingId')}")


def should_trigger_on_match_change(before: dict | None, after: dict | None) -> bool:
    """True only when a match's *status* just moved into a freeing/finished
    state. Ignoring other edits matters: the pipeline writes to matches too
    (e.g. `penaltiesApplied`), and reacting to those would loop."""
    before_status = (before or {}).get("status")
    after_status = (after or {}).get("status")
    return before_status != after_status and after_status in TRIGGER_STATUSES


@firestore_fn.on_document_updated(document="matches/{matchId}", **_RUN_OPTIONS)
def run_matching_on_match_change(
    event: firestore_fn.Event[firestore_fn.Change[firestore_fn.DocumentSnapshot | None]],
) -> None:
    before = event.data.before.to_dict() if event.data.before else None
    after = event.data.after.to_dict() if event.data.after else None
    if not should_trigger_on_match_change(before, after):
        return
    _run_matching(f"Match {event.params.get('matchId')} became {after.get('status')}")


# Needs Cloud Scheduler (Blaze plan). Without this, a pending match whose
# deadline passes stays 'pending' until some unrelated trigger happens to
# run the housekeeping, and its members stay locked out of new matches.
@scheduler_fn.on_schedule(
    schedule="every 5 minutes",
    **{k: v for k, v in _RUN_OPTIONS.items() if k != "max_instances"},
    max_instances=1,
)
def run_matching_scheduled(event: scheduler_fn.ScheduledEvent) -> None:
    _run_matching("Scheduled sweep", sweep=True)
