# EXIT-LINK

**Adaptive Emergency Communication Network**

건물 내부 통신 노드 일부에 장애가 발생하면 Heartbeat로 이를 감지하고, 대체 TCP 경로로 대피 안내 메시지를 다시 보내 수신 노드의 ACK로 전달을 확인하는 연구·시연 프로젝트입니다.

**[Live Demo](https://exit-link-mu.vercel.app/)** · [최종 실험 결과](#최종-실험-결과--fair_retry_v1) · [동작 원리](#동작-원리) · [실행 방법](#실행-방법) · [재현성 가이드](docs/submission-reproducibility.md)

![Network Monitor — 저장된 사례 t010: N2 장애 후 N1→N3→N4 우회 경로로 3개 메시지 모두 ACK 수신](docs/images/network-monitor.png)

<sub>Network Monitor · 저장된 사례 `t010` 재생 화면. 중계 노드 N2(빨간색) 장애 후 N1 → N3 → N4 경로로 전달되어 ACK 3/3을 수신했습니다. 공개 데모에서 캡처했으며 실시간 측정이 아닌 저장된 기록입니다.</sub>

> [!NOTE]
> **연구용 프로토타입입니다.** 3층 건물 배치와 위험 시나리오는 가상 데이터이며, 통신 실험은 로컬 TCP 노드 기반입니다. 실제 화재·재난 현장이나 대피 안전성을 검증한 시스템이 아닙니다.

## 한눈에 보기

- **문제** — 고정 경로에서 중계 노드가 멈추면, 같은 경로로 재시도해도 메시지가 전달되지 않습니다.
- **접근** — 6개의 독립 TCP 노드 프로세스가 Heartbeat로 이웃 상태를 감지·공유하고, 장애 링크를 제외한 경로를 다시 계산해 재전송합니다. 전달 여부는 목적지의 ACK로만 판정합니다.
- **결과** — 같은 재시도 예산(최대 4회 시도)에서 로컬 loopback 실험 전달 성공률 **Fixed + Retry 37.50% → EXIT-LINK 68.47% (+30.97%p)** · 480셀, 사전 등록 분석
- **검증** — Windows 전체 pytest **425 passed / 2 skipped**, fair_retry 실제 TCP 테스트 **46 passed**, 분석 결과 SHA-256 대조

## 최종 실험 결과 — `fair_retry_v1`

> 대표 연구 · 2026-11-16 측정(KST) · 단일 PC loopback TCP · 가상 6노드 · 사전 등록 분석

두 방식 모두 출발 노드(N1)에서 **최대 3회 재시도(최대 4회 시도)** 하는 같은 조건에서 측정했습니다. 남은 차이는 경로 정책과 Heartbeat 유무입니다.

| 방식 | 경로 정책 | 전달 성공 | 성공률 | 95% CI |
| --- | --- | ---: | ---: | --- |
| Fixed + Retry | 항상 N1 → N2 → N4, 같은 경로로 재시도, Heartbeat 없음 | 270 / 720 | **37.50%** | 37.5–37.5%<sup>※</sup> |
| EXIT-LINK | Heartbeat 장애 감지, 장애 링크를 제외한 경로로 재시도 | 493 / 720 | **68.47%** | 67.5–69.4% |
| **차이 (EXIT-LINK − Fixed + Retry)** | | | **+30.97%p** | **+30.0 ~ +31.9%p** |

- **1차 지표:** 9초 관측 창 안의 목적지(N4) 수신(delivered). 실패 메시지를 포함한 전체 메시지가 분모입니다.
- **신뢰구간:** 8개 조건 안에서 블록을 다시 뽑는 층화 블록 bootstrap(10,000회, seed `20261117`).
- **검정:** 사전 등록된 단일 1차 sign test, p ≈ 5.0×10⁻²⁹ (블록 우열 EXIT-LINK 95 · Fixed + Retry 0 · 동률 145).
- **표본:** 480셀 = 240 대응 블록 × 2방식, 유효 블록 240/240, 제외 0.
- **공통 조건:** 재시도 위치 N1, 재시도 간격 0초, 홉 타임아웃 1.5초, 클라이언트 마감 6초, 관측 창 9초, TTL 16. 장애 주입·재시작·전송 시각은 두 방식이 같은 시간표를 사용합니다.

<sub>※ Fixed + Retry의 CI 폭이 0인 이유: 8개 조건 각각에서 모든 블록이 성공하거나 모두 실패해, 조건 안에서 다시 뽑아도 평균이 바뀌지 않습니다. 표본 안에 변이가 없었다는 뜻이며 불확실성이 없다는 뜻이 아닙니다.</sub>

**장애 조건별 전달 성공** (조건당 30블록 · 방식별 90건)

| 조건 | 장애 시점 | Fixed + Retry | EXIT-LINK | 차이 |
| --- | --- | ---: | ---: | ---: |
| 정상 | — | 90/90 | 90/90 | 0%p |
| 단일 장애 | 전송 전 | 0/90 | 90/90 | +100%p |
| 단일 장애 | 전송 중 | 0/90 | 90/90 | +100%p |
| 연속 장애 | 전송 전 | 0/90 | 6/90 | +6.7%p<sup>†</sup> |
| 연속 장애 | 전송 중 | 0/90 | 37/90 | +41.1%p |
| 재시작 | 전송 전 | 90/90 | 90/90 | 0%p |
| 재시작 | 전송 중 | 90/90 | 90/90 | 0%p |
| 경로 없음 | 전송 전 | 0/90 | 0/90 | 0%p |

차이는 중계 노드 장애 조건에서만 나타났고, 정상·재시작·경로 없음 조건에서는 두 방식이 같았습니다. <sup>†</sup>연속 장애·전송 전은 8개 조건 Holm 보정 후 유의하지 않습니다(보정 전 p = 0.031 → 보정 후 p = 0.156).

**보조 지표 (ACK 지연, ACK를 받은 메시지만 · 실패 제외):** Fixed + Retry 중앙값 244 ms / p95 2,288 ms (n = 270), EXIT-LINK 중앙값 214 ms / p95 1,718 ms (n = 493).

![Analytics — fair_retry_v1 결과 화면](docs/images/analytics-fair-retry.png)

- 실험 코드: [`src/exit_link/experiments/fair_retry.py`](src/exit_link/experiments/fair_retry.py) · [`fixed_retry.py`](src/exit_link/experiments/fixed_retry.py) (커밋 `3a40f53`)
- 사전 등록 설계: [fair_retry_v1 설계 문서](docs/fair-retry-main-study-design.md)
- 원본 경로·파일 수·SHA-256·재분석 명령: [제출 재현성 가이드](docs/submission-reproducibility.md)
- 화면 데이터: [`frontend/src/data/study/fair-retry-v1-study.json`](frontend/src/data/study/fair-retry-v1-study.json) (분석 결과 파일 3개와 해시 목록의 SHA-256 기록 포함)

### 초기 비교 — `aligned_v3`

2026-10-21에 수집한 초기 비교입니다. Fixed에 재시도가 없는 조건으로 **Fixed 210/714 (29.4%)**, **EXIT-LINK 487/714 (68.2%)**, 차이 **+38.8%p**입니다. 비교 조건이 달라 최종 결론에는 `fair_retry_v1`을 사용합니다. 분석 기준·제외 조건·제한 사항은 [연구 준비 문서](docs/aligned-v3-readiness.md)를 확인하세요.

두 결과 모두 로컬 loopback 실험 결과일 뿐 실제 재난 환경의 성공률이나 대피 완료율을 의미하지 않습니다. 프론트엔드 Analytics 화면은 `fair_retry_v1`을 기본으로, `aligned_v3`를 `?study=aligned_v3`로 표시합니다.

## 동작 원리

### 노드 구성 (Topology)

6개 노드는 각각 독립 프로세스로 실행되는 TCP 서버이며, 3층 건물의 층별 동·서쪽 복도에 배치된 가상 노드입니다. 링크는 7개입니다. 실험의 출발지는 N1, 목적지는 N4입니다.

```mermaid
flowchart TB
    N5["N5<br/>3F 서쪽"] --- N6["N6<br/>3F 동쪽"]
    N5 --- N3["N3<br/>2F 서쪽"]
    N6 --- N4(["N4 · 목적지<br/>2F 동쪽"])
    N3 -.-|"우회"| N4
    N3 -.-|"우회"| N1(["N1 · 출발지<br/>1F 서쪽"])
    N4 ===|"기본"| N2["N2<br/>1F 동쪽"]
    N1 ===|"기본"| N2
```

기본 경로는 N1 → N2 → N4, N2 장애 시 우회 경로는 N1 → N3 → N4입니다. Fixed + Retry는 항상 기본 경로만 사용합니다.

### 핵심 메커니즘

| 구성 요소 | 동작 | 설정값 · 코드 |
| --- | --- | --- |
| **TCP 통신** | 4바이트 길이(big-endian) + UTF-8 JSON 프레임. 연결 1개당 요청 1개를 주고받으며 127.0.0.1에서만 통신합니다. | 최대 프레임 64 KB, 홉 타임아웃 1.5초 · [`protocol.py`](src/exit_link/communication/protocol.py) |
| **Heartbeat 장애 감지** | 각 노드가 이웃에게 주기적으로 Heartbeat를 보내고, 연속 실패·성공 횟수로 이웃 상태를 `up` → `suspect` → `down`으로 판정합니다. Heartbeat와 응답에 링크 상태 광고(advertisement)를 실어 6개 노드의 상태를 공유합니다. | 실험 설정: 탐침 약 0.1초 간격(탐침 시간 별도), 응답 대기 0.15초, 실패 2회 → down, 성공 2회 → 복구, 상태 유효 시간 3초 · [`heartbeat.py`](src/exit_link/fault_detection/heartbeat.py) · [`state.py`](src/exit_link/fault_detection/state.py) |
| **자동 우회 경로** | 양쪽 노드 모두 `up`으로 광고한 링크만으로 그래프를 만들고, 전송에 실패한 링크를 제외한 뒤 최단 경로를 다시 계산합니다. 경로가 없으면 전송하지 않고 `no_route`로 끝냅니다. | NetworkX 최단 경로 · [`routing/communication.py`](src/exit_link/routing/communication.py) |
| **ACK · 재전송** | 목적지 노드가 ACK를 만들어 같은 연결 체인을 따라 출발 노드로 돌려보냅니다. 재전송은 출발 노드에서만 하며, `connection_failed`·`timeout`·`invalid_response`만 재시도합니다. 시도마다 경로의 홉 수만큼 TTL 예산을 차감합니다. 각 노드는 `(source, message_id)`와 내용 지문으로 처리한 메시지를 기억해, 같은 메시지가 다시 오면 다시 전달하지 않고 기존 ACK를 돌려줍니다(같은 ID에 다른 내용은 거부). | 최대 재시도 3회(최대 4회 시도), TTL 16 · [`reliable.py`](src/exit_link/communication/reliable.py) · [`node.py`](src/exit_link/communication/node.py) |

### 장애 감지와 자동 우회 흐름

저장된 사례 `t010`(단일 장애 · 전송 전)의 실제 기록입니다. 시각은 관측 구간 시작 기준입니다.

```mermaid
sequenceDiagram
    autonumber
    participant N1 as N1 (출발지)
    participant N2 as N2 (중계)
    participant N3 as N3 (중계)
    participant N4 as N4 (목적지)
    Note over N2: +0.005s 장애 확인 (fault_confirmed)
    N1-xN2: M0 첫 시도 N1→N2→N4 (+0.061s 송신)
    Note over N1,N2: +0.427s N1의 Heartbeat가 N2를 down으로 판정
    N1->>N3: M1 송신 (+0.808s) · 처음부터 N1→N3→N4 선택
    N3->>N4: 중계
    N4-->>N1: M1 ACK (+0.995s)
    Note over N1: +1.560s M0 connection_failed (1,500 ms)<br/>N1–N2 링크 제외 후 경로 재계산
    N1->>N3: M0 재전송 · N1→N3→N4
    N3->>N4: 중계
    N4-->>N1: M0 ACK (+1.788s · 재전송 1회)
```

- **M0:** 장애 감지 전에 기본 경로로 보내져 첫 시도가 실패했고, 출발 노드가 실패 링크를 제외한 경로로 재전송해 ACK를 받았습니다.
- **M1:** Heartbeat가 이미 N2를 `down`으로 판정한 뒤라 처음부터 우회 경로를 선택했습니다.

## 대시보드 화면

공개 데모([exit-link-mu.vercel.app](https://exit-link-mu.vercel.app/))에서 캡처한 화면입니다. 공개 데모는 저장된 실험 기록을 재생하며 실시간 측정이 아닙니다.

| Story | Digital Twin |
| --- | --- |
| ![Story — 03 우회 전달 장면](docs/images/story.png) | ![Digital Twin — t010 재생 중인 3D 건물](docs/images/digital-twin.png) |
| 정상 통신 → 장애 → 우회 → ACK → 연구 결과를 스크롤로 따라가는 발표 화면 | Three.js 3D 건물 위에 노드 상태와 메시지 경로를 표시 (LIVE / REPLAY / CINEMATIC) |

| Replay |
| --- |
| ![Replay — t010 실험 기록 재생 분석](docs/images/replay.png) |
| 저장된 실험 기록의 타임라인·이벤트 인스펙터·메시지별 결과를 시각순으로 재생 |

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

## 시스템 구조

```mermaid
flowchart LR
    subgraph LOCAL["로컬 실험 환경 (127.0.0.1)"]
        UI["React 대시보드<br/>Vite dev server"]
        API["FastAPI<br/>REST · WebSocket<br/>exit_link.main"]
        DB[("SQLite 이력<br/>(선택)")]
        NODES["TCP 노드 프로세스 6개<br/>N1 ~ N6 · 링크 7개"]
        UI <-->|"REST · WebSocket"| API
        API <-->|"TCP 프레임<br/>상태 조회 · 전송 요청"| NODES
        API -->|"프로세스 시작·종료<br/>(장애 주입·복구)"| NODES
        API -.-> DB
    end
    subgraph PUBLIC["공개 배포 (읽기 전용)"]
        V["Vercel<br/>React 빌드 + 저장된 REPLAY·연구 JSON"]
        R["Render<br/>exit_link.public_app<br/>GET · Origin 제한 WebSocket"]
        V -->|"HTTPS GET · WSS"| R
    end
```

- **로컬 실험 환경:** 실제 TCP 노드 6개를 띄워 LIVE 관측과 장애 실험을 합니다. 실험 제어는 기본 비활성화이며, 별도 활성화와 제어 토큰이 필요합니다.
- **공개 배포:** 저장된 결과만 보여 주며 TCP 노드와 실험 제어 라우트가 없습니다.

### 기술 구성

| 영역 | 사용 기술 |
| --- | --- |
| **Backend** | Python 3.12, FastAPI, Uvicorn, WebSocket, Pydantic, NetworkX, 6개 독립 TCP 노드, Heartbeat 기반 장애 감지, 자동 경로 선택, ACK·재전송·TTL·중복 방지 |
| **Frontend** | React 18, TypeScript, Vite, Tailwind CSS, Three.js / React Three Fiber, React Flow, Recharts |
| **검증** | pytest 및 프론트엔드 타입·레이아웃·상태·연구 데이터·재생 검증 |
| **저장** | SQLite 기반 이력 기능 (선택 가능), 저장된 REPLAY JSON / 분석 JSON |
| **배포** | Vercel (프론트엔드), Render (읽기 전용 API) |

## 검증

2026-11-29, Windows · Python 3.12.10 · Node v24.21.0 · 새 clone · 현재 main과 내용이 같은 커밋 `f593465`에서 실행했습니다.

| 항목 | 결과 |
| --- | --- |
| Windows 전체 pytest | **425 passed / 2 skipped** (건너뛴 2개는 아래 실제 TCP 리허설) |
| fair_retry 테스트, 실제 TCP 포함 (`EXIT_LINK_FAIR_REAL_TCP=1`) | **46 passed** |
| `npm run verify` | typecheck 통과 · layout 38/0 · state 14/14 · building-retry 6/6 · public 13/13 · responsive 4/4 |
| `npm run verify:fair-retry` | 정적 검사 106개 통과 / 분석 결과 대조(`--analysis`) 593개 통과 |
| `npm run build` | 통과 |
| 실험 코드 해시 | 실험 당시 `plan.json`에 기록된 소스 해시와 핵심 파일 10개 일치 |

**fair_retry_v1 원본 무결성** (원본은 `.gitignore` 대상이며 별도 백업에 보관)

| 대상 | 파일 수 · 크기(파일 내용) | 해시 목록 SHA-256 |
| --- | --- | --- |
| 원시 데이터 `data/measured/fair-retry/main-33919897/` | 4,921개 · 724,009,752 B | `727998b35e581519c4168b16a22ef4bf392e21d73017acd2bdc0849d58f6e565` |
| 분석 결과 `outputs/fair-retry-main-20261116/` | 4개 · 9,075 B | `e7f12f3e23856e3a4a4e66c31251dfd34863d4edab2e8ff13bf1d2a1b7fb3dbd` |

해시 목록 형식, `plan.json`·설계 해시, 재분석 절차는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

## 실행 방법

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

<details>
<summary><b>새 clone에서의 기본 검증 및 빌드</b></summary>

```powershell
./.venv/Scripts/python.exe -m pytest
Set-Location frontend
npm ci
npm run verify
npm run build
```

실제 TCP 테스트는 Windows에서 검증되었습니다. Linux/macOS에서는 노드 종료 직후 같은 포트에 다시 바인딩하지 못해(TIME_WAIT) 재시작·복구를 포함한 일부 실제 TCP 테스트가 실패합니다.

`npm run verify`는 타입·레이아웃·상태·건물 재시도·공개 모드·반응형 검사이며 외부 연구 원본이 필요하지 않습니다. `npm run verify:fair-retry`는 원본 없이 `fair_retry_v1` 요약 JSON의 정적 검사를 수행하고, 분석 폴더를 복원한 경우 `-- --analysis outputs/fair-retry-main-20261116`으로 SHA-256까지 대조합니다. `verify:study`와 `verify:replay`는 별도 보관 원본과 해시를 대조하므로 새 clone만으로는 통과하지 않습니다. 원본 복원 경로·SHA-256·실행 명령은 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다. 실제 TCP 테스트를 포함하는 Windows 전체 검증은 `./.venv/Scripts/python.exe scripts/verify_stage5.py`이며 localhost 바인딩과 별도 결과 디렉터리를 사용합니다.

백엔드 테스트 및 운영 관련 상세 절차는 [프론트엔드 가이드](frontend/README.md), [Windows 검증 보고서](docs/windows-validation-report.md)(2026-10-21 기록), [5단계 API 가이드](docs/stage-5-api-guide.md)에 있습니다.

</details>

### 공개 웹 데모 관련 안내

공개 Vercel 사이트는 저장된 REPLAY·CINEMATIC·연구 결과와 Render의 **읽기 전용** API를 사용합니다. LIVE TCP 노드와 Simulation Lab의 장애 제어는 로컬 실험 환경에서만 동작하며 공개 배포에서 제공하지 않습니다. 실험 제어 토큰을 웹 빌드에 포함하지 않습니다. `render.yaml`은 `public_app.py`를 실행하며, Render에서 정확한 HTTPS Origin 환경변수를 별도로 설정해야 합니다. 설정·검증 절차는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

## 한계

- 모든 통신 실험은 단일 PC의 loopback(127.0.0.1) TCP에서 수행했습니다. 실제 무선 통신, 네트워크 지연·손실, 다중 장비 환경은 검증하지 않았습니다.
- 3층 건물 배치·노드 위치·위험 시나리오는 가상 데이터이며, 실제 화재·재난 현장이나 대피 안전성을 검증하지 않았습니다.
- 비교 기준(Fixed + Retry)은 항상 N1 → N2 → N4 경로로 같은 예산만큼 재시도하는 방식입니다. 다른 라우팅 프로토콜과의 비교가 아닙니다.
- 결과는 8개 장애 조건과 6노드 토폴로지에 한정되며, 다른 토폴로지·노드 수로 일반화하지 않습니다.
- 실제 TCP 재시작·복구 테스트는 Windows 기준이며, Linux/macOS에서는 TIME_WAIT 포트 재바인딩 때문에 일부가 실패합니다.

## 프로젝트 구조

```text
frontend/       React · 3D · 네트워크 시각화 · 저장된 사례
src/exit_link/  FastAPI · TCP · 장애 감지 · 통신·대피 경로
  communication/    TCP 프레임 · 노드 · ACK·재전송
  fault_detection/  Heartbeat · 이웃 상태 · 링크 상태 공유
  routing/          가용 그래프 · 최단 경로
  experiments/      비교 실험 실행기 (aligned_v3, fair_retry_v1)
scripts/        실험·검증·분석 실행기
tests/          백엔드 테스트
docs/           API 스키마·실험 설계·검증 보고서
data/           공개 가능한 설명 및 샘플
```

## 문서

| 문서 | 내용 |
| --- | --- |
| [제출 재현성 가이드](docs/submission-reproducibility.md) | 원본 복원 경로, SHA-256, 검증·재분석 명령, 공개 배포 설정 |
| [fair_retry_v1 설계 문서](docs/fair-retry-main-study-design.md) | 최종 공정 비교의 사전 등록 설계 |
| [aligned_v3 연구 준비 문서](docs/aligned-v3-readiness.md) | 초기 비교의 분석 기준·제외 조건·제한 사항 |
| [Network Comparison Design](docs/network-comparison-design.md) | 비교 실험 설계 |
| [Stage 5 Report](docs/stage-5-report.md) · [5단계 API 가이드](docs/stage-5-api-guide.md) | 백엔드 API와 실시간 연동 |
| [SQLite Guide](docs/sqlite-persistence-guide.md) | 이력 저장 기능 |
| [Windows 검증 보고서](docs/windows-validation-report.md) | 2026-10-21 Windows 검증 기록 |
| [Frontend](frontend/README.md) | 프론트엔드 구조와 검증 |
