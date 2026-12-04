/**
 * 10층 강건성·공정성 보완 연구(ten_floor_robust_v1, 352셀) — 기록된 실험 결과(실시간 아님).
 * 원본: data/measured/ten-floor-robust/main-20261203-1809 의 plan.json · analysis.json · 셀별 trial.json
 *   scripts/build_ten_floor_robust_web.py 가 analysis.json 을 그대로 옮기고 셀 요약·파생 요약(derived)을 만듭니다.
 *   npm run verify:ten-floor-robust 가 파생 요약을 셀 요약에서 다시 계산하고, --source 가 원본과 대조합니다.
 * 기존 10층 400셀 연구(tenFloorStudy.ts)와 별개 연구이며 수치를 합치지 않습니다. 이 모듈은 값을 재계산하지 않습니다.
 */
export type RbMethod = 'fixed_retry' | 'backup_route' | 'reactive_reroute' | 'exit_link';
export const RB_METHODS: RbMethod[] = ['fixed_retry', 'backup_route', 'reactive_reroute', 'exit_link'];

/** 10층 기존 색(F+R·EXIT-LINK)을 유지하고 Backup·Reactive 를 더한 4색 */
export const RB_METHOD: Record<RbMethod, { label: string; short: string; sub: string; color: string }> = {
  fixed_retry: { label: 'Fixed+Retry', short: 'F', sub: '고정 경로 P · 재시도', color: '#C86A9A' },
  backup_route: { label: 'Backup-Route', short: 'B', sub: 'P 실패 시 고정 백업 경로', color: '#C9973A' },
  reactive_reroute: { label: 'Reactive-Reroute', short: 'R', sub: '실패 응답으로 추론해 재계산', color: '#3DB39E' },
  exit_link: { label: 'EXIT-LINK', short: 'E', sub: 'Heartbeat 상태로 경로 계산', color: '#4A8FE0' },
};

export type RbCondKind = 'normal' | 'single' | 'info_lead' | 'inflight' | 'second' | 'restart' | 'cut' | 'double';
export interface RbCondSpec { kind: RbCondKind; node?: string; nodes?: string[]; hold_node?: string; second?: string; second_at?: number; restart_at?: number }

