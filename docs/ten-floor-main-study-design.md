# ten_floor_v1 10층 본 실험 사전 설계 (Pre-registration)

- 상태: **본 실험 실행 전 고정 (2026-12-01).** 이 문서의 SHA-256(줄바꿈 LF 정규화)은 모든 본 실험·리허설 `plan.json`의 `preregistration_sha256`에 기록됩니다. 계획을 만든 뒤 이 문서를 고치면 그 계획은 `validate()`에서 거부됩니다. 변경이 필요하면 새 계획을 만들고 변경 이유를 기록합니다.
- 프로토콜: `ten_floor_v1` / 브랜치: `feature/10-floor-expansion`
- 목적: 10층 건물(20개 TCP 노드, 28개 링크)에서 재시도 횟수·TTL·마감·장애 시점을 같게 맞춘 상태로 **Fixed + Retry와 EXIT-LINK의 N1 → N20 전달 성능**을 비교한다.
- 3층 연구(`fair_retry_v1`)와 코드·설정·결과를 섞지 않는다. 합산·비교 표를 만들지 않는다.

## 1. 평가 지표

| 구분 | 정의 |
|---|---|
| **1차 지표 (primary)** | 클라이언트가 메시지 전송을 시작한 시점부터 **6초 이내 목적지 N20의 실제 수신 로그(`received`)** 가 관측됨 |
| **2차 지표 (secondary)** | 전송 시작부터 **6초 이내 송신자 ACK 수신**: 출발 노드가 성공을 보고했고, 클라이언트가 그 응답을 6초 이내에 받음 |
| 별도 기록 | 중복 ACK, 시도별 경로와 결과, 재시도 횟수, 6초 이후 도착(지연 도착), 9초 관측 창 이후 도착, 6초 시도 중단(`deadline_cut`), 대기 중 중복 요청에 합류해 소모된 재시도 |
| 지연 도착 | 6초 이후 도착은 **성공에 포함하지 않는다.** 9초 관측 창은 지연 도착을 확인하는 용도로만 쓴다 |
| 관측 불가 | 목적지 로그를 읽을 수 없는 메시지는 **`unknown`** 으로 분류하고 미도착으로 세지 않는다. 비율은 관측된 메시지로 계산하고, unknown 건수와 최악·최선 경계를 함께 보고한다 |
| 분모 | 두 방식 모두 **같은 판정 규칙과 같은 분모**(분석 대상 블록의 모든 메시지)를 사용한다 |

두 지표 모두 클라이언트 전송 시작 시각(같은 PC의 `perf_counter_ns`)을 기준으로 한다. 출발 노드는 6초가 되면 진행 중인 시도를 끊으므로, 6초 이후에 수행된 재시도나 ACK는 성공이 될 수 없다. 클라이언트는 시도별 기록을 모두 받기 위해 7.5초까지 응답을 기다린다.

## 2. 실험 설계

### 2.1 기본 비교 (design `basic`)

| 조건 | 장애 시점 | 장애 내용 |
|---|---|---|
| normal | none | 장애 없음 |
| single_failure | before_send / inflight | N10 정지 |
| sequential_failures | before_send / inflight | N10 정지, +1초에 N12 정지 |
| restart | before_send / inflight | N10 정지, +1초에 N10 재시작 |
| no_route | before_send | N9·N10 정지 (N1과 N20이 분리됨) |

- 8개 조건 × 2개 방식 × **20회 반복 = 320셀**, 셀당 메시지 3개 → **960개 메시지**
- 조건별·방식별로 따로 보고한다. 정상·장애·재시작·경로 없음 조건을 합산하지 않는다.

### 2.2 공식 보완 비교 (design `supplementary_equal_pause`)

- 조건: restart before_send / restart inflight
- 두 방식 모두 매 재시도 전에 **정확히 0.5초** 대기 (`wait_mode=equal_pause`)
- 2개 조건 × 2개 방식 × **20회 반복 = 80셀**, **240개 메시지**
- 기본 비교와 합산하지 않고 따로 분석한다. 목적: 재시도 간격 때문에 Fixed + Retry의 재시작 조건 결과가 달라지는지 확인

**합계: 400셀, 1,200개 메시지.**

