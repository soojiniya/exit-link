/** Unit fixtures only: these are never dashboard data or measured TCP results. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { WsScenarioSnapshot } from '@contracts';
import { actions } from '../src/api/actions';
import { setControlToken } from '../src/api/client';
import { eventStream } from '../src/realtime/socket';
import { useApp } from '../src/store/store';
import type { Snapshot, StreamEvent } from '../src/store/types';
import { recoverySamples } from '../src/domain/analytics';
import type { WsFaultObserved } from '@contracts';

const timestamp = '2026-10-21T00:00:00Z';
const scenario: WsScenarioSnapshot = {
  schema_version: '1.0',
  state: { schema_version: '1.0', scenario_id: 'unit-scenario', building_id: 'unit-building', revision: 2,
    created_at: timestamp, updated_at: timestamp, hazards: { data_origin: 'simulation', fire_locations: [],
      dangerous_nodes: [], blocked_nodes: [], blocked_passages: [] }, data_origin: 'simulation', real_world_safety_verified: false },
  plans: [{ scenario_id: 'unit-scenario', building_id: 'unit-building', scenario_revision: 2, route_version: 2,
    start_location: 'F2_E', status: 'no_route', reason: 'no_available_exit', path: [], exit_id: null, distance_m: null,
    candidates: [], calculated_at: timestamp, algorithm: 'dijkstra', cost_unit: 'm_assumed', data_origin: 'simulation', real_world_safety_verified: false }],
  events: [],
};
const experiment = { enabled: true, experiment_id: 'unit-experiment', status: 'running',
  nodes: [{ node_id: 'N2', pid: 123, running: true }], last_error: null, observation_origin: 'real_process_control' };
const event = (type: string, payload: unknown, sequence = 1): StreamEvent => ({ type, payload, sequence,
  schema_version: '1.0', stream_id: 'unit-stream', event_id: `unit-${sequence}`, timestamp } as StreamEvent);
const originalFetch = globalThis.fetch;
function reset() {
  globalThis.fetch = originalFetch;
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ streamId: 'unit-stream' });
  setControlToken('unit-test-token-' + 'x'.repeat(32));
}

await test('creation records actual HTTP 201 rather than a fabricated 200', async () => {
  reset();
  globalThis.fetch = async () => new Response(JSON.stringify(scenario), { status: 201 });
  assert.equal((await actions.createScenario(['F2_E'])).ok, true);
  assert.equal(useApp.getState().labLog.at(-1)?.status, 201);
});

await test('heartbeat arriving before recover HTTP response clears the pending marker', async () => {
  reset();
  globalThis.fetch = async () => {
    assert.ok(useApp.getState().recoverRequested.N2);
    useApp.getState().applyEvent(event('network.event', { timestamp, node_id: 'N1', event: 'neighbor_recovered',
      transport: 'tcp_loopback', observation_origin: 'real_process', details: { neighbor: 'N2' } }));
    return new Response(JSON.stringify(experiment), { status: 200 });
  };
  assert.equal((await actions.recoverNode('N2')).ok, true);
  assert.equal(useApp.getState().recoverRequested.N2, undefined);
});

await test('503 recovery remains a failure and does not leave a recovering marker', async () => {
  reset();
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: { code: 'node_control_failed', message: 'unit bind conflict' } }), { status: 503 });
  const result = await actions.recoverNode('N2');
  assert.equal(result.ok, false);
  assert.equal(useApp.getState().recoverRequested.N2, undefined);
  assert.equal(useApp.getState().labLog.at(-1)?.status, 503);
});

await test('old scenario revision cannot overwrite a newer plan using a larger route version', () => {
  reset();
  useApp.getState().upsertScenario(scenario);
  useApp.getState().applyEvent(event('route.changed', { ...scenario.plans[0], scenario_revision: 1, route_version: 99 }));
  assert.equal(useApp.getState().scenarios['unit-scenario'].plans[0].route_version, 2);
});

await test('gap recovery across a server restart never applies an event from the old stream', async () => {
  reset();
  const snapshot = { stream_id: 'new-stream', sequence: 0, scenarios: [], deliveries: [], network: null,
    experiment: null } as unknown as Snapshot;
  globalThis.fetch = async (input) => new Response(JSON.stringify(String(input).includes('/events?')
    ? { reset_required: true, stream_id: 'new-stream', sequence: 0, events: [] } : snapshot), { status: 200 });
  // Exercise the stream handler without opening a real socket: TCP is tested separately.
  await (eventStream as unknown as { handle: (e: StreamEvent) => Promise<void> }).handle(event('scenario.changed', scenario, 5));
  assert.equal(useApp.getState().streamId, 'new-stream');
  assert.equal(useApp.getState().sequence, 0);
  assert.deepEqual(useApp.getState().scenarios, {});
});

await test('first startup after peer down is not fabricated as a restarted node', () => {
  const raw = (kind: string, node: string, at: number, neighbor?: string) => event('network.event', {
    event: kind, node_id: node, timestamp: `2026-10-21T00:00:0${at}Z`, details: { neighbor },
    transport: 'tcp_loopback', observation_origin: 'real_process',
  }, at) as WsFaultObserved;
  const initial = [raw('neighbor_down', 'N1', 1, 'N2'), raw('node_started', 'N2', 2), raw('neighbor_up', 'N1', 3, 'N2')];
  assert.equal(recoverySamples(initial).length, 0);
  const restarted = [...initial, raw('neighbor_down', 'N1', 4, 'N2'), raw('node_started', 'N2', 5), raw('neighbor_recovered', 'N1', 6, 'N2')];
  // Publication can be grouped by process instead of chronological event time.
  const samples = recoverySamples([restarted[5], restarted[4], restarted[3], ...initial]);
  assert.equal(samples.length, 1);
  assert.equal(samples[0].restartToConfirmMs, 1000);
});


// ---- P1-3: REST / WebSocket ordering and per-start route versions (unit fixtures only) ----
const planFor = (start: string, route_version: number, revision = 2, status: 'route_found' | 'no_route' = 'route_found') => ({
  ...scenario.plans[0], start_location: start, route_version, scenario_revision: revision, status,
  reason: status === 'route_found' ? 'minimum_distance' : 'no_available_exit',
  exit_id: status === 'route_found' ? 'EXIT_E' : null, distance_m: status === 'route_found' ? 22 : null,
  path: status === 'route_found' ? [start, 'EXIT_E'] : [] }) as WsScenarioSnapshot['plans'][number];
const withPlans = (plans: WsScenarioSnapshot['plans'], revision = 2, events = 0): WsScenarioSnapshot => ({
  ...scenario, state: { ...scenario.state, revision }, plans,
  events: Array.from({ length: events }, () => ({}) as never) });

await test('a stale same-revision REST snapshot does not delete a newer route from WebSocket', () => {
  reset();
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 1)]));
  // WS: a new start was registered (plan registration keeps the revision)
  useApp.getState().applyEvent(event('scenario.changed', withPlans([planFor('F2_E', 1), planFor('F3_W', 1)], 2, 2), 1));
  useApp.getState().applyEvent(event('route.changed', planFor('F3_W', 1), 2));
  // late REST response captured before the registration
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 1)], 2, 1));
  const plans = useApp.getState().scenarios['unit-scenario'].plans;
  assert.deepEqual(plans.map((p) => p.start_location).sort(), ['F2_E', 'F3_W']);
  assert.equal(useApp.getState().scenarios['unit-scenario'].events.length, 2);
});

await test('route versions are kept per start: an older plan for one start cannot replace a newer one', () => {
  reset();
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 3), planFor('F3_W', 1)]));
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 2), planFor('F3_W', 2)]));
  const plans = Object.fromEntries(useApp.getState().scenarios['unit-scenario'].plans.map((p) => [p.start_location, p.route_version]));
  assert.deepEqual(plans, { F2_E: 3, F3_W: 2 });
});

await test('a higher revision still replaces every plan, keeping no_route results', () => {
  reset();
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 1), planFor('F3_W', 1)]));
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 2, 3, 'no_route'), planFor('F3_W', 2, 3)], 3));
  const sc = useApp.getState().scenarios['unit-scenario'];
  assert.equal(sc.state.revision, 3);
  assert.equal(sc.plans.find((p) => p.start_location === 'F2_E')?.status, 'no_route');
  // an older revision arriving late is ignored
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 1)], 2));
  assert.equal(useApp.getState().scenarios['unit-scenario'].state.revision, 3);
  assert.equal(useApp.getState().scenarios['unit-scenario'].plans.length, 2);
});

await test('a snapshot older than applied events on the same stream is ignored', () => {
  reset();
  useApp.getState().upsertScenario(withPlans([planFor('F2_E', 1)]));
  useApp.getState().applyEvent(event('route.changed', planFor('F3_W', 1), 7));
  useApp.getState().replaceSnapshot({ stream_id: 'unit-stream', sequence: 3, scenarios: [withPlans([planFor('F2_E', 1)])],
    deliveries: [], network: null, experiment: null } as unknown as Snapshot);
  assert.equal(useApp.getState().sequence, 7);
  assert.equal(useApp.getState().scenarios['unit-scenario'].plans.length, 2);
});

await test('a REST response from before a server restart is not merged into the new stream', async () => {
  reset();
  globalThis.fetch = async () => {
    // the backend restarted while the request was in flight
    useApp.getState().replaceSnapshot({ stream_id: 'restarted-stream', sequence: 0, scenarios: [], deliveries: [],
      network: null, experiment: null } as unknown as Snapshot);
    return new Response(JSON.stringify(scenario), { status: 201 });
  };
  await actions.createScenario(['F2_E']);
  assert.equal(useApp.getState().streamId, 'restarted-stream');
  assert.deepEqual(useApp.getState().scenarios, {});
  assert.equal(useApp.getState().activeScenarioId, null);
});


// ---- PR #1 review: same-revision merge must be order-independent and lossless ----
const ev = (id: string, second: number, event = 'route_calculated') => ({ event_id: id, timestamp: `2026-10-21T00:00:${String(second).padStart(2, '0')}Z`,
  scenario_id: 'unit-scenario', scenario_revision: 2, event, origin: 'computation', details: {} }) as WsScenarioSnapshot['events'][number];
const withEvents = (plans: WsScenarioSnapshot['plans'], events: WsScenarioSnapshot['events']): WsScenarioSnapshot => ({
  ...scenario, state: { ...scenario.state, revision: 2 }, plans, events });
const at = (p: WsScenarioSnapshot['plans'][number], second: number, path: string[]) =>
  ({ ...p, calculated_at: `2026-10-21T00:00:${String(second).padStart(2, '0')}Z`, path }) as WsScenarioSnapshot['plans'][number];
const stateOf = () => {
  const sc = useApp.getState().scenarios['unit-scenario'];
  return { events: sc.events.map((e) => e.event_id), plans: Object.fromEntries(sc.plans.map((p) => [p.start_location, [p.route_version, p.path.join('>')]])) };
};

await test('same revision, same event count, different events: no event is lost', () => {
  reset();
  useApp.getState().upsertScenario(withEvents([planFor('F2_E', 1)], [ev('a', 1), ev('b', 2)]));
  useApp.getState().upsertScenario(withEvents([planFor('F2_E', 1)], [ev('a', 1), ev('c', 3)]));
  assert.deepEqual(stateOf().events, ['a', 'b', 'c']);
});

await test('same route_version with different path keeps the later calculation', () => {
  reset();
  const fresh = at(planFor('F2_E', 1), 9, ['F2_E', 'F2_SE', 'EXIT_E']);
  const stale = at(planFor('F2_E', 1), 1, ['F2_E', 'EXIT_W']);
  useApp.getState().upsertScenario(withEvents([fresh], [ev('a', 1)]));
  useApp.getState().upsertScenario(withEvents([stale], [ev('a', 1)]));
  assert.equal(stateOf().plans.F2_E[1], 'F2_E>F2_SE>EXIT_E');
});

await test('REST and WebSocket arriving in either order give the same final state', () => {
  const older = withEvents([at(planFor('F2_E', 1), 1, ['F2_E', 'EXIT_W'])], [ev('a', 1), ev('b', 2)]);
  const newer = withEvents([at(planFor('F2_E', 1), 5, ['F2_E', 'F2_SE', 'EXIT_E']), planFor('F3_W', 1)], [ev('a', 1), ev('c', 4)]);
  reset();
  useApp.getState().upsertScenario(older);                                          // REST first
  useApp.getState().applyEvent(event('scenario.changed', newer, 1));                // then WS
  const restFirst = stateOf();
  reset();
  useApp.getState().applyEvent(event('scenario.changed', newer, 1));                // WS first
  useApp.getState().upsertScenario(older);                                          // late REST
  const wsFirst = stateOf();
  assert.deepEqual(restFirst, wsFirst);
  assert.deepEqual(wsFirst.events, ['a', 'b', 'c']);
  assert.equal(wsFirst.plans.F2_E[1], 'F2_E>F2_SE>EXIT_E');
  assert.ok(wsFirst.plans.F3_W, 'new start must not disappear');
});

await test('stopped WebSocket ignores a late snapshot from the previous connection', async () => {
  reset();
  const stream = eventStream as unknown as { resnapshot: () => Promise<void>; stop: () => void; start: () => void; connect: () => void };
  const connect = stream.connect;
  stream.connect = () => {};
  let resolve!: (response: Response) => void;
  globalThis.fetch = () => new Promise<Response>((done) => { resolve = done; });
  try {
    stream.start();
    const pending = stream.resnapshot();
    stream.stop();
    stream.start();
    useApp.setState({ streamId: 'new-stream', sequence: 4 });
    resolve(new Response(JSON.stringify({ stream_id: 'old-stream', sequence: 3, scenarios: [], deliveries: [], network: null, experiment: null })));
    await pending;
    assert.equal(useApp.getState().streamId, 'new-stream');
    assert.equal(useApp.getState().sequence, 4);
    globalThis.fetch = async () => new Response(JSON.stringify({ stream_id: 'current-stream', sequence: 5, scenarios: [], deliveries: [], network: null, experiment: null }));
    await stream.resnapshot();
    assert.equal(useApp.getState().streamId, 'current-stream');
    assert.equal(useApp.getState().sequence, 5);
  } finally {
    stream.stop();
    stream.connect = connect;
    globalThis.fetch = originalFetch;
  }
});

reset();
