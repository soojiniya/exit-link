import type { ServerFrame } from '@contracts';
import { call, WS_URL } from '@/api/client';
import { useApp } from '@/store/store';
import type { Snapshot, StreamEvent } from '@/store/types';
import { isPublicDemo, isPublicTenFloor } from '@/domain/mode';
import { currentProfile, profileInfo, profileOfBuilding } from '@/domain/profile';
import type { BuildingView } from '@contracts';

/**
 * WebSocket 스트림 처리 (docs/stage-5-api-guide.md "WebSocket 이벤트 계약").
 * - 연결 직후 snapshot 1개로 상태 교체
 * - 같은 stream_id에서 sequence <= 적용 번호는 무시
 * - 번호가 비면 /events로 보충, reset_required 또는 stream_id 변경이면 /snapshot으로 교체
 * - 공개 읽기 전용 API(exit_link.public_app)에는 /events 가 없으므로 공개 데모에서는 /events 를 부르지 않습니다.
 *   기록 불러오기는 건너뛰고, 번호가 비면 바로 /snapshot 으로 교체합니다.
 * - 서버로는 아무 데이터도 보내지 않음(보내면 1008로 닫힘)
 */
/** 실시간 프레임 묶음 간격(ms). 표시 지연은 이 값 이하이며, 측정값(이벤트 시각)은 서버 기록 그대로입니다. */
const BATCH_MS = 16;

class EventStream {
  private ws: WebSocket | null = null;
  private retry = 0;
  private timer: number | null = null;
  private queue: Promise<void> = Promise.resolve();
  private stopped = false;
  private generation = 0;
  /**
   * 짧은 시간에 몰려 온 프레임을 모아 한 번에 적용합니다(BATCH_MS).
   * 10층(노드 20개) 실험은 Heartbeat 이벤트가 초당 수십 건씩 한꺼번에 도착하는데, 프레임마다 따로 적용하면
   * 같은 순간에 React 동기 렌더가 50번 넘게 이어져 "Maximum update depth exceeded" 경고가 납니다.
   * 순서가 맞는 이벤트는 한 작업 안에서 차례대로 적용하고(렌더 1회로 묶임), 스냅샷·번호 공백·스트림 변경은 기존 handle() 경로를 그대로 씁니다.
   */
  private pending: ServerFrame[] = [];
  private drainTimer: number | null = null;

  start() {
    // 공개 10층은 저장된 기록만 씁니다: WebSocket 을 열지 않습니다(LIVE 는 로컬 실행 전용).
    if (isPublicTenFloor()) return;
    this.generation += 1;
    this.stopped = false;
    this.connect();
  }

  stop() {
    this.generation += 1;
    this.stopped = true;
    if (this.timer) window.clearTimeout(this.timer);
    if (this.drainTimer !== null) window.clearTimeout(this.drainTimer);
    this.drainTimer = null;
    this.pending = [];
    this.ws?.close();
  }

