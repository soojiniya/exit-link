import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, BarChart3, Clapperboard } from 'lucide-react';
import { loadManifest, loadReplayCase, nodeViewsAt, type ReplayCase, type ReplayEvent } from '@/domain/replayEngine';
import { LadderMap } from '@/ui/tenfloor/LadderMap';
import { TF_METHOD, TF_STRATA, tenFloor, tenFloorValid } from '@/domain/tenFloorStudy';
import { pct } from '@/domain/study';
import { TenFloorRobustNotice } from '@/ui/study/TenFloorRobustNotice';
import type { NodeStatus } from '@/domain/network';

/**
 * 10층 STORY — 발표용 소개(10층 프로필 전용). 3층 STORY 와 별개 화면이며 3층 기록·수치를 쓰지 않습니다.
 * 장면: 정상 → 단일 장애 → 자동 우회 → 연속 장애(두 번째 우회) → 복구(재시작) → 경로 없음 → 본 실험 결과.
 * 장면의 경로·시각·장애 노드는 10층 본 실험 저장 기록(public/replay-10f, 블록 0 셀)의 이벤트에서만 찾습니다.
 * 결과 장면의 수치는 10층 본 실험 분석 JSON(domain/tenFloorStudy) 값 그대로입니다.
 */
type Cases = Record<string, ReplayCase>;
const first = (c: ReplayCase, f: (e: ReplayEvent) => boolean, after = -Infinity) => c.events.find((e) => e.offset_ms > after && f(e));
const routeBefore = (c: ReplayCase, at: ReplayEvent) => {
  const i = c.events.indexOf(at);
  for (let j = i - 1; j >= 0; j--) if (c.events[j].message_id === at.message_id && c.events[j].route && c.events[j].event === 'route_selected') return c.events[j].route!;
  return null;
};
const sec = (v: number) => `${(v / 1000).toFixed(2)}초`;

interface Scene {
  key: string;
  kicker: string;
  title: string;
  body: string[];
  caseId: string;
  t: number;
  route: string[] | null;
  previous?: string[] | null;
  tone: 'ok' | 'fail' | 'info';
}

function scenes(cases: Cases): Scene[] {
  const out: Scene[] = [];
  const acks = (c: ReplayCase) => `${c.messages.filter((m) => m.result?.ack).length}/${c.messages.length}`;
  const n = cases['basic-t011'];
  if (n) {
    const r = first(n, (e) => e.event === 'route_selected');
    const end = [...n.events].reverse().find((e) => e.event === 'delivery_result');
    if (r && end) out.push({ key: 'normal', kicker: '01 · 정상', title: '장애가 없으면 동쪽 사다리로 곧장 전달된다', caseId: n.cell.cell, t: end.offset_ms, route: r.route ?? null, tone: 'ok',
      body: [`N1 → N20, 11개 노드 · ACK ${acks(n)}`, `첫 메시지 ACK ${n.messages[0]?.result?.client_elapsed_ms?.toFixed(1) ?? '—'} ms (기록값)`] });
  }
  const s = cases['basic-t006'];
  if (s) {
    const f = first(s, (e) => e.event === 'fault_confirmed');
    const rc = first(s, (e) => e.event === 'route_changed');
    if (f && rc) out.push({ key: 'single', kicker: '02 · 단일 장애 → 자동 우회', title: `5층 ${f.node} 가 멈추자 서쪽으로 돌아간다`, caseId: s.cell.cell, t: rc.offset_ms + 1, route: rc.route ?? null, previous: routeBefore(s, rc), tone: 'ok',
      body: [`${f.node} 장애 확인 ${sec(f.offset_ms)} · 첫 시도 연결 실패 후 경로 변경 ${sec(rc.offset_ms)}`, `제외 링크 ${(rc.excluded_links ?? []).map((l) => l.join('–')).join(', ') || '없음'} · ACK ${acks(s)}`] });
  }
  const q = cases['basic-t013'];
  if (q) {
    const faults = q.events.filter((e) => e.event === 'fault_confirmed');
    const f2 = faults[1];
    const after = f2 ? first(q, (e) => e.event === 'route_selected', f2.offset_ms) : undefined;
    const rc = first(q, (e) => e.event === 'route_changed');
    if (f2 && after && rc) out.push({ key: 'sequential', kicker: '03 · 연속 장애 → 두 번째 우회', title: `${faults.map((x) => x.node).join(' → ')} 가 차례로 멈춰도 다른 길을 찾는다`, caseId: q.cell.cell, t: after.offset_ms + 1, route: after.route ?? null, previous: rc.route ?? null, tone: 'ok',
      body: [`첫 우회 ${rc.route?.join('→')}`, `${f2.node} 장애 확인 ${sec(f2.offset_ms)} 뒤 메시지 경로 ${after.route?.join('→')} · ACK ${acks(q)}`] });
  }
  const r = cases['basic-t003'];
  if (r) {
    const started = first(r, (e) => e.event === 'node_started');
    const back = started ? first(r, (e) => e.event === 'route_selected', started.offset_ms) : undefined;
    if (started && back) out.push({ key: 'recover', kicker: '04 · 복구(재시작)', title: `${started.node} 가 다시 살아나면 원래 경로로 돌아온다`, caseId: r.cell.cell, t: back.offset_ms + 1, route: back.route ?? null, tone: 'ok',
      body: [`${started.node} 재시작 ${sec(started.offset_ms)} · 이웃 노드의 복구 확인 뒤`, `세 번째 메시지 경로 ${back.route?.join('→')} · ACK ${acks(r)}`] });
  }
  const z = cases['basic-t005'];
  if (z) {
    const faults = z.events.filter((e) => e.event === 'fault_confirmed').map((e) => e.node);
    const end = [...z.events].reverse().find((e) => e.event === 'delivery_result');
    if (end) out.push({ key: 'noroute', kicker: '05 · 경로 없음', title: `5층 ${faults.join('+')} 가 모두 멈추면 위·아래가 끊긴다`, caseId: z.cell.cell, t: end.offset_ms, route: null, tone: 'fail',
      body: [`ACK ${acks(z)} · 오류 ${[...new Set(z.messages.map((m) => m.result?.error ?? '기록 없음'))].join(', ')}`, '우회할 경로가 없으면 EXIT-LINK 도 전달하지 못합니다(설계상 한계).'] });
  }
  return out;
}

