/**
 * npm run verify:layout
 * 백엔드 저장소의 building.json / communication.json(읽기 전용)과 src/data/building-layout.json을 대조합니다.
 * 실행 중인 서버가 있으면 `--api http://127.0.0.1:8000`으로 실제 /api/v1/building 응답과도 대조할 수 있습니다.
 * 10층: `--profile 10f`(building-layout-10f.json ↔ building_10f.json·communication_10f.json, 10층 API는 `--api http://127.0.0.1:8010`), 둘 다: `--all`.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { verifyLayout, type GraphBuilding, type GraphTopologyNode, type LayoutLike } from '../src/domain/layoutCheck';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const read = <T,>(p: string) => JSON.parse(readFileSync(p, 'utf8')) as T;

const apiIdx = process.argv.indexOf('--api');
// --profile 10f: 10층 배치(building-layout-10f.json) ↔ building_10f.json / communication_10f.json(또는 10층 API)
// --all: 3층·10층 배치를 모두 저장소 JSON과 대조
const profIdx = process.argv.indexOf('--profile');
const profiles = process.argv.includes('--all') ? ['3f', '10f'] : [profIdx > -1 ? process.argv[profIdx + 1] : '3f'];
const FILES: Record<string, { layout: string; building: string; communication: string }> = {
  '3f': { layout: 'building-layout.json', building: 'building.json', communication: 'communication.json' },
  '10f': { layout: 'building-layout-10f.json', building: 'building_10f.json', communication: 'communication_10f.json' },
};

let ok = true;
for (const profile of profiles) {
  const f = FILES[profile];
  if (!f) {
    console.log(`알 수 없는 프로필: ${profile}`);
    process.exit(1);
  }
  const layout = read<LayoutLike>(resolve(here, '..', 'src', 'data', f.layout));
  let building: GraphBuilding;
  let topology: GraphTopologyNode[];
  let source: string;
  if (apiIdx > -1) {
    const origin = process.argv[apiIdx + 1] ?? 'http://127.0.0.1:8000';
    building = ((await (await fetch(`${origin}/api/v1/building`)).json()) as { building: GraphBuilding }).building;
    topology = ((await (await fetch(`${origin}/api/v1/network`)).json()) as { topology: { nodes: GraphTopologyNode[] } }).topology.nodes;
    source = `${origin}/api/v1/building, /api/v1/network`;
  } else {
    const sim = resolve(root, 'src', 'exit_link', 'data', 'simulation');
    building = read<GraphBuilding>(resolve(sim, f.building));
    topology = read<{ nodes: GraphTopologyNode[] }>(resolve(sim, f.communication)).nodes;
    source = `${sim} (${f.building}, ${f.communication})`;
  }

  const r = verifyLayout(building, layout, topology);
  console.log(`\n=== 프로필 ${profile} · 배치 ${f.layout}\n비교 대상: ${source}`);
  let group = '';
  for (const i of r.items) {
    if (i.group !== group) console.log(`\n[${(group = i.group)}]`);
    console.log(`  ${i.ok ? 'PASS' : 'FAIL'}  ${i.name.padEnd(16)} ${i.detail}`);
  }
  console.log(`\n결과(${profile}): ${r.passed} 통과 / ${r.failed} 실패 — 배치는 시각화 전용 가정 좌표(m_assumed)입니다.`);
  ok &&= r.ok;
}
process.exit(ok ? 0 : 1);
