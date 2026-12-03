"""Third audit, the dashboard findings (11-15, 17): text checks on dashboard.html and sw.js,
like tests/test_audit2_dashboard.py, and one function run in node where there is one."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "casebroker" / "static"
DASH = (STATIC / "dashboard.html").read_text()
SW = (STATIC / "sw.js").read_text()


def _fn(start, span=2500):
    i = DASH.index(start)
    return DASH[i:i + span]


def test_a_reopened_old_case_keeps_its_wind_field_and_the_oldest_other_one_is_dropped():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    body = _fn("function wfTrim(")
    body = body[:body.index("\n  }\n") + 5]
    js = """
      const wfStates = new Map(); const WF_KEEP = 3;
      %s
      const open = (id) => { const s = wfStates.get(id) || {}; wfStates.set(id, s); s.field = 1; s.status = "ready"; wfTrim(id); };
      ["A", "B", "C", "D", "A"].forEach(open);
      console.log(["A", "B", "C", "D"].map((k) => wfStates.get(k).status).join(","));
    """ % body
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "ready,idle,ready,ready"
    assert DASH.count("wfTrim(id);") == 2 and "wfTrim();" not in DASH


def test_the_open_case_that_fell_off_the_page_is_fetched_fresh_and_kept_on_top():
    """Runs the shipped loadCases, with the harness of tests/test_deeplinks.py."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    body = _fn("async function loadCases(started)", 4000)
    body = body[:body.index("\n  }\n\n") + 5]
    js = """
      const asked = [], drawn = [];
      let casesShownGen = 0, casesWantGen = 0, gen = 0, openDetailId = "X", late = null;
      const casesBusy = () => {}, renderPager = () => {}, casesSkeletonDone = () => {};
      const renderCasesTable = (rows) => drawn.push(rows.map((c) => c.case_id).join(""));
      const $ = () => ({ style: {} });
      const caseList = { limit: 25, offset: 0 };
      const startCases = () => ({ gen: ++gen, single: false, promise: Promise.resolve({ total: 9, cases: [{ case_id: "A" }, { case_id: "B" }] }) });
      const api = async (path) => { asked.push(path); if (late) late(); return { case_id: "X", state: "running" }; };
      %s
      (async () => {
        const assert = require("assert");
        await loadCases();
        assert.deepStrictEqual([asked, drawn], [["/v1/cases/X"], ["XAB"]]);
        openDetailId = "A"; asked.length = drawn.length = 0;
        await loadCases();
        assert.deepStrictEqual([asked, drawn], [[], ["AB"]], "on the page: no second request, no second row");
        // A newer answer draws while the open case is being asked for: this one stands down.
        openDetailId = "X"; drawn.length = 0; late = () => { casesShownGen = gen + 1; };
        await loadCases();
        assert.deepStrictEqual(drawn, []);
      })().catch((e) => { console.error(e); process.exit(1); });
    """ % body
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_401_for_a_signed_in_user_asks_the_broker_who_they_are_and_does_not_refresh_again():
    body = _fn('setConn("bad", "unauthorized (401)")', 600)
    body = body[:body.index("} else {")]
    assert "loadAuthState();" in body and "refresh()" not in body.replace("No refresh() after", "")


def test_every_request_built_from_the_broker_field_cuts_a_slash_at_its_end():
    assert '$("broker").value.trim() + ' not in DASH
    assert DASH.count('fetch(brokerBase($("broker").value) + ') >= 6


def test_the_worker_table_is_left_alone_while_a_canary_select_is_open_and_a_choice_still_redraws():
    i = DASH.index('$("relWorkers").innerHTML = ')
    assert DASH[i - 80:i].strip().endswith('if (!document.activeElement?.matches("#relWorkers select"))')
    body = _fn("async function releaseCallForcing(", 1200)
    body = body[:body.index("await loadReleases()")]
    assert 'if ($("relWorkers").contains(document.activeElement)) document.activeElement.blur();' in body


def test_a_push_click_only_takes_a_tab_that_shows_the_dashboard():
    i = SW.index("const tab = tabs.find(")
    assert 'u.pathname === "/"' in SW[i:i + 200]
