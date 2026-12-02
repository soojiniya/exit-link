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
  /** 가로 배치(층이 왼쪽 1F → 오른쪽 10F, 위 줄 서쪽 · 아래 줄 동쪽). STORY 처럼 글 옆에 넓게 둘 때 */
  horizontal?: boolean;
  /** 장애(fail) 노드에 빨간 테두리와 '장애' 표시 */
  markFaults?: boolean;
}

const TONE = { ok: '#3FB27F', fail: '#E5484D', info: '#7CC8FF' } as const;
const pairOf = (e: LadderProps['edges'][number]): [string, string] =>
  Array.isArray(e) ? [e[0] as string, e[1] as string] : [(e as { source: string }).source, (e as { target: string }).target];
const legKey = (a: string, b: string) => (a < b ? `${a}|${b}` : `${b}|${a}`);
const legsOf = (route?: string[] | null) => new Set((route ?? []).slice(1).map((n, i) => legKey(route![i], n)));

export function LadderMap({ nodes, edges, floorOf, status = {}, route, routeTone = 'info', previous, height = 420, className, title, testId, horizontal = false, markFaults = false }: LadderProps) {
  if (horizontal) return <HorizontalLadder {...{ nodes, edges, floorOf, status, route, routeTone, previous, className, title, testId, markFaults }} />;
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

/** 가로 사다리(10층 STORY): 노드 위치·링크·상태 규칙은 세로 도식과 같고 좌표만 다릅니다. */
function HorizontalLadder({ nodes, edges, floorOf, status = {}, route, routeTone = 'info', previous, className, title, testId, markFaults }: LadderProps) {
  const floors = [...new Set(nodes.map((n) => floorOf(n.location_id)).filter((f): f is number => typeof f === 'number'))].sort((a, b) => a - b);
  const low = floors[0] ?? 1;
  const W = 720;
  const H = 196;
  const padX = 46;
  const colW = (W - padX * 2) / Math.max(1, floors.length - 1);
  const yW = 62;
  const yE = 142;
  const xOf = (loc: string) => padX + ((floorOf(loc) ?? low) - low) * colW;
  const yOf = (loc: string) => (loc.endsWith('_W') ? yW : yE);
  const pos = new Map(nodes.map((n) => [n.id, { x: xOf(n.location_id), y: yOf(n.location_id) }]));
  const onRoute = legsOf(route);
  const onPrev = legsOf(previous);
  const routeNodes = new Set(route ?? []);
  const tone = TONE[routeTone];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className={className} role="img" aria-label={title ?? '10층 통신망 도식'} data-testid={testId}>
      <text x={6} y={yW + 4} className="fill-[#6B727C]" fontSize={11}>서쪽</text>
      <text x={6} y={yE + 4} className="fill-[#6B727C]" fontSize={11}>동쪽</text>
      {floors.map((f) => (
        <text key={f} x={padX + (f - low) * colW} y={H - 6} textAnchor="middle" className="fill-[#8D98AB] font-mono" fontSize={12}>{f}F</text>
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
          <g key={k}>
            {active && <line x1={pa.x} y1={pa.y} x2={pb.x} y2={pb.y} stroke={tone} strokeWidth={11} opacity={0.18} strokeLinecap="round" />}
            <line
              x1={pa.x}
              y1={pa.y}
              x2={pb.x}
              y2={pb.y}
              stroke={active ? tone : prev ? '#E08A3C' : dead ? '#E5484D' : 'rgba(255,255,255,0.2)'}
              strokeWidth={active ? 4.5 : prev ? 2.6 : 1.6}
              strokeDasharray={prev || (dead && !active) ? '6 5' : undefined}
              strokeLinecap="round"
              opacity={dead && !active ? 0.7 : 1}
              data-link={k}
              data-active={active || undefined}
            />
          </g>
        );
      })}
      {nodes.map((n) => {
        const p = pos.get(n.id)!;
        const s = status[n.id];
        const c = s === 'recovering' ? '#7CC8FF' : s ? STATUS_COLOR[s] : '#565C64'; // 가로 도식: 재시작 기록은 파랑(정보)
        const on = routeNodes.has(n.id);
        const fault = markFaults && s === 'fail';
        const west = n.location_id.endsWith('_W');
        return (
          <g key={n.id} data-node={n.id} data-status={s ?? 'none'} data-fault={fault || undefined}>
            {fault && <circle cx={p.x} cy={p.y} r={17} fill="#E5484D" opacity={0.16} stroke="#E5484D" strokeWidth={1.6} />}
            <circle cx={p.x} cy={p.y} r={on ? 11 : 9} fill="#0E141D" stroke={fault ? '#E5484D' : on ? tone : c} strokeWidth={on || fault ? 2.8 : 1.8} />
            <circle cx={p.x} cy={p.y} r={3.8} fill={c} />
            <text x={p.x} y={west ? p.y - 20 : p.y + 27} textAnchor="middle" className={fault ? 'fill-[#FF9EA1] font-mono' : 'fill-[#C9D1DC] font-mono'} fontSize={12} fontWeight={fault || on ? 600 : 400}>
              {fault ? `${n.id} 장애` : n.id}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
