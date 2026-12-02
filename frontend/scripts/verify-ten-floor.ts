/**
 * npm run verify:ten-floor            (읽기 전용 · 저장소 파일만)
 * npm run verify:ten-floor-source     (읽기 전용 · 10층 본 실험 원본 폴더까지 대조)
 *   원본 폴더: --source <dir> 또는 EXIT_LINK_10F_MAIN_DIR (기본 ../data/measured/ten-floor/main-20261201)
 *
 * 1. 프로필 상수(층·노드·링크 수) = 백엔드 building_10f.json · communication_10f.json
 * 2. Simulation Lab 10층 프리셋 = disaster_scenario_10f.json
 * 3. 10층 분석 JSON(src/data/study/ten-floor-main-study.json): 형식·표본 수·비율 일관성, 보고된 조건별 결과와 일치
 * 4. 10층 재생 기록(public/replay-10f): 형식, 토폴로지 = communication_10f.json, 좌표 = building-layout-10f.json,
 *    공통 재생 엔진 해석(끝 상태 = 기록 ACK), 3층 기록 미포함
 * --source: 5. 분석 JSON 사본 = 원본 파일(SHA-256 과 내용) · 6. 재생 기록의 모든 이벤트·메시지 = 원본 노드 로그(gz)·trial.json
 * 원본 폴더가 없으면 --source 모드는 실패로 끝납니다(검증하지 않은 상태를 통과로 보고하지 않음).
 */
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { PROFILES } from '../src/domain/profile';
import { TEN_FLOOR_WEST_STAIR } from '../src/domain/presets';
import { TF_STRATA, TF_SUPPLEMENTARY, tenFloor, tenFloorProblems } from '../src/domain/tenFloorStudy';
import { eventsSorted, isManifest, isReplayCase, messageProgressAt, nodeViewsAt, replayDuration, type ReplayCase } from '../src/domain/replayEngine';
import { TEN_FLOOR_CORE_CASES } from '../src/ui/replay/TenFloorCasePicker';
import { tenFloorReplayPlaces } from '../src/domain/replayPlaces';

const FRONTEND = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PROJECT = resolve(FRONTEND, '..');
const SIM = resolve(PROJECT, 'src', 'exit_link', 'data', 'simulation');
const PUB = resolve(FRONTEND, 'public', 'replay-10f');
const read = <T,>(p: string) => JSON.parse(readFileSync(p, 'utf8').replace(/^﻿/, '')) as T;
const sha = (p: string) => createHash('sha256').update(readFileSync(p)).digest('hex');
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

let checks = 0;
const problems: string[] = [];
const check = (ok: boolean, msg: string) => {
  checks++;
  if (!ok) problems.push(msg);
};

type Building = { building_id: string; floors: number[]; nodes: { id: string; floor: number; kind: string }[] };
type Comm = { topology_id: string; nodes: { id: string; location_id: string }[]; edges: { source: string; target: string }[] };
const b10 = read<Building>(resolve(SIM, 'building_10f.json'));
const c10 = read<Comm>(resolve(SIM, 'communication_10f.json'));
const b3 = read<Building>(resolve(SIM, 'building.json'));
const c3 = read<Comm>(resolve(SIM, 'communication.json'));

// 1. 프로필 상수
for (const [p, b, c] of [['10f', b10, c10], ['3f', b3, c3]] as const) {
  const info = PROFILES[p];
  check(info.buildingId === b.building_id && info.topologyId === c.topology_id, `${p}: 건물·토폴로지 ID`);
  check(info.floors === b.floors.length && info.nodes === c.nodes.length && info.links === c.edges.length, `${p}: 층 ${b.floors.length} · 노드 ${c.nodes.length} · 링크 ${c.edges.length}`);
}
check(b10.nodes.length === 42 && b10.nodes.filter((n) => n.kind === 'exit').length === 2, '10f: 위치 42개 · 출구 2개');
// REPLAY 화면(건물 API 미연결)에서 쓰는 위치 목록 = 백엔드 건물 정의(층·종류·이름) 42개 모두 일치
{
  const rp = tenFloorReplayPlaces();
  const full = b10.nodes as { id: string; floor: number; kind: string; label: string }[];
  check(rp.size === full.length && full.every((n) => { const x = rp.get(n.id); return !!x && x.floor === n.floor && x.kind === n.kind && x.label === n.label; }), `REPLAY 위치 목록 ${rp.size}개 = building_10f.json(층·종류·이름)`);
}

