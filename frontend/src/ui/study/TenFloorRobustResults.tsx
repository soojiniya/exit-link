import type { ReactNode } from 'react';
import { NARROW_QUERY, useMediaQuery } from '@/ui/useMediaQuery';
import { Archive, ChevronDown, Cpu, Info, ShieldCheck } from 'lucide-react';
import raw from '@/data/study/ten-floor-robust-study.json';
import { ChartCard, Legend, SimpleTable } from '@/ui/charts';
import { cx } from '@/ui/primitives';
import {
  RB_METHOD, RB_METHODS, condLabel, mb, msOf, pct1, pctOf, robustProblems, signed,
  type RbBoot, type RbMethod, type RbPosition, type RobustStudy,
} from '@/domain/tenFloorRobust';

/**
 * 10층 강건성·공정성 보완 연구(352셀) — 기록된 실험(실시간 아님). 값은 생성 스크립트가 만든 JSON 그대로이며,
 * 이 화면은 표시용 합계(조건별 메시지 위치 3개의 합)만 만듭니다. 400셀 기본 연구와 수치를 합치지 않습니다.
 */
const d = raw as unknown as RobustStudy;
const A = d.analysis;
const D = d.derived;
const CONDS = Object.keys(d.plan.conditions);
const POS = ['0', '1', '2'] as const;
const NOT_ARRIVED = '미도착(6초 기준)';

const latency = (v: RbPosition['delivery_ms_p50']) => (v === '>6000' ? NOT_ARRIVED : v === null ? '—' : msOf(v, 1));
const ciText = (c: [number, number] | null) => (c ? `[${pct1(c[0])}, ${pct1(c[1])}]` : '—');
const label = (id: string) => condLabel(id, d.plan.conditions[id]);
function condSum(id: string, m: RbMethod) {
  const p = A.conditions[id].methods[m].positions;
  return POS.reduce((a, k) => ({ k: a.k + p[k].successes, n: a.n + p[k].messages }), { k: 0, n: 0 });
}
/** 조건·방식별 전체 셀 중 비교 불가(제외) 셀 — 표시는 주 분석(비교 가능 셀) 기준이며 제외 셀은 주석으로만 알립니다. */
const excludedOf = (id: string, m: RbMethod) => d.cells.filter((c) => c.condition === id && c.method === m && !c.comparable).map((c) => c.folder);
/** 사전등록 예측(조건별 셀당 성공 수)이 있는 칸의 일치 여부와, 예측이 없는 칸 */
function predictionSummary() {
  let agree = true;
  const none: { id: string; m: RbMethod }[] = [];
  for (const id of CONDS)
    for (const m of RB_METHODS) {
      const mm = A.conditions[id].methods[m];
      if (mm.predicted_successes_per_cell === null || !mm.prediction) none.push({ id, m });
      else if (mm.prediction.cells_agreeing !== mm.prediction.cells) agree = false;
    }
  const codes = [...new Set(none.map((x) => label(x.id).code))].join('·');
  const methods = [...new Set(none.map((x) => RB_METHOD[x.m].label))].join('·');
  return (agree ? '사전등록 예측이 있는 모든 조건에서 관측 결과가 예측과 일치했습니다.' : '사전등록 예측과 다른 조건이 있습니다(조건별 상세 표 참조).')
    + (none.length ? ` ${codes}의 ${methods}는 사전 예측이 없는 경험적 비교입니다.` : '');
}
const falseDownLine = () => `비교 가능 셀 오탐 ${D.false_down.comparable_total}건 · ${Object.entries(D.false_down.noncomparable).filter(([, n]) => n > 0).map(([c, n]) => `제외 셀 ${c} 오탐 ${n}건`).join(' · ') || '제외 셀 오탐 0건'}`;

const bootText = (b: RbBoot | null | undefined, digits: number, unit = '') =>
  !b ? '—' : b.degenerate ? `${signed(b.mean, digits, unit)} · 변동 없음` : `${signed(b.mean, digits, unit)} [${signed(b.ci95[0], digits)}, ${signed(b.ci95[1], digits)}]`;

