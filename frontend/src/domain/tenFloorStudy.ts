/**
 * 저장된 10층 본 실험(ten_floor_main_study, 사전등록) 결과. 실시간 데이터가 아닙니다.
 * 원본: data/measured/ten-floor/main-20261201 의 *-analysis.json · *-report.json · compare-wait.json · plan.json
 *   (scripts/build_ten_floor_study_web.py 가 원본 JSON 을 그대로 옮기고 SHA-256 을 기록, verify:ten-floor-source 로 대조)
 * 3층 연구(aligned_v3 · fair_retry_v1)와는 별개 연구이며 수치를 합치지 않습니다. 서식 함수만 공유합니다.
 * 이 모듈은 값을 재계산하지 않습니다(비율·차이·신뢰구간·검정값은 분석 JSON 값 그대로).
 */
import raw from '@/data/study/ten-floor-main-study.json';

export type TfMethod = 'fixed_retry' | 'exit_link';
export type TfEndpoint = 'primary' | 'secondary';

export interface TfMethodRate { successes: number; messages: number; unknown: number; rate: number; rate_ci95: [number, number]; worst_case_rate: number; best_case_rate: number }
export interface TfEndpointResult {
  methods: Record<TfMethod, TfMethodRate>;
  paired_blocks: number;
  mean_difference_exit_minus_fixed: number | null;
  difference_ci95: [number, number] | null;
  ci_degenerate: boolean;
  block_differences: Record<string, number>;
  sign_test: { n_nonzero: number; positive: number; p_value: number; holm_p_value: number };
}
export interface TfLatency { n: number; p50: number | null; p90: number | null; max: number | null }
export interface TfDescriptive { arrival_ms: TfLatency; ack_ms: TfLatency; arrived_late: number; duplicate_ack: number; retries: number; retries_consumed_by_pending_duplicate: number; deadline_cut: number }
export interface TfStratum {
  blocks_planned: number;
  blocks_analysed: number;
  blocks_excluded: unknown[];
  endpoints: Record<TfEndpoint, TfEndpointResult>;
  descriptive: Record<TfMethod, TfDescriptive>;
  sensitivity_all_completed_pairs: Record<TfEndpoint, { pairs: number; mean_difference: number | null }>;
}
export interface TfAnalysis {
  stage: string;
  design: string;
  run_id: string;
  schedule_sha256: string;
  cells_planned: number;
  cells_completed: number;
  messages_completed: number;
  aborted: unknown[];
  analysis: { unit: string; bootstrap: number; seed: number; ci: string; test: string };
  strata: Record<string, TfStratum>;
}
export interface TfReportRow {
  condition: string;
  fault_timing: string;
  method: TfMethod;
  cells_planned: number;
  cells_run: number;
  cells_comparable: number;
  messages: number;
  attempts_mean: number;
  false_down: number;
  unexpected_exits: number;
  false_connect_failures: number;
  connect_ok_ms_max: number | null;
}
export interface TfReport { cells_planned: number; cells_run: number; messages: number; rows: TfReportRow[]; excluded_cells: unknown[]; order_effect: Record<string, { n: number; p50: number | null; max: number | null }> }
export interface TfPlan {
  purpose: string;
  stage: string;
  run_id: string;
  registered_design: string;
  status: string;
  cells_planned: number;
  cells_completed: number;
  aborted: unknown[];
  resumes: unknown[];
  repetitions: number;
  seed: number;
  schedule_sha256: string;
  registered_schedule_sha256: string;
  settings_sha256: string;
  preregistration_sha256: string;
  noncomparable_cells: string[];
  settings: {
    source: string;
    destination: string;
    initial_route: string[];
    ttl: number;
    max_retries: number;
    max_attempts: number;
    client_timeout_seconds: number;
    observation_window_seconds: number;
    connect_timeout_seconds: number;
    node_hop_timeout_seconds: number;
    relay_delay_seconds: number;
    send_offsets_seconds: number[];
    secondary_fault_or_restart_seconds: number;
    faults: Record<string, string[]>;
    deadline_seconds: number;
    wait_mode: string;
    equal_pause_seconds: number;
    heartbeat: { interval_seconds: number; timeout_seconds: number; failure_threshold: number; recovery_threshold: number; state_ttl_seconds: number; persistent?: unknown };
    inflight_hold: { node: string; seconds: number; mode: string };
  };
}
export interface TfCompareWait { [scope: string]: Record<TfEndpoint, { blocks: Record<string, number>; rates: Record<string, number>; difference_equal_pause_minus_baseline: number; difference_ci95: [number, number] }> }
export interface TenFloorStudy {
  schema: 'exit-link-ten-floor-study-web-v1';
  study: 'ten_floor_main_study';
  profile: '10f';
  label: string;
  provenance: { source_dir: string; code_commit: string; files: Record<string, { file: string; sha256: string }>; plans: Record<string, { file: string; sha256: string }> };
  plans: { basic: TfPlan; supplementary: TfPlan };
  basic_analysis: TfAnalysis;
  basic_report: TfReport;
  supplementary_analysis: TfAnalysis;
  supplementary_report: TfReport;
  compare_wait: TfCompareWait;
  audits: Record<'basic' | 'supplementary', { file: string; sha256: string; summary: { audit_checks: number; mismatches: number; cells: number; aborted_not_counted: unknown[] } }>;
}

