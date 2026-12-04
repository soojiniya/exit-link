/**
 * npm run verify:ten-floor-robust          (읽기 전용 · 저장소 파일만)
 * npm run verify:ten-floor-robust-source   (읽기 전용 · 원본 연구 폴더와 독립 감사 기록까지 대조)
 *   원본: --source <dir> 또는 EXIT_LINK_10F_ROBUST_DIR (기본 ../data/measured/ten-floor-robust/main-20261203-1809)
 *   감사: --audit <dir> 또는 EXIT_LINK_AUDIT_DIR (기본 <Documents>/EXIT-LINK-AUDIT/audit352-20261204)
 *
 * 1. 화면 데이터(src/data/study/ten-floor-robust-study.json) 형식·표본 수 = 계획, 화면 검사 함수(robustProblems) 통과
 * 2. derived(생성 스크립트 요약)를 셀 요약에서 이 스크립트가 다시 계산해 모두 일치
 * 3. 독립 감사(AUDIT_FINDINGS.md)에서 보고된 값과 일치
 * --source: 4. analysis.json·plan.json 사본 = 원본(SHA-256·내용), 셀 352개 요약 = 원본 trial.json, 사전등록 문서·감사 기록 해시
 * 원본·감사 폴더가 없으면 --source 모드는 실패로 끝납니다(검증하지 않은 상태를 통과로 보고하지 않음).
 */
import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { RB_METHODS, robustProblems, type RbCell, type RbMethod, type RobustStudy } from '../src/domain/tenFloorRobust';

const FRONTEND = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PROJECT = resolve(FRONTEND, '..');
const read = <T,>(p: string) => JSON.parse(readFileSync(p, 'utf8').replace(/^﻿/, '')) as T;
const sha = (p: string) => createHash('sha256').update(readFileSync(p)).digest('hex');
const lfSha = (p: string) => createHash('sha256').update(readFileSync(p).toString('binary').replace(/\r\n/g, '\n'), 'binary').digest('hex');
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const close = (a: number, b: number, eps = 1e-6) => Math.abs(a - b) <= eps;

let checks = 0;
const problems: string[] = [];
const check = (ok: boolean, msg: string) => { checks++; if (!ok) problems.push(msg); };

const d = read<RobustStudy>(resolve(FRONTEND, 'src', 'data', 'study', 'ten-floor-robust-study.json'));
const cells = d.cells;
const comp = cells.filter((c) => c.comparable);

// 1. 형식·표본 수
const rp = robustProblems(d);
check(rp.length === 0, `화면 검사 함수: ${rp.join(', ')}`);
check(cells.length === 352 && d.plan.cells_planned === 352, '셀 352');
check(Object.values(d.plan.blocks).reduce((a, b) => a + b, 0) === 88, '블록 88');
check(cells.reduce((n, c) => n + c.messages.length, 0) === 1056, '메시지 1,056');
check(Object.keys(d.plan.conditions).length === 16, '조건 16');
check(new Set(cells.map((c) => c.index)).size === 352 && cells.every((c, i) => c.index === i && c.folder === `t${String(i).padStart(3, '0')}`), '셀 번호·폴더');
check(d.plan.aborted.length === 0 && d.plan.resumes.length === 0, '중단·재실행 0');
check(same(cells.filter((c) => !c.comparable).map((c) => c.folder), ['t027', 't046']), '비교 불가 셀 = t027, t046');
check(same(d.analysis.noncomparable_cells.map((x) => x.cell), ['t027', 't046']), 'analysis.json 비교 불가 셀');
const blocks = new Map<string, Partial<Record<RbMethod, RbCell>>>();
for (const c of cells) {
  const k = `${c.condition}|${c.block}`;
  blocks.set(k, { ...(blocks.get(k) ?? {}), [c.method]: c });
}
check(blocks.size === 88 && [...blocks.values()].every((v) => RB_METHODS.every((m) => v[m])), '블록마다 4방식');