## 3. 공통 설정 (두 방식 동일, 코드 `ten_floor.SETTINGS`에 고정)

| 항목 | 값 |
|---|---|
| 통신망 | `SYNTHETIC_NETWORK_10F` (20노드, 28링크) / 건물 `SYNTHETIC_BUILDING_10F` |
| 출발 → 목적지 | N1 → N20, 초기 경로 동쪽 계단축 N1-N2-N4-…-N18-N20 (10홉) |
| TTL | 48 (시도마다 경로 홉 수만큼 미리 예약) |
| 최대 재시도 | 3회 (최초 전송 제외, 최대 4회 시도), 출발 노드 N1에서만 |
| 재시도 대상 오류 | `connection_failed`, `timeout`, `invalid_response` |
| 메시지 마감 | 6초 (남은 시간이 1.5초 미만이면 새 시도를 시작하지 않음, 진행 중 시도는 6초에 중단) |
| 클라이언트 대기 한도 | 7.5초 |
| 관측 창 | 9초 (장애 기준 시각부터) |
| Hop timeout | 1.5초 |
| Connect timeout | 0.3초 (두 방식 동일) |
| Relay delay | 0초 |
| In-flight hold | N8, 0.3초, `first_transmission` (inflight 셀에서만, 메시지 1의 첫 전송만 지연, 두 방식 동일) |
| 장애 주입 기준 | before_send: 관측 창 시작 시 / inflight: N8이 메시지 1을 붙잡은 시점(`relay_wait`)에 N10 정지 |
| 메시지 송신 시각 | +0.05 / +0.8 / +2.5초 (inflight: 0 / +0.8 / +2.5초), 허용 오차 100ms |
| Heartbeat | Fixed + Retry: 꺼짐 / EXIT-LINK: Persistent Heartbeat, 0.1초 주기, 0.15초 timeout, 실패·복구 2회, state_ttl 6초 |
| 경로 정책 | Fixed + Retry: 항상 초기 경로 / EXIT-LINK: Heartbeat 상태 기반, 정확히 위치가 확인된 실패 링크만 제외 |
| 재시도 대기 (기본 비교) | Fixed + Retry: 즉시 재시도(3층과 동일) / EXIT-LINK: 최대 0.5초 동안 Heartbeat 상태 변화를 확인(정보 수집 동작으로 기록) |

알려진 차이(경로 정책 외): EXIT-LINK만 Heartbeat를 실행하므로 제어 트래픽과 로그 비용이 생기고, 경로가 없으면 `no_route`로 일찍 끝날 수 있다. 장애 노드는 Fixed + Retry의 고정 경로 위에 있다(연구 질문 자체이므로 조건별로만 보고한다).

## 4. 실행 순서와 반복 블록

- **블록** = (조건, 장애 시점, 반복 번호 r). 한 블록에는 두 방식의 셀이 하나씩 연속으로 실행된다.
- 반복 r마다 조건 순서를 seed로 섞고, 각 조건에서 먼저 실행할 방식은 seed로 정한 시작점에서 반복마다 번갈아 바꾼다. → **조건마다 각 방식이 정확히 20회 중 10회 먼저 실행된다.**
- 스케줄은 코드에서 결정적으로 생성되며 아래 해시로 고정한다(테스트가 같은 값을 확인함).

| design | seed | 셀 | 스케줄 SHA-256 |
|---|---|---|---|
| basic | 20261202 | 320 | `f7db290f75eecf955396a03c0ab0ad1a7e4772752e96bae063cfcf3da90e0c7d` |
| supplementary_equal_pause | 20261203 | 80 | `b89785c7a97297c621957dd2b44c3fe62af2a4593ca9c9665af0a09c4ef3bac1` |

- 실행 순서: basic 320셀 → supplementary 80셀. 두 계획은 다른 시간대에 실행되므로 보완 비교의 계획 간 비교(Fixed + Retry 기본 vs 동일 대기)는 **탐색적**으로만 해석한다.
- `prepare-registered`는 이 표의 설정·조건·seed·반복 수만 사용하며 명령줄에서 바꿀 수 없다.

## 5. 셀 판정과 중단·재개 규칙