  private connect() {
    const { setConn } = useApp.getState();
    setConn(this.retry === 0 ? 'connecting' : 'reconnecting', useApp.getState().connError);
    let ws: WebSocket;
    try {
      ws = new WebSocket(WS_URL);
    } catch (e) {
      this.scheduleReconnect(`WebSocket 생성 실패: ${(e as Error).message}`);
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
    };
    ws.onmessage = (msg) => {
      let frame: ServerFrame;
      try {
        frame = JSON.parse(String(msg.data)) as ServerFrame;
      } catch {
        return;
      }
      // 프레임 순서를 보장하기 위해 받은 순서대로 모은 뒤 직렬 큐에서 처리합니다.
      this.pending.push(frame);
      if (this.drainTimer === null) {
        const generation = this.generation;
        this.drainTimer = window.setTimeout(() => {
          if (this.stopped || generation !== this.generation) return;
          this.drainTimer = null;
          const frames = this.pending.splice(0);
          this.queue = this.queue.then(() => this.drain(frames, generation)).catch((e) => console.error('[stream]', e));
        }, BATCH_MS);
      }
    };
    ws.onclose = (ev) => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (this.stopped) return;
      const reason =
        ev.code === 1013 ? '클라이언트 큐 초과(1013) — 재접속 후 snapshot으로 복구합니다' :
        ev.code === 1008 ? '정책 위반(1008)으로 종료' :
        ev.code === 1006 ? '백엔드에 연결할 수 없음' : `연결 종료(${ev.code})`;
      this.scheduleReconnect(reason);
    };
  }

  private scheduleReconnect(reason: string) {
    useApp.getState().setConn('reconnecting', reason);
    const delay = Math.min(10_000, 800 * 2 ** this.retry);
    this.retry += 1;
    this.timer = window.setTimeout(() => this.connect(), delay);
  }

  /** 모은 프레임을 순서대로 처리합니다. 순서가 맞는 이벤트는 기다림 없이 연속 적용해 렌더를 한 번으로 묶습니다. */
  private async drain(frames: ServerFrame[], generation = this.generation) {
    for (const frame of frames) {
      if (this.stopped || generation !== this.generation) return;
      if (!this.applyInOrder(frame)) await this.handle(frame);
    }
  }

  /** handle()의 정상 경로(같은 stream_id, 다음 번호 또는 이미 받은 번호)만 동기로 처리합니다. 나머지는 false 를 돌려 handle()로 넘깁니다. */
  private applyInOrder(frame: ServerFrame): boolean {
    if (frame.type === 'snapshot') return false;
    const st = useApp.getState();
    const ev = frame as StreamEvent;
    if (ev.stream_id !== st.streamId) return false;
    if (ev.sequence <= st.sequence) return true;
    if (ev.sequence !== st.sequence + 1) return false;
    st.applyEvent(ev);
    return true;
  }

  private async handle(frame: ServerFrame) {
    const st = useApp.getState();
    if (frame.type === 'snapshot') {
      const fresh = st.streamId !== frame.payload.stream_id;
      st.replaceSnapshot(frame.payload);
      st.setConn('open', null);
      if (fresh) void this.loadHistory(frame.payload.stream_id, frame.payload.sequence);
      return;
    }
    const ev = frame as StreamEvent;
    if (ev.stream_id !== st.streamId) {
      await this.resnapshot();
      return;
    }
    if (ev.sequence <= st.sequence) return;
    if (ev.sequence > st.sequence + 1) {
      await this.fillGap(st.streamId, st.sequence);
      const current = useApp.getState();
      if (ev.stream_id !== current.streamId || current.sequence >= ev.sequence) return;
      if (ev.sequence !== current.sequence + 1) {
        await this.resnapshot();
        return;
      }
    }
    useApp.getState().applyEvent(ev);
  }

  /** 새로 연결한 경우 서버 보관 창(최근 512개)의 이벤트를 기록으로 불러옵니다. */
  private async loadHistory(streamId: string, sequence: number) {
    if (isPublicDemo()) return; // 공개 API 에 없는 경로 — 현재 상태 표시는 snapshot 으로 충분합니다
    try {
      const page = await call('GET /api/v1/events', { query: { stream_id: streamId, after: Math.max(0, sequence - 511) } });
      if (!page.reset_required) useApp.getState().ingestHistory(page.events as StreamEvent[]);
    } catch {
      /* 기록이 없어도 현재 상태 표시는 가능합니다 */
    }
  }

  private async fillGap(streamId: string, after: number) {
    useApp.getState().setConn('resyncing', null);
    if (isPublicDemo()) {
      await this.resnapshot(); // 공개 API 에는 /events 가 없으므로 snapshot 으로 다시 맞춥니다
      return;
    }
    try {
      const page = await call('GET /api/v1/events', { query: { stream_id: streamId, after } });
      if (page.reset_required || page.stream_id !== streamId) {
        await this.resnapshot();
        return;
      }
      for (const e of page.events) {
        const cur = useApp.getState();
        if ((e as StreamEvent).sequence > cur.sequence) cur.applyEvent(e as StreamEvent);
      }
      useApp.getState().setConn('open', null);
    } catch {
      await this.resnapshot();
    }
  }

  private async resnapshot() {
    const generation = this.generation;
    if (this.stopped) return;
    useApp.getState().setConn('resyncing', null);
    try {
      const snap = await call('GET /api/v1/snapshot');
      if (this.stopped || generation !== this.generation) return;
      useApp.getState().replaceSnapshot(snap as unknown as Snapshot);
      useApp.getState().setConn('open', null);
    } catch (e) {
      if (this.stopped || generation !== this.generation) return;
      useApp.getState().setConn('reconnecting', (e as Error).message);
    }
  }
}