// 2. 프리셋
const sc = read<{ starts: string[]; steps: { fire_locations: string[]; dangerous_nodes: string[]; blocked_nodes: string[]; blocked_passages: unknown[] }[] }>(resolve(SIM, 'disaster_scenario_10f.json'));
check(same(TEN_FLOOR_WEST_STAIR.starts, sc.starts), '10층 프리셋 출발지 = disaster_scenario_10f.json');
check(same(TEN_FLOOR_WEST_STAIR.steps.map((s) => s.hazards), sc.steps), '10층 프리셋 단계 = disaster_scenario_10f.json');

// 3. 분석 JSON
const tf = tenFloorProblems();
check(tf.length === 0, `10층 분석 JSON 일관성: ${tf.join(', ')}`);
const rate = (design: 'basic_analysis' | 'supplementary_analysis', scope: string, m: 'fixed_retry' | 'exit_link', e: 'primary' | 'secondary' = 'primary') =>
  tenFloor[design].strata[scope]?.endpoints[e].methods[m].rate;
// 사용자에게 보고된 본 실험 결과와 화면 데이터가 같은지(1차·2차 지표 모두)
const expected: [string, number, number][] = [
  ['normal/none', 1, 1],
  ['single_failure/before_send', 0, 1], ['single_failure/inflight', 0, 1],
  ['sequential_failures/before_send', 0, 1], ['sequential_failures/inflight', 0, 1],
  ['no_route/before_send', 0, 0],
  ['restart/before_send', 0.6667, 1], ['restart/inflight', 0.6667, 1],
];
for (const [scope, f, x] of expected)
  for (const e of ['primary', 'secondary'] as const)
    check(rate('basic_analysis', scope, 'fixed_retry', e) === f && rate('basic_analysis', scope, 'exit_link', e) === x, `기본 비교 ${scope} ${e}: F+R ${f} · EXIT ${x}`);
for (const scope of TF_SUPPLEMENTARY)
  check(rate('supplementary_analysis', scope, 'fixed_retry') === 1 && rate('supplementary_analysis', scope, 'exit_link') === 1, `보완 비교 ${scope}: 두 방식 100%`);
check(TF_STRATA.length === 8 && TF_STRATA.every((s) => tenFloor.basic_analysis.strata[s.scope]), '기본 비교 8조건');
check(tenFloor.basic_analysis.messages_completed + tenFloor.supplementary_analysis.messages_completed === 1200, '메시지 합계 1,200');
check(tenFloor.audits.basic.summary.mismatches === 0 && tenFloor.audits.supplementary.summary.mismatches === 0, '감사 불일치 0');

