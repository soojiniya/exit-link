import type { HazardUpdate } from '@contracts';
import { currentProfile } from './profile';

/**
 * 백엔드 저장소 src/exit_link/data/simulation/disaster_scenario.json(가상 시나리오)의 입력값을 그대로 옮긴 프리셋입니다.
 * 결과(경로·전송)는 프리셋에 없으며 항상 실제 API 응답으로만 표시합니다.
 */
export const WEST_STAIR_FIRE = {
  name: '가상 서쪽 계단 화재 및 출구 차단',
  button: '프리셋: 서쪽 계단 화재',
  source: 'disaster_scenario.json',
  starts: ['F3_W', 'F2_E'],
  steps: [
    { label: '1단계 · F2_SW 화재', hazards: { fire_locations: ['F2_SW'], dangerous_nodes: [], blocked_nodes: [], blocked_passages: [] } },
    { label: '2단계 · 두 출구 차단', hazards: { fire_locations: ['F2_SW'], dangerous_nodes: [], blocked_nodes: ['EXIT_W', 'EXIT_E'], blocked_passages: [] } },
  ] satisfies { label: string; hazards: HazardUpdate }[],
};

/**
 * 10층 프로필: 백엔드 src/exit_link/data/simulation/disaster_scenario_10f.json(가상 시나리오)의 입력값을 그대로 옮긴 프리셋.
 * 1단계 6층 서쪽 계단(F6_SW) 차단 · 2단계 두 출구(EXIT_W·EXIT_E)까지 차단. 결과 경로는 항상 10층 API 응답으로만 표시합니다.
 * (npm run verify:ten-floor 가 원본 파일과 값이 같은지 확인합니다)
 */
export const TEN_FLOOR_WEST_STAIR = {
  name: '가상 6층 서쪽 계단 차단 및 출구 차단(10층)',
  button: '프리셋: 6층 서쪽 계단 차단',
  source: 'disaster_scenario_10f.json',
  starts: ['F9_W', 'F6_W', 'F4_W'],
  steps: [
    { label: '1단계 · F6_SW 차단', hazards: { fire_locations: [], dangerous_nodes: [], blocked_nodes: ['F6_SW'], blocked_passages: [] } },
    { label: '2단계 · 두 출구 차단', hazards: { fire_locations: [], dangerous_nodes: [], blocked_nodes: ['F6_SW', 'EXIT_W', 'EXIT_E'], blocked_passages: [] } },
  ] satisfies { label: string; hazards: HazardUpdate }[],
};

/** 이 화면 세션 프로필의 시나리오 프리셋 */
export const SCENARIO_PRESET = currentProfile() === '10f' ? TEN_FLOOR_WEST_STAIR : WEST_STAIR_FIRE;
