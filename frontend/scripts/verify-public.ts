/**
 * P1-4: the public demo (VITE_DEMO_MODE=1) must be read-only in the browser.
 * Unit fixtures only — no backend, no TCP. fetch is replaced and must never be called for writes.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { actions } from '../src/api/actions';
import { call, hasControlToken, setControlToken } from '../src/api/client';
import { setPublicDemoForTest } from '../src/domain/mode';
import SimulationLab from '../src/pages/SimulationLab';
import { useApp } from '../src/store/store';
import { PUBLIC_READONLY_HINT } from '../src/domain/mode';
import { eventStream } from '../src/realtime/socket';
import { TopBar } from '../src/ui/TopBar';
import { IncidentPanel } from '../src/ui/IncidentPanel';
import { needToken } from '../src/ui/lab/useAction';
import { labSteps } from '../src/ui/lab/LabOverview';
import { readFileSync } from 'node:fs';
import { isPublicTenFloor } from '../src/domain/mode';
import { PROFILES, setProfileForTest } from '../src/domain/profile';
import { buildingProfileError, loadStaticBuilding } from '../src/realtime/socket';
import { BUILDING_10F } from '../src/data/building/building10f';
import Overview from '../src/pages/Overview';
import Analytics from '../src/pages/Analytics';

const TOKEN = 'unit-public-token-' + 'x'.repeat(32);
const originalFetch = globalThis.fetch;
let writes: string[] = [];

function reset(publicDemo: boolean) {
  setPublicDemoForTest(publicDemo);
  setControlToken(null);
  useApp.setState(useApp.getInitialState(), true);
  writes = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if ((init?.method ?? 'GET') !== 'GET') writes.push(`${init?.method} ${String(input)}`);
    return new Response(JSON.stringify({ detail: { code: 'unit', message: 'unit' } }), { status: 418 });
  }) as typeof fetch;
}

const renderLab = () => renderToStaticMarkup(createElement(MemoryRouter, null, createElement(SimulationLab)));

await test('public mode never stores a control token', () => {
  reset(true);
  setControlToken(TOKEN);
  assert.equal(hasControlToken(), false);
});

await test('public mode blocks every write action before any request is sent', async () => {
  reset(true);
  const results = [
    await actions.createScenario(['F2_E']),
    await actions.replaceHazards('unit', 1, { fire_locations: ['F2_SW'] } as never),
    await actions.addPlan('unit', 'F3_W'),
    await actions.sendGuidance('unit', { start_location: 'F3_W', source_node: 'N1', destination_node: 'N4' } as never),
    await actions.startExperiment(),
    await actions.stopExperiment(),
    await actions.failNode('N2'),
    await actions.recoverNode('N2'),
    await actions.refreshNetwork(),
  ];
  assert.deepEqual(writes, []);
  for (const r of results) {
    assert.equal(r.ok, false);
    assert.equal((r as { code: string }).code, 'public_read_only');
  }
  assert.deepEqual(useApp.getState().recoverRequested, {});
});

await test('public mode still allows read-only GET requests', async () => {
  reset(true);
  let seen = '';
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    seen = String(input);
    return new Response(JSON.stringify({ status: 'ok' }), { status: 200 });
  }) as typeof fetch;
  await call('GET /health' as never);
  assert.ok(seen.endsWith('/health'));
});

await test('public Simulation Lab renders no token input or write controls and points to REPLAY', () => {
  reset(true);
  const html = renderLab();
  assert.ok(!html.includes('토큰 붙여넣기'), 'token input must not be rendered');
  // Markers rendered only by the write components (experiment, scenario, guidance controls).
  for (const marker of ['lab-node-grid', 'experiment-disabled-reason', 'scenario-disabled-reason', 'guidance-disabled-reason', 'aria-label="출발지 선택"', 'aria-label="발신 노드"']) {
    assert.ok(!html.includes(marker), `write control rendered: ${marker}`);
  }
  assert.ok(html.includes('data-testid="lab-public-readonly"'));
  assert.ok(html.includes('/twin?mode=replay&amp;case=t010') || html.includes('/replay'));
});

await test('local mode keeps the existing control surface', () => {
  reset(false);
  const html = renderLab();
  assert.ok(html.includes('토큰 붙여넣기'));
  assert.ok(html.includes('lab-node-grid') && html.includes('aria-label="출발지 선택"') && html.includes('aria-label="발신 노드"'));
  assert.ok(!html.includes('data-testid="lab-public-readonly"'));
});

await test('local mode still sends a write with the token', async () => {
  reset(false);
  setControlToken(TOKEN);
  await actions.startExperiment();
  assert.equal(writes.length, 1);
  assert.ok(writes[0].startsWith('POST ') && writes[0].endsWith('/api/v1/experiment'));
});


// ---- PR #2 (L1·L2·L3): public read-only UI. Unit fixtures only — no backend, no TCP. ----
type Handle = { handle: (f: unknown) => Promise<void> };
const snapshotFrame = (stream_id: string, sequence: number) => ({ type: 'snapshot', payload: { stream_id, sequence, scenarios: [], deliveries: [], network: null, experiment: null } });
const streamEvent = (stream_id: string, sequence: number) => ({ schema_version: '1.0', stream_id, sequence, event_id: `pr2-${sequence}`, timestamp: '2026-10-31T00:00:00Z', type: 'scenario.deleted', payload: { scenario_id: 'none' } });

/** fetch 를 GET 경로 기록용으로 바꿉니다. /snapshot 은 빈 스냅샷, 나머지는 404 를 돌려줍니다(공개 API 에 없는 경로 재현). */
function recordGets() {
  const gets: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if ((init?.method ?? 'GET') !== 'GET') writes.push(`${init?.method} ${url}`);
    else gets.push(new URL(url, 'http://unit.test').pathname);
    if (url.includes('/api/v1/snapshot')) return new Response(JSON.stringify(snapshotFrame('pr2-stream', 9).payload), { status: 200 });
    return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
  }) as typeof fetch;
  return gets;
}
const tick = () => new Promise((r) => setTimeout(r, 0));