// 4. 재생 기록
const manifest: unknown = read(resolve(PUB, 'manifest.json'));
check(isManifest(manifest), 'replay-10f manifest 형식');
const cases = isManifest(manifest) ? manifest.cases : [];
check(cases.length >= 5, `replay-10f 사례 ${cases.length}건`);
// REPLAY 핵심 시나리오 5개(선택 UI)는 실제 기록을 가리키고, 각 기록의 조건·방식이 이름과 맞아야 함
const CORE_COND: Record<string, string> = { normal: 'normal', single: 'single_failure', sequential: 'sequential_failures', recover: 'restart', noroute: 'no_route' };
check(TEN_FLOOR_CORE_CASES.length === 5 && new Set(TEN_FLOOR_CORE_CASES.map((c) => c.id)).size === 5, 'REPLAY 핵심 시나리오 5개(중복 없음)');
for (const c of TEN_FLOOR_CORE_CASES) {
  const entry = cases.find((e) => e.id === c.id);
  const d = entry ? (read(resolve(PUB, entry.file)) as ReplayCase) : null;
  check(!!d && d.cell.condition === CORE_COND[c.key] && d.cell.method === 'exit_link', `REPLAY 핵심 '${c.label}' = ${c.id} (${d?.cell.condition ?? '없음'} · ${d?.cell.method ?? '-'})`);
}
const layout = read<{ building_id: string; places: Record<string, { position: [number, number] }> }>(resolve(FRONTEND, 'src', 'data', 'building-layout-10f.json'));
check(layout.building_id === b10.building_id, '10층 배치 building_id');
const floorOf = new Map(b10.nodes.map((n) => [n.id, n.floor]));
const loaded: [string, ReplayCase][] = [];
for (const entry of cases) {
  const d: unknown = read(resolve(PUB, entry.file));
  check(isReplayCase(d), `${entry.id}: 재생 형식`);
  if (!isReplayCase(d)) continue;
  loaded.push([entry.id, d]);
  check(d.cell.cell === entry.id && eventsSorted(d.events) && d.events.every((e, i) => e.seq === i), `${entry.id}: ID·정렬·seq`);
  check(!/^t\d{3}$/.test(entry.id), `${entry.id}: 3층 사례 ID 형식이 아님`);
  check((d.provenance.source_path ?? '').startsWith('data/measured/ten-floor/'), `${entry.id}: 10층 본 실험 원본 경로`);
  check(same(d.topology?.nodes, c10.nodes.map((n) => ({ id: n.id, location_id: n.location_id }))) && same(d.topology?.edges, c10.edges.map((e) => [e.source, e.target])), `${entry.id}: 토폴로지 = communication_10f.json`);
  for (const n of d.topology?.nodes ?? []) check(floorOf.has(n.location_id ?? '') && !!layout.places[n.location_id ?? ''], `${entry.id}: ${n.id} 위치 좌표`);
  const end = replayDuration(d);
  for (const m of d.messages) {
    const fin = messageProgressAt(d, m, end);
    check(fin.stage === (m.result?.ack ? 'acked' : 'failed'), `${entry.id}: 메시지 ${m.position} 끝 상태 ${fin.stage}`);
    check(m.result?.primary_endpoint !== undefined, `${entry.id}: 메시지 ${m.position} 1차 지표 기록`);
  }
  check(nodeViewsAt(d, end).filter((n) => n.status === 'fail').length === new Set(d.events.filter((e) => e.event === 'fault_confirmed').map((e) => e.node)).size, `${entry.id}: 장애 노드 수`);
}

