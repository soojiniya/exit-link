import { createContext, useContext } from 'react';
import type { FloorSel } from '@/store/types';
import { layout, placeWorld } from '@/domain/layout';

export interface SceneGeo {
  sel: FloorSel;
  /** 층 바닥 높이(월드 Y) */
  yOf: (floor: number) => number;
  /** 층 강조 정도: 선택 층 1, 그 외 0.35 */
  emphasis: (floor: number) => number;
  wallH: number;
  nodeLift: number;
  /**
   * 층이 많은 건물(10층) 전용 표시 규칙. 3층은 false 로 기존 동작 그대로입니다.
   * - 전체 보기: 층 간격을 줄이고(allGap) 중요한 노드만 상세 태그
   * - 단면 보기: 선택 층과 바로 아래·위 층만 표시(visible), 나머지 층의 노드·링크는 그리지 않음
   */
  dense: boolean;
  /** 이 층의 노드·링크·경로를 그릴지(dense 단면 보기에서만 일부 층이 false) */
  visible: (floor: number) => boolean;
}

/** 전체 보기(ALL) 층 간격: 3층은 기존 6.2, 층이 많으면(10층) 줄여서 건물이 화면에 더 크게 들어오도록 */
export const allGap = (floorCount: number) => (floorCount > 5 ? 4.3 : 6.2);

export function makeGeo(sel: FloorSel, floorCount = 3): SceneGeo {
  const dense = floorCount > 5;
  if (sel === 'ALL') {
    const gap = allGap(floorCount);
    return { sel, yOf: (f) => (f - 1) * gap, emphasis: () => 1, wallH: 1.15, nodeLift: dense ? 1.85 : 2.2, dense, visible: () => true };
  }
  return {
    sel,
    yOf: (f) => (f - sel) * layout.floor_height,
    emphasis: (f) => (f === sel ? 1 : 0.35),
    wallH: 2.4,
    nodeLift: 3.15,
    dense,
    visible: (f) => !dense || Math.abs(f - sel) <= 1,
  };
}

export const GeoCtx = createContext<SceneGeo>(makeGeo(2));
export const useGeo = () => useContext(GeoCtx);

/** 위치 ID → 월드 좌표(바닥 위 h) */
export function placePoint(id: string, floor: number, geo: SceneGeo, h = 0.08): [number, number, number] | null {
  const w = placeWorld(id);
  return w ? [w[0], geo.yOf(floor) + h, w[1]] : null;
}

/** 화면 맞춤 연출 옵션(CINEMATIC 자동 카메라·발표자 버튼) */
export interface FrameOptions {
  /** 기본 아이소 방향에서 Y축 회전(rad) */
  azimuth?: number;
  /** 기본 방향에서 극각 변화(rad, +면 더 낮은 시선 → 높이 차가 잘 보임) */
  elevation?: number;
  /** 대상 주변 여유(월드 단위) */
  padding?: number;
  /** 맞춤 배율 상한(층 맞춤 배율의 몇 배까지 확대할지) */
  maxZoomMul?: number;
  /** 화면 가장자리 UI 가 덮는 영역(px) — 이 영역을 피해 가운데 맞춤 */
  insets?: { left: number; top: number; right: number; bottom: number };
  /** 이동 속도(감쇠 계수, 클수록 빠름) */
  rate?: number;
}

/** 캔버스 밖 버튼(확대/축소/아이소 복귀)·자동 연출이 카메라를 조작하기 위한 핸들 */
export const viewApi: {
  zoomBy: (f: number) => void;
  reset: () => void;
  focus: (p: [number, number, number]) => void;
  frame: (points: [number, number, number][], o?: FrameOptions) => void;
} = {
  zoomBy: () => undefined,
  reset: () => undefined,
  focus: () => undefined,
  frame: () => undefined,
};

/** 사용자가 움직임 줄이기를 설정했는지(카메라·연출 전환을 즉시 적용) */
export const prefersReducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
