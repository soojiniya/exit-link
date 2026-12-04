import type { Place } from '@contracts';
import { STATUS_COLOR, type MessageFlow, type NodeState } from '@/domain/network';
import { timeOf } from '@/domain/format';
import { SourceBadge, cx } from '../primitives';

const STAGE: Record<string, [string, string]> = {
  routing: ['경로 계산', '#6B727C'],
  sending: ['전송 중', '#7CC8FF'],
  delivered: ['수신 확인', '#7CC8FF'],
  acked: ['ACK 수신', '#3FB27F'],
  failed: ['ACK 없음 · 전송 실패', '#E5484D'],
};

/**
 * (10층 전용) 오른쪽 패널 맨 위 요약: 메시지 경로 · ACK 결과 · 장애 위치를 큰 글씨로 먼저 보여 줍니다.
 * 값은 스토어의 관측값(최근 메시지 흐름·노드 상태)만 사용하며 새로 계산하거나 추정하지 않습니다.
 */
export function LiveSummary({ flow, nodes, places, onPickNode }: {
  flow: MessageFlow | null;
  nodes: NodeState[];
  places: Map<string, Place>;
  onPickNode?: (id: string) => void;
}) {
  const fail = nodes.filter((n) => n.status === 'fail');
  const warn = nodes.filter((n) => n.status === 'warn' || n.status === 'recovering');
  const [stageText, stageColor] = flow ? STAGE[flow.stage] ?? [flow.stage, '#6B727C'] : ['—', '#6B727C'];
  const where = (n: NodeState) => {
    const p = places.get(n.locationId);
    return p ? `${p.floor}F ${p.label}` : n.locationId;
  };
  return (
    <section className="glass-inset rounded-2xl p-4" aria-label="현재 상황 요약" data-testid="tf-live-summary">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-[13px] font-semibold text-ink">현재 상황</span>
        <SourceBadge origin="LIVE" />
      </div>

      <div className="text-[12px] text-ink-3">메시지 경로</div>
      {flow ? (
        <>
          <div className="mt-1 break-words font-mono text-[16px] font-semibold leading-snug text-action">{flow.route.join(' → ')}</div>
          {flow.previousRoute && (
            <div className="mt-1 break-words font-mono text-[12.5px] leading-snug text-[#F2878A] line-through decoration-fail/60">{flow.previousRoute.join(' → ')}</div>
          )}
        </>
      ) : (
        <div className="mt-1 text-[14px] text-ink-3">관측된 메시지 없음</div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="text-[12px] text-ink-3">ACK</span>
        <span className="rounded-md px-2 py-0.5 text-[14px] font-semibold" style={{ color: stageColor, background: `${stageColor}22` }} data-testid="tf-summary-ack">{stageText}</span>
        {flow && <span className="font-mono text-[12px] text-ink-3">시도 {flow.attempt}회차 · {timeOf(flow.updatedAt)}</span>}
      </div>

      <div className="mt-3 text-[12px] text-ink-3">장애 위치</div>
      <div className="mt-1 flex flex-wrap gap-1.5" data-testid="tf-summary-faults">
        {!fail.length && !warn.length && <span className="text-[14px] text-ink-2">장애·의심 노드 없음</span>}
        {[...fail, ...warn].map((n) => (
          <button
            key={n.id}
            type="button"
            onClick={() => onPickNode?.(n.id)}
            className={cx('rounded-lg border px-2.5 py-1 text-left text-[13.5px]', onPickNode && 'hover:brightness-125')}
            style={{ borderColor: `${STATUS_COLOR[n.status]}88`, background: `${STATUS_COLOR[n.status]}1c`, color: n.status === 'fail' ? '#FF9EA1' : '#F4BB87' }}
            title={n.reason}
          >
            <span className="font-mono font-semibold">{n.id}</span> · {n.status === 'fail' ? '장애' : '의심'} · {where(n)}
          </button>
        ))}
      </div>
    </section>
  );
}
