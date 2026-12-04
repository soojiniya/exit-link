import { useState } from 'react';
import { Play } from 'lucide-react';
import { actions, type ActionResult } from '@/api/actions';
import { useApp } from '@/store/store';
import { useActiveScenario, useNetworkDerived } from '@/store/selectors';
import type { Delivery } from '@/store/types';
import { Button, SectionLabel, SourceBadge, cx } from '../primitives';
import { FeedbackLine, needToken, useAction } from './useAction';
import { LadderMap } from '../tenfloor/LadderMap';

/**
 * 10층 시연 순서(실제 API·실제 TCP 노드): 정상 → 단일 장애(N10) → 자동 우회 → 연속 장애(N12) → 복구 → 경로 없음(N9+N10).
 * 각 단계 버튼은 api/actions.ts 의 실제 요청만 보냅니다(실험 시작·노드 종료·노드 복구·안내 전송).
 * 화면의 경로·ACK·시도 수는 이 요청들의 응답(transport_result.attempts)에서만 읽습니다. 미리 정한 결과를 표시하지 않습니다.
 * 저장된 10층 본 실험 기록과는 별개인 '실시간 시연'입니다(REPLAY·Analytics 는 본 실험 기록만 사용).
 */
type StepKey = 'normal' | 'single' | 'sequential' | 'recover' | 'noroute' | 'cleanup';
interface Step { key: StepKey; title: string; detail: string; fail?: string[]; recover?: string[]; send: boolean }

const SRC = 'N1';
const DST = 'N20';
/** 장애 주입·복구 요청 뒤 안내를 보내기 전 대기(ms) — Heartbeat 판정 시간을 두기 위한 시연 순서이며 결과를 바꾸지 않습니다. */
const SETTLE_MS = 1200;
const RECOVER_SETTLE_MS = 2500;

const STEPS: Step[] = [
  { key: 'normal', title: '1 · 정상 전송', detail: `장애 없이 ${SRC} → ${DST} 안내 전송`, send: true },
  { key: 'single', title: '2 · 단일 장애 → 자동 우회', detail: `N10 프로세스 종료 후 ${SRC} → ${DST} 전송`, fail: ['N10'], send: true },
  { key: 'sequential', title: '3 · 연속 장애 → 두 번째 우회', detail: `N12도 종료 후 ${SRC} → ${DST} 전송`, fail: ['N12'], send: true },
  { key: 'recover', title: '4 · 복구', detail: 'N10·N12 재시작 후 전송', recover: ['N10', 'N12'], send: true },
  { key: 'noroute', title: '5 · 경로 없음', detail: `N9+N10 종료 후 전송(5층 서·동 노드가 모두 없으면 위·아래가 끊김)`, fail: ['N9', 'N10'], send: true },
  { key: 'cleanup', title: '6 · 원상복구', detail: 'N9·N10 재시작(시연 전 상태로)', recover: ['N9', 'N10'], send: false },
];

const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms));
const routeOf = (d: Delivery | null | undefined) => d?.transport_result?.attempts.at(-1)?.route ?? null;
/** 경로가 없을 때 응답에 기록된 실패 사유(오류 코드·상세)만 표시합니다. */
const failureOf = (d: Delivery) => d.transport_result?.error ? `${d.transport_result.error.code}${d.transport_result.error.detail ? ` · ${d.transport_result.error.detail}` : ''}` : d.transport_error ?? '경로·오류 기록 없음';