const TONE = { ok: '#3FB27F', fail: '#E5484D', info: '#7CC8FF' } as const;
const NAV_LABEL: Record<string, string> = { normal: '정상', single: '단일 장애', sequential: '연속 장애', recover: '복구', noroute: '경로 없음' };

/**
 * 장면 시점의 노드 상태(저장 기록). 장애 확인(fault_confirmed) 뒤 같은 노드의 재시작(node_started)이 기록된 경우,
 * STORY 도식에서는 '장애' 대신 '재시작' 으로 표시합니다(기록 이벤트만 사용 · REPLAY 엔진 규칙은 바꾸지 않음).
 */
const restartedAt = (c: ReplayCase, t: number) => {
  const last = new Map<string, { fault: number; start: number }>();
  for (const e of c.events) {
    if (e.offset_ms > t || !e.node) continue;
    const v = last.get(e.node) ?? { fault: -1, start: -1 };
    if (e.event === 'fault_confirmed') v.fault = e.offset_ms;
    if (e.event === 'node_started') v.start = e.offset_ms;
    last.set(e.node, v);
  }
  return new Set([...last].filter(([, v]) => v.fault >= 0 && v.start > v.fault).map(([k]) => k));
};
const statusOf = (c: ReplayCase, t: number): Record<string, NodeStatus> => {
  const back = restartedAt(c, t);
  return Object.fromEntries(nodeViewsAt(c, t).map((v) => [v.id, (back.has(v.id) ? 'recovering' : v.status) as NodeStatus]));
};

