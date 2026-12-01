// Exercises the SHIPPED fleetCards out of dashboard.html: the strip that claims
// to be the worker fleet.
const fs = require('fs');
const src = fs.readFileSync('casebroker/static/dashboard.html', 'utf8').match(/<script>([\s\S]*)<\/script>/)[1];
const i = src.indexOf('function fleetCards(');
let d = 0, end = i;
for (let k = src.indexOf('{', i); k < src.length; k++) {
  if (src[k] === '{') d++; else if (src[k] === '}') { d--; if (d === 0) { end = k + 1; break; } }
}
eval(src.slice(i, end));
// What fleetCards reads each worker with: the page's own, so the cards and the table agree.
const grab = (name) => {
  const at = src.indexOf(`function ${name}(`);
  let depth = 0;
  for (let k = src.indexOf('{', src.indexOf(')', at)); k < src.length; k++) {
    if (src[k] === '{') depth++; else if (src[k] === '}') { depth--; if (depth === 0) return src.slice(at, k + 1); }
  }
  throw new Error('not found: ' + name);
};
eval(src.match(/const finite = .*;/)[0].replace(/^const /, 'var '));
eval(grab('workerCondition'));

const NOW = 1_000_000;
let bad = 0;
const check = (label, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) { bad++; console.log(`MISMATCH ${label}: ${JSON.stringify(got)} want ${JSON.stringify(want)}`); }
};

// A workstation solving a case had no card at all before this.
let cards = fleetCards(
  [{ worker_id: 'foam', cluster: null, current_case: 'v2-1', last_seen: NOW - 10 }],
  [], NOW);
check('workstation appears', cards.map(c => [c.name, c.working, c.idle, c.queued]),
      [['Workstations', 1, 0, null]]);
check('workstation is not stale', cards[0].stale, false);

// Two workstations, one idle: counted together, not one card each.
cards = fleetCards([
  { worker_id: 'foam', cluster: null, current_case: 'v2-1', last_seen: NOW - 10 },
  { worker_id: 'ws2', cluster: null, current_case: null, last_seen: NOW - 20 },
], [], NOW);
check('workstations aggregate', [cards.length, cards[0].working, cards[0].idle], [1, 1, 1]);

// A cluster that reports a queue keeps it, and its live workers are observed.
cards = fleetCards(
  [{ worker_id: 'phoenix-1-2', cluster: 'Phoenix', current_case: 'v2-9', last_seen: NOW - 30 }],
  [{ cluster: 'Phoenix', running: 4, queued: 3, detail: '', age_seconds: 60 }], NOW);
check('cluster keeps its queue', cards.map(c => [c.name, c.working, c.queued, c.stale]),
      [['Phoenix', 1, 3, false]]);

// A cluster with a FRESH report and no live workers yet still shows its scheduler's
// running count (jobs just started on SLURM before their first lease).
cards = fleetCards([], [{ cluster: 'ICE', running: 4, queued: 3, detail: '', age_seconds: 60 }], NOW);
check('fresh report with no workers keeps running and queued',
      [cards[0].name, cards[0].stale, cards[0].working, cards[0].queued],
      ['ICE', false, 4, 3]);

// Once a report is stale (> 15 min) but recent (< 24 h, e.g. jobs submitted and waiting in
// queue), do NOT fabricate `working` from stale `running`, while keeping `queued` visible.
cards = fleetCards([], [{ cluster: 'ICE', running: 4, queued: 3, detail: '', age_seconds: 3600 }], NOW);
check('stale recent report drops running but keeps queued',
      [cards[0].name, cards[0].stale, cards[0].expired, cards[0].report_stale, cards[0].working, cards[0].queued],
      ['ICE', true, false, true, 0, 3]);

// A cluster whose report is 11 days old (> 24 h) stays clickable/dismissible, but must
// never claim live `working` or `queued` counts from an old exited-job snapshot.
cards = fleetCards([], [{ cluster: 'ICE', running: 4, queued: 3, detail: 'e3d-node-ice: 3 pending, 4 running', age_seconds: 273 * 3600 }], NOW);
check('expired cluster drops working and queued',
      [cards[0].name, cards[0].stale, cards[0].expired, cards[0].report_stale, cards[0].working, cards[0].queued],
      ['ICE', true, true, true, 0, null]);
