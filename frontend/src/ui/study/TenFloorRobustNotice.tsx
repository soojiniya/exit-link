import { Link } from 'react-router-dom';
import { ArrowUpRight, Info } from 'lucide-react';
import { cx } from '@/ui/primitives';

/**
 * Overview · 10층 STORY 용 한 줄 안내: 기존 400셀 결과 화면은 그대로 두고, 별도 352셀 보완 연구로 이동하는 링크만 제공합니다.
 * 수치를 표시하지 않으므로 352셀 데이터 JSON 을 불러오지 않습니다(번들 영향 없음).
 */
export function TenFloorRobustNotice({ className, testId = 'tf-robust-notice' }: { className?: string; testId?: string }) {
  return (
    <aside className={cx('glass-inset flex flex-col gap-2.5 rounded-2xl px-4 py-3 sm:flex-row sm:items-center sm:justify-between', className)} data-testid={testId}>
      <p className="flex gap-1.5 text-[12.5px] leading-relaxed text-ink-2">
        <Info size={13} className="mt-0.5 shrink-0 text-ice" aria-hidden />
        <span>
          기존 400셀 연구에서는 고정 경로 대비 자동 우회 기능을 확인했습니다. 별도로 진행한 352셀 강건성·공정성 보완 연구에서는 Reactive-Reroute 와 EXIT-LINK 의 도착 결과가 동일했으며,
          사전 장애 감지의 지연 이점과 Heartbeat 통신 비용을 함께 확인했습니다. 두 연구의 수치는 합치지 않습니다.
        </span>
      </p>
      <Link to="/analytics?profile=10f&tfstudy=robust" className="lift inline-flex shrink-0 items-center gap-1 self-start rounded-full border border-ice/30 bg-ice/[0.07] px-3 py-1.5 text-[12.5px] text-ice hover:text-ink sm:self-auto" data-testid={`${testId}-link`}>
        352셀 보완 연구 보기 <ArrowUpRight size={12} />
      </Link>
    </aside>
  );
}