// 2. derived 재계산
const logFact = (n: number) => { let s = 0; for (let i = 2; i <= n; i++) s += Math.log(i); return s; };
const binomCdf = (k: number, n: number, p: number) => {
  // 로그 공간 합(큰 n·극단 p 에서 언더플로 방지)
  const lf = logFact(n);
  let s = 0;
  for (let i = 0; i <= k; i++) s += Math.exp(lf - logFact(i) - logFact(n - i) + (i ? i * Math.log(p) : 0) + (n - i ? (n - i) * Math.log(1 - p) : 0));
  return s;
};
const cp = (k: number, n: number): [number, number] => {
  const solve = (target: number, kk: number) => { let lo = 0, hi = 1; for (let i = 0; i < 100; i++) { const mid = (lo + hi) / 2; if (binomCdf(kk, n, mid) > target) lo = mid; else hi = mid; } return (lo + hi) / 2; };
  return [k === 0 ? 0 : solve(0.975, k - 1), k === n ? 1 : solve(0.025, k)];
};
const nearest = (v: number[], q: number) => { const s = [...v].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.max(0, Math.ceil(q * s.length) - 1))]; };
for (const [label, rows, tot] of [['비교 가능', comp, d.derived.totals_comparable], ['전체', cells, d.derived.totals_all]] as const) {
  for (const m of RB_METHODS) {
    const ms = rows.filter((c) => c.method === m).flatMap((c) => c.messages);
    const k = ms.filter((x) => x.success).length;
    const t = tot[m];
    check(t.successes === k && t.messages === ms.length && t.acks === ms.filter((x) => x.ack).length, `${label} ${m} 합계`);
    const ci = cp(k, ms.length);
    check(close(ci[0], t.ci95[0], 1e-6) && close(ci[1], t.ci95[1], 1e-6), `${label} ${m} Clopper–Pearson`);
    check(t.failed_attempts === ms.reduce((n, x) => n + x.failed_attempts, 0) && t.attempts === ms.reduce((n, x) => n + x.attempts.length, 0), `${label} ${m} 시도`);
  }
}
// E vs R
const er = [...blocks.entries()].filter(([, v]) => v.exit_link!.comparable && v.reactive_reroute!.comparable);
const dis = er.flatMap(([, v]) => [0, 1, 2].filter((p) => v.exit_link!.messages[p].success !== v.reactive_reroute!.messages[p].success));
check(d.derived.er_common.blocks === er.length && d.derived.er_common.messages === er.length * 3 && d.derived.er_common.disagreements.length === dis.length, 'E·R 공통 블록 요약');
const disAll = [...blocks.values()].flatMap((v) => [0, 1, 2].filter((p) => v.exit_link!.messages[p].success !== v.reactive_reroute!.messages[p].success));
check(d.derived.er_common.disagreements_all_blocks.length === disAll.length, 'E·R 전체 블록 불일치');
// C4
for (const [cond, rows] of Object.entries(d.derived.c4.by_condition)) {
  for (const m of RB_METHODS) {
    const cs = cells.filter((c) => c.condition === cond && c.method === m);
    const runner = cs.filter((c) => c.c4!.kill_during_hold);
    const prereg = runner.filter((c) => c.c4!.attempt1_on_primary === true);
    const exposed = prereg.filter((c) => c.c4!.held_next_node === c.c4!.second);
    const r = rows[m];
    check(r.cells === cs.length && r.held === cs.filter((c) => c.c4!.held).length && r.runner === runner.length && r.prereg === prereg.length && r.exposed === exposed.length
      && r.m1_success === cs.filter((c) => c.messages[0].success).length, `C4 ${cond} ${m} 재계산`);
  }
}
// 조기 우회
const early = cells.filter((c) => c.method === 'exit_link' && c.faults.some((f) => f.node === 'N10' && f.sched_ms === 0)
  && c.messages[0].attempts[0] && c.messages[0].attempts[0].t_ms < 200 && c.messages[0].attempts[0].kind !== 'P');
check(same(early.map((c) => c.folder), d.derived.early_detour.cells.map((x) => x.cell)), '조기 우회 셀 목록 재계산');
check(d.derived.early_detour.first_attempt_success === early.filter((c) => c.messages[0].attempts[0].outcome === 'ack').length, '조기 우회 첫 시도 성공 수');
// 오탐·비용·민감도
check(d.derived.false_down.comparable_total === comp.reduce((n, c) => n + c.false_down, 0), '비교 가능 셀 오탐 합계');
for (const m of RB_METHODS) {
  const cs = comp.filter((c) => c.method === m);
  for (const k of ['probes', 'control_bytes', 'control_frames', 'data_bytes', 'connects', 'connects_ok'] as const)
    check(d.derived.cost.by_method[m][k].median === nearest(cs.map((c) => c.cost[k]), 0.5) && d.derived.cost.by_method[m][k].total === cs.reduce((n, c) => n + c.cost[k], 0), `비용 ${m} ${k}`);
}
// 분석 JSON 과 셀 요약의 대응(비용 중앙값 · 조건별 성공)
for (const [cond, a] of Object.entries(d.analysis.conditions))
  for (const m of RB_METHODS) {
    const cs = comp.filter((c) => c.condition === cond && c.method === m);
    check(a.methods[m].comparable === cs.length, `${cond} ${m} 비교 가능 셀 수`);
    check(a.methods[m].cost_p50.control_bytes === nearest(cs.map((c) => c.cost.control_bytes), 0.5), `${cond} ${m} 제어 바이트 중앙값 = analysis.json`);
  }

