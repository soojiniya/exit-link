import { useEffect, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Archive, ArrowUpRight, ChevronDown, Info } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { CH, ChartCard, Legend, SimpleTable, StatTile, TipBox, axisProps } from '@/ui/charts';
import { SourceBadge } from '@/ui/primitives';
import { pValue, pct } from '@/domain/study';
import { profileInfo } from '@/domain/profile';
import { cx } from '@/ui/primitives';
import { NARROW_QUERY, useMediaQuery } from '@/ui/useMediaQuery';
import {
  TF_METHOD, TF_STRATA, TF_SUPPLEMENTARY, ms, stratumOf, tenFloor, tenFloorProblems, type TfEndpoint, type TfEndpointResult, type TfMethod, type TfStratum,
} from '@/domain/tenFloorStudy';

/**
 * 10층 본 실험(사전등록) 결과 — 저장된 분석 JSON 값만 표시합니다(실시간 아님, 재계산 없음).
 * 3층 연구(aligned_v3 · fair_retry_v1)와 별개 연구이며 이 화면은 3층 수치를 읽지 않습니다.
 */
const METHODS: TfMethod[] = ['fixed_retry', 'exit_link'];
const frac = (r: { successes: number; messages: number }) => `${r.successes}/${r.messages}`;
const diff = (v: number | null) => (v === null ? '—' : `${v >= 0 ? '+' : '−'}${Math.abs(v * 100).toFixed(1)}%p`);
const diffCi = (c: [number, number] | null) => (c ? `[${diff(c[0])}, ${diff(c[1])}]` : '—');

function endpointRows(strata: [string, TfStratum][], e: TfEndpoint) {
  return strata.map(([scope, s]) => {
    const r: TfEndpointResult = s.endpoints[e];
    const f = r.methods.fixed_retry;
    const x = r.methods.exit_link;
    return [
      stratumOf(scope)?.label ?? scope,
      `${frac(f)} (${pct(f.rate)})`,
      `${frac(x)} (${pct(x.rate)})`,
      diff(r.mean_difference_exit_minus_fixed),
      <span key="ci" title={r.ci_degenerate ? '모든 블록의 차이가 같아 재표본 구간이 한 점으로 모였습니다' : undefined}>{diffCi(r.difference_ci95)}{r.ci_degenerate ? ' ·퇴화' : ''}</span>,
      `${r.sign_test.positive}/${r.sign_test.n_nonzero}`,
      pValue(r.sign_test.p_value),
      pValue(r.sign_test.holm_p_value),
    ];
  });
}

