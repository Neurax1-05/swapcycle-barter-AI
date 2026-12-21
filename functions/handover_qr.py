"""Per-link handover QR tokens for SwapCycle (FYP2 P0.1).

Why per-TRANSACTION (per-handover-link) QR instead of per-user QR?
------------------------------------------------------------------
A permanent per-user QR can be screenshotted and replayed for future fake swaps
(reputation farming). A per-link token bound to
(matchId, giverUid, receiverUid, listingId, nonce) proves the giver is
physically present with the receiver for THIS exact item and match, and cannot
be reused anywhere else.

Access model (see firestore.rules):
  * Stored at: matches/{matchId}/handoverCodes/{giverUid}
  * Readable ONLY by `giverUid` (receiver cannot read it from Firestore to
    fake a scan without physically meeting the giver).
  * Writable ONLY by the backend Admin SDK.
"""

import hashlib
import hmac
import json
import secrets

HANDOVER_CODES_SUBCOLLECTION = "handoverCodes"
PAYLOAD_VERSION = 1


def generate_handover_code(match_id, giver_uid, receiver_uid, listing_id):
    """Create a cryptographically random one-time handover token for one link."""
    nonce = secrets.token_hex(8)  # 64-bit random hex nonce
    short_code = nonce[:8].upper()
    nonce_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    return {
        "v": PAYLOAD_VERSION,
        "matchId": str(match_id),
        "giverUid": str(giver_uid),
        "receiverUid": str(receiver_uid),
        "listingId": str(listing_id),
        "nonce": nonce,
        "shortCode": short_code,
        "nonceHash": nonce_hash,
    }


def build_qr_payload(record):
    """Compact JSON payload encoded inside the giver's QR code."""
    return json.dumps(
        {
            "v": record.get("v", PAYLOAD_VERSION),
            "matchId": record["matchId"],
            "giverUid": record["giverUid"],
            "receiverUid": record["receiverUid"],
            "listingId": record["listingId"],
            "nonce": record["nonce"],
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def verify_handover_proof(expected, presented):
    """Verify a scanned QR JSON string, dict, or manual short code.

    Returns (ok: bool, reason: str). Uses constant-time comparison to avoid
    timing leaks.
    """
    if not isinstance(expected, dict) or not expected.get("nonce"):
        return False, "Missing expected handover token."

    # Manual backup code path (8-char uppercase hex string)
    if isinstance(presented, str):
        stripped = presented.strip()
        if not stripped.startswith("{"):
            exp_short = str(expected.get("shortCode", "")).strip().upper()
            if exp_short and hmac.compare_digest(stripped.upper(), exp_short):
                return True, "verified_short_code"
            return False, "Backup code does not match."
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            return False, "QR payload is not valid JSON."
    elif isinstance(presented, dict):
        data = presented
    else:
        return False, "Invalid handover proof format."

    if not isinstance(data, dict):
        return False, "QR payload must be an object."
    if data.get("v") != PAYLOAD_VERSION:
        return False, "Unsupported QR payload version."
    for field in ("matchId", "giverUid", "receiverUid", "listingId"):
        if str(data.get(field, "")) != str(expected.get(field, "")):
            return False, f"QR {field} does not match this swap link."
    nonce = str(data.get("nonce", ""))
    if not nonce or not hmac.compare_digest(nonce, str(expected["nonce"])):
        return False, "QR token is invalid."
    return True, "verified_qr"


def write_handover_codes_for_match(db, match_id, exchanges):
    """Write one private handover code doc per exchange link.

    In exchanges[], `toUser` is the giver/owner of `listingId` and `fromUser`
    is the buyer/receiver.
    """
    if not exchanges:
        return {}
    coll = (
        db.collection("matches")
        .document(str(match_id))
        .collection(HANDOVER_CODES_SUBCOLLECTION)
    )
    written = {}
    for ex in exchanges:
        if not isinstance(ex, dict):
            continue
        giver = ex.get("toUser")
        receiver = ex.get("fromUser")
        listing_id = ex.get("listingId")
        if not (giver and receiver and listing_id):
            continue
        record = generate_handover_code(match_id, giver, receiver, listing_id)
        coll.document(str(giver)).set(record)
        written[str(giver)] = record
    return written