function Fold({ title, hint, children, testId }: { title: string; hint?: string; children: ReactNode; testId?: string }) {
  return (
    <details className="glass group rounded-2xl" data-testid={testId}>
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

const Wide = ({ children, min = 720 }: { children: ReactNode; min?: number }) => (
  <div className="panel-scroll overflow-x-auto"><div style={{ minWidth: min }}>{children}</div></div>
);
const Note = ({ children, tone = 'muted' }: { children: ReactNode; tone?: 'muted' | 'warn' }) => (
  <p className={cx('flex gap-1.5 text-2xs leading-relaxed', tone === 'warn' ? 'text-[#F0C38E]' : 'text-ink-3')}>
    <Info size={12} className="mt-0.5 shrink-0" aria-hidden /><span>{children}</span>
  </p>
);
const MethodName = ({ m }: { m: RbMethod }) => (
  <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><span className="h-2 w-2 rounded-full" style={{ background: RB_METHOD[m].color }} />{RB_METHOD[m].label}</span>
);

/** 요약 타일: 공용 StatTile 과 같은 모양이되 설명 줄을 자르지 않습니다(긴 근거 문구용). */
function Tile({ label, value, sub, tone, accent }: { label: string; value: ReactNode; sub: ReactNode; tone?: 'ok'; accent?: string }) {
  const color = tone === 'ok' ? '#5FD6A2' : '#F4F7FB';
  return (
    <div className="glass flex min-w-0 flex-col rounded-2xl px-4 py-3.5" style={accent ? { borderColor: `${accent}40` } : undefined}>
      <span className="text-2xs font-medium text-ink-2">{label}</span>
      <div className="mt-2 font-mono text-[26px] font-medium leading-none tracking-[-0.02em]" style={{ color }}>{value}</div>
      <div className="mt-2 text-2xs leading-relaxed text-ink-3">{sub}</div>
    </div>
  );
}

function Invalid({ problems }: { problems: string[] }) {
  return (
    <div role="alert" className="rounded-2xl border border-[#E9954A]/40 bg-[#E9954A]/[0.06] px-5 py-4 text-[13px] text-[#F6C79A]" data-testid="tf-robust-invalid">
      352셀 보완 연구 데이터의 형식·표본 수가 계획과 맞지 않아 수치를 표시하지 않습니다: {problems.join(', ')} · <span className="font-mono">npm run verify:ten-floor-robust</span>
    </div>
  );
}

// ── 1. 연구 식별 · 핵심 결론(상단) ──────────────────────────
function Scope() {
  const er = D.er_common;
  const c2 = A.conditions['C2-info-lead-N10']?.paired.exit_link_minus_backup_route.message1_delivery_ms_both_succeeded;
  const c2r = A.conditions['C2-info-lead-N10']?.paired.exit_link_minus_reactive_reroute.message1_delivery_ms_both_succeeded;
  const e = D.cost.by_method.exit_link;
  return (
    <div className="glass-inset flex flex-col gap-2.5 rounded-2xl px-4 py-3.5" data-testid="tf-robust-scope">
      <div className="flex flex-wrap items-center gap-2">
        <span className="pill h-auto min-h-7 whitespace-normal border-ice/30 bg-ice/[0.07] px-3 py-1 text-2xs text-ice"><Archive size={12} aria-hidden /> RECORDED · 기록된 실험 · 실시간 아님</span>
        <span className="pill h-auto min-h-7 whitespace-normal border-white/15 bg-white/[0.04] px-3 py-1 text-2xs text-ink-2"><Cpu size={12} aria-hidden /> 실제 Windows loopback TCP 노드 프로세스 20개</span>
        <span className="pill h-auto min-h-7 whitespace-normal border-ok/35 bg-ok/[0.06] px-3 py-1 text-2xs text-[#7CE0B2]"><ShieldCheck size={12} aria-hidden /> 독립 감사 완료</span>
      </div>
      <h2 className="text-[17px] font-semibold text-ink">{d.label}</h2>
      <p className="text-[14px] leading-relaxed text-ink" data-testid="tf-robust-headline">
        <b className="font-semibold">핵심 결론</b> · EXIT-LINK 와 Reactive-Reroute 의 도착 결과는 공통 {er.blocks}블록 {er.messages}메시지에서 모두 같았습니다.
        사전 장애 감지(C2)에서는 EXIT-LINK 가 메시지 1 전달 지연을 약 {c2 && c2r ? `${Math.abs(c2.mean ?? 0).toFixed(0)}–${Math.abs(c2r.mean ?? 0).toFixed(0)}` : '—'} ms 줄였지만,
        그 대가로 셀당 Heartbeat 제어 트래픽 {mb(e.control_bytes.median)}(중앙값, 애플리케이션 프레임 바이트)가 발생했습니다.
      </p>
    </div>
  );
}

/** 출처·무결성(접기): 연구 ID · 사전등록 · 원본 · 감사 기록 해시 */
function Provenance() {
  const p = d.plan;
  const pv = d.provenance;
  return (
    <Fold title="출처 · 무결성" hint="사전등록 문서 · run_id · 코드 · 원본 파일과 독립 감사 기록의 SHA-256" testId="tf-robust-provenance">
      <Wide min={560}>
        <SimpleTable head={['항목', '값']} rows={[
          ['사전등록 문서', <span key="pr" className="font-mono">{pv.preregistration.file} · LF SHA-256 {p.preregistration_sha256} · STATUS: FROZEN</span>],
          ['run_id · 준비 시각', <span key="ri" className="font-mono">{p.run_id} · {p.prepared_at}</span>],
          ['코드 커밋', <span key="gc" className="font-mono">{p.git_commit}</span>],
          ['일정 · 설정 SHA-256', <span key="ss" className="font-mono">{p.schedule_sha256} · {p.settings_sha256}</span>],
          ['원본 폴더', <span key="sd" className="font-mono">{pv.source_dir}</span>],
          ...Object.values(pv.files).map((f) => [`원본 ${f.file}`, <span key={f.file} className="font-mono">{f.sha256}</span>]),
          ['독립 감사 기록', <span key="au" className="font-mono">{pv.audit.dir}</span>],
          [pv.audit.findings.file, <span key="af" className="font-mono">{pv.audit.findings.sha256}</span>],
          [pv.audit.copy_manifest.file, <span key="cm" className="font-mono">{pv.audit.copy_manifest.sha256}</span>],
        ]} />
      </Wide>
      <Note>화면 데이터는 scripts/build_ten_floor_robust_web.py 가 원본을 읽기만 해서 만들었고, npm run verify:ten-floor-robust-source 가 위 해시와 셀 352개의 trial.json 을 다시 대조합니다.</Note>
    </Fold>
  );
}

// ── 2. 요약 수치 ───────────────────────────────────────────
function Kpis() {
  const p = d.plan;
  const blocks = Object.values(p.blocks).reduce((a, b) => a + b, 0);
  const excl = D.excluded.length;
  const er = D.er_common;
  const e = D.cost.by_method.exit_link;
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4" data-testid="tf-robust-kpis">
      <Tile label="규모" value={`${p.cells_completed}셀 · ${blocks}블록`} sub={`${(p.cells_completed * p.messages_per_cell).toLocaleString()}메시지 · ${CONDS.length}조건 × ${RB_METHODS.length}방식 · 대응 블록(Williams 순서)`} accent={RB_METHOD.exit_link.color} />
      <Tile label="제외 · 중단 · 재실행" value={`${excl} · ${p.aborted.length} · ${p.resumes.length}`} sub={<>{p.cells_completed}셀 모두 완료 · 비교 불가 {excl}셀({pctOf(excl, p.cells_completed, 2)}) · 자동 중단 기준(비교 불가 {pct1(p.noncomparable_stop.max_rate, 0)} 초과) 미해당<br /><span data-testid="tf-robust-false-down">{falseDownLine()}</span></>} tone="ok" />
      <Tile label="EXIT-LINK vs Reactive-Reroute" value={`결과 차이 ${er.disagreements.length}건`} sub={`공통 ${er.blocks}블록 · ${er.messages}메시지의 성공·실패가 메시지마다 같음`} />
      <Tile label="Heartbeat 제어 트래픽(EXIT-LINK 셀 중앙값)" value={mb(e.control_bytes.median)} sub={`${e.control_bytes.median.toLocaleString()} B · 애플리케이션 프레임 바이트(패킷 아님) · 다른 3방식 0`} />
    </div>
  );
}

// ── 3. 핵심 발견 ───────────────────────────────────────────
function Findings() {
  const c2 = A.conditions['C2-info-lead-N10']?.paired;
  const n12 = D.c4.by_condition['C4-second-N12'];
  const items: { title: string; body: ReactNode; color: string }[] = [
    {
      title: '도착률: Reactive-Reroute = EXIT-LINK',
      color: RB_METHOD.reactive_reroute.color,
      body: <>두 방식 모두 {D.totals_comparable.exit_link.successes}/{D.totals_comparable.exit_link.messages}. 공통 {D.er_common.blocks}블록 {D.er_common.messages}메시지에서 성공·실패가 하나도 다르지 않았습니다. 도착률로는 EXIT-LINK 의 우위를 주장할 수 없습니다.</>,
    },
    {
      title: '사전 장애 감지(C2): 메시지 1 지연 감소',
      color: RB_METHOD.exit_link.color,
      body: c2 ? <>EXIT-LINK 는 전송 전에 N10 장애를 알고 첫 시도부터 우회했습니다. Backup 대비 {signed(c2.exit_link_minus_backup_route.message1_delivery_ms_both_succeeded.mean ?? 0, 1, ' ms')}, Reactive 대비 {signed(c2.exit_link_minus_reactive_reroute.message1_delivery_ms_both_succeeded.mean ?? 0, 1, ' ms')}({c2.exit_link_minus_backup_route.message1_delivery_ms_both_succeeded.pairs}블록 평균) · 실패 시도 1회 적음.</> : '—',
    },
    {
      title: '연속 장애(C4): 방식마다 끊긴 경로가 다름',
      color: RB_METHOD.backup_route.color,
      body: <>C4-N12 의 두 번째 장애는 Reactive·EXIT-LINK 경로({n12.exit_link.next_nodes.join(', ')})만 끊었고 Backup 경로({n12.backup_route.next_nodes.join(', ')})는 끊지 않았습니다. 이 조건에서 Backup 이 빠른 것은 연속 장애 대응 우위가 아닙니다.</>,
    },
    {
      title: 'Heartbeat 비용',
      color: CHc,
      body: <>EXIT-LINK 셀당 중앙값 probe {D.cost.by_method.exit_link.probes.median.toLocaleString()}회 · 제어 {mb(D.cost.by_method.exit_link.control_bytes.median)} · TCP 연결 {D.cost.by_method.exit_link.connects.median}회(Reactive {D.cost.by_method.reactive_reroute.connects.median}회). 관측 창 {D.cost.observation_window_seconds}초 기준 애플리케이션 프레임 바이트입니다.</>,
    },
  ];
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4" data-testid="tf-robust-findings">
      {items.map((it) => (
        <article key={it.title} className="glass flex min-w-0 flex-col rounded-2xl border border-white/[0.09] px-4 py-3.5">
          <div className="mb-2 h-1 w-10 rounded-full" style={{ background: it.color }} />
          <h3 className="text-[14px] font-semibold text-ink">{it.title}</h3>
          <p className="mt-1.5 text-[12.5px] leading-relaxed text-ink-2">{it.body}</p>
        </article>
      ))}
    </div>
  );
}
const CHc = '#8D98AB';

