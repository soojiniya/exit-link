/**
 * 건물 프로필(3층·10층) 선택.
 *
 * - 한 화면 세션은 한 프로필만 봅니다. 3층(3f)이 기본이며 기존 3층 화면·API·기록은 그대로입니다.
 * - 10층(10f)은 별도 API 프로세스(EXIT_LINK_PROFILE=10f, 기본 http://127.0.0.1:8010)와
 *   10층 전용 저장 기록(public/replay-10f, 10층 본 실험 분석 JSON)만 씁니다. 3층 기록을 10층으로 표시하지 않습니다.
 * - 프로필은 주소의 ?profile= 값 → 브라우저 저장값 → 3f 순서로 정합니다.
 *   전환하면 페이지를 다시 불러와 LIVE 스토어·WebSocket 을 섞지 않습니다.
 */
export type ProfileId = '3f' | '10f';

export interface ProfileInfo {
  id: ProfileId;
  label: string;
  short: string;
  buildingId: string;
  topologyId: string;
  floors: number;
  nodes: number;
  links: number;
  /** 저장된 실험 기록 재생 목록(public 아래 폴더) */
  replayDir: string;
  /** 바로가기 기본 재생 사례(단일 장애 → 우회) */
  defaultCase: string;
}

export const PROFILES: Record<ProfileId, ProfileInfo> = {
  '3f': { id: '3f', label: '3층 건물', short: '3F', buildingId: 'SYNTHETIC_BUILDING_01', topologyId: 'SYNTHETIC_NETWORK_01', floors: 3, nodes: 6, links: 7, replayDir: 'replay', defaultCase: 't010' },
  '10f': { id: '10f', label: '10층 건물', short: '10F', buildingId: 'SYNTHETIC_BUILDING_10F', topologyId: 'SYNTHETIC_NETWORK_10F', floors: 10, nodes: 20, links: 28, replayDir: 'replay-10f', defaultCase: 'basic-t006' },
};

const KEY = 'exit-link-profile';
const isProfile = (v: unknown): v is ProfileId => v === '3f' || v === '10f';

function initialProfile(): ProfileId {
  if (typeof window === 'undefined') return '3f';
  try {
    const q = new URLSearchParams(window.location.search).get('profile');
    if (isProfile(q)) {
      // 주소로 고른 프로필은 새로고침·주소 직접 입력에도 유지되도록 저장합니다.
      try {
        window.localStorage.setItem(KEY, q);
      } catch {
        /* 저장소를 쓸 수 없으면 이 세션에만 적용 */
      }
      return q;
    }
  } catch {
    /* 주소를 읽지 못하면 아래로 */
  }
  try {
    const v = window.localStorage.getItem(KEY);
    if (isProfile(v)) return v;
  } catch {
    /* 저장소를 쓸 수 없는 환경 */
  }
  return '3f';
}

let current: ProfileId = initialProfile();

export const currentProfile = (): ProfileId => current;
export const profileInfo = (): ProfileInfo => PROFILES[current];
export const isTenFloor = () => current === '10f';

/** 단위 테스트 전용 */
export const setProfileForTest = (p: ProfileId) => {
  current = p;
};

/** 건물 ID → 프로필 (API 응답이 어느 프로필인지 확인할 때) */
export const profileOfBuilding = (buildingId: string | undefined): ProfileId | null =>
  (Object.values(PROFILES).find((p) => p.buildingId === buildingId)?.id ?? null);

/** 프로필 전환: 저장 후 같은 화면을 새 프로필로 다시 불러옵니다(제어 토큰은 메모리에만 있으므로 다시 입력해야 합니다). */
export function switchProfile(next: ProfileId) {
  if (next === current) return;
  try {
    window.localStorage.setItem(KEY, next);
  } catch {
    /* 저장하지 못해도 주소 값으로 전환됩니다 */
  }
  const url = new URL(window.location.href);
  url.search = '';
  url.searchParams.set('profile', next);
  window.location.assign(url.toString());
}