export const eventStream = new EventStream();

type BuildingLoad = { controller: AbortController | null; timer: number | null };
let buildingLoad: BuildingLoad | null = null;

/**
 * 받은 건물이 다른 프로필의 건물이면 오류 문구를 돌려줍니다(예: 10층 화면에 3층 건물이 표시되지 않게).
 * 알려진 두 건물 ID(3층·10층)만 비교하며, 같은 프로필이면 null 입니다.
 */
export function buildingProfileError(building: BuildingView | null | undefined): string | null {
  const id = (building as { building?: { building_id?: string } } | null | undefined)?.building?.building_id;
  const owner = profileOfBuilding(id);
  if (!owner || owner === currentProfile()) return null;
  return `건물 데이터의 프로필이 맞지 않아 표시하지 않습니다: ${profileInfo().short} 화면에 ${id} 를 받았습니다(필요: ${profileInfo().buildingId})`;
}

/**
 * 공개 10층: 백엔드 building_view() 로 만든 정적 JSON 을 불러옵니다(API 요청 없음).
 * 파일은 scripts/export_public_building.py 가 생성하고 tests/test_public_building_10f.py 가 백엔드 결과와 대조합니다.
 */
export function loadStaticBuilding(): () => void {
  let cancelled = false;
  void import('@/data/building/building10f')
    .then(({ BUILDING_10F }) => {
      if (cancelled) return;
      const err = buildingProfileError(BUILDING_10F);
      useApp.getState().setBuilding(err ? null : BUILDING_10F, err);
    })
    .catch((e: unknown) => {
      if (!cancelled) useApp.getState().setBuilding(null, `저장된 10층 건물 데이터를 불러오지 못했습니다: ${(e as Error).message}`);
    });
  return () => {
    cancelled = true;
  };
}

/** 한 화면 세션에 한 요청·한 재시도 타이머만 허용합니다. 반환값은 effect cleanup에서 호출합니다. */
export function loadBuilding(): () => void {
  if (buildingLoad) stopBuildingLoad(buildingLoad);
  const session: BuildingLoad = { controller: null, timer: null };
  buildingLoad = session;

  const attempt = async () => {
    if (buildingLoad !== session) return;
    const controller = new AbortController();
    session.controller = controller;
    try {
      const building = await call('GET /api/v1/building', {}, controller.signal);
      if (buildingLoad === session && !controller.signal.aborted) {
        // 다른 프로필의 건물은 표시하지 않습니다(다시 요청해도 바뀌지 않으므로 재시도하지 않음).
        const mismatch = buildingProfileError(building);
        useApp.getState().setBuilding(mismatch ? null : building, mismatch);
      }
    } catch (e) {
      if (buildingLoad !== session || controller.signal.aborted) return;
      useApp.getState().setBuilding(null, (e as Error).message);
      session.timer = window.setTimeout(() => {
        session.timer = null;
        void attempt();
      }, 3000);
    } finally {
      if (session.controller === controller) session.controller = null;
    }
  };
  void attempt();
  return () => stopBuildingLoad(session);
}

function stopBuildingLoad(session: BuildingLoad) {
  if (buildingLoad !== session) return;
  buildingLoad = null;
  if (session.timer !== null) window.clearTimeout(session.timer);
  session.timer = null;
  session.controller?.abort();
  session.controller = null;
}
