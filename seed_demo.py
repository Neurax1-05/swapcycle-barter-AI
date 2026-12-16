"""Demo data so you can try a match + chat with ONE real account.

Creates two fake students (Alex and Bella) and listings/wants that form a
3-person swap cycle with YOUR account:

    you   -> receive Alex's camera
    Alex  -> receives Bella's bicycle
    Bella -> receives YOUR guitar          (the app shows each hand-over)

Usage (from the project folder, with serviceAccountKey.json present):

    py seed_demo.py                       # create the demo data
    py firestore_bridge.py --no-ai        # run the matcher once -> a match appears
    py seed_demo.py confirm               # Alex and Bella confirm the match
    py seed_demo.py reply "hi, library at 3?"            # message from Alex
    py seed_demo.py reply "ok!" --from bella             # message from Bella
    py seed_demo.py clean                 # remove ALL demo data again

Your uid is the "uid" field on your document in the Firestore `users`
collection (it is used by default below; change with --uid).

Everything it creates has an id starting with "demo_" so `clean` is safe.
Uses the admin key, so it bypasses the security rules (that is its job).
"""
import argparse
from datetime import datetime, timezone

DEFAULT_UID = "DdJyFJiJv9hyhgnA2JDHqPbMZuy1"
ALEX, BELLA = "demo_alex", "demo_bella"
NAMES = {ALEX: "Alex Tan (demo)", BELLA: "Bella Lim (demo)"}


def _pref(uid, raw, desired, category, keywords):
    return {
        "userId": uid,
        "rawText": raw,
        "status": "processed",
        "aiModel": "seed",
        "normalized": {
            "item_category": category,
            "desired_item": desired,
            "acceptable_brands": [],
            "minimum_condition": "any",
            "budget_or_value_signal": 0.5,
            "flexibility": 0.3,
            "keywords": keywords,
            "notes": "",
            "urgency": "none",
            "urgency_reason": "",
        },
    }


def build_seed(uid):
    """(users, listings, preferences) as plain dicts keyed by document id.
    Timestamps are added when writing."""
    users = {
        ALEX: {"displayName": NAMES[ALEX], "photoUrl": ""},
        BELLA: {"displayName": NAMES[BELLA], "photoUrl": ""},
    }
    listings = {
        "demo_guitar": {
            "ownerId": uid, "item": "Acoustic guitar", "category": "guitar",
            "brand": "Yamaha", "condition": "good",
            "valueMin": 250, "valueMax": 400,
        },
        "demo_camera": {
            "ownerId": ALEX, "item": "Digital camera", "category": "camera",
            "brand": "Canon", "condition": "good",
            "valueMin": 250, "valueMax": 400,
        },
        "demo_bicycle": {
            "ownerId": BELLA, "item": "Mountain bicycle", "category": "bicycle",
            "brand": "Giant", "condition": "good",
            "valueMin": 250, "valueMax": 400,
        },
    }
    for listing in listings.values():
        listing.update(status="active", valueSource="user")
    prefs = {
        "demo_pref_you": _pref(uid, "I want a digital camera", "digital camera",
                               "camera", ["camera", "digital"]),
        "demo_pref_alex": _pref(ALEX, "I want a mountain bicycle", "mountain bicycle",
                                "bicycle", ["bicycle", "mountain"]),
        "demo_pref_bella": _pref(BELLA, "I want an acoustic guitar", "acoustic guitar",
                                 "guitar", ["guitar", "acoustic"]),
    }
    return users, listings, prefs


# ------------------------------------------------------------------ Firestore
def _db():
    import firestore_bridge as bridge
    return bridge.initialize_firebase()


def seed(uid):
    from firebase_admin import firestore
    db = _db()
    users, listings, prefs = build_seed(uid)
    now = datetime.now(timezone.utc)
    for doc_id, d in users.items():
        db.collection("users").document(doc_id).set(
            {**d, "createdAt": firestore.SERVER_TIMESTAMP,
             "lastSeen": firestore.SERVER_TIMESTAMP, "consentVersion": 1})
    for doc_id, d in listings.items():
        db.collection("listings").document(doc_id).set(
            {**d, "createdAt": firestore.SERVER_TIMESTAMP})
    for doc_id, d in prefs.items():
        db.collection("preferences").document(doc_id).set(
            {**d, "submittedAt": now})
    print("Seeded: 2 fake users, 3 listings, 3 wants.")
    print("Next:   py firestore_bridge.py --no-ai   (then open the app)")


def _my_match(db, uid):
    best = None
    for doc in db.collection("matches").where("cycle", "array_contains", uid).stream():
        d = doc.to_dict() or {}
        if d.get("status") in ("pending", "confirmed") and ALEX in d.get("cycle", []):
            best = doc
    return best


def confirm(uid):
    db = _db()
    m = _my_match(db, uid)
    if not m:
        print("No open demo match yet. Run: py firestore_bridge.py --no-ai")
        return
    m.reference.update({f"confirmations.{ALEX}": True, f"confirmations.{BELLA}": True})
    print(f"Alex and Bella confirmed match {m.id}. Now confirm it in the app.")


def reply(uid, text, sender):
    from firebase_admin import firestore
    db = _db()
    m = _my_match(db, uid)
    if not m:
        print("No open demo match yet. Run: py firestore_bridge.py --no-ai")
        return
    chat_id = "_".join(sorted([uid, sender]))
    m.reference.collection("chats").document(chat_id).collection("messages").add({
        "type": "text", "text": text, "senderId": sender,
        "senderName": NAMES[sender], "createdAt": firestore.SERVER_TIMESTAMP,
    })
    print(f"{NAMES[sender]} said: {text}")


def clean(uid):
    db = _db()
    users, listings, prefs = build_seed(uid)
    for coll, ids in (("users", users), ("listings", listings), ("preferences", prefs)):
        for doc_id in ids:
            db.collection(coll).document(doc_id).delete()
    for doc in db.collection("matches").where("cycle", "array_contains", ALEX).stream():
        for chat in doc.reference.collection("chats").list_documents():
            for msg in chat.collection("messages").stream():
                msg.reference.delete()
        doc.reference.delete()
    for coll in ("reliability",):
        for who in (ALEX, BELLA):
            db.collection(coll).document(who).delete()
    # locks, so you can be matched again
    for who in (uid, ALEX, BELLA):
        db.collection("userLocks").document(who).delete()
    print("Demo data removed (users, listings, wants, matches, chats).")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", nargs="?", default="seed",
                   choices=["seed", "confirm", "reply", "clean"])
    p.add_argument("text", nargs="?", default="Hi! Where should we meet?")
    p.add_argument("--uid", default=DEFAULT_UID)
    p.add_argument("--from", dest="sender", default="alex", choices=["alex", "bella"])
    a = p.parse_args()
    if a.command == "seed":
        seed(a.uid)
    elif a.command == "confirm":
        confirm(a.uid)
    elif a.command == "reply":
        reply(a.uid, a.text, ALEX if a.sender == "alex" else BELLA)
    else:
        clean(a.uid)


if __name__ == "__main__":
    main()
