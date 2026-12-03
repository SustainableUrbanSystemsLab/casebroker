"""Second audit, the dashboard findings (42-45) and the kill-switch gate: text checks on
dashboard.html, like tests/test_release_files.py does, since the page has no JS harness."""
from pathlib import Path

DASH = (Path(__file__).resolve().parent.parent / "casebroker" / "static" / "dashboard.html").read_text()


def _fn(start, span=2500):
    i = DASH.index(start)
    return DASH[i:i + span]


def test_a_done_count_that_grew_without_a_new_id_does_not_fire_a_second_case_finished_notice():
    body = _fn("async function checkFinished(")
    body = body[:body.index("\n  }\n")]
    assert "fireNotification(fresh, doneCount)" in body
    assert body.count("fireNotification(") == 1 and "case(s)" not in body


def test_escape_on_a_looked_up_case_leaves_the_lookup_instead_of_reloading_the_same_case():
    body = _fn('e.key === "Escape"', 500)
    assert "caseList.singleId = null" in body and "requeryCases()" in body


def test_requeue_and_park_are_drawn_only_for_an_admin_because_the_server_refuses_everyone_else():
    i = DASH.index("Pull off node</dt>")
    assert 'c.state === "leased" && isAdminNow()' in DASH[i - 200:i]


def test_a_failed_approve_or_deny_redraws_the_pairing_list_so_the_button_is_enabled_again():
    body = _fn('e.target.closest("[data-pair]")', 700)
    caught = body[body.index("catch (err)"):body.index("loadPairings()")]
    assert "pairShown = null" in caught


def test_the_kill_switch_is_hidden_when_the_previous_target_is_the_current_one():
    assert '$("relKillBtn").hidden = !(back && r.target_build && back !== r.target_build);' in _fn("function renderReleases(", 6000)
