import { useMemo } from 'react';
import { Html, Line } from '@react-three/drei';
import { useThree } from '@react-three/fiber';
import type { Place } from '@contracts';
import { STATUS_COLOR, type NodeState } from '@/domain/network';
import { PLATE_D, PLATE_W } from '@/domain/layout';
import { useGeo } from './sceneContext';

/**
 * (10층 전용) 층 번호 표시와 장애 층 강조.
 * - 각 층 판의 왼쪽 모서리에 층 번호(10F~1F)를 붙여 전체 보기에서 층을 바로 읽을 수 있게 합니다.
 * - 장애(fail) 노드가 있는 층은 붉은 테두리와 "5F · 장애 N10" 표시, 의심·복구 중이면 주황으로 강조합니다.
 * - 카메라는 움직이지 않습니다(사용자가 옮긴 시점을 유지).
 */
export function FloorMarkers({ floors, nodes, topology, places }: {
  floors: number[];
  nodes: NodeState[];
  topology: ReadonlyArray<{ id: string; location_id: string }> | null;
  places: Map<string, Place>;
}) {
  const geo = useGeo();
  // 좁은 화면(휴대폰)에서는 층 번호만(장애 층은 색으로 구분) — 글자가 화면 밖으로 잘리지 않도록
  const narrow = useThree((s) => s.size.width) < 640;
  const byFloor = useMemo(() => {
    const m = new Map<number, { fail: string[]; warn: string[] }>();
    for (const n of nodes) {
      const loc = topology?.find((t) => t.id === n.id)?.location_id ?? n.locationId;
      const f = places.get(loc)?.floor;
      if (f === undefined) continue;
      const e = m.get(f) ?? { fail: [], warn: [] };
      if (n.status === 'fail') e.fail.push(n.id);
      else if (n.status === 'warn' || n.status === 'recovering') e.warn.push(n.id);
      m.set(f, e);
    }
    return m;
  }, [nodes, topology, places]);

  const shown = floors.filter((f) => (geo.sel === 'ALL' ? true : f === geo.sel || f === (geo.sel as number) - 1));
  const w = PLATE_W / 2 + 0.45;
  const d = PLATE_D / 2 + 0.45;
  return (
    <group>
      {shown.map((f) => {
        const y = geo.yOf(f);
        const st = byFloor.get(f);
        const tone = st?.fail.length ? 'fail' : st?.warn.length ? 'warn' : null;
        const col = tone ? STATUS_COLOR[tone] : null;
        const dim = geo.sel !== 'ALL' && f !== geo.sel;
        const ids = tone === 'fail' ? st!.fail : tone === 'warn' ? st!.warn : [];
        return (
          <group key={f}>
            {col && !dim && (
              <Line
                points={[[-w, y + 0.22, -d], [w, y + 0.22, -d], [w, y + 0.22, d], [-w, y + 0.22, d], [-w, y + 0.22, -d]]}
                color={col}
                lineWidth={3.2}
                transparent
                opacity={0.95}
                depthTest={false}
                renderOrder={6}
              />
            )}
            {/* 전체 보기: 판 왼쪽 뒤 모서리(층 번호가 한 줄로 정렬) · 단면 보기: 왼쪽 앞 모서리(왼쪽 상태 카드에 가리지 않음) */}
            <Html position={geo.sel === 'ALL' ? [-w - 0.6, y + 0.35, -d] : [-w + 1.5, y + 0.35, d + 0.9]} center zIndexRange={[25, 15]} style={{ pointerEvents: 'none', opacity: dim ? 0.55 : 1 }}>
              <div
                data-floor-marker={f}
                data-floor-tone={tone ?? 'none'}
                className="flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-2 py-0.5 font-mono shadow-lg"
                style={{
                  background: tone === 'fail' ? 'rgba(42,21,23,0.94)' : tone === 'warn' ? 'rgba(42,30,18,0.94)' : 'rgba(16,20,26,0.86)',
                  borderColor: col ?? 'rgba(255,255,255,0.14)',
                  color: tone === 'fail' ? '#FF9EA1' : tone === 'warn' ? '#F4BB87' : '#C9D2DE',
                }}
              >
                <span className="text-[13px] font-semibold">{f}F</span>
                {tone && !narrow && <span className="text-[12px]">· {tone === 'fail' ? '장애' : '의심'} {ids.join(' · ')}</span>}
              </div>
            </Html>
          </group>
        );
      })}
    </group>
  );
}
