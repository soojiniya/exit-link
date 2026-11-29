# EXIT-LINK

🌐 **[Live Demo — EXIT-LINK 웹사이트](https://exit-link-mu.vercel.app/)**


**Adaptive Emergency Communication Network** — 건물 내부 통신 노드 일부에 장애가 발생했을 때 대체 TCP 경로를 탐색하고, 대피 안내 메시지 전달과 ACK 수신을 시각적으로 확인하는 연구·시연 프로젝트입니다.

> **연구용 프로토타입입니다.** 3층 건물 배치와 위험 시나리오는 가상 데이터이며, 통신 실험은 로컬 TCP 노드 기반입니다. 실제 화재·재난 현장이나 대피 안전성을 검증한 시스템이 아닙니다.

## 주요 기능

| 화면 | 설명 |
| --- | --- |
| **Overview** | 시스템 소개, LIVE 상태와 저장된 사례·연구 결과를 구분해 표시 |
| **Digital Twin** | Three.js 기반 3D 건물·층별 표시, LIVE / REPLAY / CINEMATIC |
| **Network Monitor** | 6개 통신 노드와 링크, 전달 경로·장애·ACK 흐름 시각화 |
| **Simulation Lab** | 실험 시작, 노드 장애·복구, 안내 전송을 위한 제어 화면 (기본 비활성화) |
| **Analytics** | 저장된 비교 실험 결과(기본: `fair_retry_v1` 최종 공정 비교, 보조: `aligned_v3` 초기 비교), 전달 성공률과 측정 지표 |
| **Replay** | 기록된 실험 사례의 타임라인과 사건별 재생 |
| **Story** | 정상 통신 → 장애 → 우회 경로 → ACK → 연구 결과를 보여 주는 스크롤형 발표 화면 |

**저장된 재생 사례**

- `t012`: 정상 전달, ACK 3/3
- `t010`: N2 장애 후 N3 경유 우회, ACK 3/3
- `t000`: 복수 장애 조건에서 고정 경로 전달 실패, ACK 0/3

재생 사례는 저장된 기록이며 실시간 측정이 아닙니다. 통계 비교는 별도의 저장된 실험 데이터에 근거하며, 사례 3개를 성능 표본으로 합산하지 않습니다.

## 기술 구성

- **Backend:** Python, FastAPI, WebSocket, 6개 독립 TCP 노드, Heartbeat 기반 장애 감지, 자동 경로 선택, ACK·재전송·TTL·중복 방지
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Three.js / React Three Fiber, React Flow, Recharts
- **검증:** pytest 및 프론트엔드 타입·레이아웃·상태·연구 데이터·재생 검증
- **저장:** SQLite 기반 이력 기능 (선택 가능), 저장된 REPLAY JSON / 분석 JSON

## 로컬 실행

Windows PowerShell에서 저장소를 복제하고 **프로젝트 루트**에서 실행합니다. Python 3.12와 Node.js **20.19.0 이상(20 계열) 또는 22.12.0 이상**이 필요합니다(Vite 8의 `engines`; Node 21은 지원 범위 밖입니다).

```powershell
git clone https://github.com/soojiniya/exit-link.git
cd exit-link
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

**터미널 1 — 백엔드 (읽기 전용, 실험 제어 비활성화)**

```powershell
$env:EXIT_LINK_PERSISTENCE_ENABLED = '0'
Remove-Item Env:EXIT_LINK_ENABLE_EXPERIMENTS, Env:EXIT_LINK_CONTROL_TOKEN -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m uvicorn exit_link.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers --ws-max-size 4096
```

**터미널 2 — 프론트엔드**

```powershell
cd frontend
npm ci
npm run dev
```

브라우저에서 **http://127.0.0.1:5173** 에 접속합니다. 백엔드를 실행하지 않으면 LIVE 데이터·3D 레이아웃 검증 등 일부 기능이 제한될 수 있으나, 저장된 REPLAY·STORY·연구 결과 데이터는 별도로 제공됩니다.

### 새 clone에서의 기본 검증 및 빌드

```powershell
./.venv/Scripts/python.exe -m pytest
Set-Location frontend
npm ci
npm run verify
npm run build
```

실제 TCP 테스트는 Windows에서 검증되었습니다. Linux/macOS에서는 노드 종료 직후 같은 포트에 다시 바인딩하지 못해(TIME_WAIT) 재시작·복구를 포함한 일부 실제 TCP 테스트가 실패합니다.

`npm run verify`는 타입·레이아웃·상태·건물 재시도·공개 모드·반응형 검사이며 외부 연구 원본이 필요하지 않습니다. `npm run verify:fair-retry`는 원본 없이 `fair_retry_v1` 요약 JSON의 정적 검사를 수행하고, 분석 폴더를 복원한 경우 `-- --analysis outputs/fair-retry-main-20261116`으로 SHA-256까지 대조합니다. `verify:study`와 `verify:replay`는 별도 보관 원본과 해시를 대조하므로 새 clone만으로는 통과하지 않습니다. 원본 복원 경로·SHA-256·실행 명령은 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다. 실제 TCP 테스트를 포함하는 Windows 전체 검증은 `./.venv/Scripts/python.exe scripts/verify_stage5.py`이며 localhost 바인딩과 별도 결과 디렉터리를 사용합니다.

백엔드 테스트 및 운영 관련 상세 절차는 [프론트엔드 가이드](frontend/README.md), [Windows 검증 보고서](docs/windows-validation-report.md), [5단계 API 가이드](docs/stage-5-api-guide.md)에 있습니다.

## 저장된 비교 실험 해석

**최종 공정 비교 — `fair_retry_v1` (2026-11-16 측정, KST):** 두 방식 모두 출발 노드(N1)에서 최대 3회 재시도하는 같은 조건에서 **Fixed+Retry 270/720 (37.50%)**, **EXIT-LINK 493/720 (68.47%)**, 전달 성공률 차이 **+30.97%p**입니다(95% 층화 블록 부트스트랩 CI +30.0~+31.9%p, 유효 블록 240/240, 사전 등록된 단일 1차 sign test p≈5.0×10⁻²⁹). 실험 코드는 `src/exit_link/experiments/fair_retry.py`·`fixed_retry.py`(커밋 `3a40f53`), 사전 등록 설계는 [fair_retry_v1 설계 문서](docs/fair-retry-main-study-design.md), 원본·해시는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

**초기 비교 — `aligned_v3` (2026-10-21 수집):** Fixed에 재시도가 없는 조건으로 **Fixed 210/714 (29.4%)**, **EXIT-LINK 487/714 (68.2%)**, 차이 **+38.8%p**입니다. 비교 조건이 달라 최종 결론에는 `fair_retry_v1`을 사용합니다. 분석 기준·제외 조건·제한 사항은 [연구 준비 문서](docs/aligned-v3-readiness.md)를 확인하세요.

두 결과 모두 로컬 loopback 실험 결과일 뿐 실제 재난 환경의 성공률이나 대피 완료율을 의미하지 않습니다. 프론트엔드 Analytics 화면은 `fair_retry_v1`을 기본으로, `aligned_v3`를 `?study=aligned_v3`로 표시합니다.

## 공개 웹 데모 관련 안내

공개 Vercel 사이트는 저장된 REPLAY·CINEMATIC·연구 결과와 Render의 **읽기 전용** API를 사용합니다. LIVE TCP 노드와 Simulation Lab의 장애 제어는 로컬 실험 환경에서만 동작하며 공개 배포에서 제공하지 않습니다. 실험 제어 토큰을 웹 빌드에 포함하지 않습니다. `render.yaml`은 `public_app.py`를 실행하며, Render에서 정확한 HTTPS Origin 환경변수를 별도로 설정해야 합니다. 설정·검증 절차는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

## 프로젝트 구조

```text
frontend/       React · 3D · 네트워크 시각화 · 저장된 사례
src/exit_link/  FastAPI · TCP · 장애 감지 · 통신·대피 경로
scripts/        실험·검증·분석 실행기
tests/          백엔드 테스트
docs/           API 스키마·실험 설계·검증 보고서
data/           공개 가능한 설명 및 샘플
```

**관련 문서:** [Frontend](frontend/README.md) · [Network Comparison Design](docs/network-comparison-design.md) · [Stage 5 Report](docs/stage-5-report.md) · [SQLite Guide](docs/sqlite-persistence-guide.md)