export interface RbPosition {
  messages: number; successes: number; unknown: number; rate_ci95: [number, number] | null; ack_within_6s: number;
  delivery_ms_p50: number | '>6000' | null; delivery_ms_p90: number | '>6000' | null; first_attempt_success: number; failed_attempts_mean: number | null;
}
export interface RbBoot { mean: number; ci95: [number, number]; degenerate: boolean; blocks: number }
export interface RbPaired { successes_per_cell: RbBoot | null; message1_failed_attempts: RbBoot | null; message1_delivery_ms_both_succeeded: { pairs: number } & Partial<RbBoot> }
export interface RbAnalysisCondition {
  methods: Record<RbMethod, { cells: number; comparable: number; positions: Record<'0' | '1' | '2', RbPosition>; cost_p50: Record<string, number>; predicted_successes_per_cell: number | null; prediction: { cells_agreeing: number; cells: number; disagreeing: unknown[] } | null }>;
  paired: Record<'exit_link_minus_fixed_retry' | 'exit_link_minus_backup_route' | 'exit_link_minus_reactive_reroute', RbPaired>;
  blocks: { total: number; used_for_pairing: number; excluded: number[] };
  c4: unknown; c5: unknown;
}
export interface RbAttempt { n: number; kind: 'P' | 'B' | 'other' | 'none'; route: string[] | null; reason: string | null; t_ms: number; outcome: string | null }
export interface RbMessage { position: number; success: boolean; arrival_ms: number | null; ack: boolean; failed_attempts: number; attempts: RbAttempt[]; arrived_by_attempt: number | null; ack_attempt: number | null }
export interface RbCell {
  index: number; folder: string; condition: string; block: number; method: RbMethod; comparable: boolean; trial_sha256: string;
  cleanup: { error: string | null; normal_stop_confirmed: boolean | null; processes_exited: boolean; ports_free: boolean };
  timing_valid: boolean;
  faults: { node: string; sched_ms: number; issued_ms: number; confirmed_ms: number }[];
  restarts: { node: string; requested_ms: number; started_ms: number }[];
  messages: RbMessage[];
  cost: { probes: number; control_bytes: number; control_frames: number; data_bytes: number; connects: number; connects_ok: number };
  neighbor_down_n10_first_ms: number | null; false_down: number;
  c4: null | { second: string; held: boolean; held_next_node: string | null; kill_during_hold: boolean; attempt1_on_primary: boolean | null; relay_wait_ms: number | null; relay_release_ms: number | null; kill_issued_ms: number; arrival_ms: number | null };
}
export interface RbTotals { cells: number; successes: number; messages: number; ci95: [number, number]; acks: number; attempts: number; failed_attempts: number }
export interface RbC4Row { cells: number; noncomparable: number; held: number; runner: number; prereg: number; exposed: number; m1_success: number; m1_success_exposed: number; next_nodes: string[] }
export interface RbC4Note { cell: string; condition: string; method: RbMethod; block: number; runner: boolean; prereg: boolean; attempt1_on_primary: boolean | null; attempt1_route: string[] | null; relay_wait_ms: number | null; relay_release_ms: number | null; kill_issued_ms: number; held_next_node: string | null; second: string; arrival_ms: number | null; m1_success: boolean }
export interface RbEarly { cell: string; condition: string; block: number; comparable: boolean; attempt1_ms: number; attempt1_route: string[] | null; attempt1_outcome: string | null; suspect_ms: number | null; neighbor_down_ms: number | null; first_attempt_success: boolean; m1_success: boolean; m1_failed_attempts: number }
export interface RbStat { median: number; min: number; max: number; total: number }
export interface RbDerived {
  totals_comparable: Record<RbMethod, RbTotals>;
  totals_all: Record<RbMethod, RbTotals>;
  blocks: { total: number; complete: number; with_noncomparable: [string, number][] };
  er_common: { blocks: number; messages: number; disagreements: unknown[]; successes: Record<'exit_link' | 'reactive_reroute', number>; by_position: Record<'exit_link' | 'reactive_reroute', number[]>; all_blocks: number; all_messages: number; disagreements_all_blocks: unknown[] };
  c4: { by_condition: Record<string, Record<RbMethod, RbC4Row>>; unrealised_notes: RbC4Note[] };
  early_detour: { eligible_cells: number; cells: RbEarly[]; first_attempt_success: number; first_attempt_failed: number };
  false_down: { comparable_total: number; noncomparable: Record<string, number> };
  cost: { by_method: Record<RbMethod, Record<'probes' | 'control_bytes' | 'control_frames' | 'data_bytes' | 'connects' | 'connects_ok', RbStat>>; exit_link_by_condition: Record<string, { cells: number; probes: [number, number]; control_bytes: [number, number]; connects: [number, number] }>; exit_link_delivered: number; exit_link_control_bytes_per_delivered: number; observation_window_seconds: number };
  excluded: { cell: string; condition: string; method: RbMethod; block: number; cleanup: RbCell['cleanup']; timing_valid: boolean; successes: number; m1_arrival_ms: number | null; m1_failed_attempts: number; false_down: number; partner_successes: Record<RbMethod, number> }[];
  selection_bias: { by_method: Record<RbMethod, { success_only_p50: number | null; success_only_p90: number | null; success_n: number; censored_p50: number | null; censored_p90: number | null; messages: number }>; common_all_four: { messages: number; blocks: number; by_method: Record<RbMethod, { p50: number; p90: number; mean: number }> } };
  c5: Record<string, { restart_at_s: number; node_started_ms: [number, number]; requested_ms: [number, number]; fixed_attempt_ms: [number, number][]; m1_success: Record<RbMethod, number>; cells_per_method: Record<RbMethod, number> }>;
}
export interface RobustStudy {
  schema: 'exit-link-ten-floor-robust-web-v1';
  study: 'ten_floor_robust_v1';
  profile: '10f';
  label: string;
  provenance: {
    source_dir: string;
    files: Record<string, { file: string; sha256: string }>;
    preregistration: { file: string; sha256_lf: string };
    audit: { dir: string; findings: { file: string; sha256: string }; copy_manifest: { file: string; sha256: string } };
  };
  plan: {
    run_id: string; stage: string; status: string; seed: number; cells_planned: number; cells_completed: number; messages_per_cell: number;
    blocks: Record<string, number>; methods: RbMethod[]; conditions: Record<string, RbCondSpec>; aborted: unknown[]; resumes: unknown[]; git_commit: string;
    schedule_sha256: string; settings_sha256: string; preregistration_sha256: string; frozen_manifest: Record<string, string>;
    noncomparable_stop: { min_completed: number; max_rate: number }; prepared_at: string;
    settings: {
      primary_route: string[]; backup_route: string[]; ttl: number; max_retries: number; observation_window_seconds: number;
      send_offsets_seconds: Record<string, number[]>; node_hop_timeout_seconds: number; connect_timeout_seconds: number; hold_seconds: number;
      heartbeat: { interval_seconds: number; timeout_seconds: number; failure_threshold: number; recovery_threshold: number; state_ttl_seconds: number; enabled_for: string[]; persistent: boolean };
      retry: { deadline_seconds: number; attempt_reserve_seconds: number; pause_seconds: number; memory_ttl_seconds: number; wait: string };
    };
  };
  analysis: { run_id: string; cells_planned: number; cells_completed: number; noncomparable_cells: { cell: string; condition: string; method: RbMethod }[]; aborted: unknown[]; plan_status: string; conditions: Record<string, RbAnalysisCondition>; scope: string };
  cells: RbCell[];
  derived: RbDerived;
}