| 상태 | 정의 | 처리 |
|---|---|---|
| 유효 셀 | 체크포인트됨, `comparable=true` | 분석에 포함 |
| 비교 불가 셀 | 체크포인트됨, `comparable=false` (시각 위반, 정리 실패, 비정상 종료, 노드 시작 실패, 중복 수신 등) | **재실행하지 않는다.** 대응 블록의 두 셀을 1차 분석에서 제외하고 사유를 기록. 민감도 분석에는 포함 |
| 중단 셀 | 폴더는 있으나 체크포인트 없음 (작업자 중지, 충돌, 전원 차단) | 폴더를 수정·삭제하지 않고 `aborted`로 기록, 그 셀의 노드 프로세스만 정리한 뒤 **같은 스케줄 위치를 새 폴더(`tNNN-aK`)에서 1회씩, 최대 2회** 다시 실행 |

- 재개는 `execute --resume`으로만 가능하다. `--resume` 없이 중단 셀이 발견되면 실행을 거부한다.
- 체크포인트된 셀은 다시 실행하지 않는다. 체크포인트 이후 `trial.json`이나 로그 목록이 바뀌면 실행·분석이 거부된다.
- 셀 상태가 `completed`가 아니거나 프로세스 정리가 확인되지 않으면 실행은 그 셀 경계에서 멈춘다(작업자가 확인 후 같은 명령으로 계속).
- 남은 디스크가 5 GiB 미만이면 셀 경계에서 `paused_low_disk`로 멈춘다.
- **중복 집계 방지:** 집계는 스케줄 위치마다 체크포인트된 폴더 1개만 읽고, 해시와 `experiment_id` 유일성을 확인한다. 중단 폴더는 목록으로만 보고한다.
- 사전 계획과 다른 제외·재실행이 생기면 이유를 결과 보고서에 기록한다.

## 6. 통계 방법 (`experiments/ten_floor_analysis.py`, 표준 라이브러리만 사용)

- **분석 단위:** 대응 반복 블록. 같은 셀의 메시지 3개를 독립 표본으로 가정하지 않는다. 셀별 값은 지표 성공 비율(0, 1/3, 2/3, 1; unknown 제외).
- **블록 차이:** d_r = p(EXIT-LINK) − p(Fixed + Retry).
- **조건별 보고:** 방식별 성공 건수/메시지 수, 비율과 95% 블록 bootstrap 신뢰구간, 평균 차이와 95% 백분위 블록 bootstrap 신뢰구간(10,000회, seed `20261204`).
- **검정:** 블록 차이의 부호에 대한 정확 양측 부호 검정(동률 제외). 가정은 블록 간 독립뿐이다. 한 design의 조건들에 Holm 보정을 적용한다(basic 8개, supplementary 2개 각각).
- **해석 규칙:** 모든 블록의 차이가 같아 신뢰구간 폭이 0이면 "표본 안에서 변이가 없음"으로 적고 불확실성이 없다는 뜻으로 쓰지 않는다. 표본이 부족해 구간이 넓으면 그대로 보고한다. 유의하지 않은 결과도 보고한다.
- **민감도 분석:** 비교 불가 셀이 있는 블록까지 포함한 전체 체크포인트 블록의 평균 차이.
- **보완 비교(탐색적):** restart 조건에서 Fixed + Retry 비율의 차이(동일 대기 − 기본), 계획별 블록 독립 bootstrap 95% 구간.
- **기술 통계:** 성공 메시지의 도착 시간·ACK 시간 p50/p90/최대, 지연 도착, 중복 ACK, 재시도 수, 중복 합류로 소모된 재시도, 6초 중단 횟수.

## 7. 자료 분리, 무결성, 백업

- 위치: `data/measured/ten-floor/main-<YYYYMMDD>/basic`, `.../supplementary` (git 미추적). 예비 실험(`pilot*`)·리허설(`rehearsal-*`) 폴더와 다른 이름, 다른 `purpose`(`ten_floor_main_study` / `ten_floor_main_rehearsal` / `ten_floor_fair_retry_pilot`)와 `run_id`를 쓴다. fair_retry 폴더나 다른 연구의 `plan.json` 아래에는 만들 수 없다.
- `plan.json` 기록: `source_sha256`(src 전체), `settings_sha256`, `schedule_sha256`, `registered_schedule_sha256`, `preregistration_sha256`, 셀별 체크포인트 해시.
- 로그: 셀이 끝나면 노드 로그를 gzip으로 **무손실 압축**하고, 압축본을 풀어 원본과 같은지 확인한 뒤 원본 해시·크기를 `p/log_manifest.json`에 기록한다(예비 실험 기준 원본의 약 4~6%).
- 실행 후 `manifest`로 결과 폴더 전체의 SHA-256 목록(`MANIFEST.sha256`)을 만들고, 백업 사본에서 `manifest --verify`로 확인한다.

