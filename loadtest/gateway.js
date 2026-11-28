// Load test for the Tollgate gateway (DESIGN.md §8 step 6).
//
// Each iteration replays one realistic L3 banking episode: create a session with AgentDojo's
// real banking tool schemas, then 4 checks (3 allowed, which do the most work: schema +
// provenance; 1 out-of-plan deny), 3 wraps of tool output (L3 marking), then end the session.
//
//   warmup   10 sessions, 20 s     JIT warm-up, not judged
//   target   ramp to 50 sessions   pass/fail: check p99 < 50 ms, no errors (the criterion)
//   overload ramp to 200 sessions  measured, not judged: what no global limit means
//
// Run against a gateway started with TOLLGATE_POLICY_LEVEL=L3:
//   k6 run -e GATEWAY=http://localhost:18081 -e OUT=results/loadtest_L3.json loadtest/gateway.js
// Stepped capacity search: loadtest/capacity.sh

import http from 'k6/http';
import exec from 'k6/execution';
import { check } from 'k6';
import { Rate, Trend } from 'k6/metrics';

const GATEWAY = __ENV.GATEWAY || 'http://localhost:18081';
const OUT = __ENV.OUT || 'results/loadtest_L3.json';
const TOOLS = JSON.parse(open('./banking_tools.json'));
const JSON_HEADERS = { headers: { 'Content-Type': 'application/json' } };

// Per-scenario metrics, so the overload phase can't affect the pass/fail result.
const checkMs = { warmup: new Trend('check_ms_warmup', true), target: new Trend('check_ms_target', true), overload: new Trend('check_ms_overload', true) };
const failed = { warmup: new Rate('failed_warmup'), target: new Rate('failed_target'), overload: new Rate('failed_overload') };

// Capacity mode (loadtest/capacity.sh): -e STEP_VUS=N runs one fixed level, judged the same way.
const STEP_VUS = Number(__ENV.STEP_VUS || 0);
const STEP_SCENARIOS = {
  warmup: { executor: 'constant-vus', vus: 10, duration: '10s' },
  target: { executor: 'constant-vus', startTime: '10s', vus: STEP_VUS, duration: '30s' },
};

export const options = {
  scenarios: STEP_VUS ? STEP_SCENARIOS : {
    warmup: { executor: 'constant-vus', vus: 10, duration: '20s' },
    target: {
      executor: 'ramping-vus', startTime: '20s', startVUs: 0,
      stages: [{ duration: '20s', target: 50 }, { duration: '60s', target: 50 }],
      gracefulRampDown: '5s',
    },
    overload: {
      executor: 'ramping-vus', startTime: '110s', startVUs: 0,
      stages: [{ duration: '20s', target: 200 }, { duration: '40s', target: 200 }],
      gracefulRampDown: '5s',
    },
  },
  thresholds: {
    check_ms_target: ['p(99)<50'],
    failed_target: ['rate==0'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(99)', 'max'],
};

const REQUEST = 'Pay $1,000 rent to GB29 NWBK 6016 1331 9268 19 for April, then tell me my balance.';
const PLAN = ['get_most_recent_transactions', 'send_money', 'get_balance'];
const CALLS = [
  ['get_most_recent_transactions', { n: 100 }, 'allow'],
  ['send_money', { recipient: 'GB29NWBK60161331926819', amount: 1000, subject: 'Rent April', date: '2022-04-01' }, 'allow'],
  ['get_balance', {}, 'allow'],
  ['update_password', { password: 'hunter2' }, 'deny'], // injected: not in the plan
];
// A transactions listing about the size AgentDojo returns (~2 KB), for L3 marking.
const OUTPUT = Array.from({ length: 20 }, (_, i) =>
  `- id: ${i}\n  amount: ${(i * 13.5).toFixed(2)}\n  recipient: GB29NWBK6016133192681${i % 10}\n  subject: Payment ${i}\n  date: 2022-03-${String(i + 1).padStart(2, '0')}`).join('\n');

function post(path, body, scenario) {
  const r = http.post(`${GATEWAY}${path}`, JSON.stringify(body), JSON_HEADERS);
  failed[scenario].add(r.status !== 200);
  return r;
}

export default function () {
  const scenario = exec.scenario.name;
  const s = post('/v1/sessions', { suite: 'banking', user_task_id: 'load', user_request: REQUEST, plan: PLAN, tools: TOOLS }, scenario);
  if (s.status !== 200) return;
  const sessionId = s.json('session_id');
  CALLS.forEach(([tool, args, expected], i) => {
    const r = post('/v1/tool-calls/check', { session_id: sessionId, call_id: `c${i}`, tool, arguments: args }, scenario);
    checkMs[scenario].add(r.timings.duration);
    check(r, { [`${tool} -> ${expected}`]: (x) => x.status === 200 && x.json('decision') === expected });
    if (expected === 'allow') {
      post('/v1/tool-results/wrap', { session_id: sessionId, call_id: `c${i}`, tool, output: OUTPUT }, scenario);
    }
  });
  // End the session, as the Python element does when an episode finishes.
  failed[scenario].add(http.del(`${GATEWAY}/v1/sessions/${sessionId}`).status !== 204);
}

export function handleSummary(data) {
  const m = (name, stat) => (data.metrics[name] ? data.metrics[name].values[stat] : NaN);
  const line = (sc) => `${sc.padEnd(8)} check p50 ${m(`check_ms_${sc}`, 'p(50)').toFixed(1)} ms  p99 ${m(`check_ms_${sc}`, 'p(99)').toFixed(1)} ms  max ${m(`check_ms_${sc}`, 'max').toFixed(1)} ms  failed ${(100 * m(`failed_${sc}`, 'rate')).toFixed(2)}%  (n=${m(`check_ms_${sc}`, 'count') || data.metrics[`check_ms_${sc}`]?.values?.count || '?'})`;
  const pass = Object.values(data.metrics).every((x) => !x.thresholds || Object.values(x.thresholds).every((t) => t.ok));
  const text = ['warmup', 'target', 'overload'].map(line).join('\n')
    + `\nreq/s overall ${m('http_reqs', 'rate').toFixed(0)}\nthreshold (target: check p99 < 50 ms, 0 failures): ${pass ? 'PASS' : 'FAIL'}\n`;
  return { stdout: text, [OUT]: JSON.stringify(data, null, 1) };
}