// 3. 독립 감사 보고값(AUDIT_FINDINGS.md · out/*.txt)
const tc = d.derived.totals_comparable, ta = d.derived.totals_all;
check(tc.fixed_retry.successes === 112 && tc.backup_route.successes === 216 && tc.reactive_reroute.successes === 249 && tc.exit_link.successes === 249, '감사: 도착 112·216·249·249');
check(tc.reactive_reroute.messages === 261 && tc.exit_link.messages === 261 && ta.exit_link.successes === 252 && ta.reactive_reroute.successes === 252, '감사: 261 분모 · 민감도 252/264');
check(d.derived.er_common.blocks === 86 && d.derived.er_common.messages === 258 && d.derived.er_common.disagreements.length === 0, '감사: E=R 86블록 258메시지 불일치 0');
const c2 = d.analysis.conditions['C2-info-lead-N10'].paired;
check(close(c2.exit_link_minus_backup_route.message1_delivery_ms_both_succeeded.mean ?? 0, -815.0727625, 1e-6) && close(c2.exit_link_minus_reactive_reroute.message1_delivery_ms_both_succeeded.mean ?? 0, -816.7374125, 1e-6), '감사: C2 −815.1 / −816.7 ms');
const n12 = d.derived.c4.by_condition['C4-second-N12'], n13 = d.derived.c4.by_condition['C4-second-N13'];
check(n12.backup_route.exposed === 0 && n12.reactive_reroute.exposed === 8 && n12.exit_link.exposed === 7 && n12.exit_link.runner === 8 && n12.exit_link.prereg === 7, '감사: C4-N12 차단 B0·R8·E7 · E 러너 8 / 사전등록 7');
check(n13.backup_route.exposed === 8 && n13.backup_route.m1_success === 0 && n13.reactive_reroute.exposed === 0 && n13.exit_link.exposed === 0 && n13.exit_link.prereg === 7, '감사: C4-N13 차단 B8(0/8)·R0·E0 · E 사전등록 7');
check(same(d.derived.c4.unrealised_notes.map((n) => n.cell).sort(), ['t113', 't343']), '감사: C4 미실현 t113·t343');
check(same(d.derived.early_detour.cells.map((x) => x.cell), ['t034', 't073', 't113', 't197', 't225', 't239', 't343']) && d.derived.early_detour.first_attempt_success === 2 && d.derived.early_detour.first_attempt_failed === 5, '감사: 조기 우회 7셀(성공 2·실패 5)');
check(d.derived.false_down.comparable_total === 0 && d.derived.false_down.noncomparable.t046 === 18 && d.derived.false_down.noncomparable.t027 === 0, '감사: 오탐 비교 가능 0 · t046 18');
check(d.derived.cost.by_method.exit_link.control_bytes.median === 31273847 && d.derived.cost.by_method.exit_link.probes.median === 4964 && d.derived.cost.by_method.exit_link.connects.median === 157, '감사: 제어 31,273,847 B · probe 4,964 · TCP 157');
check(RB_METHODS.filter((m) => m !== 'exit_link').every((m) => d.derived.cost.by_method[m].control_bytes.total === 0 && d.derived.cost.by_method[m].probes.total === 0), '감사: 다른 3방식 Heartbeat 0');
check(d.derived.c5['C5-restart-D2.0'].m1_success.fixed_retry === 0 && d.derived.c5['C5-restart-D2.0'].fixed_attempt_ms[3][1] < d.derived.c5['C5-restart-D2.0'].node_started_ms[0], '감사: C5-D2.0 F 마지막 시도 < N10 기동');