// ── 4. 4방식 도착률 + CP 95% ─────────────────────────────────
function OverallChart() {
  const t = D.totals_comparable;
  const table = (
    <SimpleTable head={['방식', '셀', '도착/메시지', '비율', 'Clopper–Pearson 95%', 'ACK(6초)', '시도', '실패 시도']}
      rows={RB_METHODS.map((m) => [RB_METHOD[m].label, t[m].cells, `${t[m].successes}/${t[m].messages}`, pctOf(t[m].successes, t[m].messages), ciText(t[m].ci95), t[m].acks, t[m].attempts, t[m].failed_attempts])} />
  );
  return (
    <ChartCard title="4방식 목적지 도착 비율(6초 안) · 비교 가능 셀" subtitle="이 연구의 16조건 구성(조건마다 블록 4 또는 8)에서 메시지를 합한 비율입니다. 조건 구성에 따라 달라지며 일반적인 재난 통신 성공 확률이 아닙니다. 가로 선은 Clopper–Pearson 95% 구간." table={table}>
      <div className="space-y-3.5" data-testid="tf-robust-overall">
        {RB_METHODS.map((m) => {
          const r = t[m]; const rate = r.successes / r.messages;
          return (
            <div key={m}>
              <div className="flex flex-wrap items-baseline justify-between gap-2 text-[12.5px]">
                <span className="text-ink-2"><MethodName m={m} /> <span className="ml-1 text-[11.5px] text-ink-3">{RB_METHOD[m].sub}</span></span>
                <span className="font-mono text-ink"><b className="text-[15px] font-semibold" style={{ color: RB_METHOD[m].color }}>{pctOf(r.successes, r.messages)}</b> <span className="text-[11.5px] text-ink-3">{r.successes}/{r.messages} · 95% {ciText(r.ci95)}</span></span>
              </div>
              <div className="relative mt-1.5 h-3 rounded-full bg-white/[0.06]">
                <div className="h-full rounded-full" style={{ width: `${rate * 100}%`, background: RB_METHOD[m].color, opacity: 0.85 }} />
                <div className="absolute top-1/2 h-[2px] -translate-y-1/2 bg-white/80" style={{ left: `${r.ci95[0] * 100}%`, width: `${(r.ci95[1] - r.ci95[0]) * 100}%` }} aria-hidden />
                <div className="absolute top-0 h-3 w-[2px] bg-white/80" style={{ left: `${r.ci95[0] * 100}%` }} aria-hidden />
                <div className="absolute top-0 h-3 w-[2px] bg-white/80" style={{ left: `calc(${r.ci95[1] * 100}% - 2px)` }} aria-hidden />
              </div>
            </div>
          );
        })}
        <Note>Reactive-Reroute · EXIT-LINK 는 비교 가능 셀이 {t.exit_link.cells}개입니다(제외 셀 1개씩). 제외 셀을 포함한 민감도 분석은 아래 ‘제외 셀 · 민감도’에 있습니다.</Note>
      </div>
    </ChartCard>
  );
}

