import type { Place } from '@contracts';
import { layout10f } from './layout';

/**
 * (10층 REPLAY 전용) 건물 정의(GET /api/v1/building)를 받지 않은 상태에서 쓰는 위치 목록.
 * REPLAY 화면은 LIVE API 에 연결하지 않으므로, 배치 파일(building-layout-10f.json)의 위치 ID 에서
 * 층·종류·이름을 만듭니다. 위치 ID 규칙: F{층}_{W|E|SW|SE}, EXIT_{W|E}.
 * 결과가 src/exit_link/data/simulation/building_10f.json 과 42개 모두 같은지 verify:ten-floor 가 검사합니다.
 */
const SIDE: Record<string, [Place['kind'], string]> = {
  W: ['corridor', '서쪽 복도'],
  E: ['corridor', '동쪽 복도'],
  SW: ['stair', '서쪽 계단참'],
  SE: ['stair', '동쪽 계단참'],
};

export function tenFloorPlaceFromId(id: string): Place | null {
  const m = /^F(\d+)_(W|E|SW|SE)$/.exec(id);
  if (m) {
    const [kind, name] = SIDE[m[2]];
    return { id, floor: Number(m[1]), kind, label: `${m[1]}층 ${name}` };
  }
  const x = /^EXIT_(W|E)$/.exec(id);
  if (x) return { id, floor: 1, kind: 'exit', label: `1층 ${x[1] === 'W' ? '서쪽' : '동쪽'} 외부 비상구` };
  return null;
}

export function tenFloorReplayPlaces(): Map<string, Place> {
  const m = new Map<string, Place>();
  for (const id of Object.keys(layout10f.places)) {
    const p = tenFloorPlaceFromId(id);
    if (p) m.set(id, p);
  }
  return m;
}
