import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, List, X } from 'lucide-react';
import type { Manifest } from '@/domain/replayEngine';
import { cx } from '@/ui/primitives';

/**
 * 10층 REPLAY 사례 선택(10층 전용 · 3층 화면은 기존 선택 UI 그대로).
 *
 * 기본 화면에는 핵심 시나리오 5개만 보이고, 나머지 기록은 '전체 기록 보기'에서 고릅니다.
 * 실험 ID(basic-t006 등)는 기본 버튼에 쓰지 않고 '전체 기록 보기' 목록(상세)에만 표시합니다.
 * 기록 파일·manifest 는 읽기만 하며, 목록에 없는 ID 는 버튼을 만들지 않습니다.
 */
export const TEN_FLOOR_CORE_CASES: ReadonlyArray<{ key: string; id: string; label: string; hint: string }> = [
  { key: 'normal', id: 'basic-t011', label: '정상 통신', hint: '장애 없음' },
  { key: 'single', id: 'basic-t006', label: '단일 장애', hint: '노드 1개 장애 · 우회' },
  { key: 'sequential', id: 'basic-t001', label: '연속 장애', hint: '노드 장애가 잇따름' },
  { key: 'recover', id: 'basic-t003', label: '장애 복구', hint: '장애 노드 재시작' },
  { key: 'noroute', id: 'basic-t005', label: '경로 없음', hint: '우회할 경로 없음' },
];

const SELECTED = 'border-[#7CC8FF]/70 bg-[#7CC8FF]/[0.16] text-[#EAF6FF] shadow-[0_0_0_1px_rgba(124,200,255,0.35),0_0_24px_-10px_#7CC8FF]';
const IDLE = 'border-white/[0.09] bg-white/[0.03] text-ink-2 hover:border-white/25 hover:text-ink';