// 화면 문구 근거: 예측 없는 칸 = C5 Fixed+Retry 3개, 예측 있는 칸은 모두 일치 · 히트맵 제외 셀 주석 대상
const noPred = Object.entries(d.analysis.conditions).flatMap(([id, a]) => RB_METHODS.filter((m) => a.methods[m].predicted_successes_per_cell === null).map((m) => `${id}|${m}`));
check(same(noPred, ['C5-restart-D0.5|fixed_retry', 'C5-restart-D1.0|fixed_retry', 'C5-restart-D2.0|fixed_retry']), `예측 없는 칸 = C5 Fixed+Retry (${noPred.join(', ')})`);
check(Object.values(d.analysis.conditions).every((a) => RB_METHODS.every((m) => !a.methods[m].prediction || a.methods[m].prediction!.cells_agreeing === a.methods[m].prediction!.cells)), '예측 있는 칸 모두 일치');
const exMarks = cells.filter((c) => !c.comparable).map((c) => `${c.condition}|${c.method}|${c.folder}`);
check(same(exMarks, ['C4-second-N12|reactive_reroute|t027', 'C1-single-N10|exit_link|t046']), '히트맵 제외 셀 주석: C4-N12 R t027 · C1-N10 E t046');
check(d.derived.early_detour.cells.every((c) => c.m1_success), '조기 우회 7셀 모두 최종 도착');
// C5 시각화 근거: Fixed+Retry 시도 시각 범위 = 셀 요약
for (const [id, c5] of Object.entries(d.derived.c5)) {
  const f = cells.filter((c) => c.condition === id && c.method === 'fixed_retry');
  c5.fixed_attempt_ms.forEach((r, i) => {
    const ts = f.filter((c) => c.messages[0].attempts.length > i).map((c) => c.messages[0].attempts[i].t_ms);
    check(close(Math.min(...ts), r[0], 1e-9) && close(Math.max(...ts), r[1], 1e-9), `C5 ${id} 시도 ${i + 1} 시각 범위`);
  });
}