/** 조건 이름(사전등록 조건 정의에서 만든 표시용 이름) */
export function condLabel(id: string, spec: RbCondSpec): { code: string; label: string; short: string } {
  const code = id.split('-')[0];
  switch (spec.kind) {
    case 'normal': return { code, label: '정상 · 장애 없음', short: '정상' };
    case 'single': return { code, label: `단일 장애 ${spec.node} (t0 kill)`, short: `단일 ${spec.node}` };
    case 'info_lead': return { code, label: `사전 장애 감지 ${spec.node} (t0 kill · 메시지 1은 1초 뒤 전송)`, short: `사전감지 ${spec.node}` };
    case 'inflight': return { code, label: `전송 중 장애 ${spec.node} (${spec.hold_node}에서 붙잡는 동안)`, short: `전송중 ${spec.node}` };
    case 'second': return { code, label: `연속 장애 ${spec.node} → ${spec.second} (${spec.hold_node} 대기 중 t0+${spec.second_at}s kill)`, short: `연속 ${spec.node}→${spec.second}` };
    case 'restart': return { code, label: `재시작 ${spec.node} (t0 kill · ${spec.restart_at}s 뒤 재시작 명령)`, short: `재시작 D${spec.restart_at}` };
    case 'cut': return { code, label: `경로 없음 ${(spec.nodes ?? []).join('+')}`, short: `경로없음 ${(spec.nodes ?? []).join('+')}` };
    case 'double': return { code, label: `이중 장애 ${(spec.nodes ?? []).join('+')} (양쪽 경로에 하나씩)`, short: `이중 ${(spec.nodes ?? []).join('+')}` };
    default: return { code, label: id, short: id };
  }
}

/** 형식·표본 수·장부 일관성(맞지 않으면 화면은 수치를 표시하지 않습니다) */
export function robustProblems(d: RobustStudy): string[] {
  const out: string[] = [];
  if (d?.schema !== 'exit-link-ten-floor-robust-web-v1' || d.profile !== '10f' || d.study !== 'ten_floor_robust_v1') return ['형식 표시 오류'];
  const p = d.plan;
  if (p.stage !== 'main' || p.status !== 'completed') out.push('계획 상태');
  if (d.cells.length !== p.cells_planned || p.cells_completed !== p.cells_planned) out.push('셀 수');
  const blockSum = Object.values(p.blocks).reduce((a, b) => a + b, 0);
  if (blockSum * RB_METHODS.length !== p.cells_planned) out.push('블록 수');
  if (d.analysis.run_id !== p.run_id || d.analysis.cells_completed !== p.cells_completed) out.push('분석 run_id·셀 수');
  if (d.cells.some((c) => c.messages.length !== p.messages_per_cell)) out.push('셀별 메시지 수');
  for (const id of Object.keys(p.conditions)) {
    const a = d.analysis.conditions[id];
    if (!a) { out.push(`${id} 분석 없음`); continue; }
    for (const m of RB_METHODS) {
      const cs = d.cells.filter((c) => c.condition === id && c.method === m && c.comparable);
      for (const pos of ['0', '1', '2'] as const) {
        const r = a.methods[m].positions[pos];
        const k = cs.filter((c) => c.messages[Number(pos)].success).length;
        if (r.messages !== cs.length || r.successes !== k) out.push(`${id} ${m} 메시지 ${Number(pos) + 1}`);
      }
    }
  }
  for (const m of RB_METHODS) {
    const t = d.derived.totals_comparable[m];
    const ms = d.cells.filter((c) => c.method === m && c.comparable).flatMap((c) => c.messages);
    if (t.messages !== ms.length || t.successes !== ms.filter((x) => x.success).length) out.push(`${m} 합계`);
  }
  return out;
}

export const pctOf = (k: number, n: number, digits = 1) => (n ? `${((k / n) * 100).toFixed(digits)}%` : '—');
export const pct1 = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;
export const msOf = (v: number | null | undefined, digits = 0) => (v === null || v === undefined ? '—' : `${v.toLocaleString('ko-KR', { maximumFractionDigits: digits, minimumFractionDigits: digits })} ms`);
export const mb = (bytes: number, digits = 2) => `${(bytes / 1e6).toFixed(digits)} MB`;
export const signed = (v: number, digits = 1, unit = '') => `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(digits)}${unit}`;