export function TenFloorDemo() {
  const hasToken = useApp((s) => s.hasToken);
  const building = useApp((s) => s.building);
  const { network, experiment, nodes } = useNetworkDerived();
  const scenario = useActiveScenario();
  const a = useAction();
  const [results, setResults] = useState<Partial<Record<StepKey, Delivery | { error: string }>>>({});
  const [selected, setSelected] = useState<StepKey | null>(null);
  const running = experiment?.status === 'running';
  const start = scenario?.plans[0]?.start_location;
  const reason =
    needToken(hasToken) ??
    (!experiment?.enabled ? '서버에서 실험 제어가 비활성화되어 있습니다' : !running ? '먼저 실험을 시작하세요(20개 노드)' : !scenario || !start ? '활성 시나리오가 없습니다(시나리오 생성 후 진행)' : undefined);

  const floorOf = (loc: string) => building?.building.nodes.find((n) => n.id === loc)?.floor;
  const status = Object.fromEntries(nodes.map((n) => [n.id, n.status]));

  const runStep = async (step: Step): Promise<ActionResult<Delivery | null>> => {
    for (const id of step.fail ?? []) {
      const r = await actions.failNode(id);
      if (!r.ok && r.code !== 'node_state_conflict') return r as ActionResult<Delivery | null>;
    }
    for (const id of step.recover ?? []) {
      const r = await actions.recoverNode(id);
      if (!r.ok && r.code !== 'node_state_conflict') return r as ActionResult<Delivery | null>;
    }
    if (step.fail?.length) await sleep(SETTLE_MS);
    if (step.recover?.length) await sleep(RECOVER_SETTLE_MS);
    if (!step.send) return { ok: true, data: null };
    const sc = useApp.getState().scenarios[scenario!.state.scenario_id] ?? scenario!;
    const r = await actions.sendGuidance(sc.state.scenario_id, {
      start_location: start!, source_node: SRC, destination_node: DST, expected_revision: sc.state.revision, ttl: 48, max_retries: 3, timeout_seconds: 10,
    });
    return r;
  };

  const exec = (step: Step) =>
    a.exec(step.key, () => runStep(step), (d) => {
      setSelected(step.key);
      if (!d) return `${step.title} 완료`;
      setResults((x) => ({ ...x, [step.key]: d }));
      const route = routeOf(d);
      return {
        bad: !d.ack_received,
        text: `${d.ack_received ? 'ACK 수신' : 'ACK 없음'} · 시도 ${d.transport_result?.attempts.length ?? 0}회 · ${route ? route.join('→') : failureOf(d)}`,
      };
    });

  const shown = selected ? results[selected] : undefined;
  const shownDelivery = shown && 'message_id' in shown ? shown : null;
  const attempts = shownDelivery?.transport_result?.attempts ?? [];

  return (
    <section data-testid="ten-floor-demo">
      <SectionLabel right={<SourceBadge origin="LIVE" />}>10층 시연 순서 (실제 API · 실제 TCP)</SectionLabel>
      <p className="mb-3 text-2xs leading-relaxed text-ink-3">
        버튼마다 실제 제어 요청을 보내고, 경로·ACK 는 응답의 시도 기록(transport_result.attempts)만 표시합니다. TTL 48 · 최대 재시도 3 · 장애·복구 요청 후 Heartbeat 판정을 위해 {SETTLE_MS / 1000}–{RECOVER_SETTLE_MS / 1000}초 기다린 뒤 전송합니다.
        이 화면은 실시간 시연이며, 10층 본 실험 결과(Analytics·REPLAY)와 섞지 않습니다.
      </p>
      <div className="grid gap-4 md:grid-cols-[1fr_200px]">
        <ol className="space-y-1.5">
          {STEPS.map((s) => {
            const r = results[s.key];
            const d = r && 'message_id' in r ? r : null;
            return (
              <li key={s.key} data-testid={`demo-step-${s.key}`} className={cx('flex items-center justify-between gap-2 rounded-xl border px-3 py-2', selected === s.key ? 'border-action/40 bg-action/[0.06]' : 'border-white/[0.07] bg-white/[0.02]')}>
                <button className="min-w-0 text-left" onClick={() => setSelected(s.key)} disabled={!r}>
                  <div className="text-[12.5px] text-ink">{s.title}</div>
                  <div className="text-2xs text-ink-3">{s.detail}</div>
                  {d && (
                    <div className={cx('mt-0.5 font-mono text-[10.5px]', d.ack_received ? 'text-[#73C9A0]' : 'text-[#F2878A]')} data-testid={`demo-result-${s.key}`}>
                      {d.ack_received ? 'ACK' : 'ACK 없음'} · {routeOf(d)?.join('→') ?? failureOf(d)}
                    </div>
                  )}
                </button>
                <Button variant={s.key === 'normal' ? 'primary' : 'outline'} disabled={!!reason || !!a.busy} title={reason} onClick={() => exec(s)}>
                  <Play size={12} /> {a.busy === s.key ? '진행 중…' : '실행'}
                </Button>
              </li>
            );
          })}
        </ol>
        <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] p-2">
          {network ? (
            <LadderMap
              nodes={network.topology.nodes}
              edges={network.topology.edges}
              floorOf={floorOf}
              status={status}
              route={routeOf(shownDelivery)}
              routeTone={shownDelivery ? (shownDelivery.ack_received ? 'ok' : 'fail') : 'info'}
              previous={attempts.length > 1 ? attempts[0].route : null}
              height={380}
              className="h-auto w-full"
              title="10층 통신망 — 선택한 단계의 실제 전송 경로"
              testId="demo-ladder"
            />
          ) : (
            <div className="p-3 text-2xs text-ink-3">10층 API 토폴로지를 아직 받지 못했습니다.</div>
          )}
          <div className="mt-1 px-1 text-[10px] leading-snug text-ink-3">
            실선: 마지막 시도 경로 · 주황 점선: 첫 시도 경로(재시도한 경우) · 노드 색: 실제 TCP 관측 상태
          </div>
        </div>
      </div>
      {reason && <p className="mt-2 text-2xs text-ink-3" data-testid="demo-disabled-reason">실행 불가: {reason}</p>}
      <FeedbackLine msg={a.msg} />
    </section>
  );
}
