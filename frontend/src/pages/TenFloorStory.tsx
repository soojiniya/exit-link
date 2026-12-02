import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, BarChart3, Clapperboard } from 'lucide-react';
import { loadManifest, loadReplayCase, nodeViewsAt, type ReplayCase, type ReplayEvent } from '@/domain/replayEngine';
import { LadderMap } from '@/ui/tenfloor/LadderMap';
import { TF_METHOD, TF_STRATA, tenFloor, tenFloorValid } from '@/domain/tenFloorStudy';
import { pct } from '@/domain/study';
import { cx } from '@/ui/primitives';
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

const statusOf = (c: ReplayCase, t: number): Record<string, NodeStatus> =>
  Object.fromEntries(nodeViewsAt(c, t).map((v) => [v.id, v.status as NodeStatus]));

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

  return (
    <div className="panel-scroll h-full" data-testid="tf-story">
      <div className="mx-auto max-w-[1200px] space-y-16 px-6 pb-24 pt-12 md:px-10">
        <header>
          <div className="eyebrow">EXIT-LINK · STORY · 10층</div>
          <h1 className="mt-5 text-[clamp(36px,4.6vw,68px)] font-extralight leading-[1] tracking-[-0.04em] text-ink">
            <span className="text-sheen font-light">10층, 20개 노드</span>에서도 길을 찾는다
          </h1>
          <p className="mt-5 max-w-[70ch] text-[15px] leading-relaxed text-ink-2">
            가상 10층 건물의 통신 노드 {any?.topology?.nodes.length ?? '—'}개 · 링크 {any?.topology?.edges.length ?? '—'}개가 실제 TCP 로 주고받은 10층 본 실험 기록을 따라갑니다.
            장면마다 사전등록 본 실험의 첫 블록(블록 0) 기록을 쓰며, 경로·시각·장애 노드는 모두 기록 이벤트에서 읽었습니다.
          </p>
          {problem && <div role="alert" className="mt-4 rounded-xl border border-[#E9954A]/40 bg-[#E9954A]/[0.06] px-4 py-3 text-[13px] text-[#F6C79A]">저장된 10층 기록을 불러오지 못했습니다: {problem}</div>}
        </header>

        {!cases && !problem && <div className="glass h-[420px] animate-pulse rounded-[24px]" />}
        {cases && list.map((sc, i) => {
          const c = cases[sc.caseId];
          return (
            <section key={sc.key} className={cx('grid items-center gap-8 md:grid-cols-[1fr_260px]', i % 2 === 1 && 'md:grid-cols-[260px_1fr]')} data-testid={`tf-story-${sc.key}`}>
              <div className={cx(i % 2 === 1 && 'md:order-2')}>
                <div className="font-mono text-[12px] tracking-[0.14em] text-ink-3">{sc.kicker}</div>
                <h2 className="mt-3 text-[clamp(24px,2.6vw,36px)] font-light leading-tight tracking-[-0.02em] text-ink">{sc.title}</h2>
                <ul className="mt-4 space-y-1.5 text-[14px] leading-relaxed text-ink-2">
                  {sc.body.map((b) => <li key={b}>{b}</li>)}
                  {sc.route && <li className="font-mono text-[12.5px] text-[#BFE4FF]">{sc.route.join(' → ')}</li>}
                </ul>
                <div className="mt-4 flex flex-wrap gap-2 text-[12px] text-ink-3">
                  <span className="rounded-full border border-white/12 px-2.5 py-0.5">기록 {c.cell.cell} · {c.cell.method === 'exit_link' ? 'EXIT-LINK' : 'Fixed+Retry'}</span>
                  <Link to={`/twin?mode=cinematic&case=${c.cell.cell}`} className="inline-flex items-center gap-1 rounded-full border border-white/12 px-2.5 py-0.5 text-ink-2 hover:text-ink"><Clapperboard size={12} /> CINEMATIC</Link>
                  <Link to={`/replay?case=${c.cell.cell}`} className="inline-flex items-center gap-1 rounded-full border border-white/12 px-2.5 py-0.5 text-ink-2 hover:text-ink">REPLAY <ArrowUpRight size={11} /></Link>
                </div>
              </div>
              <div className={cx('glass rounded-[22px] p-3', i % 2 === 1 && 'md:order-1')}>
                <LadderMap
                  nodes={c.topology?.nodes.map((n) => ({ id: n.id, location_id: n.location_id ?? '' })) ?? []}
                  edges={c.topology?.edges ?? []}
                  floorOf={floorOf}
                  status={statusOf(c, sc.t)}
                  route={sc.route}
                  previous={sc.previous}
                  routeTone={sc.tone}
                  height={380}
                  className="h-auto w-full"
                  title={`${sc.kicker} — ${c.cell.cell} 기록 ${sc.t.toFixed(0)} ms 시점`}
                />
                <div className="px-1 text-[10.5px] text-ink-3">기록 {sc.t.toFixed(0)} ms 시점 · 빨강: 장애 확인 · 주황: 이웃이 의심·장애로 판정 · 회색: 기록 없음</div>
              </div>
            </section>
          );
        })}

        <section className="space-y-5" data-testid="tf-story-results">
          <div className="font-mono text-[12px] tracking-[0.14em] text-ink-3">06 · 사전등록 본 실험 결과</div>
          <h2 className="text-[clamp(24px,2.6vw,36px)] font-light leading-tight tracking-[-0.02em] text-ink">조건마다 20블록, 1,200개 메시지</h2>
          {!tenFloorValid ? (
            <p className="text-[13px] text-[#F6C79A]">10층 분석 파일 검증에 실패해 수치를 표시하지 않습니다.</p>
          ) : (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              {TF_STRATA.map((st) => {
                const r = tenFloor.basic_analysis.strata[st.scope].endpoints.primary.methods;
                return (
                  <div key={st.scope} className="glass rounded-2xl px-4 py-3">
                    <div className="text-[12px] text-ink-3">{st.label}</div>
                    <div className="mt-2 flex items-baseline justify-between font-mono text-[13px]">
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
          <Link to="/analytics" className="story-btn lift inline-flex items-center gap-2 rounded-full border border-ice/30 bg-ice/[0.07] px-4 py-2 text-[13px] text-ice hover:text-ink"><BarChart3 size={14} /> 10층 본 실험 자세히 <ArrowUpRight size={14} /></Link>
        </section>
      </div>
    </div>
  );
}