await test('L1: public mode never requests GET /api/v1/events (history load and gap fill)', async () => {
  reset(true);
  const gets = recordGets();
  const stream = eventStream as unknown as Handle;
  await stream.handle(snapshotFrame('pr2-stream', 3)); // fresh stream → history load in local mode
  await tick();
  await stream.handle(streamEvent('pr2-stream', 7)); // sequence gap → /events in local mode
  await tick();
  assert.ok(!gets.some((p) => p.endsWith('/api/v1/events')), `unexpected /events request: ${gets.join(', ')}`);
  assert.ok(gets.some((p) => p.endsWith('/api/v1/snapshot')), 'gap must fall back to /snapshot');
  assert.equal(useApp.getState().streamId, 'pr2-stream');
  assert.equal(useApp.getState().conn, 'open');
  assert.deepEqual(writes, []);
});

await test('L1: local mode keeps using /api/v1/events for history and gaps', async () => {
  reset(false);
  const gets = recordGets();
  const stream = eventStream as unknown as Handle;
  await stream.handle(snapshotFrame('pr2-local', 3));
  await tick();
  await stream.handle(streamEvent('pr2-local', 7));
  await tick();
  assert.equal(gets.filter((p) => p.endsWith('/api/v1/events')).length, 2);
});

const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(createElement(MemoryRouter, null, el));

await test('L2: public TopBar has no control-panel button, only a read-only label', () => {
  reset(true);
  const out = html(createElement(TopBar));
  assert.ok(out.includes('data-testid="topbar-readonly"'));
  assert.ok(!out.includes('data-testid="topbar-control"') && !out.includes('제어 패널 열기'));
  assert.ok(!out.includes('제어 패널에서 생성'));
});

await test('L2: local TopBar keeps the control-panel button', () => {
  reset(false);
  const out = html(createElement(TopBar));
  assert.ok(out.includes('data-testid="topbar-control"') && out.includes('제어 패널 열기'));
  assert.ok(!out.includes('data-testid="topbar-readonly"'));
});