function RateChart({ strata, testId }: { strata: [string, TfStratum][]; testId: string }) {
  // 좁은 화면: 막대 위 값 표시를 생략(툴팁·표로 확인)하고 조건 이름을 기울여 겹치지 않게 함
  const narrow = useMediaQuery(NARROW_QUERY);
  const data = strata.map(([scope, s]) => ({
    name: stratumOf(scope)?.short ?? scope,
    label: stratumOf(scope)?.label ?? scope,
    fixed_retry: s.endpoints.primary.methods.fixed_retry.rate * 100,
    exit_link: s.endpoints.primary.methods.exit_link.rate * 100,
    f: frac(s.endpoints.primary.methods.fixed_retry),
    x: frac(s.endpoints.primary.methods.exit_link),
  }));
  return (
    <div data-testid={testId}>
      <Legend items={METHODS.map((m) => ({ label: TF_METHOD[m].label, color: TF_METHOD[m].color }))} />
      <div className="mt-3 h-[260px]">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 18, right: 8, left: -14, bottom: 0 }} barGap={2}>
            <CartesianGrid stroke={CH.grid} vertical={false} />
            <XAxis dataKey="name" {...axisProps} interval={0} tick={{ ...axisProps.tick, fontSize: 10 }} {...(narrow ? { angle: -40, textAnchor: 'end', height: 46 } : {})} />
            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} unit="%" {...axisProps} />
            <Tooltip
              cursor={{ fill: 'rgba(255,255,255,0.04)' }}
              content={({ active, payload }) =>
                active && payload?.length ? (
                  <TipBox
                    title={(payload[0].payload as { label: string }).label}
                    rows={[
                      { label: TF_METHOD.fixed_retry.label, value: `${(payload[0].payload as { f: string }).f} · ${(payload[0].payload as { fixed_retry: number }).fixed_retry.toFixed(1)}%`, color: TF_METHOD.fixed_retry.color },
                      { label: TF_METHOD.exit_link.label, value: `${(payload[0].payload as { x: string }).x} · ${(payload[0].payload as { exit_link: number }).exit_link.toFixed(1)}%`, color: TF_METHOD.exit_link.color },
                    ]}
                  />
                ) : null
              }
            />
            {METHODS.map((m) => (
              <Bar key={m} dataKey={m} fill={TF_METHOD[m].color} radius={[4, 4, 0, 0]} maxBarSize={28} isAnimationActive={false}>
                {/* 0% 막대도 보이도록 값 표시(분석 JSON 비율 그대로) */}
                {!narrow && <LabelList dataKey={m} position="top" formatter={(v: number) => `${v.toFixed(0)}%`} style={{ fill: TF_METHOD[m].color, fontSize: 10, fontFamily: 'JetBrains Mono, monospace' }} />}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

const HEAD = ['조건', 'Fixed+Retry', 'EXIT-LINK', '차이(EXIT−F+R)', '95% CI(블록 부트스트랩)', '양(+)블록/차이 블록', '부호 검정 p', 'Holm p'];

/** 상세 표를 담는 접기 영역(기본 접힘 · 키보드로 열 수 있는 native details) */
function Fold({ title, hint, children, testId, defaultOpen = false }: { title: string; hint?: string; children: ReactNode; testId?: string; defaultOpen?: boolean }) {
  return (
    <details className="glass group rounded-2xl" data-testid={testId} open={defaultOpen || undefined}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-2xl px-5 py-3.5 text-left transition hover:bg-white/[0.02] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#7CC8FF] [&::-webkit-details-marker]:hidden">
        <span className="min-w-0">
          <span className="block text-[14px] font-semibold text-ink">{title}</span>
          {hint && <span className="mt-0.5 block text-[12.5px] text-ink-3">{hint}</span>}
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-white/12 px-2.5 py-1 text-[12px] text-ink-2">
          <span className="group-open:hidden">펼치기</span><span className="hidden group-open:inline">접기</span>
          <ChevronDown size={14} aria-hidden className="transition-transform group-open:rotate-180" />
        </span>
      </summary>
      <div className="border-t border-white/[0.06] px-5 pb-5 pt-4">{children}</div>
    </details>
  );
}

// ── 조건 묶음별 핵심 결과(분석 JSON 의 성공 건수를 합산해 표시 · 재계산한 검정 없음) ──
type Group = { key: string; label: string; scopes: string[] };
const GROUPS: Group[] = [
  { key: 'normal', label: '정상', scopes: ['normal/none'] },
  { key: 'single', label: '단일 장애(N10)', scopes: ['single_failure/before_send', 'single_failure/inflight'] },
  { key: 'sequential', label: '연속 장애(N10→N12)', scopes: ['sequential_failures/before_send', 'sequential_failures/inflight'] },
  { key: 'restart', label: '재시작(N10)', scopes: ['restart/before_send', 'restart/inflight'] },
  { key: 'no_route', label: '경로 없음(N9+N10)', scopes: ['no_route/before_send'] },
];

function sumOf(strata: Record<string, TfStratum>, scopes: string[], m: TfMethod) {
  return scopes.reduce((a, sc) => {
    const r = strata[sc].endpoints.primary.methods[m];
    return { successes: a.successes + r.successes, messages: a.messages + r.messages };
  }, { successes: 0, messages: 0 });
}
const uniq = (xs: string[]) => [...new Set(xs)].join(' · ');
const rateOf = (r: { successes: number; messages: number }) => (r.messages ? r.successes / r.messages : 0);

function meaning(key: string, f: number, x: number, suppSame: boolean | null): string {
  if (key === 'restart') {
    return suppSame
      ? 'Fixed+Retry 는 즉시 재시도 4회를 노드가 다시 뜨기 전에 모두 써 첫 메시지를 잃었습니다. 재시도 전 0.5초 대기를 같게 둔 보완 비교에서는 두 방식 차이가 없습니다.'
      : 'Fixed+Retry 는 즉시 재시도를 노드가 다시 뜨기 전에 모두 써 첫 메시지를 잃었습니다. 아래 보완 비교를 함께 보세요.';
  }
  if (f === x) return x === 0 ? '우회할 경로가 없으면 두 방식 모두 전달하지 못합니다.' : '장애가 없으면 두 방식 모두 전달합니다.';
  if (x > f) return '장애 노드가 Fixed+Retry 고정 경로 위에 있어 고정 경로는 실패하고, EXIT-LINK 는 Heartbeat 로 장애를 알고 우회했습니다.';
  return '조건별 표를 확인하세요.';
}

export function TenFloorKeySummary({ compact = false }: { compact?: boolean }) {
  const b = tenFloor.basic_analysis.strata;
  const s = tenFloor.supplementary_analysis.strata;
  return (
    <div className={cx('grid grid-cols-1 gap-3 sm:grid-cols-2', compact ? 'xl:grid-cols-5' : 'lg:grid-cols-3 xl:grid-cols-5')} data-testid="tf-key-summary">
      {GROUPS.map((g) => {
        const f = sumOf(b, g.scopes, 'fixed_retry');
        const x = sumOf(b, g.scopes, 'exit_link');
        const fr = rateOf(f), xr = rateOf(x);
        const supp = g.key === 'restart' && g.scopes.every((sc) => s[sc]) ? { f: sumOf(s, g.scopes, 'fixed_retry'), x: sumOf(s, g.scopes, 'exit_link') } : null;
        const suppSame = supp ? supp.f.successes === supp.x.successes : null;
        const diffs = uniq(g.scopes.map((sc) => diff(b[sc].endpoints.primary.mean_difference_exit_minus_fixed)));
        const holm = uniq(g.scopes.map((sc) => pValue(b[sc].endpoints.primary.sign_test.holm_p_value)));
        const tone = xr > fr ? 'border-[#4A8FE0]/35' : xr === 0 ? 'border-[#E5484D]/35' : 'border-white/[0.09]';
        return (
          <article key={g.key} className={cx('glass flex min-w-0 flex-col rounded-2xl border px-4 py-3.5', tone)} data-testid={`tf-key-${g.key}`}>
            <div className="flex items-baseline justify-between gap-2">
              <h3 className="text-[14.5px] font-semibold text-ink">{g.label}</h3>
              <span className="font-mono text-[11.5px] text-ink-3">{g.scopes.length > 1 ? '전송 전+중' : '조건 1개'}</span>
            </div>
            <div className="mt-2.5 space-y-1.5">
              {([['fixed_retry', f, fr], ['exit_link', x, xr]] as const).map(([m, r, rate]) => (
                <div key={m}>
                  <div className="flex items-baseline justify-between gap-2 text-[12.5px]">
                    <span className="text-ink-2">{TF_METHOD[m].label}</span>
                    <span className="font-mono text-ink"><b className="text-[16px] font-semibold" style={{ color: TF_METHOD[m].color }}>{pct(rate)}</b> <span className="text-[11.5px] text-ink-3">{frac(r)}</span></span>
                  </div>
                  <div className="mt-1 h-1.5 rounded-full bg-white/[0.06]"><div className="h-full rounded-full" style={{ width: `${rate * 100}%`, background: TF_METHOD[m].color }} /></div>
                </div>
              ))}
            </div>
            <div className="mt-2.5 font-mono text-[11.5px] text-ink-3">차이 {diffs} · Holm p {holm}</div>
            {supp && (
              <div className="mt-2 rounded-lg border border-white/[0.08] bg-white/[0.025] px-2.5 py-1.5 text-[12px] text-ink-2" data-testid="tf-key-restart-supp">
                보완(동일 0.5초 대기) · F+R <span className="font-mono">{pct(rateOf(supp.f))}</span> · EXIT <span className="font-mono">{pct(rateOf(supp.x))}</span>
              </div>
            )}
            {!compact && <p className="mt-2 text-[12.5px] leading-relaxed text-ink-3">{meaning(g.key, fr, xr, suppSame)}</p>}
          </article>
        );
      })}
    </div>
  );
}

/** 규모 한 줄: 10층 · 20노드 · 400셀 · 1,200메시지(기본 320 + 보완 80 을 나눠 표시) */
export function TenFloorScale() {
  const p = profileInfo();
  const b = tenFloor.basic_analysis;
  const s = tenFloor.supplementary_analysis;
  const items: [string, string, string][] = [
    [`${p.floors}층`, '건물', '가상 10층 건물'],
    [`${p.nodes}노드`, '통신 노드', `링크 ${p.links}개`],
    [`${(b.cells_completed + s.cells_completed).toLocaleString()}셀`, '실험 셀', `기본 ${b.cells_completed} + 재시작 보완 ${s.cells_completed}`],
    [`${(b.messages_completed + s.messages_completed).toLocaleString()}메시지`, '전송 메시지', `기본 ${b.messages_completed.toLocaleString()} + 보완 ${s.messages_completed}`],
  ];
  return (
    <div className="grid grid-cols-2 gap-2 md:grid-cols-4" data-testid="tf-scale">
      {items.map(([v, k, sub]) => (
        <div key={k} className="glass-inset rounded-xl px-3.5 py-2.5">
          <div className="text-[12px] text-ink-3">{k}</div>
          <div className="mt-0.5 font-mono text-[17px] font-semibold tracking-[-0.01em] text-ink sm:text-[20px]">{v}</div>
          <div className="text-[11.5px] text-ink-3">{sub}</div>
        </div>
      ))}
    </div>
  );
}

function Invalid({ problems }: { problems: string[] }) {
  return (
    <div role="alert" className="rounded-2xl border border-[#E9954A]/40 bg-[#E9954A]/[0.06] px-5 py-4 text-[13px] text-[#F6C79A]" data-testid="tf-invalid">
      10층 본 실험 분석 파일의 형식·표본 수가 사전등록 계획과 맞지 않아 수치를 표시하지 않습니다: {problems.join(', ')} · <span className="font-mono">npm run verify:ten-floor</span>
    </div>
  );
}

function basicStrata() {
  const b = tenFloor.basic_analysis;
  return TF_STRATA.map((x) => [x.scope, b.strata[x.scope]] as [string, TfStratum]);
}

/** Overview 용 요약: 규모 · 조건별 핵심 결과 · 성공률 차트 · 한계 요약. 상세 표는 Analytics 로 연결합니다. */
export function TenFloorOverviewSummary() {
  const problems = tenFloorProblems();
  if (problems.length) return <Invalid problems={problems} />;
  const basic = basicStrata();
  const set = tenFloor.plans.basic.settings;
  return (
    <div className="space-y-4" data-testid="tf-results-overview">
      <TenFloorScale />
      <TenFloorKeySummary compact />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.45fr_1fr]">
        <ChartCard
          title="1차 지표 · 6초 안 목적지 도착 비율(기본 비교)"
          subtitle="조건별 Fixed+Retry · EXIT-LINK. 분모는 두 방식 모두 조건당 60메시지(20블록 × 3)."
          origin="SIM"
          table={<SimpleTable head={HEAD} rows={endpointRows(basic, 'primary')} />}
        >
          <RateChart strata={basic} testId="tf-chart-basic" />
        </ChartCard>
        <div className="glass flex flex-col rounded-2xl p-5" data-testid="ov-tf-limits">
          <h3 className="text-[14px] font-semibold text-ink">해석 범위 · 한계(요약)</h3>
          <ul className="mt-2.5 list-disc space-y-1.5 pl-4 text-[13px] leading-relaxed text-ink-2">
            <li>한 Windows PC 안의 loopback TCP 시험이며 건물·통신망은 가상(synthetic) 데이터입니다.</li>
            <li>장애 대상 N10·N12 는 Fixed+Retry 고정 경로 위에 있어 장애 조건은 Fixed+Retry 에 불리하게 설계되었습니다.</li>
            <li>재시작 조건 차이는 즉시 재시도 때문이며, 대기 시간을 같게 하면 두 방식 모두 100% 입니다.</li>
            <li>모든 블록 결과가 같아 신뢰구간이 한 점으로 모였습니다(조건당 20블록 · 연결 타임아웃 {set.connect_timeout_seconds}초).</li>
          </ul>
          <div className="mt-auto flex flex-wrap gap-2 pt-4">
            <Link to="/analytics#tf-limits" className="lift inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/[0.04] px-3 py-1.5 text-[12.5px] text-ink-2 hover:text-ink" data-testid="ov-link-tf-limits">
              한계 자세히 <ArrowUpRight size={12} />
            </Link>
            <Link to="/analytics" className="lift inline-flex items-center gap-1 rounded-full border border-ice/30 bg-ice/[0.07] px-3 py-1.5 text-[12.5px] text-ice hover:text-ink" data-testid="ov-link-tf-detail">
              통계 · ACK · 지연 · 설정 표 <ArrowUpRight size={12} />
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}

export function TenFloorResults() {
  const location = useLocation();
  useEffect(() => {
    if (location.hash !== '#tf-limits') return;
    const t = window.setTimeout(() => document.getElementById('tf-limits')?.scrollIntoView({ block: 'start' }), 60);
    return () => window.clearTimeout(t);
  }, [location.hash]);
  const problems = tenFloorProblems();
  if (problems.length) return <Invalid problems={problems} />;
  const b = tenFloor.basic_analysis;
  const s = tenFloor.supplementary_analysis;
  const pb = tenFloor.plans.basic;
  const set = pb.settings;
  const basic = basicStrata();
  const supp = TF_SUPPLEMENTARY.map((x) => [x, s.strata[x]] as [string, TfStratum]);
  const same = basic.every(([, st]) => METHODS.every((m) => st.endpoints.primary.methods[m].successes === st.endpoints.secondary.methods[m].successes));
  const unknown = [...basic, ...supp].reduce((n, [, st]) => n + METHODS.reduce((k, m) => k + st.endpoints.primary.methods[m].unknown, 0), 0);
  const cw = tenFloor.compare_wait;
  const suppRows = supp.map(([scope, st]) => ({ scope, f: st.endpoints.primary.methods.fixed_retry, x: st.endpoints.primary.methods.exit_link, holm: st.endpoints.primary.sign_test.holm_p_value }));
  const baseRestart = TF_SUPPLEMENTARY.map((sc) => b.strata[sc].endpoints.primary.methods.fixed_retry);

  return (
    <div className="tf-readable space-y-6" data-testid="tf-results">
      <div className="glass-inset flex flex-col gap-2 rounded-2xl px-4 py-3" data-testid="tf-scope">
        <div className="flex flex-wrap items-center gap-2">
          <SourceBadge origin="SIM" />
          <span className="pill h-auto min-h-7 whitespace-normal border-ice/30 bg-ice/[0.07] px-3 py-1 text-2xs text-ice"><Archive size={12} aria-hidden /> {tenFloor.label}</span>
        </div>
        <p className="flex gap-1.5 text-[12.5px] leading-relaxed text-ink-3">
          <Info size={13} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            저장된 10층 본 실험 결과입니다(실시간 아님). 3층 연구(aligned_v3·fair_retry_v1)와 다른 건물·통신망·실행이며 수치를 합치지 않습니다.
            원본 <span className="font-mono">{tenFloor.provenance.source_dir}</span> · 코드 <span className="font-mono">{tenFloor.provenance.code_commit.slice(0, 7)}</span> · 사전등록 문서 SHA-256 <span className="font-mono">{pb.preregistration_sha256.slice(0, 12)}…</span>
          </span>
        </p>
      </div>

      {/* 핵심 결과 요약(맨 위) */}
      <section className="space-y-3" data-testid="tf-key">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[17px] font-semibold text-ink">핵심 결과</h2>
          <span className="text-[12.5px] text-ink-3">1차 지표(6초 안 목적지 도착) · 기본 비교 · 조건 묶음별 합계</span>
        </div>
        <TenFloorScale />
        <TenFloorKeySummary />
      </section>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4" data-testid="tf-kpis">
        <StatTile label="기본 비교" value={`${b.cells_completed}셀`} sub={`메시지 ${b.messages_completed}건 · 8조건 × 2방식 × ${pb.repetitions}블록`} accent={TF_METHOD.exit_link.color} />
        <StatTile label="재시작 보완 비교(동일 0.5초 대기)" value={`${s.cells_completed}셀`} sub={`메시지 ${s.messages_completed}건 · 2조건 × 2방식 × ${tenFloor.plans.supplementary.repetitions}블록`} />
        <StatTile label="제외 · 중단 · 재실행" value={`${pb.noncomparable_cells.length + tenFloor.plans.supplementary.noncomparable_cells.length} · ${pb.aborted.length + tenFloor.plans.supplementary.aborted.length} · ${pb.resumes.length + tenFloor.plans.supplementary.resumes.length}`} sub={`관측 불가(unknown) 메시지 ${unknown}건`} tone="ok" />
        <StatTile label="로그 ↔ JSON 대조" value={`${tenFloor.audits.basic.summary.audit_checks + tenFloor.audits.supplementary.summary.audit_checks}건`} sub={`불일치 ${tenFloor.audits.basic.summary.mismatches + tenFloor.audits.supplementary.summary.mismatches}건`} tone="ok" />
      </div>

      <ChartCard
        title="1차 지표 · 6초 안 목적지 도착 비율(기본 비교)"
        subtitle={`조건별 Fixed+Retry · EXIT-LINK. 2차 지표(6초 안 송신자 ACK)는 ${same ? '모든 조건에서 1차와 같은 건수입니다' : '아래 표를 보세요'}. 분모는 두 방식 모두 조건당 60메시지(20블록 × 3).`}
        origin="SIM"
        table={<SimpleTable head={HEAD} rows={endpointRows(basic, 'primary')} />}
      >
        <RateChart strata={basic} testId="tf-chart-basic" />
      </ChartCard>

      <Fold
        title="조건별 결과 · 대응 블록 분석(기본 비교 320셀)"
        hint="1차·2차(ACK) 지표 · 차이 · 95% CI · 부호 검정 p · Holm 보정 p"
        testId="tf-table-basic"
      >
        <p className="text-2xs leading-relaxed text-ink-3">
          분석 단위는 20개 대응 블록입니다(같은 셀의 메시지 3건을 독립 표본으로 보지 않음). 차이는 블록별 EXIT-LINK − Fixed+Retry 성공 비율의 평균,
          95% CI는 블록 부트스트랩({b.analysis.bootstrap.toLocaleString()}회, seed {b.analysis.seed}), 검정은 블록 차이 부호의 정확 양측 부호 검정(동률 제외)이며 8개 조건에 Holm 보정을 적용했습니다. 가정은 블록 간 독립입니다.
        </p>
        <div className="panel-scroll mt-3 overflow-x-auto">
          <div className="min-w-[860px]">
            <div className="mb-1 text-2xs text-ink-2">1차 지표 · 6초 안 목적지 도착</div>
            <SimpleTable head={HEAD} rows={endpointRows(basic, 'primary')} />
            <div className="mb-1 mt-4 text-2xs text-ink-2">2차 지표 · 6초 안 송신자 ACK</div>
            <SimpleTable head={HEAD} rows={endpointRows(basic, 'secondary')} />
          </div>
        </div>
        <p className="mt-3 text-2xs leading-relaxed text-[#F0C38E]" data-testid="tf-degenerate-note">
          모든 조건에서 20개 블록의 결과가 서로 같아 부트스트랩 신뢰구간이 한 점으로 모였습니다(표의 ‘퇴화’). 이는 이 시험 환경(한 PC의 loopback, 고정된 장애 주입)에서 결과가 재현되었다는 뜻이며, 실제 건물 환경의 불확실성을 나타내지 않습니다.
        </p>
      </Fold>

      <Fold title="조건별 실제 지연 시간 · 재시도(기본 비교)" hint="도착·ACK p50 / p90 / 최대 · 재시도 · 시도 중단 · 지연 도착 · 중복 ACK" testId="tf-latency">
        <p className="text-2xs text-ink-3">성공 메시지의 송신 시작 → 첫 목적지 도착·ACK 수신 시간(ms, 분석 JSON 의 p50 / p90 / 최대). 재시도는 첫 시도를 뺀 추가 시도 합계입니다.</p>
        <div className="panel-scroll mt-3 overflow-x-auto">
          <div className="min-w-[860px]">
            <SimpleTable
              head={['조건', '방식', '도착 n', '도착 p50 / p90 / 최대', 'ACK p50 / p90 / 최대', '재시도', '6초 시도 중단', '지연 도착', '중복 ACK']}
              rows={basic.flatMap(([scope, st]) =>
                METHODS.map((m) => {
                  const d = st.descriptive[m];
                  return [
                    stratumOf(scope)?.short ?? scope,
                    TF_METHOD[m].label,
                    d.arrival_ms.n,
                    `${ms(d.arrival_ms.p50, 1)} / ${ms(d.arrival_ms.p90, 1)} / ${ms(d.arrival_ms.max, 1)}`,
                    `${ms(d.ack_ms.p50, 1)} / ${ms(d.ack_ms.p90, 1)} / ${ms(d.ack_ms.max, 1)}`,
                    d.retries,
                    d.deadline_cut,
                    d.arrived_late,
                    d.duplicate_ack,
                  ];
                }),
              )}
            />
          </div>
        </div>
      </Fold>

      <section className="glass rounded-2xl p-5" data-testid="tf-supplementary">
        <h2 className="text-[15px] font-semibold text-ink">재시작 보완 비교(80셀) · 두 방식 모두 재시도 전 0.5초 동일 대기</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">
          기본 비교의 재시작 조건에서 Fixed+Retry 는 {baseRestart.map((r) => `${frac(r)}(${pct(r.rate)})`).join(' · ')} 였습니다. 즉시 재시도 4회를 N10 이 다시 뜨기 전에 모두 써 첫 메시지를 잃었기 때문이며, 경로 선택의 차이가 아닙니다.
          재시도 간격을 두 방식 모두 0.5초로 같게 둔 별도 사전등록 비교에서는{' '}
          {suppRows.map((r) => `${stratumOf(r.scope)?.short ?? r.scope} F+R ${pct(r.f.rate)} · EXIT ${pct(r.x.rate)}(Holm p ${pValue(r.holm)})`).join(', ')} 로 차이가 없습니다.
          따라서 재시작 조건의 기본 비교 차이는 EXIT-LINK 의 우회 효과로 해석하지 않습니다(별도 분석 · 기본 비교와 합산하지 않음).
        </p>
        <div className="mt-3 rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2 text-2xs leading-relaxed text-ink-3" data-testid="tf-compare-wait">
          <b className="font-medium text-ink-2">탐색적 비교(확증 결과 아님)</b> · Fixed+Retry 의 즉시 재시도(기본) vs 0.5초 대기(보완):{' '}
          {Object.entries(cw).map(([scope, v]) => (
            <span key={scope} className="mr-3 font-mono">
              {stratumOf(scope)?.short ?? scope} {pct(v.primary.rates.baseline)} → {pct(v.primary.rates.equal_pause)}
            </span>
          ))}
          · 서로 다른 실행의 독립 비교이므로 대응 블록 검정을 적용하지 않습니다.
        </div>
        <details className="group mt-3" data-testid="tf-supplementary-tables">
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-full border border-white/12 px-3 py-1 text-[12.5px] text-ink-2 hover:text-ink [&::-webkit-details-marker]:hidden">
            보완 비교 표(통계 · 지연) <ChevronDown size={13} aria-hidden className="transition-transform group-open:rotate-180" />
          </summary>
          <div className="panel-scroll mt-3 overflow-x-auto">
            <div className="min-w-[860px]">
              <SimpleTable head={HEAD} rows={endpointRows(supp, 'primary')} />
              <div className="mt-3">
                <SimpleTable
                  head={['조건', '방식', '도착 p50 / p90 / 최대', 'ACK p50 / p90 / 최대', '재시도']}
                  rows={supp.flatMap(([scope, st]) =>
                    METHODS.map((m) => {
                      const d = st.descriptive[m];
                      return [stratumOf(scope)?.short ?? scope, TF_METHOD[m].label, `${ms(d.arrival_ms.p50, 1)} / ${ms(d.arrival_ms.p90, 1)} / ${ms(d.arrival_ms.max, 1)}`, `${ms(d.ack_ms.p50, 1)} / ${ms(d.ack_ms.p90, 1)} / ${ms(d.ack_ms.max, 1)}`, d.retries];
                    }),
                  )}
                />
              </div>
            </div>
          </div>
        </details>
      </section>

      <Fold title="사전등록 실행 설정(두 방식 공통)" hint="송수신 · TTL · 재시도 · 타임아웃 · Heartbeat · 장애 대상 · 송신 시점" testId="tf-settings">
        <div className="panel-scroll overflow-x-auto"><div className="min-w-[560px]">
        <SimpleTable
          head={['항목', '값']}
          rows={[
            ['송신 → 수신', `${set.source} → ${set.destination} · 초기 경로 ${set.initial_route.join('→')}`],
            ['TTL · 최대 재시도', `${set.ttl} · ${set.max_retries}회(최대 ${set.max_attempts}회 시도)`],
            ['메시지 마감 · 클라이언트 한도 · 관측 창', `${set.deadline_seconds}초 · ${set.client_timeout_seconds}초 · ${set.observation_window_seconds}초`],
            ['홉 타임아웃 · 연결 타임아웃 · 중계 지연', `${set.node_hop_timeout_seconds}초 · ${set.connect_timeout_seconds}초 · ${set.relay_delay_seconds}초`],
            ['Heartbeat(EXIT-LINK 지속 연결)', `간격 ${set.heartbeat.interval_seconds}초 · 판정 ${set.heartbeat.timeout_seconds}초 · 장애 ${set.heartbeat.failure_threshold}회 · 복구 ${set.heartbeat.recovery_threshold}회 · 상태 유효 ${set.heartbeat.state_ttl_seconds}초`],
            ['전송 중 장애 보류', `${set.inflight_hold.node} ${set.inflight_hold.seconds}초 · ${set.inflight_hold.mode}`],
            ['장애 대상', Object.entries(set.faults).map(([k, v]) => `${k}: ${v.join('+')}`).join(' · ')],
            ['메시지 송신 시점', `${set.send_offsets_seconds.join(' · ')}초`],
            ['재시도 대기', `기본 비교 ${set.wait_mode} · 보완 비교 ${tenFloor.plans.supplementary.settings.wait_mode} ${tenFloor.plans.supplementary.settings.equal_pause_seconds}초`],
          ]}
        />
        </div></div>
      </Fold>

      <section id="tf-limits" className="glass scroll-mt-6 rounded-2xl p-5" data-testid="tf-limits">
        <h2 className="text-[15px] font-semibold text-ink">해석 범위 · 한계</h2>
        <ul className="mt-3 list-disc space-y-1.5 pl-4 text-[13px] leading-relaxed text-ink-2">
          <li>한 Windows PC 안의 loopback TCP 시험입니다. 실제 건물 무선망·평면도가 아니며 건물과 통신망은 가상(synthetic) 데이터입니다.</li>
          <li>장애 대상 N10·N12 는 Fixed+Retry 의 고정 경로(동쪽 N1→N2→…→N20) 위에 있어 장애 조건은 Fixed+Retry 에 불리하게 설계되었습니다. 결과는 조건별로만 해석합니다.</li>
          <li>재시작 조건의 차이는 경로 선택이 아니라 즉시 재시도 때문입니다. 재시도 간격을 같게 하면(보완 비교) 두 방식 모두 100%입니다.</li>
          <li>경로 없음(N9+N10)은 두 방식 모두 0% 로, 우회할 경로가 없으면 EXIT-LINK 도 전달하지 못합니다.</li>
          <li>결과가 모든 블록에서 같아 신뢰구간이 퇴화했습니다. 조건당 20블록은 작은 표본이며 다른 토폴로지·장애 형태로 일반화할 수 없습니다.</li>
          <li>Windows 에서 죽은 노드로의 연결은 즉시 거부되지 않고 연결 타임아웃({set.connect_timeout_seconds}초)까지 기다립니다.</li>
        </ul>
      </section>
    </div>
  );
}
