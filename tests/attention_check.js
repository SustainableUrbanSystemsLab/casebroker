// Exercises the SHIPPED attentionItems out of dashboard.html: what the page tells
// somebody to act on, and what it must stay quiet about.
const fs = require('fs');
const assert = require('assert');
const src = fs.readFileSync('casebroker/static/dashboard.html', 'utf8').match(/<script>([\s\S]*)<\/script>/)[1];
const grab = (name) => {
  const at = src.indexOf(`\n  function ${name}(`);
  assert(at >= 0, 'not found: ' + name);
  return src.slice(at, src.indexOf('\n  }\n', at) + 4);
};
eval(src.match(/const finite = .*;/)[0].replace(/^const /, 'var '));
for (const f of ['workerCondition', 'firstSentence', 'ageShort', 'relTime', 'buildState', 'attentionItems']) eval(grab(f));

const NOW = Math.floor(Date.now() / 1000);
const live = { last_seen: NOW - 20, build: '2' };
const w = (id, more) => ({ worker_id: id, ...live, ...more });
const policy = { target_build: '2', target_since: NOW - 60, target_apply: 'case', stuck_after: { case: 3600 }, blocked_builds: [] };
const titles = (st, r = policy) => attentionItems(st, r, NOW).map((i) => i.title);

// A good day, an ended SLURM job and a rollout under way are not problems.
assert.deepStrictEqual(titles({ workers: [w('a')], by_state: { done: 3, pending: 9 } }), []);
assert.deepStrictEqual(titles({ workers: [w('job-1', { last_seen: NOW - 7200 })] }), []);
assert.deepStrictEqual(titles({ workers: [w('a', { build: '1' })] }), []);
assert.deepStrictEqual(titles({}, null), [], 'before the release catalog arrives');

// A silent worker matters while it holds a case.
assert.deepStrictEqual(titles({ workers: [w('a', { last_seen: NOW - 2820, current_case: 'v2-1' })] }), ['a has not reported for 47m']);

// Builds: stuck, rolled back and blocked, each once.
const old = { ...policy, target_since: NOW - 7200 };
assert.deepStrictEqual(titles({ workers: [w('a', { build: '1' })] }, old), ['a is stuck on an old build']);
assert.deepStrictEqual(titles({ workers: [w('a', { build: '1', update_failed: 'x' })] }, old), ['a could not update']);
assert.deepStrictEqual(titles({ workers: [w('a', { build: '1' })] }, { ...old, blocked_builds: ['1'] }), ['a runs a blocked build']);

// An admin's drain is a decision; the broker's own is a symptom.
assert.deepStrictEqual(titles({ workers: [w('a', { drain: 1, drain_reason: 'reboot' })] }), []);
assert.deepStrictEqual(titles({ workers: [w('a', { drain: 1, drain_reason: 'drained by the broker: 5 failed' })] }), ['a was drained automatically']);

// Worst first, and the button leads to the right place.
const items = attentionItems({ expired_leases: 1, expired_lease_release_in_seconds: 5400, by_state: { quarantined: 12 },
                               workers: [w('a', { unfit: 'disk full. Make room' })] }, policy, NOW);
assert.deepStrictEqual(items.map((i) => [i.level, i.title, i.go]), [
  ['bad', 'a cannot run cases', 'worker'], ['bad', '12 cases are quarantined', 'cases'], ['warn', '1 lease has expired', null]]);
assert.strictEqual(items[0].text, 'disk full');
assert.strictEqual(items[2].text, 'Released for other machines in 1 h 30 min.');

// A whole cluster failing is one line.
const many = attentionItems({ workers: ['a', 'b', 'c', 'd', 'e'].map((id) => w(id, { unfit: 'no MPI' })) }, policy, NOW);
assert.deepStrictEqual(many.map((i) => [i.title, i.text, i.go]), [['5 workers cannot run cases', 'a, b, c and 2 more', null]]);
console.log('attention list: all cases agree');
