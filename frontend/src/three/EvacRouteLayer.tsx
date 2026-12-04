import { useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Html, Line } from '@react-three/drei';
import * as THREE from 'three';
import type { Place, WsEvacuationPlan } from '@contracts';
import { useGeo, placePoint } from './sceneContext';

type V3 = [number, number, number];

// 진행 방향(+Z)을 가리키는 납작한 삼각 화살표
const chevronGeo = new THREE.ConeGeometry(0.32, 0.7, 3).rotateX(Math.PI / 2).scale(1, 0.35, 1);

/**
 * 경로 점들을 연속 구간으로 나눕니다. 3층·전체 보기는 한 구간(기존과 같음),
 * 10층 단면 보기는 보이는 층(선택 층 ±1)의 점만 남기고 끊긴 곳에서 구간을 나눕니다.
 */
function useRouteRuns(path: string[], places: Map<string, Place>) {
  const geo = useGeo();
  return useMemo(() => {
    const runs: V3[][] = [[]];
    for (const id of path) {
      const p = places.get(id);
      if (p && !geo.visible(p.floor)) {
        if (runs[runs.length - 1].length) runs.push([]);
        continue;
      }
      const v = p && placePoint(id, p.floor, geo, 0.14);
      if (v) runs[runs.length - 1].push(v);
    }
    return runs.filter((r) => r.length >= 2);
  }, [path, places, geo]);
}

function Chevrons({ pts, color }: { pts: V3[]; color: string }) {
  const curve = useMemo(() => new THREE.CurvePath<THREE.Vector3>(), []);
  useMemo(() => {
    curve.curves.length = 0;
    for (let i = 0; i < pts.length - 1; i++) curve.add(new THREE.LineCurve3(new THREE.Vector3(...pts[i]), new THREE.Vector3(...pts[i + 1])));
  }, [pts, curve]);
  const len = useMemo(() => (pts.length > 1 ? curve.getLength() : 0), [curve, pts]);
  const count = Math.max(2, Math.floor(len / 2.6));
  const group = useRef<THREE.Group>(null);
  const tmp = useMemo(() => new THREE.Vector3(), []);
  useFrame(({ clock }) => {
    if (!group.current || len === 0) return;
    const t0 = (clock.elapsedTime * 1.4) / len;
    group.current.children.forEach((c, i) => {
      const u = (t0 + i / count) % 1;
      const p = curve.getPointAt(u);
      const tan = curve.getTangentAt(u, tmp);
      c.position.copy(p);
      c.rotation.set(0, Math.atan2(tan.x, tan.z), 0);
    });
  });
  if (pts.length < 2) return null;
  return (
    <group ref={group}>
      {Array.from({ length: count }, (_, i) => (
        <mesh key={i} renderOrder={5} geometry={chevronGeo}>
          <meshBasicMaterial color={color} transparent opacity={0.95} depthTest={false} />
        </mesh>
      ))}
    </group>
  );
}

function PlanPath({ plan, places, highlighted }: { plan: WsEvacuationPlan; places: Map<string, Place>; highlighted: boolean }) {
  const geo = useGeo();
  const runs = useRouteRuns(plan.path, places);
  const dashed = useRef<({ material: { dashOffset: number } } | null)[]>([]);
  useFrame((_, dt) => {
    for (const d of dashed.current) if (d) d.material.dashOffset -= dt * 1.6;
  });
  const startPlace = places.get(plan.start_location);
  const start = startPlace && geo.visible(startPlace.floor) ? placePoint(plan.start_location, startPlace.floor, geo, 0.14) : null;

  if (plan.status === 'no_route') {
    return start ? <NoRouteMarker at={start} plan={plan} /> : null;
  }
  if (!runs.length) return null;
  const endId = plan.path.at(-1);
  const endPlace = endId ? places.get(endId) : undefined;
  const end = endId && endPlace && geo.visible(endPlace.floor) ? placePoint(endId, endPlace.floor, geo, 0.14) : null;
  const c = '#4CC38A';
  // 10층: 선을 굵게, 표시 글씨를 크게(색은 기존 대피 경로 초록 그대로)
  const wOuter = geo.dense ? (highlighted ? 9 : 7) : highlighted ? 7 : 5;
  const wInner = geo.dense ? (highlighted ? 4 : 3) : highlighted ? 3 : 2;
  return (
    <group>
      {runs.map((pts, i) => (
        <group key={i}>
          <Line points={pts} color={c} lineWidth={wOuter} transparent opacity={geo.dense ? 0.42 : 0.35} depthTest={false} renderOrder={4} />
          <Line
            ref={((el: unknown) => { dashed.current[i] = el as { material: { dashOffset: number } } | null; }) as never}
            points={pts}
            color="#9BE3BE"
            lineWidth={wInner}
            dashed
            dashSize={0.7}
            gapSize={0.5}
            depthTest={false}
            renderOrder={5}
          />
          <Chevrons pts={pts} color={c} />
        </group>
      ))}
      {start && (
        <Html position={[start[0], start[1] + 0.6, start[2]]} center zIndexRange={[18, 10]} style={{ pointerEvents: 'none' }}>
          <div className={cx_('whitespace-nowrap rounded-full border border-ok/60 bg-[#16181Bdd] font-mono text-[#73C9A0]', geo.dense ? 'px-2.5 py-0.5 text-[12px]' : 'px-2 py-0.5 text-[10px]')}>
            출발 {plan.start_location}
          </div>
        </Html>
      )}
      {end && (
        <Html position={[end[0], end[1] + 1.1, end[2]]} center zIndexRange={[18, 10]} style={{ pointerEvents: 'none' }}>
          <div className={cx_('whitespace-nowrap rounded-md bg-ok font-semibold text-[#0f1a14]', geo.dense ? 'px-2 py-0.5 text-[12.5px]' : 'px-1.5 py-0.5 text-[10px]')}>
            {plan.exit_id} · {plan.distance_m}m
          </div>
        </Html>
      )}
    </group>
  );
}

const cx_ = (...c: (string | false | undefined)[]) => c.filter(Boolean).join(' ');

function NoRouteMarker({ at, plan }: { at: V3; plan: WsEvacuationPlan }) {
  const geo = useGeo();
  const ring = useRef<THREE.Mesh>(null);
  useFrame(({ clock }) => {
    if (ring.current) {
      const s = 1 + 0.35 * Math.sin(clock.elapsedTime * 4);
      ring.current.scale.set(s, s, s);
    }
  });
  return (
    <group position={at}>
      <mesh ref={ring} rotation={[-Math.PI / 2, 0, 0]} renderOrder={6}>
        <ringGeometry args={[0.7, 0.95, 32]} />
        <meshBasicMaterial color="#E5484D" transparent opacity={0.9} depthTest={false} />
      </mesh>
      <Html position={[0, 0.9, 0]} center zIndexRange={[18, 10]} style={{ pointerEvents: 'none' }}>
        <div className={cx_('whitespace-nowrap rounded-md border border-fail bg-[#2a1517ee] font-semibold text-[#F2878A]', geo.dense ? 'px-2 py-0.5 text-[12.5px]' : 'px-1.5 py-0.5 text-[10px]')}>
          경로 없음 · {plan.start_location}
        </div>
      </Html>
    </group>
  );
}

export function EvacRouteLayer({ plans, places, highlight }: { plans: WsEvacuationPlan[]; places: Map<string, Place>; highlight?: string | null }) {
  return (
    <group>
      {plans.map((p) => (
        <PlanPath key={`${p.scenario_id}-${p.start_location}`} plan={p} places={places} highlighted={highlight === p.start_location} />
      ))}
    </group>
  );
}
