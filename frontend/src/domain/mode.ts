import { isTenFloor } from '@/domain/profile';

/**
 * 공개 데모(VITE_DEMO_MODE=1) 여부. 공개 데모는 저장된 기록을 보여 주는 읽기 전용 환경입니다.
 * 쓰기 요청 차단은 api/client.ts, 화면 구성은 pages/SimulationLab.tsx가 이 값을 사용합니다.
 */
let publicDemo = (import.meta.env?.VITE_DEMO_MODE as string | undefined) === '1';

export const isPublicDemo = () => publicDemo;

/** 단위 테스트 전용: 빌드 환경 변수 없이 공개/로컬 모드를 전환합니다. */
export const setPublicDemoForTest = (value: boolean) => {
  publicDemo = value;
};

/** 공개 데모에서 쓰기 관련 버튼·문구 대신 보여 주는 읽기 전용 안내(토큰을 요구하는 문구를 쓰지 않습니다). */
export const PUBLIC_READONLY_HINT = '공개 화면은 읽기 전용입니다 — 제어 요청을 보내지 않습니다';

/**
 * 공개 사이트의 10층 프로필. 10층 공개 화면은 저장된 기록(정적 JSON·재생 파일)만 씁니다.
 * - API·WebSocket 요청을 보내지 않습니다(api/client.ts · realtime/socket.ts · App.tsx).
 * - 건물 데이터는 백엔드 building_view() 에서 생성한 정적 JSON(data/building/building-10f.json)입니다.
 * - 실제 TCP 노드 20개가 필요한 LIVE 는 로컬 실행 전용으로 안내합니다.
 * 3층 공개 화면과 로컬 실행(공개 데모가 아닌 빌드)에는 영향이 없습니다.
 */
export const isPublicTenFloor = () => publicDemo && isTenFloor();

export const LOCAL_ONLY_10F_TITLE = '10층 LIVE 는 로컬 실행 전용입니다';
export const LOCAL_ONLY_10F_HINT = '공개 사이트의 10층 화면은 저장된 실험 기록만 보여 줍니다 — 실제 TCP 노드 20개를 띄우는 LIVE 관측·제어는 로컬에서 실행합니다';
