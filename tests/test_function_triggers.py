"""The Cloud Function's match trigger must fire on a status change into a
freeing/finished state and NOT on the pipeline's own writes (loop guard)."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("firebase_functions")
pytest.importorskip("firebase_admin")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))
import main as fn  # noqa: E402


@pytest.mark.parametrize("new", ["declined", "expired", "completed"])
def test_status_change_into_freeing_state_triggers(new):
    assert fn.should_trigger_on_match_change({"status": "pending"}, {"status": new})


def test_pipeline_own_write_does_not_retrigger():
    # e.g. reliability scoring sets penaltiesApplied; status unchanged
    assert not fn.should_trigger_on_match_change(
        {"status": "declined"}, {"status": "declined", "penaltiesApplied": True})


@pytest.mark.parametrize("new", ["pending", "confirmed"])
def test_open_states_do_not_trigger(new):
    assert not fn.should_trigger_on_match_change({"status": "pending"}, {"status": new})


def test_missing_documents_are_safe():
    assert not fn.should_trigger_on_match_change(None, None)
