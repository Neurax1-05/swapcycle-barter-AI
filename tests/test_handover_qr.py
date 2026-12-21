"""Tests for per-link handover QR tokens (`handover_qr.py`)."""

import json

import handover_qr as hq


def test_generate_and_verify_valid_qr_payload():
    rec = hq.generate_handover_code("m1", "alice", "bob", "l_guitar")
    payload = hq.build_qr_payload(rec)
    ok, reason = hq.verify_handover_proof(rec, payload)
    assert ok is True
    assert reason == "verified_qr"


def test_short_code_backup_works_case_insensitively():
    rec = hq.generate_handover_code("m1", "alice", "bob", "l_guitar")
    ok, reason = hq.verify_handover_proof(rec, rec["shortCode"].lower())
    assert ok is True
    assert reason == "verified_short_code"
    ok_bad, _ = hq.verify_handover_proof(rec, "DEADBEEF")
    assert ok_bad is False


def test_replay_and_mismatched_link_fields_rejected():
    rec = hq.generate_handover_code("m1", "alice", "bob", "l_guitar")
    data = json.loads(hq.build_qr_payload(rec))

    for field, wrong in (
        ("matchId", "m2"),
        ("giverUid", "carol"),
        ("receiverUid", "carol"),
        ("listingId", "l_other"),
        ("nonce", "0000000000000000"),
        ("v", 2),
    ):
        tampered = dict(data, **{field: wrong})
        ok, _ = hq.verify_handover_proof(rec, json.dumps(tampered))
        assert ok is False, f"expected {field}={wrong} to fail"


def test_write_handover_codes_creates_unique_per_link_docs():
    written = {}

    class _Doc:
        def __init__(self, path):
            self.path = path

        def set(self, data):
            written[self.path] = data

    class _Coll:
        def __init__(self, prefix=""):
            self.prefix = prefix

        def document(self, doc_id):
            return _DocRef(f"{self.prefix}/{doc_id}")

    class _DocRef(_Doc):
        def collection(self, name):
            return _Coll(f"{self.path}/{name}")

    class _DB:
        def collection(self, name):
            return _Coll(name)

    exchanges = [
        {"fromUser": "b", "toUser": "a", "listingId": "la"},
        {"fromUser": "c", "toUser": "b", "listingId": "lb"},
        {"fromUser": "a", "toUser": "c", "listingId": "lc"},
    ]
    out = hq.write_handover_codes_for_match(_DB(), "m1", exchanges)
    assert set(out.keys()) == {"a", "b", "c"}
    assert len({r["nonce"] for r in out.values()}) == 3
    assert set(written.keys()) == {
        "matches/m1/handoverCodes/a",
        "matches/m1/handoverCodes/b",
        "matches/m1/handoverCodes/c",
    }
