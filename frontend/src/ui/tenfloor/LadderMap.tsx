import { STATUS_COLOR, type NodeStatus } from '@/domain/network';

/**
 * 10층 통신망(사다리형) 2D 도식: 층마다 서쪽·동쪽 복도 노드 2개, 같은 층 가로 링크와 서쪽·동쪽 수직 링크.
 * 노드 위치는 통신 노드의 location_id(층·서/동)로만 정하며, 링크는 토폴로지 edges 그대로 그립니다(새 링크를 만들지 않음).
 * 상태 색·경로는 호출하는 쪽이 실제 API 응답 또는 저장된 실험 기록에서 넘깁니다.
 */
export interface LadderNode { id: string; location_id: string }
export interface LadderProps {
  nodes: ReadonlyArray<LadderNode>;
  edges: ReadonlyArray<{ source: string; target: string } | readonly [string, string] | string[]>;
  floorOf: (locationId: string) => number | undefined;
  status?: Record<string, NodeStatus | undefined>;
  /** 강조할 경로(노드 ID 순서) */
  route?: string[] | null;
  routeTone?: 'ok' | 'fail' | 'info';
  /** 이전 경로(점선) */
  previous?: string[] | null;
  height?: number;
  className?: string;
  title?: string;
  testId?: string;
}

const TONE = { ok: '#3FB27F', fail: '#E5484D', info: '#7CC8FF' } as const;
const pairOf = (e: LadderProps['edges'][number]): [string, string] =>
  Array.isArray(e) ? [e[0] as string, e[1] as string] : [(e as { source: string }).source, (e as { target: string }).target];
const legKey = (a: string, b: string) => (a < b ? `${a}|${b}` : `${b}|${a}`);
const legsOf = (route?: string[] | null) => new Set((route ?? []).slice(1).map((n, i) => legKey(route![i], n)));

export function LadderMap({ nodes, edges, floorOf, status = {}, route, routeTone = 'info', previous, height = 420, className, title, testId }: LadderProps) {
  const floors = [...new Set(nodes.map((n) => floorOf(n.location_id)).filter((f): f is number => typeof f === 'number'))].sort((a, b) => a - b);
  const top = floors.at(-1) ?? 1;
  const W = 220;
  const padY = 22;
  const rowH = (height - padY * 2) / Math.max(1, floors.length - 1);
  const xOf = (loc: string) => (loc.endsWith('_W') ? 70 : 170);
  const yOf = (loc: string) => padY + (top - (floorOf(loc) ?? 1)) * rowH;
  const pos = new Map(nodes.map((n) => [n.id, { x: xOf(n.location_id), y: yOf(n.location_id) }]));
  const onRoute = legsOf(route);
  const onPrev = legsOf(previous);
  const routeNodes = new Set(route ?? []);
  const tone = TONE[routeTone];

  return (
    <svg viewBox={`0 0 ${W} ${height}`} className={className} role="img" aria-label={title ?? '10층 통신망 도식'} data-testid={testId}>
      {floors.map((f) => (
        <text key={f} x={14} y={padY + (top - f) * rowH + 4} className="fill-[#6B727C] font-mono" fontSize={10}>{f}F</text>
      ))}
      {edges.map((e) => {
        const [a, b] = pairOf(e);
        const pa = pos.get(a);
        const pb = pos.get(b);
        if (!pa || !pb) return null;
        const k = legKey(a, b);
        const active = onRoute.has(k);
        const prev = !active && onPrev.has(k);
        const dead = status[a] === 'fail' || status[b] === 'fail';
        return (
          <line
            key={k}
            x1={pa.x}
            y1={pa.y}
            x2={pb.x}
            y2={pb.y}
            stroke={active ? tone : prev ? '#E08A3C' : dead ? '#E5484D' : 'rgba(255,255,255,0.18)'}
            strokeWidth={active ? 3.2 : prev ? 2 : 1.4}
            strokeDasharray={prev || (dead && !active) ? '5 4' : undefined}
            opacity={dead && !active ? 0.6 : 1}
            data-link={k}
            data-active={active || undefined}
          />
        );
      })}
      {nodes.map((n) => {
        const p = pos.get(n.id)!;
        const s = status[n.id];
        const c = s ? STATUS_COLOR[s] : '#565C64';
        return (
          <g key={n.id} data-node={n.id} data-status={s ?? 'none'}>
            <circle cx={p.x} cy={p.y} r={routeNodes.has(n.id) ? 9.5 : 8} fill="#0E141D" stroke={routeNodes.has(n.id) ? tone : c} strokeWidth={routeNodes.has(n.id) ? 2.4 : 1.8} />
            <circle cx={p.x} cy={p.y} r={3.2} fill={c} />
            <text x={p.x + (n.location_id.endsWith('_W') ? -14 : 14)} y={p.y + 3.5} textAnchor={n.location_id.endsWith('_W') ? 'end' : 'start'} className="fill-[#C9D1DC] font-mono" fontSize={10}>
              {n.id}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