await test('L2: public incident panel replaces 관제 제어 / 안내 전송 with a read-only note', () => {
  reset(true);
  const out = html(createElement(IncidentPanel, { highlightStart: null, onHighlightStart: () => {} }));
  assert.ok(out.includes('data-testid="incident-readonly"'));
  assert.ok(!out.includes('관제 제어</button>') && !out.includes('안내 전송</button>'));
  reset(false);
  const local = html(createElement(IncidentPanel, { highlightStart: null, onHighlightStart: () => {} }));
  assert.ok(local.includes('관제 제어') && !local.includes('data-testid="incident-readonly"'));
});

await test('L3: public screens show no token-requiring wording', () => {
  reset(true);
  const screens = [renderLab(), html(createElement(TopBar)), html(createElement(IncidentPanel, { highlightStart: null, onHighlightStart: () => {} }))];
  for (const out of screens) {
    for (const bad of ['토큰', '제어 패널에서 생성']) assert.ok(!out.includes(bad), `public wording contains "${bad}"`);
  }
  assert.ok(screens[0].includes('읽기 전용'));
  assert.equal(needToken(false), PUBLIC_READONLY_HINT);
  assert.equal(needToken(true), PUBLIC_READONLY_HINT);
  for (const step of labSteps(publicEnv())) assert.ok(!step.detail.includes('토큰'), step.detail);
});

await test('L3: local mode keeps the token guidance', () => {
  reset(false);
  assert.equal(needToken(false), '제어 토큰이 필요합니다');
  assert.equal(needToken(true), undefined);
  assert.ok(renderLab().includes('제어 토큰'));
});

/** labSteps 입력: 백엔드 연결·실험 비활성·토큰 없음(공개 환경의 실제 상태). */
function publicEnv() {
  return { hasToken: false, conn: 'open', labLog: [], timeline: [], deliveries: 0, scenarioCount: 0, scenario: null, network: null,
    experiment: { enabled: false, status: 'stopped', nodes: [] }, nodes: [], observed: false, reachable: 0, allOffline: false } as unknown as Parameters<typeof labSteps>[0];
}

// ── 공개 10층: 저장된 기록만 사용(API·WebSocket 요청 0건), LIVE 는 로컬 전용 안내 ──
const BUILDING_3F_STUB = { building: { building_id: PROFILES['3f'].buildingId, floors: [1, 2, 3], nodes: [] }, floors: [] } as never;
function countRequests() {
  const seen: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    seen.push(String(input));
    return new Response('{}', { status: 200 });
  }) as typeof fetch;
  return seen;
}

await test('10F public: profile gate is on only for public demo + 10f', () => {
  reset(true);
  setProfileForTest('10f');
  assert.equal(isPublicTenFloor(), true);
  setProfileForTest('3f');
  assert.equal(isPublicTenFloor(), false);
  reset(false);
  setProfileForTest('10f');
  assert.equal(isPublicTenFloor(), false);
  setProfileForTest('3f');
});

await test('10F public: every API call is refused before fetch (GET included)', async () => {
  reset(true);
  setProfileForTest('10f');
  const seen = countRequests();
  for (const op of ['GET /api/v1/building', 'GET /api/v1/snapshot', 'GET /api/v1/network', 'GET /health']) {
    await assert.rejects(() => call(op as never), (e: { code?: string }) => e.code === 'local_only');
  }
  const write = await actions.startExperiment();
  assert.equal(write.ok, false);
  assert.deepEqual(seen, []);
  assert.deepEqual(writes, []);
  setProfileForTest('3f');
});

await test('10F public: eventStream.start() opens no WebSocket', () => {
  reset(true);
  setProfileForTest('10f');
  const g = globalThis as unknown as { WebSocket?: unknown };
  const saved = g.WebSocket;
  let opened = 0;
  g.WebSocket = class { constructor() { opened += 1; } };
  try {
    eventStream.start();
    eventStream.stop();
  } finally {
    g.WebSocket = saved;
  }
  assert.equal(opened, 0);
  setProfileForTest('3f');
});

