# EXIT-LINK

**Adaptive Emergency Communication Network**

> **통신이 끊겨도, 대피 안내까지 멈춰서는 안 된다.**

건물 안 통신 노드 일부가 멈추면 Heartbeat로 이를 감지하고, 대체 TCP 경로로 대피 안내 메시지를 다시 보내 목적지 노드의 ACK로 전달을 확인하는 연구·시연 프로젝트입니다. 3층(노드 6개) 연구로 시작해 10층(노드 20개)으로 확장했습니다.

**[공개 데모 (3층·10층)](https://exit-link-mu.vercel.app/)** · [10층 Analytics (400셀)](https://exit-link-mu.vercel.app/analytics?profile=10f) · [10층 Analytics (352셀)](https://exit-link-mu.vercel.app/analytics?profile=10f&tfstudy=robust) · [실험 결과](#6-실험-결과) · [독립 감사](#7-독립-감사-352셀) · [한계](#8-한계) · [실행 방법](#9-실행-방법) · [재현성 가이드](docs/submission-reproducibility.md)

![10층 Digital Twin — 저장된 사례 basic-t006 재생: N10 장애 후 서쪽 축으로 우회해 ACK 수신](docs/images/10f-digital-twin.png)

<sub>10층 Digital Twin · 저장된 사례 `basic-t006`(10층 본 실험 basic, 단일 장애·전송 전, EXIT-LINK) 재생 화면입니다. N10(빨간색) 장애 후 메시지 0이 N1 → N3 → N5 → N7 → N9 → N11 → N12 → … → N20 경로로 재전송되어 ACK를 받았습니다. 로컬 읽기 전용 10층 API에 연결한 상태에서 캡처했으며 실시간 측정이 아닌 저장된 기록입니다.</sub>

> [!IMPORTANT]
> **공개 데모에서 3층·10층 프로필을 선택할 수 있습니다.** 10층 공개 화면은 저장된 실제 TCP 실험 기록을 REPLAY·CINEMATIC·STORY로 재생하고 400셀·352셀 연구 결과를 Analytics에 표시합니다. 실제 20노드 TCP LIVE와 장애 실험 제어는 [로컬 실행](#9-실행-방법) 전용입니다.

> [!NOTE]
> **연구용 프로토타입입니다.** 건물 배치와 위험 시나리오는 가상 데이터이며, 모든 통신 실험은 단일 Windows PC의 loopback(127.0.0.1) TCP 노드 프로세스로 수행했습니다. 실제 화재·재난 현장, 외부 네트워크, 대피 안전성을 검증한 시스템이 아닙니다.

## 한눈에 보기

**3층 (공개 데모)** · 노드 6개 · 링크 7개 · N1 → N4

- `fair_retry_v1` 480셀: 같은 재시도 예산에서 전달 성공 **Fixed + Retry 270/720 → EXIT-LINK 493/720**

**10층 (공개 기록 재생·로컬 LIVE)** · 노드 20개 · 링크 28개(사다리형) · N1 → N20 · 두 연구는 서로 합산하지 않습니다

- `ten_floor_v1` 400셀: 단일·연속 장애 조건마다 **Fixed + Retry 0/60 → EXIT-LINK 60/60**
- `ten_floor_robust_v1` 352셀: 더 강한 기준선 Reactive-Reroute와 **도착률이 같았고(249/261)**, 차이는 사전 장애 감지 시 **전달 시간 약 815–817 ms 단축**과 그 대가인 **Heartbeat 제어 트래픽**에서 나타났습니다

- **문제** — 고정 경로에서 중계 노드가 멈추면, 같은 경로로 재시도해도 메시지가 전달되지 않습니다.
- **접근** — 독립 TCP 노드 프로세스가 Heartbeat로 이웃 상태를 감지·공유하고, 장애 링크를 제외한 경로를 다시 계산해 재전송합니다. 전달 여부는 목적지의 ACK·수신 기록으로만 판정합니다.
- **검증** — 연구마다 실행 전에 설계를 문서로 고정(사전 등록)하고 원본 SHA-256 목록과 백업을 대조했습니다. 10층 352셀 연구는 원시 로그를 독립 감사로 다시 계산했습니다(불일치 0).

## 1. 문제 제기

화재 같은 상황에서 건물 내부 통신 장비 일부가 멈추면, 미리 정해 둔 경로로만 안내를 보내는 방식은 그 경로 위 장비 하나만 멈춰도 전달에 실패합니다. 같은 경로로 몇 번을 다시 보내도 결과는 같습니다. 이 프로젝트는 다음을 묻습니다.

- 장애를 **먼저 알아차리고** 다른 경로로 보내면 전달이 얼마나 유지되는가?
- 그 이점은 Heartbeat 덕분인가, 단순히 "실패하면 다른 길로 다시 보내기" 때문인가?
- 그 대가(제어 트래픽, 연결 수)는 얼마인가?

## 2. 해결 방식

### 핵심 메커니즘

| 구성 요소 | 동작 | 설정값 · 코드 |
| --- | --- | --- |
| **TCP 통신** | 4바이트 길이(big-endian) + UTF-8 JSON 프레임. 연결 1개당 요청 1개를 주고받으며 127.0.0.1에서만 통신합니다. | 최대 프레임 64 KB, 홉 타임아웃 1.5초 · [`protocol.py`](src/exit_link/communication/protocol.py) |
| **Heartbeat 장애 감지** | 각 노드가 이웃에게 주기적으로 Heartbeat를 보내고, 연속 실패·성공 횟수로 이웃 상태를 `up` → `suspect` → `down`으로 판정합니다. Heartbeat와 응답에 링크 상태 광고(advertisement)를 실어 노드 상태를 공유합니다. | 3층 실험 설정: 탐침 약 0.1초 간격(탐침 시간 별도), 응답 대기 0.15초, 실패 2회 → down, 성공 2회 → 복구, 상태 유효 시간 3초 · [`heartbeat.py`](src/exit_link/fault_detection/heartbeat.py) · [`state.py`](src/exit_link/fault_detection/state.py) |
| **자동 우회 경로** | 양쪽 노드 모두 `up`으로 광고한 링크만으로 그래프를 만들고, 전송에 실패한 링크를 제외한 뒤 최단 경로를 다시 계산합니다. 경로가 없으면 전송하지 않고 `no_route`로 끝냅니다. | NetworkX 최단 경로 · [`routing/communication.py`](src/exit_link/routing/communication.py) |
| **ACK · 재전송** | 목적지 노드가 ACK를 만들어 같은 연결 체인을 따라 출발 노드로 돌려보냅니다. 재전송은 출발 노드에서만 하며, `connection_failed`·`timeout`·`invalid_response`만 재시도합니다. 시도마다 경로의 홉 수만큼 TTL 예산을 차감합니다. 각 노드는 `(source, message_id)`와 내용 지문으로 처리한 메시지를 기억해, 같은 메시지가 다시 오면 다시 전달하지 않고 기존 ACK를 돌려줍니다(같은 ID에 다른 내용은 거부). | 최대 재시도 3회(최대 4회 시도) · TTL 3층 16, 10층 48 · [`reliable.py`](src/exit_link/communication/reliable.py) · [`node.py`](src/exit_link/communication/node.py) |

10층 연구에서는 같은 메커니즘에 상시 연결 Heartbeat(Persistent Heartbeat, 0.1초 주기)와 6초 전달 마감을 더했습니다. 10층 설정의 정본은 [10층 본 실험 설계 §3](docs/ten-floor-main-study-design.md)과 [보완 연구 설계 §2](docs/ten-floor-robust-study-design.md)에 있습니다.

### 3층 노드 구성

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

### 장애 감지와 자동 우회 흐름 (3층 사례 `t010`)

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

## 3. 실제 시스템

```mermaid
flowchart LR
    subgraph LOCAL["로컬 실험 환경 (127.0.0.1)"]
        UI["React 대시보드<br/>Vite dev server :5173<br/>?profile=3f / 10f"]
        API3["FastAPI · 3층<br/>exit_link.main :8000"]
        API10["FastAPI · 10층<br/>EXIT_LINK_PROFILE=10f :8010"]
        N3F["TCP 노드 6개<br/>N1~N6 · 링크 7개"]
        N10F["TCP 노드 20개<br/>N1~N20 · 링크 28개<br/>:9101~9120"]
        DB[("SQLite 이력<br/>(선택)")]
        UI <-->|"REST · WebSocket"| API3
        UI <-->|"REST · WebSocket"| API10
        API3 <-->|"TCP 프레임"| N3F
        API10 <-->|"TCP 프레임"| N10F
        API3 -.-> DB
        API10 -.-> DB
    end
    subgraph PUBLIC["공개 배포 (읽기 전용 · 3층/10층 선택)"]
        V["Vercel<br/>3층·10층 React 화면"]
        S["10층 정적 건물·REPLAY·연구 JSON"]
        R["Render<br/>3층 exit_link.public_app<br/>GET · Origin 제한 WebSocket"]
        V -->|"3층: HTTPS GET · WSS"| R
        V -->|"10층: 정적 데이터"| S
    end
```

- **한 API 프로세스는 한 프로필만 제공합니다.** 3층 API(기본 포트 8000)와 10층 API(`EXIT_LINK_PROFILE=10f`, 프론트엔드 기본 연결 포트 8010)는 별도 프로세스이며, 화면도 한 세션에 한 프로필만 봅니다. 3층 기록을 10층으로 표시하지 않습니다.
- **LIVE TCP 노드와 실험 제어는 로컬 전용입니다.** 실험 제어는 기본 비활성화이며, 별도 활성화와 32자 이상 제어 토큰이 필요합니다.
- **연구 실행기는 대시보드와 별개입니다.** `scripts/run_ten_floor.py`, `scripts/run_ten_floor_robust.py`가 셀마다 노드를 새로 띄우고 정리하며, 포트는 실행기가 다시 할당합니다.
- **공개 배포**는 3층 읽기 전용 API·저장 기록과 10층 정적 건물·저장 기록·연구 결과를 제공합니다. 10층 공개 화면은 API·WebSocket·방문자 localhost에 연결하지 않습니다. 공개 TCP 노드와 실험 제어 라우트는 없으며 `render.yaml`은 3층 `public_app`을 실행합니다.

### 기술 구성

| 영역 | 사용 기술 |
| --- | --- |
| **Backend** | Python 3.12, FastAPI, Uvicorn, WebSocket, Pydantic, NetworkX, 독립 TCP 노드 프로세스, Heartbeat 장애 감지, 자동 경로 선택, ACK·재전송·TTL·중복 방지 |
| **Frontend** | React 18, TypeScript, Vite 8, Tailwind CSS, Three.js / React Three Fiber, React Flow, Recharts |
| **검증** | pytest, 프론트엔드 타입·레이아웃·상태·연구 데이터·재생 검증 스크립트 |
| **저장** | SQLite 이력(선택), 저장된 REPLAY JSON, 분석 JSON |
| **배포** | Vercel(3층·10층 프론트엔드와 10층 정적 기록), Render(3층 읽기 전용 API) |

## 4. 3층에서 10층으로

10층 확장은 3층 코드·설정·결과를 그대로 두고 **프로필**을 추가하는 방식으로 만들었습니다. 10층 통신망의 N1~N6과 링크 7개는 3층 통신망과 같습니다([`communication_10f.json`](src/exit_link/data/simulation/communication_10f.json)).

| | 3층 | 10층 |
| --- | --- | --- |
| 건물 · 통신망 ID | `SYNTHETIC_BUILDING_01` · `SYNTHETIC_NETWORK_01` | `SYNTHETIC_BUILDING_10F` · `SYNTHETIC_NETWORK_10F` |
| 노드 · 링크 | 6 · 7 | 20 · 28 |
| 기본(고정) 경로 | N1 → N2 → N4 (2홉) | 동쪽 축 N1 → N2 → N4 → … → N18 → N20 (10홉) |
| 저장된 재생 사례 | `frontend/public/replay/` | `frontend/public/replay-10f/` (10층 본 실험 basic·supplementary 블록 0의 10개 사례) |
| 화면 주소 | 기본 | `?profile=10f` |

**10층 통신망 (사다리형, 층마다 서쪽·동쪽 노드)**

```mermaid
flowchart BT
    N1(["N1 · 출발지<br/>1F 서"]) === N2["N2<br/>1F 동"]
    N1 --- N3["N3 · 2F 서"]
    N2 === N4["N4 · 2F 동"]
    N3 --- N4
    N3 --- N5["N5 · 3F 서"]
    N4 === N6["N6 · 3F 동"]
    N5 --- N6
    N5 --- N7["N7 · 4F 서"]
    N6 === N8["N8 · 4F 동"]
    N7 --- N8
    N7 --- N9["N9 · 5F 서"]
    N8 === N10["N10 · 5F 동"]
    N9 --- N10
    N9 --- N11["N11 · 6F 서"]
    N10 === N12["N12 · 6F 동"]
    N11 --- N12
    N11 --- N13["N13 · 7F 서"]
    N12 === N14["N14 · 7F 동"]
    N13 --- N14
    N13 --- N15["N15 · 8F 서"]
    N14 === N16["N16 · 8F 동"]
    N15 --- N16
    N15 --- N17["N17 · 9F 서"]
    N16 === N18["N18 · 9F 동"]
    N17 --- N18
    N17 --- N19["N19 · 10F 서"]
    N18 === N20(["N20 · 목적지<br/>10F 동"])
    N19 --- N20
```

링크 28개는 `communication_10f.json`과 같고, 배치는 Mermaid 자동 배치라 같은 층 노드가 비스듬히 보일 수 있습니다. 굵은 선이 기본 경로 P(동쪽 축)입니다. 352셀 보완 연구의 Backup-Route가 쓰는 백업 경로 B는 서쪽 축 N1 → N3 → … → N19 → N20입니다.

## 5. 기능 소개

| 10층 Network Monitor | 10층 Replay |
| --- | --- |
| ![10층 Network Monitor — basic-t006 재생: N10 장애, N9–N11–N12 우회](docs/images/10f-network-monitor.png) | ![10층 Replay — basic-t006 실험 기록 재생 분석](docs/images/10f-replay.png) |
| 20개 노드를 층별로 펼친 토폴로지 위에 장애(빨간색)·우회 경로·ACK를 표시합니다. 노드 배지는 저장된 기록 기준입니다. | 저장된 기록의 타임라인·이벤트 인스펙터(151개 이벤트)·메시지별 결과를 시각순으로 재생합니다. |

<sub>두 화면 모두 저장된 사례 `basic-t006` 재생이며 실시간 측정이 아닙니다. 로컬 실행 화면에서 캡처했습니다.</sub>

| 화면 | 설명 |
| --- | --- |
| **Overview** | 시스템 소개, LIVE 상태와 저장된 사례·연구 결과를 구분해 표시 |
| **Digital Twin** | Three.js 3D 건물·층별 표시, LIVE / REPLAY / CINEMATIC |
| **Network Monitor** | 통신 노드와 링크, 전달 경로·장애·ACK 흐름 시각화 |
| **Simulation Lab** | 실험 시작, 노드 장애·복구, 안내 전송 제어 (기본 비활성화) |
| **Analytics** | 저장된 연구 결과. 3층: `fair_retry_v1`(기본), `aligned_v3`(`?study=aligned_v3`). 10층: 400셀 본 실험(기본), 352셀 보완 연구(`&tfstudy=robust`) |
| **Replay** | 기록된 실험 사례의 타임라인과 사건별 재생 |
| **Story** | 정상 통신 → 장애 → 우회 경로 → ACK → 연구 결과를 보여 주는 스크롤형 발표 화면 |

<details>
<summary><b>3층 화면 (공개 데모에서 캡처)</b></summary>

| Network Monitor | Story |
| --- | --- |
| ![Network Monitor — 저장된 사례 t010: N2 장애 후 N1→N3→N4 우회 경로로 3개 메시지 모두 ACK 수신](docs/images/network-monitor.png) | ![Story — 03 우회 전달 장면](docs/images/story.png) |
| 저장된 사례 `t010`. 중계 노드 N2(빨간색) 장애 후 N1 → N3 → N4 경로로 전달되어 ACK 3/3을 수신했습니다. | 정상 통신 → 장애 → 우회 → ACK → 연구 결과를 스크롤로 따라가는 발표 화면 |

| Digital Twin | Replay |
| --- | --- |
| ![Digital Twin — t010 재생 중인 3D 건물](docs/images/digital-twin.png) | ![Replay — t010 실험 기록 재생 분석](docs/images/replay.png) |
| Three.js 3D 건물 위에 노드 상태와 메시지 경로를 표시 (LIVE / REPLAY / CINEMATIC) | 저장된 실험 기록의 타임라인·이벤트 인스펙터·메시지별 결과를 시각순으로 재생 |

공개 데모([exit-link-mu.vercel.app](https://exit-link-mu.vercel.app/))는 저장된 실험 기록을 재생하며 실시간 측정이 아닙니다.

**3층 저장된 재생 사례:** `t012` 정상 전달, ACK 3/3 · `t010` N2 장애 후 N3 경유 우회, ACK 3/3 · `t000` 복수 장애 조건에서 고정 경로 전달 실패, ACK 0/3. 재생 사례는 저장된 기록이며, 통계 비교는 별도의 저장된 실험 데이터에 근거합니다. 사례를 성능 표본으로 합산하지 않습니다.

</details>

## 6. 실험 결과

네 연구는 **설계·기준선·지표가 서로 다르므로 합산하거나 하나의 표로 비교하지 않습니다.** 모두 단일 Windows PC의 loopback TCP 실험입니다.

| 연구 | 건물 | 규모 | 비교 방식 | 위치 |
| --- | --- | --- | --- | --- |
| [`aligned_v3`](#61-3층--aligned_v3-초기-비교) | 3층 | 714개 메시지 | Fixed(재시도 없음) vs EXIT-LINK | 초기 비교 |
| [`fair_retry_v1`](#62-3층--fair_retry_v1-최종-공정-비교) | 3층 | 480셀 | Fixed + Retry vs EXIT-LINK (같은 재시도 예산) | 3층 최종 결론 |
| [`ten_floor_v1`](#63-10층--ten_floor_v1-본-실험-400셀) | 10층 | 400셀 = 기본 320 + 보완 80 | Fixed + Retry vs EXIT-LINK | 사전 등록 |
| [`ten_floor_robust_v1`](#64-10층--ten_floor_robust_v1-보완-연구-352셀) | 10층 | 352셀 | Fixed + Retry · Backup-Route · Reactive-Reroute · EXIT-LINK | 사전 등록 · 독립 감사 |

두 10층 연구는 서로 다른 질문을 위한 별개의 실험입니다. 400셀과 352셀을 더하지 않으며, 352셀 연구는 400셀 연구를 고치거나 개선한 재실행이 아니라 다른 기준선을 추가한 별도 연구입니다.

### 6.1 3층 — `aligned_v3` 초기 비교

2026-10-21에 수집한 초기 비교입니다. Fixed에 재시도가 없는 조건으로 **Fixed 210/714 (29.4%)**, **EXIT-LINK 487/714 (68.2%)**, 차이 **+38.8%p**입니다. 비교 조건이 달라 3층 최종 결론에는 `fair_retry_v1`을 사용합니다. 분석 기준·제외 조건·제한 사항은 [연구 준비 문서](docs/aligned-v3-readiness.md)를 확인하세요.

### 6.2 3층 — `fair_retry_v1` 최종 공정 비교

> 2026-11-16 측정(KST) · 단일 PC loopback TCP · 가상 6노드 · 사전 등록 분석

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

<sub>※ Fixed + Retry의 CI 폭이 0인 이유: 8개 조건 각각에서 모든 블록이 성공하거나 모두 실패해, 조건 안에서 다시 뽑아도 평균이 바뀌지 않습니다. 표본 안에 변이가 없었다는 뜻이며 불확실성이 없다는 뜻이 아닙니다.</sub>

<details>
<summary><b>장애 조건별 결과 · 공통 조건 · 보조 지표 · 원본 무결성</b></summary>

**공통 조건:** 재시도 위치 N1, 재시도 간격 0초, 홉 타임아웃 1.5초, 클라이언트 마감 6초, 관측 창 9초, TTL 16. 장애 주입·재시작·전송 시각은 두 방식이 같은 시간표를 사용합니다.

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

**원본 무결성** (원본은 `.gitignore` 대상이며 별도 백업에 보관)

| 대상 | 파일 수 · 크기(파일 내용) | 해시 목록 SHA-256 |
| --- | --- | --- |
| 원시 데이터 `data/measured/fair-retry/main-33919897/` | 4,921개 · 724,009,752 B | `727998b35e581519c4168b16a22ef4bf392e21d73017acd2bdc0849d58f6e565` |
| 분석 결과 `outputs/fair-retry-main-20261116/` | 4개 · 9,075 B | `e7f12f3e23856e3a4a4e66c31251dfd34863d4edab2e8ff13bf1d2a1b7fb3dbd` |

해시 목록 형식, `plan.json`·설계 해시, 재분석 절차는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

</details>

두 3층 결과 모두 로컬 loopback 실험 결과일 뿐 실제 재난 환경의 성공률이나 대피 완료율을 의미하지 않습니다.

### 6.3 10층 — `ten_floor_v1` 본 실험 (400셀)

> 2026-12-01 사전 등록 · 원본 `data/measured/ten-floor/main-20261201` · 코드 커밋 `1bf4697` · [설계 문서](docs/ten-floor-main-study-design.md)

Fixed + Retry와 EXIT-LINK의 **N1 → N20 전달**을 재시도 횟수·TTL·마감·장애 시점을 같게 맞춰 비교했습니다. 1차 지표는 전송 시작 후 **6초 안에 N20의 실제 수신 기록**이 있는지이며, 6초 이후 도착은 성공으로 세지 않습니다. 장애 노드 N10은 Fixed + Retry의 고정 경로 위에 있으므로 결과는 조건별로만 해석합니다.

**기본 비교 (`basic`, 320셀 · 960개 메시지)** — 조건마다 20블록, 방식별 60개 메시지

| 조건 | 장애 시점 | Fixed + Retry | EXIT-LINK |
| --- | --- | ---: | ---: |
| 정상 | — | 60/60 | 60/60 |
| 단일 장애 (N10) | 전송 전 | 0/60 | 60/60 |
| 단일 장애 (N10) | 전송 중 | 0/60 | 60/60 |
| 연속 장애 (N10, +1초 N12) | 전송 전 | 0/60 | 60/60 |
| 연속 장애 (N10, +1초 N12) | 전송 중 | 0/60 | 60/60 |
| 재시작 (N10, +1초 재시작) | 전송 전 | 40/60 | 60/60 |
| 재시작 (N10, +1초 재시작) | 전송 중 | 40/60 | 60/60 |
| 경로 없음 (N9·N10) | 전송 전 | 0/60 | 0/60 |

**보완 비교 (`supplementary_equal_pause`, 80셀 · 240개 메시지)** — 두 방식 모두 매 재시도 전 정확히 0.5초 대기

| 조건 | 장애 시점 | Fixed + Retry | EXIT-LINK |
| --- | --- | ---: | ---: |
| 재시작 | 전송 전 | 60/60 | 60/60 |
| 재시작 | 전송 중 | 60/60 | 60/60 |

- 기본 비교의 재시작 조건에서 Fixed + Retry가 40/60이었던 것은 **즉시 재시도** 설정과 관련이 있었습니다. 재시도 전 대기를 같게(0.5초) 맞춘 보완 비교에서는 두 방식이 같았습니다. 기본·보완 비교는 다른 시간대에 실행했으므로 이 계획 간 비교는 탐색적입니다.
- 차이가 있는 6개 조건에서 모든 블록의 차이가 같아 bootstrap 구간 폭이 0입니다("표본 안에서 변이가 없음"). 부호 검정 Holm 보정 p = 1.5×10⁻⁵(각 조건).
- 이 연구의 Fixed + Retry는 항상 동쪽 축으로만 보내는 약한 기준선입니다. 이 한계 때문에 아래 352셀 연구를 별도로 설계했습니다.
- 유효 셀 400/400, 중단 0. 실행기 자체 감사: basic 14,478개 검사 · supplementary 3,258개 검사, 불일치 0. (이 연구는 별도 독립 감사를 하지 않았습니다.)

### 6.4 10층 — `ten_floor_robust_v1` 보완 연구 (352셀)

> 2026-12-03 사전 등록(FROZEN) · 실행 `main-20261203-1809` · 코드 커밋 `9d45744` · [설계 문서](docs/ten-floor-robust-study-design.md) · 가설 검정 없음(구조적으로 정해지는 결과에 p값을 붙이지 않음)

EXIT-LINK의 장점이 **Heartbeat 사전 정보**에서 오는지, **실패 후 재경로**에서 오는지, **약한 기준선** 때문인지 구분하기 위해 더 강한 기준선 두 개를 추가했습니다. 모든 방식이 같은 재시도 대기(0.5초), 최대 4회 시도, 6초 마감, TTL 48을 씁니다.

| 방식 | 경로 선택 | Heartbeat |
| --- | --- | --- |
| Fixed+Retry (F) | 항상 동쪽 축 P | 끔 |
| Backup-Route (B) | P가 실패하면 미리 정한 서쪽 축 B | 끔 |
| Reactive-Reroute (R) | 자기 실패 응답에서 추론한 노드·링크를 빼고 정적 최단 경로 | 끔 |
| EXIT-LINK (E) | Heartbeat 링크 상태로 첫 시도부터 경로 선택 | 켬 |

16개 세부 조건 × 4방식, 88블록 = 352셀(1,056개 메시지). 352셀 모두 완료, 중단·재실행 0, 비교 불가 2셀(0.57%).

![10층 Analytics — 352셀 보완 연구 핵심 결과와 16조건 × 4방식 도착 표](docs/images/10f-analytics-robust.png)

**전체 도착 (6초 안 N20 도착 · 비교 가능한 셀)**

| 방식 | 도착 / 메시지 | 비율 | 95% CI (Clopper–Pearson) |
| --- | ---: | ---: | --- |
| Fixed+Retry | 112 / 264 | 42.4% | 36.4–48.6% |
| Backup-Route | 216 / 264 | 81.8% | 76.6–86.3% |
| Reactive-Reroute | 249 / 261 | 95.4% | 92.1–97.6% |
| EXIT-LINK | 249 / 261 | 95.4% | 92.1–97.6% |

이 비율은 이 연구의 16개 조건 구성(조건마다 블록 4 또는 8)에서 메시지를 합한 값입니다. 조건 구성에 따라 달라지며 일반적인 재난 통신 성공 확률이 아닙니다.

**핵심 결과**

1. **도착률: Reactive-Reroute = EXIT-LINK.** 두 방식이 모두 비교 가능한 공통 **86블록 258메시지**에서 성공·실패가 메시지마다 하나도 다르지 않았습니다(불일치 0). 도착률로는 EXIT-LINK의 우위를 주장할 수 없습니다.
2. **사전 장애 감지(C2)에서 전달 시간 단축.** N10을 t0에 멈추고 메시지 1을 1초 뒤에 보낸 조건에서, EXIT-LINK는 처음부터 우회해 메시지 1의 실패 시도가 없었습니다(8셀 모두 첫 시도 성공). 대응 블록 평균 차이(EXIT-LINK − X, 8블록, 95% 블록 bootstrap): **Backup −815.1 ms [−820.6, −808.6]**, **Reactive −816.7 ms [−823.1, −809.8]**, 즉 약 815–817 ms 짧았습니다. 메시지 1 중앙값은 Backup 832.7 ms, Reactive 832.8 ms, EXIT-LINK 13.5 ms입니다.
3. **연속 장애(C4): 두 번째 장애는 각 방식의 경로에 똑같이 작용하지 않았습니다.** 붙잡힌 메시지의 다음 홉이 방식마다 달라, 두 번째 장애가 실제로 끊은 경로도 달랐습니다. C4-N12의 두 번째 장애는 Reactive·EXIT-LINK의 경로(N11 → N12)를 끊었고 Backup의 경로(N11 → N13)는 끊지 않았습니다. **따라서 C4-N12에서 Backup이 빠른 것은 연속 장애에 더 잘 대응해서가 아닙니다.** 반대로 C4-N13에서는 Backup의 경로만 끊겨 Backup의 메시지 1이 0/8이었습니다.
4. **비용: Heartbeat 제어 트래픽.** EXIT-LINK 셀당 Heartbeat 제어 트래픽 중앙값은 **31,273,847 B(31.27 MB)**, probe 4,964회, TCP 연결 157회(Backup·Reactive 35회)입니다. 바이트 수는 **애플리케이션 프레임 기준이며 패킷 바이트가 아닙니다.** 관측 창 11초 기준이고, 다른 세 방식의 제어 트래픽은 0입니다.

![10층 Analytics — C2 메시지 1 전달 시간과 C4 두 번째 장애가 끊은 경로](docs/images/10f-analytics-c2-c4.png)

<details>
<summary><b>조기 우회 · 오탐 · 제외 셀 · 민감도 · C4 실현 기준 · C5 재시작</b></summary>

**조기 우회 7셀 (EXIT-LINK).** 장애 직후 지속 연결이 끊기면(약 2 ms) 이웃이 `suspect`(2–95 ms)가 되고, `up`이 아닌 링크는 경로 그래프에서 빠집니다. 그래서 `down` 판정(230–366 ms) 전에 첫 시도가 기본 경로가 아닌 경로로 나간 셀이 7개 있었습니다. 이 중 **2셀(t034, t113)은 첫 시도에 성공**했고(백업 쪽으로 완전히 우회), **5셀(t073, t197, t225, t239, t343)은 첫 시도에 실패**했습니다(N9 → N10, 즉 멈춘 노드를 지나는 우회). 5셀 모두 재시도로 메시지 1을 전달했습니다.

**오탐(false down).** 비교 가능한 셀에서 0건입니다. 제외 셀 t046에서는 18건이 있었습니다(4.4–4.9초 무렵 여러 노드 로그가 0.6–1.7초 동시에 멈춤). "오탐 0건"은 비교 가능한 셀에 한정한 표현입니다.

**제외 셀 2개** (사전 등록 §5 기준, 재실행하지 않음)

| 셀 | 조건 · 방식 | 사유 | 메시지 |
| --- | --- | --- | --- |
| t027 | C4-second-N12 · Reactive-Reroute · 블록 6 | 정리 단계 N1 `shutdown_unconfirmed` | 3/3 성공 |
| t046 | C1-single-N10 · EXIT-LINK · 블록 3 | 정리 단계 N2 `shutdown_unconfirmed` | 3/3 성공 |

두 셀 모두 프로세스는 종료되고 포트는 반환되었습니다. **민감도 분석**(두 셀 포함): Reactive-Reroute·EXIT-LINK 모두 252/264로 결론이 같습니다. 88블록 264메시지 전체에서도 두 방식의 불일치는 0입니다.

**C4 실현 기준.** 사전 등록 기준(메시지 1이 N11에 붙잡힌 동안 두 번째 장애 + 첫 시도가 P 경로)으로 EXIT-LINK의 실현은 C4-N12 7/8(t343 미실현), C4-N13 7/8(t113 미실현)입니다. 실제로 노출된 셀(붙잡힌 메시지의 다음 홉이 멈춘 노드): C4-N12 → Reactive 8, EXIT-LINK 7, Backup 0 · C4-N13 → Backup 8, Reactive 0, EXIT-LINK 0.

**C5 재시작.** D0.5·D1.0에서는 네 방식 모두 메시지 1이 8/8이었습니다. D2.0에서 Fixed+Retry의 메시지 1은 0/8이었는데, 마지막(4번째) 시도가 2.49–2.53초에 시작된 반면 재시작한 노드의 기동 완료는 2.66초 이후였기 때문입니다(최대 4회 시도 정책).

**조건별 결과.** 16조건 × 4방식 표는 위 Analytics 화면에 있습니다. 예: 경로 없음(C6)은 네 방식 모두 0/12, 이중 장애 N10+N13(C7)은 Fixed·Backup 0/12, Reactive·EXIT-LINK 12/12입니다.

</details>

**원본과 화면 데이터.** 원본 `data/measured/ten-floor-robust/main-20261203-1809`(git 미추적)의 `plan.json`·`analysis.json`·`mechanism.json`·`MANIFEST.sha256` SHA-256은 화면 데이터 [`ten-floor-robust-study.json`](frontend/src/data/study/ten-floor-robust-study.json)의 `provenance`에 기록되어 있습니다. 화면 데이터는 [`scripts/build_ten_floor_robust_web.py`](scripts/build_ten_floor_robust_web.py)가 원본을 읽기만 해서 만듭니다.

## 7. 독립 감사 (352셀)

2026-12-04에 352셀 결과를 실행 코드와 별도로 작성한 스크립트로 감사했습니다. 원본은 읽기 전용으로만 다뤘고, 감사 스크립트·로그는 저장소 밖(`Documents\EXIT-LINK-AUDIT\audit352-20261204`)에 보관했으며 저장소에 포함하지 않습니다.

| 항목 | 결과 |
| --- | --- |
| 원본 무결성 | 원본·백업 **8,547 / 8,547** 파일 SHA-256 감사 전후 일치 |
| 재계산 | 1,056개 메시지를 원시 로그에서 다시 계산(N20 수신 독립 재계산 포함), **불일치 0** |
| E = R | 공통 86블록 258메시지 불일치 0 |
| C2 | E − B −815.1 ms, E − R −816.7 ms 재현 |

감사는 데이터 오류를 찾지 못했고, 다음 네 가지는 해석과 서술을 바로잡아야 할 사항으로 보고했습니다. 이 README와 Analytics 화면은 이를 반영했습니다.

1. `analysis.json`의 C4 '실현'에 사전 등록 조건(첫 시도 우회 = 미실현)이 빠져 있음 → 사전 등록 기준으로 서술(6.4)
2. 조기 우회 7셀(2 성공 · 5 실패)
3. 제외 셀 t046의 오탐 18건 → "오탐 0건"은 비교 가능한 셀 한정
4. 제외 셀 2개의 사유는 `trial.json`에만 있고 `analysis.json`에는 `null`

감사 보고서 `AUDIT_FINDINGS.md`의 SHA-256 `516121881ed27e1afb5901431356ca925e37c8be365f42a8b4b06c396be1c616`은 화면 데이터의 `provenance.audit`에도 기록되어 있습니다.

## 8. 한계

- **실제 재난이나 외부 네트워크에서 검증하지 않았습니다.** 모든 통신 실험은 단일 Windows PC의 loopback(127.0.0.1) TCP에서 수행했습니다. 실제 무선 통신, 네트워크 지연·손실, 다중 장비 환경은 검증하지 않았습니다.
- 건물 배치·노드 위치·위험 시나리오는 가상 데이터이며, 실제 화재·재난 현장이나 대피 안전성을 검증하지 않았습니다.
- 장애는 노드 프로세스 종료(kill)와 재시작으로만 주입했습니다. 부분 손실, 지연, 링크 단위 장애는 다루지 않았습니다.
- 10층 결과는 사다리형 20노드, 출발·목적지 한 쌍(N1 → N20), 사전 등록한 타이머 설정에 한정됩니다. 3층 결과는 8개 장애 조건과 6노드 토폴로지에 한정됩니다. 다른 토폴로지·노드 수로 일반화하지 않습니다.
- 3층 `fair_retry_v1`과 10층 400셀의 기준선(Fixed + Retry)은 항상 같은 경로로 재시도하는 약한 기준선입니다. 352셀 연구에서 더 강한 기준선(Reactive-Reroute)과 비교했을 때 **도착률 차이는 없었습니다.**
- EXIT-LINK의 Heartbeat는 셀당 약 31 MB(애플리케이션 프레임 기준, 11초 관측 창)의 제어 트래픽을 씁니다. 실제 저대역 무선망에서 감당할 수 있는지 검증하지 않았습니다.
- 표본은 작습니다(10층 조건당 블록 4–20개). 구간이 넓거나 폭이 0인 경우 그대로 보고했습니다.
- 실제 TCP 재시작·복구 테스트는 Windows 기준입니다. Linux/macOS에서는 TIME_WAIT 포트 재바인딩 때문에 일부가 실패합니다.

## 9. 실행 방법

Windows PowerShell에서 **프로젝트 루트**에서 실행합니다. Python 3.12와 Node.js **20.19.0 이상(20 계열) 또는 22.12.0 이상**이 필요합니다(Vite 8의 `engines`; Node 21은 지원 범위 밖입니다). 3층·10층 프로필은 현재 `main`에 포함되어 있습니다.

```powershell
git clone https://github.com/soojiniya/exit-link.git
cd exit-link
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

**터미널 1 — 3층 백엔드 (읽기 전용, 실험 제어 비활성화)**

```powershell
$env:EXIT_LINK_PERSISTENCE_ENABLED = '0'
Remove-Item Env:EXIT_LINK_PROFILE, Env:EXIT_LINK_ENABLE_EXPERIMENTS, Env:EXIT_LINK_CONTROL_TOKEN -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m uvicorn exit_link.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers --ws-max-size 4096
```

**터미널 2 — 10층 백엔드 (읽기 전용, 별도 프로세스)**

```powershell
$env:EXIT_LINK_PROFILE = '10f'
$env:EXIT_LINK_PERSISTENCE_ENABLED = '0'
Remove-Item Env:EXIT_LINK_ENABLE_EXPERIMENTS, Env:EXIT_LINK_CONTROL_TOKEN -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m uvicorn exit_link.main:app --host 127.0.0.1 --port 8010 --workers 1 --no-proxy-headers --ws-max-size 4096
```

**터미널 3 — 프론트엔드**

```powershell
cd frontend
npm ci
npm run dev
```

| 주소 | 내용 |
| --- | --- |
| http://127.0.0.1:5173 | 3층 (기본) |
| http://127.0.0.1:5173/?profile=10f | 10층 (선택한 프로필은 브라우저에 저장되며, 화면 상단 3F / 10F로 전환) |
| http://127.0.0.1:5173/analytics?profile=10f&tfstudy=robust | 10층 352셀 보완 연구 |

- API는 `http://127.0.0.1:5173`·`http://localhost:5173` Origin만 허용합니다. 다른 포트로 API를 띄우면 `VITE_API_ORIGIN`(3층)·`VITE_API_ORIGIN_10F`(10층)으로 프론트엔드의 연결 주소를 바꿉니다.
- 읽기 전용 백엔드는 TCP 노드를 시작하지 않으므로 LIVE 노드 상태는 관측되지 않습니다. 저장된 REPLAY·STORY·연구 결과는 화면에 포함되어 있지만, 10층 건물 데이터를 쓰는 Digital Twin·Network Monitor에는 10층 백엔드가 필요합니다.
- LIVE 노드 실행과 장애 제어(실험 제어 토큰 필요)는 [프론트엔드 가이드](frontend/README.md)를 따릅니다. 10층 LIVE는 노드 프로세스 20개를 띄웁니다.

<details>
<summary><b>테스트 · 데이터 검증 · 빌드</b></summary>

```powershell
.\.venv\Scripts\python.exe -m pytest
Set-Location frontend
npm ci
npm run verify
npm run build
```

| 명령 | 내용 | 새 clone에서 |
| --- | --- | --- |
| `npm run verify` | 타입·레이아웃·상태·건물 재시도·공개 모드·반응형 + 10층 400셀·352셀 화면 데이터 정적 검사 | 통과 |
| `npm run verify:fair-retry` | `fair_retry_v1` 요약 JSON 정적 검사. 분석 폴더를 복원하면 `-- --analysis outputs/fair-retry-main-20261116`으로 SHA-256까지 대조 | 정적 검사 통과 |
| `npm run verify:ten-floor-source` · `npm run verify:ten-floor-robust-source` | 10층 화면 데이터를 원본(`data/measured/...`)과 대조 | 원본 필요 |
| `npm run verify:study` · `npm run verify:replay` | 별도 보관 원본과 해시 대조 | 원본 필요 |

실제 노드 프로세스를 띄우는 pytest는 기본으로 건너뛰며, `EXIT_LINK_FAIR_REAL_TCP=1`(3층 fair_retry), `EXIT_LINK_10F_REAL_TCP=1`(10층 노드 20개), `EXIT_LINK_ROBUST_REAL_TCP=1`(10층 보완 연구)로 켭니다. 실제 TCP 테스트는 Windows에서 검증되었습니다. Linux/macOS에서는 노드 종료 직후 같은 포트에 다시 바인딩하지 못해(TIME_WAIT) 재시작·복구를 포함한 일부 실제 TCP 테스트가 실패합니다. 실제 TCP 테스트를 포함하는 Windows 전체 검증은 `.\.venv\Scripts\python.exe scripts\verify_stage5.py`이며 localhost 바인딩과 별도 결과 디렉터리를 사용합니다. 원본 복원 경로·SHA-256·재분석 명령은 [제출 재현성 가이드](docs/submission-reproducibility.md), 10층 실험 재현 명령은 각 설계 문서에 있습니다.

백엔드 테스트 및 운영 관련 상세 절차는 [프론트엔드 가이드](frontend/README.md), [Windows 검증 보고서](docs/windows-validation-report.md)(2026-10-21 기록), [5단계 API 가이드](docs/stage-5-api-guide.md)에 있습니다.

</details>

### 공개 웹 데모 관련 안내

공개 Vercel 사이트에서 3층·10층 프로필을 선택할 수 있습니다. 3층은 저장된 REPLAY·CINEMATIC·연구 결과와 Render의 **읽기 전용** API를 사용합니다. 10층은 정적 건물 데이터와 저장된 실험 기록으로 REPLAY·CINEMATIC·STORY 및 Analytics(400셀·352셀)를 제공하며 공개 화면에서 API·WebSocket·방문자 localhost에 연결하지 않습니다. 실제 TCP LIVE 노드와 Simulation Lab의 장애 제어는 로컬 실험 환경에서만 동작합니다. 실험 제어 토큰을 웹 빌드에 포함하지 않습니다. `render.yaml`은 3층 `public_app.py`를 실행하며, Render에서 정확한 HTTPS Origin 환경변수를 별도로 설정해야 합니다. 설정·검증 절차는 [제출 재현성 가이드](docs/submission-reproducibility.md)에 있습니다.

## 10. 검증 기록

다시 실행하지 않은 항목은 **과거 결과**로 표시합니다. 연구 실험(3층 480셀, 10층 400셀·352셀)은 README 작성 때 다시 실행하지 않았습니다.

| 날짜 | 환경 · 대상 | 결과 |
| --- | --- | --- |
| 2026-12-04 | Windows · Python 3.12.10 · Node v24.21.0 · `%TEMP%`의 새 clone(`9d45744`) + 커밋 전 변경분 17개 파일 | 위 실행 방법의 설치 명령 그대로 · pytest **619 passed / 11 skipped**(건너뛴 11개는 실제 노드 프로세스를 띄우는 선택 테스트: 10층 6 · 보완 연구 3 · fair_retry 2) · `npm ci` · `npm run verify` 통과(typecheck · layout 3층 38/0 · 10층 115/0 · state 14 · building-retry 6 · public 13 · responsive 4 · 10층 400셀 화면 데이터 360개 · 352셀 225개) · `verify:fair-retry` 106개 · `npm run build` 통과 · 3층·10층 API를 README와 같은 인자로 임시 포트(58000·58011)에 띄워 `/health` 200, `/api/v1/building` 200(`SYNTHETIC_BUILDING_01` · `SYNTHETIC_BUILDING_10F`), 허용되지 않은 Origin 403 확인 |
| 2026-12-04 | Windows · 작업 트리(352셀 Analytics 반영) | `npm run verify` 통과(10층 400셀 화면 데이터 360개 · 352셀 225개 검사 포함) · `verify:ten-floor-robust-source` 4,561개 · `verify:ten-floor-source` 2,186개 · `verify:study` 4,954개 · `verify:fair-retry` 106개 · `verify:replay` 3,330개 통과 · `npm run build` 통과 · 352셀 원본 manifest 8,547/8,547 |
| 2026-11-29 (과거 결과) | Windows · Python 3.12.10 · Node v24.21.0 · 새 clone · 커밋 `f593465`(3층) | pytest **425 passed / 2 skipped** · fair_retry 실제 TCP 포함(`EXIT_LINK_FAIR_REAL_TCP=1`) **46 passed** · `npm run verify` 통과 · `verify:fair-retry` 정적 106 / 분석 대조 593 통과 · build 통과 · 실험 코드 해시가 `plan.json` 기록과 핵심 파일 10개 일치 |

## 11. AI 활용과 기여

이 프로젝트는 AI 코딩 도구(Claude)를 사용해 개발했습니다. 아래는 저장소 기록과 작업 도구 기록으로 **확인되는 사실만** 적은 것입니다.

- **git 기록** (브랜치 `feature/10-floor-expansion`, 커밋 46개 기준): 작성자가 `Claude`인 커밋 7개, 작성자가 `soojiniya`이면서 `Co-Authored-By: Claude …` 트레일러가 붙은 커밋 18개, 둘 다 없는 커밋 21개입니다. 10층 확장 커밋 13개(`cf91c28` ~ `9d45744`)에는 모두 이 트레일러가 있습니다.
- **커밋 수로 사람과 AI의 기여 비율을 추정하지 않습니다.** 커밋 하나의 작업량과 결정 주체는 커밋 메타데이터로 알 수 없습니다.
- 10층 352셀 Analytics 화면, 352셀 독립 감사 스크립트, 이 README와 10층 스크린샷은 Claude와의 작업 세션에서 작성되었고, 각 단계는 저장소 소유자의 승인 지시를 받아 진행되었습니다(작업 세션 기록 기준).
- 연구 설계는 실행 전에 문서로 고정(사전 등록)했고, 원본 데이터·백업·감사 기록은 SHA-256으로 대조했습니다. 이 README의 수치는 원본 분석 파일과 감사 결과에서 확인한 값만 사용했습니다.

> [!NOTE]
> **저장소 소유자 확인이 필요한 항목** — 근거 자료가 없어 README에 단정하지 않았습니다.
> - 연구 질문·문제 설정과 비교 기준선 선택을 누가 정했는지
> - 사전 등록 설계의 검토·승인과 Windows PC에서의 실험 실행·감독을 누가 했는지
> - 결과 해석과 한계 서술의 최종 판단
> - Claude 표시가 없는 커밋 21개의 작성 방식
> - 발표·보고서 등 저장소 밖의 개인 기여

## 12. 프로젝트 구조 · 문서

```text
frontend/       React · 3D · 네트워크 시각화 · 저장된 사례(public/replay, public/replay-10f)
src/exit_link/  FastAPI · TCP · 장애 감지 · 통신·대피 경로
  communication/    TCP 프레임 · 노드 · ACK·재전송
  fault_detection/  Heartbeat · 이웃 상태 · 링크 상태 공유
  routing/          가용 그래프 · 최단 경로
  experiments/      비교 실험 실행기 (aligned_v3, fair_retry_v1, ten_floor_v1)
  data/simulation/  3층·10층 건물·통신망·시나리오(가상)
src/exit_link_robust/  10층 보완 연구(ten_floor_robust_v1) 방식·실행기
scripts/        실험·검증·분석 실행기, 화면 데이터 생성
tests/          백엔드 테스트
docs/           API 스키마·실험 설계·검증 보고서·README 이미지
data/           공개 가능한 설명 및 샘플 (측정 원본은 git 미추적)
```

| 문서 | 내용 |
| --- | --- |
| [제출 재현성 가이드](docs/submission-reproducibility.md) | 원본 복원 경로, SHA-256, 검증·재분석 명령, 공개 배포 설정 |
| [fair_retry_v1 설계 문서](docs/fair-retry-main-study-design.md) | 3층 최종 공정 비교의 사전 등록 설계 |
| [aligned_v3 연구 준비 문서](docs/aligned-v3-readiness.md) | 3층 초기 비교의 분석 기준·제외 조건·제한 사항 |
| [10층 본 실험 설계](docs/ten-floor-main-study-design.md) | `ten_floor_v1` 400셀 사전 등록 설계·재현 명령 |
| [10층 보완 연구 설계](docs/ten-floor-robust-study-design.md) | `ten_floor_robust_v1` 352셀 사전 등록 설계 |
| [Network Comparison Design](docs/network-comparison-design.md) | 비교 실험 설계 |
| [Stage 5 Report](docs/stage-5-report.md) · [5단계 API 가이드](docs/stage-5-api-guide.md) | 백엔드 API와 실시간 연동 |
| [SQLite Guide](docs/sqlite-persistence-guide.md) | 이력 저장 기능 |
| [Windows 검증 보고서](docs/windows-validation-report.md) | 2026-10-21 Windows 검증 기록 |
| [Frontend](frontend/README.md) | 프론트엔드 구조와 검증 |