export function TenFloorCasePicker({ manifest, caseId, onSelect, detail = false }: {
  manifest: Manifest | null;
  caseId: string;
  onSelect: (id: string) => void;
  /** /replay: 선택한 기록의 설명을 버튼 줄 아래 한 줄로 표시(실험 ID 제외) */
  detail?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<CSSProperties | null>(null);
  const all = manifest?.cases ?? [];
  const core = TEN_FLOOR_CORE_CASES.filter((c) => all.some((e) => e.id === c.id));
  const coreSelected = core.some((c) => c.id === caseId);
  const current = all.find((e) => e.id === caseId);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (box.current?.contains(t) || list.current?.contains(t)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('pointerdown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);

  // 목록은 body 에 띄워(fixed) 다른 패널에 가리지 않고 화면 안에 들어오도록 위치를 계산
  useLayoutEffect(() => {
    if (!open) { setPos(null); return; }
    const place = () => {
      const a = (box.current ?? toggle.current)?.getBoundingClientRect();
      if (!a) return;
      const vw = window.innerWidth, vh = window.innerHeight, m = 8;
      const width = Math.min(560, vw - m * 2);
      const left = Math.min(Math.max(a.left, m), vw - width - m);
      const below = vh - a.bottom - m * 2, above = a.top - m * 2;
      const down = below >= 260 || below >= above;
      setPos(down
        ? { position: 'fixed', left, width, top: a.bottom + m, maxHeight: Math.min(480, Math.max(160, below)) }
        : { position: 'fixed', left, width, bottom: vh - a.top + m, maxHeight: Math.min(480, Math.max(160, above)) });
    };
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true); };
  }, [open]);

  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const ids = core.map((c) => c.id);
    const i = ids.indexOf(caseId);
    const n = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? i + 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? i - 1 : null;
    if (n === null || !ids.length) return;
    e.preventDefault();
    const next = ids[(n + ids.length) % ids.length];
    onSelect(next);
    // 사례를 불러오는 동안 화면이 다시 그려질 수 있어, 새 버튼이 나타날 때까지 짧게 재시도해 포커스를 옮김
    // (약 1.5초 동안, 포커스가 body 로 빠졌을 때만 되돌림 — 사용자가 다른 곳을 누르면 건드리지 않음)
    let tries = 0;
    const focusNext = () => {
      const el = document.querySelector<HTMLElement>(`[data-testid="tf-case-picker"] [data-case="${next}"]`);
      const lost = !document.activeElement || document.activeElement === document.body;
      if (el && el.getAttribute('aria-checked') === 'true' && (tries === 0 || lost)) el.focus();
      if (++tries < 90) window.requestAnimationFrame(focusNext);
    };
    window.requestAnimationFrame(focusNext);
  };

  return (
    <div className="min-w-0 max-w-full">
    <div ref={box} className="relative flex min-w-0 flex-wrap items-stretch gap-1.5 max-sm:w-full" data-testid="tf-case-picker">
      <div
        role="radiogroup"
        aria-label="핵심 시나리오"
        onKeyDown={onKey}
        className="flex min-w-0 flex-wrap gap-1.5"
      >
        {core.map((c) => {
          const on = c.id === caseId;
          return (
            <button
              key={c.id}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on || (!coreSelected && c === core[0]) ? 0 : -1}
              data-case={c.id}
              data-testid={`tf-core-${c.key}`}
              onClick={() => onSelect(c.id)}
              title={`${c.label} · ${c.hint}`}
              className={cx(
                'lift inline-flex h-8 min-w-0 items-center gap-1.5 rounded-full border px-3 text-[12.5px] transition',
                on ? SELECTED : IDLE,
              )}
            >
              <span className={cx('inline-flex items-center gap-1.5', on && 'font-semibold')}>
                {on && <Check size={12} className="shrink-0 text-[#7CC8FF]" aria-hidden />}
                {c.label}
              </span>
            </button>
          );
        })}
      </div>

      <div className="flex min-w-0 flex-wrap items-stretch gap-1.5">
      {/* 핵심 5개 밖의 기록을 고른 경우: 그 기록을 강조된 칩으로 보여 줌(ID 는 숨김) */}
      {current && !coreSelected && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          data-testid="tf-other-selected"
          title="전체 기록에서 선택한 기록"
          className={cx('lift inline-flex h-8 min-w-0 max-w-[260px] items-center gap-1.5 rounded-full border px-3 text-[12.5px] transition', SELECTED)}
        >
          <Check size={12} className="shrink-0 text-[#7CC8FF]" aria-hidden />
          <span className="truncate font-semibold">{current.title}</span>
        </button>
      )}

      <button
        type="button"
        aria-expanded={open}
        ref={toggle}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        data-testid="tf-all-toggle"
        className={cx(
          'lift inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap border border-dashed transition',
          'h-8 rounded-full px-3 text-[12.5px]',
          open ? 'border-white/30 bg-white/[0.08] text-ink' : 'border-white/15 bg-transparent text-ink-2 hover:border-white/30 hover:text-ink',
        )}
      >
        <List size={13} aria-hidden /> 전체 기록 보기 <span className="font-mono text-[11px] text-ink-3">{all.length}</span>
        <ChevronDown size={13} aria-hidden className={cx('transition', open && 'rotate-180')} />
      </button>
      </div>

      {open && pos && createPortal(
        <div
          role="dialog"
          aria-label="전체 재생 기록"
          data-testid="tf-all-list"
          ref={list}
          style={pos}
          className="z-[80] flex flex-col rounded-2xl border border-white/12 bg-[#0B1322]/[0.97] p-2 shadow-[0_24px_60px_-20px_rgba(0,0,0,0.85)] backdrop-blur-xl"
        >
          <div className="flex items-center justify-between px-2 pb-1.5 pt-1">
            <span className="text-[12px] text-ink-2">저장된 10층 기록 {all.length}건 · 10층 본 실험 블록 0</span>
            <button type="button" onClick={() => setOpen(false)} aria-label="닫기" className="rounded-full p-1 text-ink-3 hover:text-ink"><X size={14} /></button>
          </div>
          <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
            {all.map((e) => {
              const on = e.id === caseId;
              const coreLabel = TEN_FLOOR_CORE_CASES.find((c) => c.id === e.id)?.label;
              return (
                <li key={e.id}>
                  <button
                    type="button"
                    aria-current={on ? 'true' : undefined}
                    data-testid={`tf-all-${e.id}`}
                    onClick={() => { onSelect(e.id); setOpen(false); }}
                    className={cx('w-full rounded-xl border px-3 py-2 text-left transition', on ? SELECTED : 'border-transparent hover:border-white/15 hover:bg-white/[0.04]')}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex min-w-0 items-center gap-1.5 text-[13px] text-ink">
                        {on && <Check size={12} className="shrink-0 text-[#7CC8FF]" aria-hidden />}
                        <span className="truncate">{e.title}</span>
                        {coreLabel && <span className="hidden shrink-0 rounded-full border border-white/10 px-1.5 text-[10.5px] text-ink-3 sm:inline">핵심 · {coreLabel}</span>}
                      </span>
                      <span className="shrink-0 font-mono text-[11px] text-ink-3">{e.id}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[11.5px] text-ink-3" title={e.description}>{e.description}</div>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>,
        document.body,
      )}
    </div>
    {detail && current && (
      <div className="mt-1.5 truncate text-[12.5px] text-ink-3" title={current.description} data-testid="tf-case-detail">
        <span className="font-medium text-ink-2">{current.title}</span> · {current.description}
      </div>
    )}
    </div>
  );
}