export const tenFloor = raw as unknown as TenFloorStudy;

/** 기본 비교의 사전등록 조건 순서(표시 순서) */
export const TF_STRATA: { scope: string; label: string; short: string; group: 'normal' | 'fault' | 'restart' | 'no_route' }[] = [
  { scope: 'normal/none', label: '정상 · 장애 없음', short: '정상', group: 'normal' },
  { scope: 'single_failure/before_send', label: '단일 장애(N10) · 전송 전', short: '단일·전', group: 'fault' },
  { scope: 'single_failure/inflight', label: '단일 장애(N10) · 전송 중', short: '단일·중', group: 'fault' },
  { scope: 'sequential_failures/before_send', label: '연속 장애(N10→N12) · 전송 전', short: '연속·전', group: 'fault' },
  { scope: 'sequential_failures/inflight', label: '연속 장애(N10→N12) · 전송 중', short: '연속·중', group: 'fault' },
  { scope: 'restart/before_send', label: '재시작(N10) · 전송 전', short: '재시작·전', group: 'restart' },
  { scope: 'restart/inflight', label: '재시작(N10) · 전송 중', short: '재시작·중', group: 'restart' },
  { scope: 'no_route/before_send', label: '경로 없음(N9+N10)', short: '경로 없음', group: 'no_route' },
];
export const TF_SUPPLEMENTARY = ['restart/before_send', 'restart/inflight'];
export const TF_METHOD = {
  fixed_retry: { label: 'Fixed+Retry', sub: '고정 경로 · 즉시 재시도', color: '#C86A9A' },
  exit_link: { label: 'EXIT-LINK', sub: 'Heartbeat 기반 우회', color: '#4A8FE0' },
} as const;

/** 형식·표본 수가 사전등록 계획과 맞는지(맞지 않으면 화면은 수치를 표시하지 않습니다) */
export function tenFloorProblems(d: TenFloorStudy = tenFloor): string[] {
  const out: string[] = [];
  if (d.schema !== 'exit-link-ten-floor-study-web-v1' || d.profile !== '10f') out.push('형식 표시 오류');
  const designs: [TfAnalysis, TfPlan, number, string[]][] = [
    [d.basic_analysis, d.plans?.basic, 320, TF_STRATA.map((s) => s.scope)],
    [d.supplementary_analysis, d.plans?.supplementary, 80, TF_SUPPLEMENTARY],
  ];
  for (const [a, p, cells, scopes] of designs) {
    if (!a || !p) {
      out.push('분석 또는 계획 누락');
      continue;
    }
    if (a.cells_planned !== cells || a.cells_completed !== cells || a.messages_completed !== cells * 3) out.push(`${a.design}: 셀·메시지 수`);
    if (p.cells_completed !== cells || p.stage !== 'main' || p.status !== 'completed') out.push(`${a.design}: 계획 상태`);
    if (a.schedule_sha256 !== p.schedule_sha256 || p.schedule_sha256 !== p.registered_schedule_sha256) out.push(`${a.design}: 일정 해시`);
    for (const s of scopes) {
      const st = a.strata[s];
      if (!st) {
        out.push(`${a.design}: ${s} 없음`);
        continue;
      }
      for (const e of ['primary', 'secondary'] as const)
        for (const m of ['fixed_retry', 'exit_link'] as const) {
          const r = st.endpoints[e].methods[m];
          if (r.messages !== st.blocks_planned * 3) out.push(`${a.design}: ${s} ${m} 메시지 수`);
          if (Math.abs(r.successes / Math.max(1, r.messages - r.unknown) - r.rate) > 5e-4) out.push(`${a.design}: ${s} ${m} 비율`);
        }
    }
  }
  return out;
}
export const tenFloorValid = tenFloorProblems().length === 0;

export const stratumOf = (scope: string) => TF_STRATA.find((s) => s.scope === scope);
export const ms = (v: number | null | undefined, digits = 0) => (v === null || v === undefined ? '—' : `${v.toFixed(digits)} ms`);