// ── 5. 16조건 × 4방식 히트맵 ─────────────────────────────────
function Heatmap() {
  const narrow = useMediaQuery(NARROW_QUERY);
  const marks = CONDS.flatMap((id) => RB_METHODS.map((m) => ({ id, m, cells: excludedOf(id, m) }))).filter((x) => x.cells.length);
  const bg = (k: number, n: number) => {
    if (!n) return 'transparent';
    const r = k / n;
    return r === 0 ? 'rgba(216,69,96,0.16)' : `rgba(74,143,224,${(0.12 + 0.55 * r).toFixed(3)})`;
  };
  const table = (
    <SimpleTable head={['코드', '조건', ...RB_METHODS.map((m) => RB_METHOD[m].label), '블록']}
      rows={CONDS.map((id) => [label(id).code, label(id).label, ...RB_METHODS.map((m) => { const s = condSum(id, m); return `${s.k}/${s.n}`; }), d.plan.blocks[id]])} />
  );
  return (
    <ChartCard title="16조건 × 4방식 · 목적지 도착(6초 안)" subtitle={`칸 = 성공 메시지/비교 가능 메시지(메시지 1·2·3 합계). 파랑이 진할수록 높고 붉은 칸은 0입니다. ${predictionSummary()}`} table={table}>
      <div className="panel-scroll overflow-x-auto" data-testid="tf-robust-heatmap">
        <table className={cx('w-full border-separate text-[12px]', narrow ? 'table-fixed border-spacing-[3px]' : 'min-w-[620px] border-spacing-1')}>
          <thead>
            <tr>
              <th className={cx('sticky left-0 z-[1] bg-[#0F151F] py-1 text-left font-normal text-ink-3', narrow ? 'w-[84px] px-1' : 'px-2')}>조건</th>
              {RB_METHODS.map((m) => (
                <th key={m} className={cx('py-1 text-center font-normal text-ink-3', narrow ? 'px-0' : 'px-2')} title={RB_METHOD[m].label}>
                  {narrow ? <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: RB_METHOD[m].color }} />{RB_METHOD[m].short}</span> : <MethodName m={m} />}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {CONDS.map((id) => {
              const l = label(id);
              return (
                <tr key={id}>
                  <th scope="row" className={cx('sticky left-0 z-[1] bg-[#0F151F] py-1 text-left font-normal text-ink-2', narrow ? 'px-1 text-[11px] leading-tight' : 'whitespace-nowrap px-2')} title={l.label}><span className={cx('font-mono text-ink-3', narrow ? 'block text-[10px]' : 'mr-1.5 text-[11px]')}>{l.code}</span>{l.short}</th>
                  {RB_METHODS.map((m) => {
                    const s = condSum(id, m);
                    const ex = excludedOf(id, m);
                    return (
                      <td key={m} className={cx('rounded-md text-center font-medium tabular-nums text-ink', narrow ? 'px-0 py-1' : 'px-2 py-1.5 text-[12.5px]')} style={{ background: bg(s.k, s.n) }}
                        title={`${l.label} · ${RB_METHOD[m].label} ${s.k}/${s.n}${ex.length ? ` · 제외 셀 ${ex.join(', ')}` : ''}`}>
                        {narrow ? (
                          <span className="block leading-none">
                            <span className="block text-[12px]">{s.k}{ex.length ? <span className="text-[#F0C38E]">*</span> : null}</span>
                            <span className="mt-0.5 block text-[10px] font-normal text-ink-2">/{s.n}</span>
                          </span>
                        ) : (
                          <>{s.k}/{s.n}{ex.length ? <sup className="ml-0.5 text-[#F0C38E]">*</sup> : null}</>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="mt-2 space-y-1">
        {marks.map((x) => (
          <Note key={`${x.id}-${x.m}`}><span className="text-[#F0C38E]">*</span> {label(x.id).short} · {RB_METHOD[x.m].label}: 제외 셀 {x.cells.length}개({x.cells.join(', ')})를 뺀 비교 가능 셀 기준입니다(사전등록 주 분석).</Note>
        ))}
        {narrow && <Note>F = Fixed+Retry · B = Backup-Route · R = Reactive-Reroute · E = EXIT-LINK</Note>}
      </div>
    </ChartCard>
  );
}

// ── 6. C2 사전 장애 감지 ─────────────────────────────────────
function C2Card() {
  const id = 'C2-info-lead-N10';
  const a = A.conditions[id];
  const pr = a.paired;
  const eCells = d.cells.filter((c) => c.condition === id && c.method === 'exit_link');
  const detour = eCells.filter((c) => c.messages[0].attempts[0]?.kind !== 'P').length;
  const firstOk = eCells.filter((c) => c.messages[0].attempts[0]?.outcome === 'ack').length;
  const downs = eCells.map((c) => c.neighbor_down_n10_first_ms).filter((v): v is number => v !== null);
  const send = d.plan.settings.send_offsets_seconds.info_lead[0];
  const vals = RB_METHODS.map((m) => a.methods[m].positions['0'].delivery_ms_p50).filter((v): v is number => typeof v === 'number');
  const max = Math.max(...vals);
  const t = (k: 'exit_link_minus_backup_route' | 'exit_link_minus_reactive_reroute') => pr[k].message1_delivery_ms_both_succeeded;
  return (
    <ChartCard title="C2 · 사전 장애 감지: 메시지 1 전달 시간(중앙값)" subtitle={`N10 을 t0 에 kill 하고 메시지 1을 ${send}초 뒤에 보냅니다. 막대 = 메시지 1 전송 시작 → N20 첫 도착(ms, 블록 ${a.methods.exit_link.cells}개). Fixed+Retry 는 6초 안에 도착하지 않아 시간 대신 미도착으로 표시합니다.`}>
      <div className="space-y-3" data-testid="tf-robust-c2">
        {RB_METHODS.map((m) => {
          const p = a.methods[m].positions['0'];
          const v = p.delivery_ms_p50;
          return (
            <div key={m} className="grid grid-cols-1 items-center gap-1 sm:grid-cols-[minmax(120px,160px)_1fr] sm:gap-3">
              <span className="text-[12.5px] text-ink-2"><MethodName m={m} /></span>
              {typeof v === 'number' ? (
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <div className="h-3 min-w-[6px] rounded-full" style={{ width: `${Math.max(1.5, (v / max) * 60)}%`, background: RB_METHOD[m].color }} />
                  <span className="font-mono text-[12px] text-ink"><span className="whitespace-nowrap">{msOf(v, 1)}</span> <span className="text-ink-3">· {p.successes}/{p.messages} · 실패 시도 평균 {p.failed_attempts_mean?.toFixed(2)}</span></span>
                </div>
              ) : (
                <span className="inline-flex w-fit items-center rounded-full border border-[#D84560]/40 bg-[#D84560]/[0.08] px-2.5 py-0.5 font-mono text-[11.5px] text-[#F2878A]">{NOT_ARRIVED} · {p.successes}/{p.messages}</span>
              )}
            </div>
          );
        })}
        <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2 text-[12.5px] leading-relaxed text-ink-2">
          대응 블록 차이(EXIT-LINK − X, 메시지 1): Backup {bootText(t('exit_link_minus_backup_route') as RbBoot, 1, ' ms')} · Reactive {bootText(t('exit_link_minus_reactive_reroute') as RbBoot, 1, ' ms')} ({t('exit_link_minus_backup_route').pairs}쌍, 95% 블록 부트스트랩) ·
          실패 시도 Backup {bootText(pr.exit_link_minus_backup_route.message1_failed_attempts, 0)} · Reactive {bootText(pr.exit_link_minus_reactive_reroute.message1_failed_attempts, 0)}.
          <br />근거: EXIT-LINK {eCells.length}셀 모두 공식 N10 장애 확정(neighbor_down)이 {downs.length ? `${msOf(Math.min(...downs), 1)}–${msOf(Math.max(...downs), 1)}` : '—'}에 기록된 뒤 전송했고, 시도 1이 P 를 피한 셀 {detour}/{eCells.length} · 첫 시도 성공 {firstOk}/{eCells.length}.
          Backup·Reactive 는 P 로 보낸 시도 1이 N8 의 연결 실패로 끝난 뒤 0.5초 대기 후 재시도했습니다.
        </div>
      </div>
    </ChartCard>
  );
}

// ── 7. C4 실제 경로 차단 ─────────────────────────────────────
function C4Card() {
  const conds = Object.keys(D.c4.by_condition);
  return (
    <ChartCard title="C4 · 두 번째 장애가 실제로 그 방식의 경로를 끊었는가" subtitle="N10 을 t0 에 kill, 메시지 1이 N11 에서 붙잡혀 있는 동안 t0+1.0초에 두 번째 노드를 kill 합니다. 붙잡힌 메시지의 다음 홉이 방식마다 달라, 두 번째 장애가 끊는 경로도 방식마다 다릅니다.">
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2" data-testid="tf-robust-c4">
        {conds.map((id) => {
          const rows = D.c4.by_condition[id];
          return (
            <div key={id} className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
              <div className="text-[13px] font-semibold text-ink">{label(id).label}</div>
              <div className="mt-2 space-y-1.5">
                {RB_METHODS.map((m) => {
                  const r = rows[m];
                  const hit = r.exposed > 0;
                  const ex = excludedOf(id, m);
                  return (
                    <div key={m} className="grid grid-cols-1 items-center gap-1 text-[12px] sm:grid-cols-[minmax(116px,150px)_1fr] sm:gap-2">
                      <span className="text-ink-2"><MethodName m={m} /></span>
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className={cx('whitespace-nowrap rounded-full border px-2 py-0.5 font-mono text-[11px]', hit ? 'border-[#D84560]/45 bg-[#D84560]/[0.08] text-[#F2878A]' : 'border-white/12 text-ink-3')}>
                          {r.held ? `N11→${r.next_nodes.join('/')} · 경로 차단 ${r.exposed}/${r.cells}` : 'N11 를 지나지 않음'}
                        </span>
                        {r.held > 0 && <span className="whitespace-nowrap font-mono text-[11px] text-ink-3">사전등록 실현 {r.prereg}/{r.cells}</span>}
                        <span className="whitespace-nowrap font-mono text-ink">메시지 1 {r.m1_success}/{r.cells}</span>
                        {ex.length > 0 && <span className="whitespace-nowrap text-[11px] text-[#F0C38E]">제외 셀 {ex.join(', ')} 포함</span>}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
      <Note>이 카드는 제외 셀을 포함한 전체 실행 기록(방식마다 {D.c4.by_condition[conds[0]].fixed_retry.cells}셀)입니다. 주 분석(히트맵·도착률)은 사전등록대로 제외 셀을 뺀 비교 가능 셀 기준입니다.</Note>
      <Note>‘사전등록 실현’ = 메시지 1이 N11 에 붙잡힌 동안 두 번째 kill + 첫 시도가 P 경로. ‘경로 차단’ = 사전등록 실현이면서 붙잡힌 메시지의 다음 홉이 kill 된 노드(독립 감사 기준). 두 값은 다릅니다. 러너 기준과의 차이와 t113·t343 은 아래 ‘C4 상세’에 있습니다.</Note>
    </ChartCard>
  );
}

// ── 상세: 조건별 표 ───────────────────────────────────────────
function ConditionTables() {
  return (
    <Fold title="조건별 상세 표(메시지 위치별)" hint="성공/메시지 · Clopper–Pearson 95% · ACK · 전달 p50/p90 · 첫 시도 성공 · 평균 실패 시도" testId="tf-robust-table-conditions">
      <Note>전달 시간은 전송 시작 → N20 첫 도착이며, 6초 안에 도착하지 않은 메시지는 버리지 않고 ‘{NOT_ARRIVED}’로 넣어 분위수를 계산했습니다(nearest-rank). 표본이 블록 4–8개라 구간이 넓습니다.</Note>
      <Wide min={980}>
        <SimpleTable
          head={['조건', '방식', '메시지', '성공', '95% 구간', 'ACK', 'p50', 'p90', '첫 시도 성공', '평균 실패 시도', '예측 일치(셀)']}
          rows={CONDS.flatMap((id) => RB_METHODS.flatMap((m) => {
            const mm = A.conditions[id].methods[m];
            return POS.map((k) => {
              const p = mm.positions[k];
              return [
                k === '0' && m === 'fixed_retry' ? `${label(id).code} ${label(id).short}` : '',
                k === '0' ? RB_METHOD[m].label : '', `#${Number(k) + 1}`, `${p.successes}/${p.messages}`, ciText(p.rate_ci95), p.ack_within_6s,
                latency(p.delivery_ms_p50), latency(p.delivery_ms_p90), p.first_attempt_success, p.failed_attempts_mean?.toFixed(2) ?? '—',
                k === '0' && mm.prediction ? `${mm.prediction.cells_agreeing}/${mm.prediction.cells}` : '',
              ];
            });
          }))}
        />
      </Wide>
    </Fold>
  );
}

// ── 상세: 대응 블록 차이 ─────────────────────────────────────
function PairedTable() {
  const keys = [['exit_link_minus_fixed_retry', 'F'], ['exit_link_minus_backup_route', 'B'], ['exit_link_minus_reactive_reroute', 'R']] as const;
  return (
    <Fold title="대응 블록 차이(EXIT-LINK − 다른 방식)" hint="셀당 성공 수 · 메시지 1 실패 시도 · 둘 다 성공한 블록의 메시지 1 전달 시간 · 퍼센타일 부트스트랩 95%" testId="tf-robust-table-paired">
      <Note>사전등록 규칙대로 네 방식이 모두 비교 가능한 블록만 씁니다(C1-N10 블록 3, C4-N12 블록 6 제외). 부트스트랩 10,000회·seed 20261211, 가설 검정은 없습니다(사전등록).</Note>
      <Note tone="warn">‘변동 없음’은 모든 블록의 차이가 같아 구간이 한 점으로 모였다는 뜻입니다. 결과가 토폴로지로 정해지고 블록이 4–8개뿐이어서 생긴 것이며, 추정이 정밀하다는 뜻이 아닙니다.</Note>
      <Wide min={1040}>
        <SimpleTable
          head={['조건', '쌍 블록', '비교', '셀당 성공 수 차이', '메시지 1 실패 시도 차이', '메시지 1 전달 시간 차이(둘 다 성공)', '시간 쌍']}
          rows={CONDS.flatMap((id) => keys.map(([k, ab], i) => {
            const p = A.conditions[id].paired[k];
            const t = p.message1_delivery_ms_both_succeeded;
            return [i === 0 ? `${label(id).code} ${label(id).short}` : '', i === 0 ? A.conditions[id].blocks.used_for_pairing : '', `E − ${ab}`,
              bootText(p.successes_per_cell, 2), bootText(p.message1_failed_attempts, 2), t.pairs ? bootText(t as RbBoot, 1, ' ms') : '—', t.pairs];
          }))}
        />
      </Wide>
    </Fold>
  );
}

// ── 상세: C4 정의 비교 ───────────────────────────────────────
function C4Detail() {
  const notes = D.c4.unrealised_notes;
  return (
    <Fold title="C4 상세 · 실현 기준 세 가지" hint="러너 기준 · 사전등록 기준 · 실제 경로 차단 · t113 / t343" testId="tf-robust-c4-detail">
      <ul className="list-disc space-y-1 pl-4 text-[12.5px] leading-relaxed text-ink-2">
        <li><b className="font-medium text-ink">러너 기준</b>(analysis.json 의 집계): 메시지 1이 N11 에 붙잡혀 있는 동안 두 번째 kill 이 발행됨.</li>
        <li><b className="font-medium text-ink">사전등록 기준</b>(설계 문서 §5): 러너 기준 + 메시지 1 첫 시도가 P 경로(첫 시도부터 우회한 셀은 미실현).</li>
        <li><b className="font-medium text-ink">실제 경로 차단</b>(독립 감사): 사전등록 기준 + 붙잡힌 메시지의 다음 홉이 kill 된 노드.</li>
      </ul>
      <Wide min={760}>
        <SimpleTable
          head={['조건', '방식', '셀', 'N11 대기', '러너 실현', '사전등록 실현', '실제 경로 차단', '다음 홉', '메시지 1 성공', '차단 셀 중 성공']}
          rows={Object.entries(D.c4.by_condition).flatMap(([id, rows]) => RB_METHODS.map((m, i) => {
            const r = rows[m];
            return [i === 0 ? label(id).short : '', RB_METHOD[m].label, r.cells, r.held, r.runner, r.prereg, r.exposed, r.next_nodes.join(', ') || '—', r.m1_success, r.exposed ? `${r.m1_success_exposed}/${r.exposed}` : '—'];
          }))}
        />
      </Wide>
      <div className="mt-3 grid grid-cols-1 gap-2 lg:grid-cols-2" data-testid="tf-robust-c4-notes">
        {notes.map((n) => (
          <div key={n.cell} className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2 text-[12.5px] leading-relaxed text-ink-2">
            <b className="font-mono text-ink">{n.cell}</b> · {label(n.condition).short} · {RB_METHOD[n.method].label} · 블록 {n.block}<br />
            t0 기준 · 첫 시도 {n.attempt1_on_primary ? 'P' : `P 아님${n.attempt1_route ? ` (${n.attempt1_route.join('→')})` : ''}`} · N11 대기 {msOf(n.relay_wait_ms, 1)}–{msOf(n.relay_release_ms, 1)} · 두 번째 kill {msOf(n.kill_issued_ms, 1)} · 메시지 1 {n.m1_success ? `도착 ${msOf(n.arrival_ms, 1)}` : '미도착'}<br />
            러너 기준 {n.runner ? '실현' : '미실현'} · 사전등록 기준 {n.prereg ? '실현' : '미실현'}.{' '}
            {!n.runner ? '첫 시도가 이미 우회해 kill 전에 도착했으므로 두 기준 모두 미실현입니다.' : '러너 집계는 실현으로 세지만 첫 시도가 P 가 아니어서 사전등록 기준으로는 미실현입니다.'}
          </div>
        ))}
      </div>
      {(() => {
        const a = D.c4.by_condition['C4-second-N12'], b = D.c4.by_condition['C4-second-N13'];
        return (
          <Note>C4-N12 에서 Backup 이 EXIT-LINK 보다 빠른 것은 Backup 의 다음 홉이 {a.backup_route.next_nodes.join(', ')} 이어서 두 번째 장애({d.plan.conditions['C4-second-N12'].second})가 Backup 경로에 없었기 때문입니다(실제 차단 {a.backup_route.exposed}/{a.backup_route.cells}).
            C4-N13 에서는 반대로 Backup 경로만 끊겼고(차단 {b.backup_route.exposed}/{b.backup_route.cells}) Backup 의 메시지 1은 {b.backup_route.m1_success}/{b.backup_route.cells} 도착했습니다. Reactive·EXIT-LINK 는 이 조건에서 다음 홉이 {b.exit_link.next_nodes.join(', ')} 이라 두 번째 장애에 노출되지 않았습니다.</Note>
        );
      })()}
    </Fold>
  );
}

// ── 상세: C5 재시작 ─────────────────────────────────────────
function C5Detail() {
  const narrow = useMediaQuery(NARROW_QUERY);
  const ids = Object.keys(D.c5);
  // 시간축: 실제 값(기동·재시작 명령·시도 시각)의 최댓값을 0.5초 단위로 올림
  const maxMs = Math.max(...ids.flatMap((id) => [D.c5[id].node_started_ms[1], D.c5[id].requested_ms[1], ...D.c5[id].fixed_attempt_ms.map((r) => r[1])]));
  const span = Math.ceil(maxMs / 500) * 500;
  const ticks = Array.from({ length: span / 500 + 1 }, (_, i) => i * 500);
  const x = (v: number) => `${(v / span) * 100}%`;
  return (
    <Fold title="C5 재시작 · 시도 시각과 노드 기동 시각" hint="Fixed+Retry 의 메시지 1 시도 vs 재시작 명령 · N10 기동 · 4방식 메시지 1 결과" testId="tf-robust-c5">
      <div className="space-y-5">
        {ids.map((id) => {
          const c = D.c5[id];
          const fCells = d.cells.filter((cell) => cell.condition === id && cell.method === 'fixed_retry');
          const attempts = c.fixed_attempt_ms.map((r, i) => {
            const withI = fCells.filter((cell) => cell.messages[0].attempts.length > i);
            const ok = withI.filter((cell) => cell.messages[0].attempts[i].outcome === 'ack').length;
            return { i, r, n: withI.length, ok };
          });
          return (
            <div key={id} data-testid={`tf-robust-c5-${id}`}>
              <div className="flex flex-wrap items-baseline justify-between gap-2 text-[12.5px]">
                <span className="font-semibold text-ink">{label(id).label}</span>
                <span className="font-mono text-ink-3">{RB_METHODS.map((m) => `${RB_METHOD[m].short} ${c.m1_success[m]}/${c.cells_per_method[m]}`).join(' · ')}</span>
              </div>
              <div className="relative mt-2 h-10 rounded-lg bg-white/[0.03]">
                {ticks.map((t) => <div key={t} className="absolute top-0 h-full w-px bg-white/[0.06]" style={{ left: x(t) }} aria-hidden />)}
                <div className="absolute top-0 h-full rounded bg-[#3FC28A]/20" style={{ left: x(c.node_started_ms[0]), width: `calc(${x(c.node_started_ms[1] - c.node_started_ms[0])} + 2px)` }} title={`N10 기동(로그) ${msOf(c.node_started_ms[0], 0)}–${msOf(c.node_started_ms[1], 0)}`} />
                <div className="absolute top-0 h-full w-[3px] rounded bg-[#E9954A]" style={{ left: x(c.requested_ms[0]) }} title={`재시작 명령 ${msOf(c.requested_ms[0], 0)}–${msOf(c.requested_ms[1], 0)}`} />
                {attempts.map((a) => {
                  const fill = a.ok === a.n ? RB_METHOD.fixed_retry.color : a.ok === 0 ? 'transparent' : `${RB_METHOD.fixed_retry.color}80`;
                  return (
                    <div key={a.i} className="absolute top-2 flex -translate-x-1/2 flex-col items-center" style={{ left: x((a.r[0] + a.r[1]) / 2) }} title={`Fixed+Retry 시도 ${a.i + 1}: ${msOf(a.r[0], 0)}–${msOf(a.r[1], 0)} · 성공 ${a.ok}/${a.n}`}>
                      <span className="h-3 w-3 rounded-full border-2" style={{ borderColor: RB_METHOD.fixed_retry.color, background: fill }} />
                      {!narrow && <span className="font-mono text-[10px] text-ink-3">#{a.i + 1}</span>}
                    </div>
                  );
                })}
              </div>
              <div className="relative mt-0.5 h-4 font-mono text-[10px] text-ink-3" aria-hidden>
                {ticks.filter((t) => !narrow || t % 1000 === 0).map((t) => <span key={t} className="absolute -translate-x-1/2" style={{ left: x(t) }}>{(t / 1000).toFixed(t % 1000 ? 1 : 0)}s</span>)}
              </div>
              <div className="mt-1 font-mono text-[11px] leading-relaxed text-ink-3">
                재시작 명령 {msOf(c.requested_ms[0], 0)}–{msOf(c.requested_ms[1], 0)} · N10 기동(로그) {msOf(c.node_started_ms[0], 0)}–{msOf(c.node_started_ms[1], 0)}
                <br />Fixed+Retry {attempts.map((a) => `#${a.i + 1} ${msOf(a.r[0], 0)} ${a.ok === a.n ? '성공' : a.ok === 0 ? '실패' : `성공 ${a.ok}/${a.n}`}`).join(' · ')}
              </div>
            </div>
          );
        })}
        <Legend items={[
          { label: 'Fixed+Retry 시도 · 채움 = 성공(ACK) · 빈 원 = 실패', color: RB_METHOD.fixed_retry.color },
          { label: '재시작 명령(첫 셀 기준)', color: '#E9954A' },
          { label: `N10 기동 시각 범위(조건마다 ${RB_METHODS.reduce((k, m) => k + D.c5[ids[0]].cells_per_method[m], 0)}셀)`, color: '#3FC28A' },
        ]} />
        <Note>시각은 t0 기준이며 각 조건 셀들의 실제 기록 범위입니다(점 위치는 범위의 중앙). 모든 방식은 재시도 전 {d.plan.settings.retry.pause_seconds}초를 같게 기다리고 최대 {d.plan.settings.max_retries + 1}회 시도합니다. 재시작이 늦은 조건에서 Fixed+Retry 의 마지막 시도가 N10 기동보다 먼저 끝나 메시지 1을 잃었습니다. 마감({d.plan.settings.retry.deadline_seconds}초)이 아니라 최대 시도 횟수 정책으로 설명됩니다. 다른 3방식은 우회 경로로 도착했습니다.</Note>
      </div>
    </Fold>
  );
}

// ── 상세: E vs R 공통 블록 ───────────────────────────────────
function ErDetail() {
  const e = D.er_common;
  return (
    <Fold title="Reactive-Reroute vs EXIT-LINK · 공통 블록 메시지 단위 비교" hint={`공통 ${e.blocks}블록 · ${e.messages}메시지 · 불일치 ${e.disagreements.length}건`} testId="tf-robust-er">
      <Wide min={520}>
        <SimpleTable head={['범위', '블록', '메시지', 'Reactive 성공', 'EXIT-LINK 성공', '성공·실패가 다른 메시지']}
          rows={[
            ...[0, 1, 2].map((p) => [`메시지 ${p + 1}`, e.blocks, e.blocks, e.by_position.reactive_reroute[p], e.by_position.exit_link[p], '—']),
            ['합계(둘 다 비교 가능)', e.blocks, e.messages, e.successes.reactive_reroute, e.successes.exit_link, e.disagreements.length],
            ['제외 셀 포함 전체 블록', e.all_blocks, e.all_messages, '—', '—', e.disagreements_all_blocks.length],
          ]} />
      </Wide>
      <Note>집계 비율이 같다는 것뿐 아니라 같은 블록·같은 메시지에서 결과가 모두 같았습니다. 성공 차이는 없고, 차이는 지연(C2)과 비용(Heartbeat)에서만 나타납니다.</Note>
    </Fold>
  );
}

// ── 상세: 조기 우회 ─────────────────────────────────────────
function EarlyDetail() {
  const e = D.early_detour;
  return (
    <Fold title={`조기 우회 ${e.cells.length}셀(첫 시도 성공 ${e.first_attempt_success} · 첫 시도 실패 ${e.first_attempt_failed} · 최종 도착 ${e.cells.filter((c) => c.m1_success).length})`} hint={`EXIT-LINK · t0 에 N10 kill · 메시지 1을 바로 보낸 ${e.eligible_cells}셀 중 첫 시도가 P 를 피한 셀`} testId="tf-robust-early">
      <Wide min={860}>
        <SimpleTable head={['셀', '조건', '블록', 'N10 의심(첫 기록)', '공식 장애 확정', '시도 1', '시도 1 경로', '시도 1 결과', '메시지 1']}
          rows={e.cells.map((c) => [c.cell, label(c.condition).short, c.block, msOf(c.suspect_ms, 1), msOf(c.neighbor_down_ms, 1), msOf(c.attempt1_ms, 1),
            c.attempt1_route ? c.attempt1_route.join('→') : '—', c.first_attempt_success ? '성공(ACK)' : c.attempt1_outcome === 'connection_failed' ? '실패(연결 실패)' : c.attempt1_outcome ?? '—', c.m1_success ? `도착 · 실패 시도 ${c.m1_failed_attempts}` : '미도착'])} />
      </Wide>
      <Note>순서(원시 로그): kill 직후 지속 Heartbeat 연결이 끊기고(ConnectionResetError) 이웃이 N10 을 ‘의심’으로 기록 → 링크 상태가 ‘up’ 이 아니면 경로 그래프에서 빠짐(routing/communication.py) → 공식 장애 확정은 그보다 늦게 기록됩니다.</Note>
      <Note tone="warn">일부 링크 정보만 전달된 상태에서 경로를 계산한 셀은 죽은 N10 으로 가는 N9→N10 을 골라 실패했습니다. N1 이 그 순간 무엇을 알았는지는 로그로 확인할 수 없어 추정입니다. 조기 우회를 EXIT-LINK 의 안정적인 이점으로 주장하지 않습니다.</Note>
    </Fold>
  );
}

// ── 상세: 비용 ───────────────────────────────────────────────
function CostDetail() {
  const c = D.cost;
  const byCond = c.exit_link_by_condition;
  const maxB = Math.max(...Object.values(byCond).map((v) => v.control_bytes[1]));
  return (
    <Fold title="Heartbeat 통신 비용" hint="방식별 셀 중앙값 · EXIT-LINK 조건별 범위 · 애플리케이션 프레임 바이트" testId="tf-robust-cost">
      <Wide min={760}>
        <SimpleTable head={['방식', 'Heartbeat probe', '제어 바이트', '제어 프레임', '데이터 바이트', 'TCP 연결(성공)']}
          rows={RB_METHODS.map((m) => {
            const s = c.by_method[m];
            return [RB_METHOD[m].label, s.probes.median.toLocaleString(), `${s.control_bytes.median.toLocaleString()} B`, s.control_frames.median.toLocaleString(), `${s.data_bytes.median.toLocaleString()} B`, `${s.connects.median} (${s.connects_ok.median})`];
          })} />
      </Wide>
      <div className="mt-4 space-y-1.5" data-testid="tf-robust-cost-conditions">
        <div className="text-2xs text-ink-2">EXIT-LINK 조건별 제어 바이트(셀 최소–최대)</div>
        {CONDS.map((id) => {
          const v = byCond[id];
          return (
            <div key={id} className="grid grid-cols-[minmax(96px,150px)_1fr] items-center gap-x-2 gap-y-0.5 text-[12px] md:grid-cols-[minmax(112px,150px)_1fr_auto]">
              <span className="truncate text-ink-2" title={label(id).label}><span className="mr-1 font-mono text-[11px] text-ink-3">{label(id).code}</span>{label(id).short}</span>
              <div className="relative h-2.5 rounded-full bg-white/[0.05]">
                <div className="absolute top-0 h-full rounded-full" style={{ left: `${(v.control_bytes[0] / maxB) * 100}%`, width: `max(3px, ${((v.control_bytes[1] - v.control_bytes[0]) / maxB) * 100}%)`, background: RB_METHOD.exit_link.color }} />
                <div className="h-full rounded-full bg-[#4A8FE0]/25" style={{ width: `${(v.control_bytes[0] / maxB) * 100}%` }} />
              </div>
              <span className="col-span-2 font-mono text-[11.5px] text-ink-3 md:col-span-1 md:whitespace-nowrap">{mb(v.control_bytes[0], 1)}–{mb(v.control_bytes[1], 1)} · probe {v.probes[0].toLocaleString()}–{v.probes[1].toLocaleString()} · TCP {v.connects[0]}–{v.connects[1]}</span>
            </div>
          );
        })}
      </div>
      <div className="mt-3 space-y-1.5">
        <Note>제어 바이트는 노드가 보낸 Heartbeat·HeartbeatReply 프레임의 애플리케이션 계층 길이 합(관측 창 {c.observation_window_seconds}초)입니다. TCP/IP 헤더와 실제 네트워크 패킷 바이트는 측정하지 않았습니다.</Note>
        <Note>살아 있는 노드가 많을수록 비용이 큽니다(장애 노드가 없는 조건이 가장 큼). EXIT-LINK 의 추가 TCP 연결은 대부분 죽은 이웃에 대한 Heartbeat 재연결 실패입니다.</Note>
        <Note>배달된 메시지 1건당 제어 바이트 {mb(c.exit_link_control_bytes_per_delivered, 1)}({c.exit_link_delivered}건 기준)은 셀마다 메시지가 3개뿐인 이 설계에서 나온 값이며, 메시지가 잦으면 건당 값은 줄어듭니다.</Note>
      </div>
    </Fold>
  );
}

// ── 상세: 제외 셀 · 민감도 ───────────────────────────────────
function ExcludedDetail() {
  const all = D.totals_all;
  const cmp = D.totals_comparable;
  return (
    <Fold title={`제외 셀 ${D.excluded.length}개 · 민감도 분석`} hint={`${D.excluded.map((x) => x.cell).join(' · ')} · ${falseDownLine()}`} testId="tf-robust-excluded">
      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        {D.excluded.map((x) => (
          <div key={x.cell} className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2.5 text-[12.5px] leading-relaxed text-ink-2">
            <b className="font-mono text-ink">{x.cell}</b> · {label(x.condition).short} · {RB_METHOD[x.method].label} · 블록 {x.block}<br />
            제외 사유: 정상 종료 확인 실패 <span className="font-mono text-[11.5px] text-ink-3">{x.cleanup.error}</span><br />
            프로세스 종료 {x.cleanup.processes_exited ? '확인' : '실패'} · 포트 반환 {x.cleanup.ports_free ? '확인' : '실패'} · 타이밍 {x.timing_valid ? '기준 안' : '기준 밖'} ·
            메시지 {x.successes}/3 도착(메시지 1 {msOf(x.m1_arrival_ms, 1)}) · 같은 블록 {RB_METHODS.map((m) => `${RB_METHOD[m].short} ${x.partner_successes[m]}/3`).join(' ')} · 오탐 {x.false_down}건
          </div>
        ))}
      </div>
      <Note>사전등록 §5 ‘정상 종료나 프로세스 정리 실패’에 해당해 제외했으며, 결과를 본 뒤 고른 제외나 재실행은 없습니다. {Object.entries(D.false_down.noncomparable).filter(([, n]) => n > 0).map(([cell, n]) => `${cell} 에서는 관측 중 여러 노드의 로그가 동시에 멈춘 구간(독립 감사에서 원시 로그로 확인)에 장애를 주입하지 않은 노드에 대한 오탐 ${n}건이 있었습니다.`).join(' ')} 비교 가능 셀의 오탐은 {D.false_down.comparable_total}건입니다.</Note>
      <div className="mt-3">
        <Wide min={620}>
          <SimpleTable head={['방식', '비교 가능 셀(주 분석)', '비율', '제외 셀 포함 352셀', '비율']}
            rows={RB_METHODS.map((m) => [RB_METHOD[m].label, `${cmp[m].successes}/${cmp[m].messages}`, pctOf(cmp[m].successes, cmp[m].messages), `${all[m].successes}/${all[m].messages}`, pctOf(all[m].successes, all[m].messages)])} />
        </Wide>
      </div>
      <Note>주 분석(사전등록)은 비교 가능 셀 기준이며 바꾸지 않았습니다. 제외 셀을 포함해도 Reactive-Reroute 와 EXIT-LINK 는 같은 결과입니다.</Note>
    </Fold>
  );
}

// ── 상세: 선택 편향 ─────────────────────────────────────────
function BiasDetail() {
  const s = D.selection_bias;
  const cen = (v: number | null) => (v === null ? NOT_ARRIVED : msOf(v, 1));
  return (
    <Fold title="성공 메시지만 비교할 때의 선택 편향" hint="성공만 · 미도착 포함(중단값) · 네 방식이 모두 도착한 같은 메시지" testId="tf-robust-bias">
      <Wide min={820}>
        <SimpleTable head={['방식', '성공만 p50 / p90', '성공 n', '미도착 포함 p50 / p90', `4방식 공통 ${s.common_all_four.messages}메시지 p50 / p90 / 평균`]}
          rows={RB_METHODS.map((m) => {
            const b = s.by_method[m]; const c = s.common_all_four.by_method[m];
            return [RB_METHOD[m].label, `${msOf(b.success_only_p50, 1)} / ${msOf(b.success_only_p90, 1)}`, `${b.success_n}/${b.messages}`, `${cen(b.censored_p50)} / ${cen(b.censored_p90)}`, `${msOf(c.p50, 1)} / ${msOf(c.p90, 1)} / ${msOf(c.mean, 1)}`];
          })} />
      </Wide>
      <Note>Fixed+Retry 는 장애가 P 밖에 있는 쉬운 조건에서만 성공하므로, 성공 메시지만 보면 지연이 가장 짧아 보입니다. 방식 간 지연은 같은 메시지끼리(마지막 열) 또는 조건별 대응 블록 차이로 비교해야 합니다.</Note>
    </Fold>
  );
}

// ── 상세: 설정 ───────────────────────────────────────────────
function SettingsDetail() {
  const s = d.plan.settings;
  const hb = s.heartbeat;
  return (
    <Fold title="사전등록 실행 설정(4방식 공통)" hint="경로 · TTL · 재시도 · 마감 · 타임아웃 · Heartbeat · 송신 시점" testId="tf-robust-settings">
      <Wide min={560}>
        <SimpleTable head={['항목', '값']} rows={[
          ['송신 → 수신 · P / B 경로', `${s.primary_route[0]} → ${s.primary_route[s.primary_route.length - 1]} · P ${s.primary_route.join('→')} · B ${s.backup_route.join('→')}`],
          ['TTL · 최대 시도', `${s.ttl} · ${s.max_retries + 1}회(재시도 ${s.max_retries}회)`],
          ['마감 · 새 시도 최소 잔여 · 재시도 전 대기', `${s.retry.deadline_seconds}초 · ${s.retry.attempt_reserve_seconds}초 · ${s.retry.pause_seconds}초(${s.retry.wait})`],
          ['연결 · 홉 타임아웃 · 관측 창', `${s.connect_timeout_seconds}초 · ${s.node_hop_timeout_seconds}초 · ${s.observation_window_seconds}초`],
          ['출발지 기억 유효(B·R)', `${s.retry.memory_ttl_seconds}초`],
          ['Heartbeat(EXIT-LINK 만)', `간격 ${hb.interval_seconds}초 · 판정 ${hb.timeout_seconds}초 · 장애 ${hb.failure_threshold}회 · 복구 ${hb.recovery_threshold}회 · 상태 유효 ${hb.state_ttl_seconds}초 · 지속 연결 ${hb.persistent ? '사용' : '미사용'}`],
          ['메시지 송신 시점(초)', Object.entries(s.send_offsets_seconds).map(([k, v]) => `${k} ${v.join(' · ')}`).join(' / ')],
          ['자동 중단 기준', `완료 ${d.plan.noncomparable_stop.min_completed}셀 이상에서 비교 불가 ${pct1(d.plan.noncomparable_stop.max_rate, 0)} 초과`],
        ]} />
      </Wide>
    </Fold>
  );
}

// ── 해석 범위 · 한계 ─────────────────────────────────────────
function Limits() {
  const s = d.plan.settings;
  return (
    <section id="tf-robust-limits" className="glass scroll-mt-6 rounded-2xl p-5" data-testid="tf-robust-limits">
      <h2 className="text-[15px] font-semibold text-ink">해석 범위 · 한계</h2>
      <ul className="mt-3 list-disc space-y-1.5 pl-4 text-[13px] leading-relaxed text-ink-2">
        <li>한 Windows PC 안에서 실제 TCP 노드 프로세스를 loopback 으로 연결한 기록입니다. 건물·통신망(20노드 사다리, 출발 {s.primary_route[0]} → 도착 {s.primary_route[s.primary_route.length - 1]} 한 쌍)은 가상이며, 실제 무선망·건물 환경이나 실제 재난 대응 효과는 측정하지 않았습니다.</li>
        <li>도착 비율은 이 연구의 16조건 구성에서 메시지를 센 값입니다. 조건마다 블록 수가 다르고 결과가 장애 위치와 토폴로지로 정해지므로, 일반적인 재난 통신 성공 확률로 읽지 않습니다.</li>
        <li>모든 블록 결과가 같아 많은 95% 구간이 한 점으로 모였습니다. 조건당 블록 4–8개의 반복 한계이며 정밀하다는 뜻이 아닙니다. 사전등록대로 가설 검정은 하지 않았습니다.</li>
        <li>Reactive-Reroute 와 EXIT-LINK 의 도착 결과는 메시지 단위로 같습니다. EXIT-LINK 의 확인된 이점은 사전 장애 감지(C2)의 지연 감소이고, 그 대가는 Heartbeat 통신 비용입니다.</li>
        <li>C4 의 두 번째 장애는 방식마다 다른 경로를 끊었습니다. 같은 장애 노출에서의 연속 장애 대응력 비교로 쓰지 않습니다.</li>
        <li>조기 우회는 {D.early_detour.eligible_cells}셀 중 {D.early_detour.cells.length}셀에서만 나타났고, 그중 {D.early_detour.first_attempt_failed}셀은 첫 시도가 실패했지만 최종적으로는 {D.early_detour.cells.filter((c) => c.m1_success).length}셀 모두 메시지가 도착했습니다(첫 시도 실패 ≠ 최종 전달 실패). 안정적인 이점으로 주장하지 않습니다.</li>
        <li>Heartbeat 바이트는 애플리케이션 프레임 길이이며 패킷 바이트가 아닙니다. 오탐은 {falseDownLine()}입니다. 분위수는 nearest-rank 입니다.</li>
        <li>기본 연구 400셀과는 코드·조건·재시도 대기 정책이 다른 별개 실험입니다. 두 연구를 합치거나 400셀 → 352셀 변화를 성능 향상으로 해석하지 않습니다.</li>
      </ul>
    </section>
  );
}

export default function TenFloorRobustResults() {
  const problems = robustProblems(d);
  if (problems.length) return <Invalid problems={problems} />;
  return (
    <div className="tf-readable space-y-6" data-testid="tf-robust-results">
      <Scope />
      <section className="space-y-3" data-testid="tf-robust-key">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[17px] font-semibold text-ink">핵심 결과</h2>
          <span className="text-[12.5px] text-ink-3">주 지표: N20 첫 도착이 전송 시작 후 {d.plan.settings.retry.deadline_seconds}초 안 · 비교 가능 셀</span>
        </div>
        <Kpis />
        <Findings />
      </section>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1fr_1.25fr]">
        <OverallChart />
        <Heatmap />
      </div>
      <C2Card />
      <C4Card />
      <section className="space-y-2.5" data-testid="tf-robust-details">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[15px] font-semibold text-ink">상세 근거</h2>
          <span className="text-[12.5px] text-ink-3">값은 analysis.json 과 셀별 trial.json 에서 생성 스크립트가 옮긴 값이며 독립 감사로 원시 로그와 대조했습니다.</span>
        </div>
        <Provenance />
        <ConditionTables />
        <PairedTable />
        <C4Detail />
        <C5Detail />
        <ErDetail />
        <EarlyDetail />
        <CostDetail />
        <ExcludedDetail />
        <BiasDetail />
        <SettingsDetail />
      </section>
      <Limits />
    </div>
  );
}