check('expired detail is labeled as historical', cards[0].detail, 'last report: e3d-node-ice: 3 pending, 4 running');

// Live workers on a cluster keep the card fresh even if the optional scheduler report is expired.
cards = fleetCards(
  [{ worker_id: 'ice-1', cluster: 'ICE', current_case: 'v2-1', last_seen: NOW - 20 }],
  [{ cluster: 'ICE', running: 4, queued: 9, detail: 'old', age_seconds: 273 * 3600 }], NOW);
check('live workers override expired report staleness',
      [cards[0].stale, cards[0].report_stale, cards[0].working, cards[0].queued],
      [false, true, 1, null]);

// Both kinds at once, busiest first.
cards = fleetCards([
  { worker_id: 'foam', cluster: null, current_case: null, last_seen: NOW - 10 },
  { worker_id: 'p1', cluster: 'Phoenix', current_case: 'v2-1', last_seen: NOW - 10 },
  { worker_id: 'p2', cluster: 'Phoenix', current_case: 'v2-2', last_seen: NOW - 10 },
], [{ cluster: 'Phoenix', running: 2, queued: 7, detail: '', age_seconds: 30 }], NOW);
check('both kinds, busiest first', cards.map(c => c.name), ['Phoenix', 'Workstations']);
check('idle workstation still counted', cards[1].idle, 1);

// A workstation nobody has heard from in an hour reads stale, by the same 300 s
// rule the Workers table's Offline badge uses -- two panels must not disagree.
cards = fleetCards([{ worker_id: 'foam', cluster: null, current_case: null, last_seen: NOW - 3600 }], [], NOW);
check('quiet workstation is stale', cards[0].stale, true);

// Nine working and two gone for 16 h: the gone ones are OFFLINE, not idle -- the
// Workers table's Offline badge (300 s) and this card must say the same thing.
cards = fleetCards([
  { worker_id: 'foam', cluster: null, current_case: 'v2-1', last_seen: NOW - 20 },
  { worker_id: 'ws2', cluster: null, current_case: null, last_seen: NOW - 30 },
  { worker_id: 'gone1', cluster: null, current_case: null, last_seen: NOW - 16 * 3600 },
  { worker_id: 'gone2', cluster: null, current_case: null, last_seen: NOW - 17 * 3600 },
], [], NOW);
check('offline is not idle', [cards[0].working, cards[0].idle, cards[0].offline], [1, 1, 2]);
check('a live worker keeps the card fresh', cards[0].stale, false);
// The boundary is the table's: < 300 s is Active, 300 s is Offline.
cards = fleetCards([{ worker_id: 'a', cluster: null, current_case: null, last_seen: NOW - 299 },
                    { worker_id: 'b', cluster: null, current_case: null, last_seen: NOW - 300 }], [], NOW);
check('offline boundary matches the table', [cards[0].idle, cards[0].offline], [1, 1]);

// One cluster, two spellings: E3D's --cluster Phoenix and the retired reporter's lowercase
// row, which the fleet table keeps for good. One card, the live worker's spelling, and the
// queue from the fresher report whichever order the two arrive in.
for (const fleet of [
  [{ cluster: 'Phoenix', queued: 4, running: 2, age_seconds: 60 }, { cluster: 'phoenix', queued: 20, running: 0, age_seconds: 86400 * 40 }],
  [{ cluster: 'phoenix', queued: 20, running: 0, age_seconds: 86400 * 40 }, { cluster: 'Phoenix', queued: 4, running: 2, age_seconds: 60 }],
]) {
  cards = fleetCards([{ worker_id: 'phoenix-4711', cluster: 'Phoenix', current_case: 'v2-1', last_seen: NOW - 10 }], fleet, NOW);
  check('one card per cluster, any case', cards.map(c => [c.name, c.working, c.queued, c.stale, c.cluster]),
        [['Phoenix', 1, 4, false, true]]);
}
cards = fleetCards([{ worker_id: 'ws', cluster: null, current_case: null, last_seen: NOW - 10 }], [], NOW);
check('the workstations card is not a cluster', !!cards[0].cluster, false);

console.log(bad === 0 ? 'fleet strip: all cases agree' : `${bad} mismatches`);
process.exit(bad === 0 ? 0 : 1);
