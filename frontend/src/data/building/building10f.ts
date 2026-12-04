import type { BuildingView } from '@contracts';
import raw from './building-10f.json';

/**
 * 공개 사이트 10층의 건물 정의. 10층 백엔드 GET /api/v1/building 응답 그대로입니다.
 * 손으로 고치지 않습니다: scripts/export_public_building.py 로 생성하고 tests/test_public_building_10f.py 가 백엔드와 대조합니다.
 * 공개 10층에서만 동적으로 불러오므로 3층 화면 번들에는 포함되지 않습니다.
 */
export const BUILDING_10F = raw as unknown as BuildingView;
