import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Info } from 'lucide-react';
import { LOCAL_ONLY_10F_HINT, LOCAL_ONLY_10F_TITLE } from '@/domain/mode';

/**
 * 공개 사이트 10층의 "LIVE 는 로컬 실행 전용" 안내.
 * 공개 10층(isPublicTenFloor)에서만 쓰이며, 실제 관측 값처럼 보이는 숫자·상태 점을 표시하지 않습니다.
 * 3층 공개 화면과 로컬 실행 화면에는 나타나지 않습니다.
 */
const RECORDED_LINKS: { to: string; label: string }[] = [
  { to: '/twin?mode=replay', label: 'Digital Twin REPLAY' },
  { to: '/twin?mode=cinematic', label: 'CINEMATIC' },
  { to: '/network?mode=replay', label: 'Network Monitor REPLAY' },
  { to: '/analytics', label: '연구 결과' },
];

export function LocalOnlyNotice({ testId, detail, links = true }: { testId: string; detail?: ReactNode; links?: boolean }) {
  return (
    <div className="flex flex-col gap-3.5 rounded-2xl border border-white/[0.08] bg-white/[0.025] px-5 py-4" data-testid={testId} data-local-only="10f">
      <div className="flex min-w-0 items-start gap-3">
        <Info size={17} className="mt-0.5 shrink-0 text-ink-3" />
        <div className="min-w-0">
          <div className="text-[14px] text-ink">{LOCAL_ONLY_10F_TITLE}</div>
          <div className="mt-0.5 text-[12.5px] leading-relaxed text-ink-3">{LOCAL_ONLY_10F_HINT}.{detail ? <> {detail}</> : null}</div>
        </div>
      </div>
      {links && (
        <div className="flex flex-wrap gap-2 pl-[29px]">
          {RECORDED_LINKS.map((l) => (
            <Link key={l.to} to={l.to} className="lift inline-flex h-9 items-center gap-1.5 rounded-full border border-white/12 bg-white/[0.04] px-3.5 text-[12.5px] text-ink">
              {l.label} <ArrowRight size={13} />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

/** Digital Twin · Network Monitor 의 LIVE 탭 자리(공개 10층). 위에 모드 전환을 그대로 두어 REPLAY 로 돌아갈 수 있습니다. */
export function LocalOnlyStage({ modeSwitch, testId }: { modeSwitch: ReactNode; testId: string }) {
  return (
    <div className="flex h-full min-h-0 flex-col items-center gap-6 overflow-auto px-4 pb-10 pt-6">
      <div className="control-bar glass-float flex max-w-full flex-wrap items-center gap-2.5 rounded-[22px] px-2.5 py-2">{modeSwitch}</div>
      <div className="w-full max-w-[880px]">
        <LocalOnlyNotice
          testId={testId}
          detail="LIVE 탭은 실제 노드 프로세스를 관측할 때만 의미가 있어 공개 사이트에서는 표시하지 않습니다. 위의 REPLAY·CINEMATIC 에서 저장된 10층 실험 기록을 재생할 수 있습니다."
        />
      </div>
    </div>
  );
}