## 8. 재현 실행 명령 (Windows PowerShell, 승인 후)

```powershell
$Repo = 'C:\Users\User\Documents\Codex\2026-10-20\exit-link-fastapi-python-tcp-socket\outputs\exit-link'
$W    = 'C:\Users\User\Documents\Codex\exit-link-10f-main-<YYYYMMDD>'
$Out  = "$Repo\data\measured\ten-floor\main-<YYYYMMDD>"
git clone --no-hardlinks --branch feature/10-floor-expansion $Repo $W
Set-Location $W; git checkout <커밋 SHA>
C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$R = '.\.venv\Scripts\python.exe'
& $R scripts\run_ten_floor.py prepare-registered --design basic --stage main --dir "$Out\basic"
& $R scripts\run_ten_floor.py prepare-registered --design supplementary_equal_pause --stage main --dir "$Out\supplementary"
& $R scripts\run_ten_floor.py execute --dir "$Out\basic" --max-cells 400           # 완료될 때까지 반복
& $R scripts\run_ten_floor.py execute --dir "$Out\supplementary" --max-cells 400
# 중단되었다면 같은 명령에 --resume을 붙여 재개 (중단 셀은 aborted로 기록)
foreach ($p in 'basic','supplementary') {
  & $R scripts\run_ten_floor.py audit   --dir "$Out\$p" --out "$Out\$p-audit.json"
  & $R scripts\run_ten_floor.py report  --dir "$Out\$p" --out "$Out\$p-report.json"
  & $R scripts\run_ten_floor.py analyze --dir "$Out\$p" --out "$Out\$p-analysis.json"
}
& $R scripts\run_ten_floor.py compare-wait --dir "$Out\basic" --dir2 "$Out\supplementary" --out "$Out\compare-wait.json"
& $R scripts\run_ten_floor.py manifest --dir $Out
robocopy $Out "C:\Users\User\Documents\EXIT-LINK-BACKUP\ten-floor-main-<YYYYMMDD>" /E /COPY:DAT /R:1 /W:1
& $R scripts\run_ten_floor.py manifest --dir "C:\Users\User\Documents\EXIT-LINK-BACKUP\ten-floor-main-<YYYYMMDD>" --verify
```

## 9. 예상 규모

| 항목 | 값 |
|---|---|
| 셀 / 메시지 | 400셀 / 1,200개 (basic 320 / 960, supplementary 80 / 240) |
| 실행 시간 | 셀당 약 26초(예비 실험 실측) → 약 2.9시간 + 분석 |
| 로그 용량 | EXIT-LINK 셀 원본 약 20 MB, Fixed + Retry 약 0.2 MB → 원본 약 4.1 GB, 압축 후 약 0.2 GB |

## 10. 알려진 한계

- 단일 Windows PC의 loopback 통신이며 실제 건물 무선망이 아니다.
- Windows에서 죽은 노드로의 연결은 즉시 거부되지 않고 connect timeout(0.3초)까지 기다린다.
- 장애 대상은 Fixed + Retry의 고정 경로 위에 있으므로 조건별로만 해석한다.
- restart 조건의 Fixed + Retry 결과는 재시도 간격에 민감하다(예비 실험: 즉시 재시도 6/9, 0.5초 대기 6/6). 보완 비교로 따로 보고한다.
- 반복 20회는 조건별 차이를 추정하기 위한 소규모 표본이다. 구간이 넓으면 그대로 보고한다.

## 11. 리허설

본 실험과 같은 design·설정으로 5개 블록 이내의 리허설을 별도 폴더(`rehearsal-*`, purpose `ten_floor_main_rehearsal`)에서 실행해 실행 경로를 점검한다. **리허설 결과는 본 실험에 포함하지 않는다.**