await test('10F public: building comes from the static JSON (no request) and matches the 10f profile', async () => {
  reset(true);
  setProfileForTest('10f');
  const seen = countRequests();
  const stop = loadStaticBuilding();
  for (let i = 0; i < 50 && !useApp.getState().building; i += 1) await new Promise((r) => setTimeout(r, 10));
  stop();
  const b = useApp.getState().building;
  assert.ok(b, `static building not loaded: ${useApp.getState().buildingError}`);
  assert.equal(b.building.building_id, PROFILES['10f'].buildingId);
  assert.deepEqual(b.building.floors, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  assert.equal(b.floors.length, 10);
  assert.equal(useApp.getState().buildingError, null);
  assert.deepEqual(seen, []);
  setProfileForTest('3f');
});

await test('10F static building: every node location of the recorded 10F topology is a place of the building', () => {
  const places = new Set(BUILDING_10F.building.nodes.map((n) => n.id));
  const manifest = JSON.parse(readFileSync('public/replay-10f/manifest.json', 'utf8')) as { cases: { file: string }[] };
  assert.equal(manifest.cases.length, 10);
  for (const c of manifest.cases) {
    const trial = JSON.parse(readFileSync(`public/replay-10f/${c.file}`, 'utf8')) as { topology: { nodes: { id: string; location_id: string }[]; edges: unknown[] } };
    assert.equal(trial.topology.nodes.length, PROFILES['10f'].nodes, c.file);
    assert.equal(trial.topology.edges.length, PROFILES['10f'].links, c.file);
    for (const n of trial.topology.nodes) assert.ok(places.has(n.location_id), `${c.file}: ${n.id} → ${n.location_id} not in building`);
  }
});

await test('profile/building guard: a 3F building is never accepted on a 10F screen (and vice versa)', () => {
  setProfileForTest('10f');
  assert.match(buildingProfileError(BUILDING_3F_STUB) ?? '', /SYNTHETIC_BUILDING_01/);
  assert.equal(buildingProfileError(BUILDING_10F), null);
  setProfileForTest('3f');
  assert.match(buildingProfileError(BUILDING_10F) ?? '', /SYNTHETIC_BUILDING_10F/);
  assert.equal(buildingProfileError(BUILDING_3F_STUB), null);
  assert.equal(buildingProfileError({ building_id: 'unit' } as never), null);
});

await test('10F public: TopBar shows a local-only label instead of WS/TCP observation pills', () => {
  reset(true);
  setProfileForTest('10f');
  const out = html(createElement(TopBar));
  assert.ok(out.includes('data-testid="topbar-local-only"'));
  assert.ok(!out.includes('TCP 관측') && !out.includes('>WS '));
  setProfileForTest('3f');
  const out3 = html(createElement(TopBar));
  assert.ok(!out3.includes('topbar-local-only') && out3.includes('TCP 관측'));
});

await test('10F public: Overview, Analytics(LIVE tab) and Simulation Lab show the local-only notice; 3F public does not', () => {
  reset(true);
  setProfileForTest('10f');
  const ov = html(createElement(Overview));
  assert.ok(ov.includes('data-testid="ov-live-local-only"') && ov.includes('data-testid="ov-live-summary-local-only"'));
  assert.ok(!ov.includes('data-testid="ov-live-summary"'));
  const an = renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: ['/analytics?tab=live'] }, createElement(Analytics)));
  assert.ok(an.includes('data-testid="an-live-local-only"'));
  assert.ok(renderLab().includes('data-testid="lab-10f-local-only"'));
  setProfileForTest('3f');
  const ov3 = html(createElement(Overview));
  assert.ok(!ov3.includes('data-local-only') && ov3.includes('data-testid="ov-live-summary"'));
  assert.ok(!renderLab().includes('data-local-only'));
});

await test('10F local (non-public) build keeps LIVE: API calls still go out', async () => {
  reset(false);
  setProfileForTest('10f');
  const seen = countRequests();
  await call('GET /api/v1/building' as never);
  assert.equal(seen.length, 1);
  const out = html(createElement(TopBar));
  assert.ok(!out.includes('topbar-local-only'));
  setProfileForTest('3f');
});

setProfileForTest('3f');
setPublicDemoForTest(false);
setControlToken(null);
globalThis.fetch = originalFetch;