// --source
const argv = process.argv.slice(2);
const argOf = (flag: string) => { const i = argv.indexOf(flag); return i >= 0 ? argv[i + 1] : undefined; };
if (argv.includes('--source')) {
  const dir = resolve(argOf('--source-dir') ?? process.env.EXIT_LINK_10F_ROBUST_DIR ?? resolve(PROJECT, 'data', 'measured', 'ten-floor-robust', 'main-20261203-1809'));
  const audit = resolve(argOf('--audit') ?? process.env.EXIT_LINK_AUDIT_DIR ?? resolve(PROJECT, '..', '..', '..', '..', '..', 'EXIT-LINK-AUDIT', 'audit352-20261204'));
  console.log(`원본 폴더: ${dir}\n감사 기록: ${audit}`);
  if (!existsSync(resolve(dir, 'plan.json'))) check(false, `원본 폴더 ${dir} 없음 — 원본 대조를 하지 못했습니다`);
  else {
    for (const f of Object.values(d.provenance.files)) check(f.sha256 === sha(resolve(dir, f.file)), `${f.file} SHA-256`);
    check(same(d.analysis, read(resolve(dir, 'analysis.json'))), 'analysis.json 내용 = 화면 데이터');
    const plan = read<Record<string, any>>(resolve(dir, 'plan.json'));
    for (const k of ['run_id', 'stage', 'status', 'seed', 'cells_planned', 'messages_per_cell', 'blocks', 'methods', 'conditions', 'aborted', 'resumes', 'git_commit', 'schedule_sha256', 'settings_sha256', 'preregistration_sha256', 'frozen_manifest', 'noncomparable_stop', 'prepared_at'] as const)
      check(same((d.plan as Record<string, unknown>)[k], plan[k]), `plan.${k}`);
    for (const k of Object.keys(d.plan.settings)) check(same((d.plan.settings as Record<string, unknown>)[k], plan.settings[k]), `plan.settings.${k}`);
    check(lfSha(resolve(PROJECT, d.provenance.preregistration.file)) === plan.preregistration_sha256, '사전등록 문서 LF SHA-256');
    const P = plan.settings.primary_route as string[], B = plan.settings.backup_route as string[];
    const kind = (r: string[] | null) => (r === null ? 'none' : same(r, P) ? 'P' : same(r, B) ? 'B' : 'other');
    // 생성 스크립트는 Python round(…, 1)(짝수 반올림)을 씁니다. 0.1 ms 반올림 차이는 허용합니다.
    const rel = (ns: number | null, t0: number) => (ns === null ? null : (ns - t0) / 1e6);
    const near = (a: number | null, b: number | null) => (a === null || b === null ? a === b : Math.abs(a - b) <= 0.05 + 1e-9);
    for (const c of cells) {
      const entry = plan.completed[String(c.index)];
      const path = resolve(dir, entry.folder, 'trial.json');
      check(sha(path) === entry.sha256 && entry.sha256 === c.trial_sha256 && entry.comparable === c.comparable, `${c.folder}: trial.json 해시·비교 가능 여부`);
      const t = read<Record<string, any>>(path);
      const t0 = t.t0_perf_ns as number;
      check(t.condition === c.condition && t.block === c.block && t.method === c.method, `${c.folder}: 조건·블록·방식`);
      const msgs = [...t.messages].sort((a, b) => a.position - b.position);
      msgs.forEach((m: any, i: number) => {
        const r = c.messages[i];
        const okEnd = (m.primary_endpoint === 'success') === r.success && (r.success ? m.first_arrival_ms === r.arrival_ms : r.arrival_ms === null)
          && m.failed_attempts === r.failed_attempts && Boolean(m.ack_within_deadline) === r.ack && m.arrived_by_attempt === r.arrived_by_attempt && m.ack_attempt === r.ack_attempt;
        check(okEnd, `${c.folder}: 메시지 ${i + 1} 결과`);
        check(same(m.attempts.map((a: any) => [a.attempt, kind(a.route), kind(a.route) === 'other' ? a.route : null, a.route_reason, a.outcome]),
          r.attempts.map((a) => [a.n, a.kind, a.route, a.reason, a.outcome])) && m.attempts.every((a: any, j: number) => near(rel(a.started_perf_ns, t0), r.attempts[j]?.t_ms ?? null)), `${c.folder}: 메시지 ${i + 1} 시도`);
      });
      const cost = t.cost;
      check(same([cost.heartbeat_probes, cost.control_bytes, cost.control_frames, cost.data_bytes, t.connects.total, t.connects.ok], [c.cost.probes, c.cost.control_bytes, c.cost.control_frames, c.cost.data_bytes, c.cost.connects, c.cost.connects_ok]), `${c.folder}: 비용`);
      check(t.heartbeat.false_down.length === c.false_down, `${c.folder}: 오탐`);
      check(t.faults.length === c.faults.length && t.faults.every((f: any, j: number) => f.node === c.faults[j].node && near(rel(f.scheduled_perf_ns, t0), c.faults[j].sched_ms) && near(rel(f.issued_perf_ns, t0), c.faults[j].issued_ms)), `${c.folder}: 장애 시각`);
      if (t.c4) check(t.c4.held === c.c4?.held && t.c4.held_next_node === c.c4?.held_next_node && t.c4.kill_during_hold === c.c4?.kill_during_hold && t.c4.message1_attempt1_on_primary === c.c4?.attempt1_on_primary, `${c.folder}: C4 기록`);
      check(Boolean(t.cleanup.error) === !c.comparable && (t.cleanup.error ?? null) === c.cleanup.error, `${c.folder}: 정리 기록`);
    }
  }
  if (!existsSync(resolve(audit, 'AUDIT_FINDINGS.md'))) check(false, `감사 기록 ${audit} 없음 — 감사 대조를 하지 못했습니다`);
  else {
    check(sha(resolve(audit, 'AUDIT_FINDINGS.md')) === d.provenance.audit.findings.sha256, 'AUDIT_FINDINGS.md SHA-256');
    check(sha(resolve(audit, 'COPY_MANIFEST.sha256')) === d.provenance.audit.copy_manifest.sha256, 'COPY_MANIFEST.sha256 SHA-256');
    const findings = readFileSync(resolve(audit, 'AUDIT_FINDINGS.md'), 'utf8');
    for (const s of ['t113', 't343', 't034', 't073', 't197', 't225', 't239', 't046', 't027', '31.27 MB', '258메시지']) check(findings.includes(s), `AUDIT_FINDINGS.md 에 '${s}'`);
  }
}

if (problems.length) {
  console.error(`verify:ten-floor-robust: ${checks}건 검사 · 실패 ${problems.length}건`);
  for (const p of problems.slice(0, 60)) console.error(' -', p);
  process.exit(1);
}
console.log(`verify:ten-floor-robust: ${checks}건 검사 · 실패 0건${argv.includes('--source') ? ' · 원본·감사 대조 포함' : ''}`);