export default function TenFloorStory() {
  const [cases, setCases] = useState<Cases | null>(null);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    const ctl = new AbortController();
    loadManifest(ctl.signal)
      .then((m) => Promise.all(m.cases.map((e) => loadReplayCase(e, ctl.signal))))
      .then((list) => setCases(Object.fromEntries(list.map((c) => [c.cell.cell, c]))))
      .catch((e: unknown) => { if (!ctl.signal.aborted) setProblem(String(e)); });
    return () => ctl.abort();
  }, []);
  const list = cases ? scenes(cases) : [];
  const any = cases ? Object.values(cases)[0] : undefined;
  const floorOf = (loc: string) => Number(/^F(\d+)_/.exec(loc)?.[1] ?? 1);

  const nav = [...list.map((sc) => ({ key: sc.key, label: NAV_LABEL[sc.key] ?? sc.kicker })), { key: 'results', label: '결과' }];
  const go = (key: string) => document.getElementById(`story-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });

  return (
    <div className="panel-scroll h-full" data-testid="tf-story">
      <div className="mx-auto max-w-[1280px] space-y-5 px-4 pb-16 pt-8 md:px-8">
        <header>
          <div className="eyebrow">EXIT-LINK · STORY · 10층</div>
          <h1 className="mt-3 text-[clamp(30px,3.6vw,52px)] font-extralight leading-[1.05] tracking-[-0.035em] text-ink">
            <span className="text-sheen font-light">10층, 20개 노드</span>에서도 길을 찾는다
          </h1>
          <p className="mt-3 max-w-[90ch] text-[14px] leading-relaxed text-ink-2">
            가상 10층 건물의 통신 노드 {any?.topology?.nodes.length ?? '—'}개 · 링크 {any?.topology?.edges.length ?? '—'}개가 실제 TCP 로 주고받은 10층 본 실험 기록을 따라갑니다.
            장면마다 사전등록 본 실험의 첫 블록(블록 0) 기록을 쓰며, 경로·시각·장애 노드는 모두 기록 이벤트에서 읽었습니다.
          </p>
          {problem && <div role="alert" className="mt-4 rounded-xl border border-[#E9954A]/40 bg-[#E9954A]/[0.06] px-4 py-3 text-[13px] text-[#F6C79A]">저장된 10층 기록을 불러오지 못했습니다: {problem}</div>}
        </header>

        {/* 장면 흐름: 정상 → 단일 장애 → 연속 장애 → 복구 → 경로 없음 → 결과 */}
        <nav aria-label="장면 순서" className="sticky top-0 z-20 -mx-1 rounded-2xl border border-white/[0.07] bg-[#0A0F17]/90 px-2 py-2 backdrop-blur" data-testid="tf-story-nav">
          <ol className="flex flex-wrap items-center gap-1">
            {nav.map((n, i) => (
              <li key={n.key} className="flex items-center gap-1">
                <button type="button" onClick={() => go(n.key)} className="lift inline-flex h-8 items-center gap-1.5 rounded-full border border-white/[0.09] bg-white/[0.03] px-3 text-[12.5px] text-ink-2 hover:border-white/25 hover:text-ink" data-testid={`tf-story-nav-${n.key}`}>
                  <span className="font-mono text-[11px] text-ink-3">{String(i + 1).padStart(2, '0')}</span>{n.label}
                </button>
                {i < nav.length - 1 && <span aria-hidden className="text-ink-3">→</span>}
              </li>
            ))}
          </ol>
        </nav>

        {!cases && !problem && <div className="glass h-[420px] animate-pulse rounded-[24px]" />}
        {cases && list.map((sc) => {
          const c = cases[sc.caseId];
          const st = statusOf(c, sc.t);
          const byId = (a: string, b: string) => Number(a.slice(1)) - Number(b.slice(1));
          const faults = Object.entries(st).filter(([, v]) => v === 'fail').map(([k]) => k).sort(byId);
          const restarted = Object.entries(st).filter(([, v]) => v === 'recovering').map(([k]) => k).sort(byId);
          return (
            <section key={sc.key} id={`story-${sc.key}`} className="glass scroll-mt-16 grid items-center gap-5 rounded-[22px] p-5 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.3fr)]" data-testid={`tf-story-${sc.key}`}>
              <div className="min-w-0">
                <div className="font-mono text-[12px] tracking-[0.14em] text-ink-3">{sc.kicker}</div>
                <h2 className="mt-2 text-[clamp(21px,2vw,28px)] font-light leading-tight tracking-[-0.02em] text-ink">{sc.title}</h2>
                <ul className="mt-3 space-y-1 text-[14px] leading-relaxed text-ink-2 [overflow-wrap:anywhere]">
                  {sc.body.map((b) => <li key={b}>{b}</li>)}
                </ul>
                {sc.route && <div className="mt-2 break-words font-mono text-[13px] leading-relaxed text-[#BFE4FF]">{sc.route.join(' → ')}</div>}
                <div className="mt-3 flex flex-wrap gap-2 text-[12px] text-ink-3">
                  <span className="rounded-full border border-white/12 px-2.5 py-0.5">기록 {c.cell.cell} · {c.cell.method === 'exit_link' ? 'EXIT-LINK' : 'Fixed+Retry'}</span>
                  <Link to={`/twin?mode=cinematic&case=${c.cell.cell}`} className="inline-flex items-center gap-1 rounded-full border border-white/12 px-2.5 py-0.5 text-ink-2 hover:text-ink"><Clapperboard size={12} /> CINEMATIC</Link>
                  <Link to={`/replay?case=${c.cell.cell}`} className="inline-flex items-center gap-1 rounded-full border border-white/12 px-2.5 py-0.5 text-ink-2 hover:text-ink">REPLAY <ArrowUpRight size={11} /></Link>
                </div>
              </div>
              <div className="min-w-0 rounded-2xl border border-white/[0.07] bg-[#0B111A]/70 p-3">
                <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[12px]" data-testid={`tf-story-${sc.key}-legend`}>
                  {faults.length > 0 && <span className="rounded-full border border-[#E5484D]/50 bg-[#E5484D]/[0.1] px-2 py-0.5 text-[#FF9EA1]">장애 {faults.join(' · ')}</span>}
                  {restarted.length > 0 && <span className="rounded-full border border-[#7CC8FF]/50 bg-[#7CC8FF]/[0.08] px-2 py-0.5 text-[#BFE4FF]">재시작 {restarted.join(' · ')}</span>}
                  {sc.route ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5" style={{ borderColor: `${TONE[sc.tone]}66`, color: TONE[sc.tone] }}>
                      <span className="h-[3px] w-4 rounded" style={{ background: TONE[sc.tone] }} />{sc.previous ? '우회 경로' : '전송 경로'}
                    </span>
                  ) : (
                    <span className="rounded-full border border-[#E5484D]/50 px-2 py-0.5 text-[#FF9EA1]">전송 경로 없음</span>
                  )}
                  {sc.previous && <span className="inline-flex items-center gap-1.5 rounded-full border border-[#E08A3C]/50 px-2 py-0.5 text-[#F2B47A]"><span className="h-0 w-4 border-t-2 border-dashed border-[#E08A3C]" />이전 경로</span>}
                  <span className="ml-auto font-mono text-[11.5px] text-ink-3">기록 {sc.t.toFixed(0)} ms 시점</span>
                </div>
                {(() => {
                  const props = {
                    nodes: c.topology?.nodes.map((n) => ({ id: n.id, location_id: n.location_id ?? '' })) ?? [],
                    edges: c.topology?.edges ?? [],
                    floorOf, status: st, route: sc.route, previous: sc.previous, routeTone: sc.tone,
                    title: `${sc.kicker} — ${c.cell.cell} 기록 ${sc.t.toFixed(0)} ms 시점`,
                  };
                  // 넓은 화면은 가로 도식(글 옆에 크게), 휴대폰 폭은 세로 도식
                  return (
                    <>
                      <LadderMap {...props} horizontal markFaults className="hidden h-auto w-full sm:block" />
                      <LadderMap {...props} height={380} className="mx-auto block h-auto w-full max-w-[260px] sm:hidden" />
                    </>
                  );
                })()}
                <div className="px-1 text-[11.5px] text-ink-3">빨강: 장애 확인 · 주황: 이웃이 의심·장애로 판정 · 재시작 노드는 위 ‘재시작’ 표시 · 회색: 기록 없음</div>
              </div>
            </section>
          );
        })}

        <section id="story-results" className="glass scroll-mt-16 space-y-4 rounded-[22px] p-5" data-testid="tf-story-results">
          <div className="font-mono text-[12px] tracking-[0.14em] text-ink-3">06 · 사전등록 본 실험 결과</div>
          <h2 className="text-[clamp(21px,2vw,28px)] font-light leading-tight tracking-[-0.02em] text-ink">조건마다 20블록, 1,200개 메시지</h2>
          {!tenFloorValid ? (
            <p className="text-[13px] text-[#F6C79A]">10층 분석 파일 검증에 실패해 수치를 표시하지 않습니다.</p>
          ) : (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              {TF_STRATA.map((st) => {
                const r = tenFloor.basic_analysis.strata[st.scope].endpoints.primary.methods;
                return (
                  <div key={st.scope} className="glass rounded-2xl px-4 py-3">
                    <div className="text-[12px] text-ink-3">{st.label}</div>
                    <div className="mt-2 flex flex-wrap items-baseline justify-between gap-x-2 font-mono text-[13px]">
                      <span style={{ color: TF_METHOD.fixed_retry.color }}>F+R {pct(r.fixed_retry.rate, 1)}</span>
                      <span style={{ color: TF_METHOD.exit_link.color }}>EXIT {pct(r.exit_link.rate, 1)}</span>
                    </div>
                    <div className="mt-1 text-[11px] text-ink-3">{r.fixed_retry.successes}/{r.fixed_retry.messages} · {r.exit_link.successes}/{r.exit_link.messages}</div>
                  </div>
                );
              })}
            </div>
          )}
          <p className="max-w-[80ch] text-[13px] leading-relaxed text-ink-3">
            1차 지표(6초 안 목적지 도착) · 기본 비교 320셀. 재시도 간격을 0.5초로 같게 한 재시작 보완 비교(80셀)에서는 두 방식 모두 100%였습니다. 장애 대상이 Fixed+Retry 고정 경로 위에 있는 조건이므로 조건별로만 해석합니다.
          </p>
          <TenFloorRobustNotice testId="tf-story-robust-notice" />
          <Link to="/analytics" className="story-btn lift inline-flex items-center gap-2 rounded-full border border-ice/30 bg-ice/[0.07] px-4 py-2 text-[13px] text-ice hover:text-ink"><BarChart3 size={14} /> 10층 본 실험 자세히 <ArrowUpRight size={14} /></Link>
        </section>
      </div>
    </div>
  );
}