// 5·6. 원본 대조
const sourceMode = process.argv.includes('--source');
if (sourceMode) {
  const i = process.argv.indexOf('--source');
  const arg = process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[i + 1] : undefined;
  const dir = resolve(arg ?? process.env.EXIT_LINK_10F_MAIN_DIR ?? resolve(PROJECT, 'data', 'measured', 'ten-floor', 'main-20261201'));
  if (!existsSync(resolve(dir, 'basic', 'plan.json'))) {
    check(false, `원본 폴더 ${dir} 없음 — 원본 대조를 하지 못했습니다`);
  } else {
    console.log(`원본 폴더: ${dir}`);
    for (const [key, f] of Object.entries(tenFloor.provenance.files)) {
      check(f.sha256 === sha(resolve(dir, f.file)), `${f.file} SHA-256`);
      check(same((tenFloor as unknown as Record<string, unknown>)[key], read(resolve(dir, f.file))), `${f.file} 내용 = 화면 데이터`);
    }
    for (const [design, f] of Object.entries(tenFloor.provenance.plans)) {
      check(f.sha256 === sha(resolve(dir, f.file)), `${f.file} SHA-256`);
      const plan = read<Record<string, any>>(resolve(dir, f.file));
      const p = tenFloor.plans[design as 'basic' | 'supplementary'];
      check(p.run_id === plan.run_id && p.schedule_sha256 === plan.schedule_sha256 && p.preregistration_sha256 === plan.preregistration_sha256 && p.cells_completed === Object.keys(plan.completed).length, `${design}: 계획 식별값`);
    }
    for (const [design, a] of Object.entries(tenFloor.audits)) {
      check(a.sha256 === sha(resolve(dir, a.file)) && same(a.summary, read<{ summary: unknown }>(resolve(dir, a.file)).summary), `${design}: 감사 요약`);
    }
    const INSTR = new Set(['state_updated', 'benchmark_control_frame', 'benchmark_probe_attempt', 'benchmark_connect']);
    const KEEP = ['node', 'event', 'message_id', 'route', 'next_node', 'from_node', 'attempt', 'excluded_links', 'neighbor', 'status', 'previous', 'reason', 'code', 'detail'];
    for (const [id, d] of loaded) {
      const cell = resolve(dir, d.provenance.source_cell ?? '');
      const trial = read<Record<string, any>>(resolve(cell, 'trial.json'));
      check(d.provenance.trial_sha256 === sha(resolve(cell, 'trial.json')), `${id}: trial.json 해시`);
      check(d.provenance.log_manifest_sha256 === sha(resolve(cell, 'p', 'log_manifest.json')), `${id}: log_manifest 해시`);
      check(d.cell.experiment_id === trial.experiment_id && d.cell.method === trial.method && d.cell.condition === trial.condition && trial.repetition === 0, `${id}: 셀 정보·블록 0`);
      const ws: number = trial.window_start_perf_ns;
      const we: number = trial.observation_ended_perf_ns;
      const off = (p: number) => Math.round(((p - ws) / 1e6) * 1e4) / 1e4;
      const lm = read<{ logs: { log: string; gz: string; sha256: string }[] }>(resolve(cell, 'p', 'log_manifest.json'));
      const raw: Record<string, any>[] = [];
      for (const l of lm.logs) {
        const buf = gunzipSync(readFileSync(resolve(cell, 'p', l.gz)));
        check(createHash('sha256').update(buf).digest('hex') === l.sha256 && d.provenance.node_log_sha256?.[l.log] === l.sha256, `${id}: ${l.log} 원본 해시`);
        for (const line of buf.toString('utf8').split('\n')) if (line.trim()) raw.push(JSON.parse(line));
      }
      const window = raw.filter((r) => !INSTR.has(r.event) && typeof r.benchmark_perf_ns === 'number' && r.benchmark_perf_ns >= ws && r.benchmark_perf_ns <= we);
      const used = new Set<Record<string, any>>();
      for (const e of d.events) {
        if (e.event === 'fault_confirmed') {
          const f = (trial.faults as Record<string, any>[]).filter((x) => x.node === e.node);
          check(f.length === 1 && off(f[0].confirmed_perf_ns) === e.offset_ms, `${id}: 장애 ${e.node} 시각`);
          continue;
        }
        const m = window.filter((r) => !used.has(r) && r.event === e.event && r.node === e.node && r.message_id === e.message_id && off(r.benchmark_perf_ns) === e.offset_ms && KEEP.every((k) => same(r[k], (e as Record<string, unknown>)[k])));
        check(m.length >= 1, `${id}: 이벤트 ${e.seq}(${e.event}) 원본 일치 없음`);
        if (m.length) used.add(m[0]);
      }
      check(used.size === window.length, `${id}: 관측 구간 원본 이벤트 ${window.length - used.size}건 누락`);
      for (const m of d.messages) {
        const r = (trial.messages as Record<string, any>[]).find((x) => x.message_id === m.message_id);
        check(!!r, `${id}: 메시지 ${m.position} 원본`);
        if (!r) continue;
        const res = m.result ?? {};
        check(res.ack === r.ack_received && same(res.route, r.ack_route) && res.client_elapsed_ms === r.client_elapsed_ms && res.delivered_observed === r.delivered_observed && res.primary_endpoint === r.primary_endpoint && res.ack_within_deadline === r.ack_within_deadline && res.outcome === r.outcome, `${id}: 메시지 ${m.position} 결과`);
        check(same((m.attempts ?? []).map((a) => [a.number, a.route, a.duration_ms, a.outcome]), (r.attempts ?? []).map((a: Record<string, any>) => [a.number, a.route, a.duration_ms, a.outcome])), `${id}: 메시지 ${m.position} 시도 기록`);
        check(off(r.started_perf_ns) === m.started_offset_ms, `${id}: 메시지 ${m.position} 시작 시각`);
      }
    }
  }
}

// 다른 폴더의 3층 기록이 섞이지 않았는지
check(readdirSync(PUB).every((f) => f === 'manifest.json' || /^(basic|supplementary)-t\d{3}\.json$/.test(f)), 'replay-10f 폴더에는 10층 본 실험 사례만');

console.log(`verify:ten-floor${sourceMode ? '-source' : ''}: ${checks}건 검사 · 실패 ${problems.length}건`);
for (const p of problems.slice(0, 40)) console.log('  FAIL', p);
process.exit(problems.length ? 1 : 0);
