import { lazy, Suspense } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { Info } from 'lucide-react';
import { TenFloorResults } from '@/ui/study/TenFloorResults';

/** 352셀 보완 연구 화면은 이 탭을 열 때만 불러옵니다(데이터 JSON 포함). */
const TenFloorRobustResults = lazy(() => import('@/ui/study/TenFloorRobustResults'));

/**
 * 10층 RECORDED STUDY: 저장된 10층 연구 두 개를 나눠 보여 줍니다.
 *  - 기본(주소값 없음): 기존 400셀 기본 연구 화면(TenFloorResults, 변경 없음)
 *  - ?tfstudy=robust: 강건성·공정성 보완 연구(352셀 · ten_floor_robust_v1)
 * #tf-limits 로 들어오면(Overview 의 '한계 자세히' 링크) 항상 400셀 화면을 보여 줍니다.
 * 두 연구는 코드·조건·재시도 대기 정책이 다른 별개 실행이며 수치를 합치지 않습니다.
 */
export function TenFloorStudies() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const robust = params.get('tfstudy') === 'robust' && location.hash !== '#tf-limits';
  const pick = (r: boolean) => {
    const next = new URLSearchParams(params);
    if (r) next.set('tfstudy', 'robust');
    else next.delete('tfstudy');
    setParams(next, { replace: true });
  };
  return (
    <div className="space-y-5">
      <div className="glass-inset flex flex-col gap-3 rounded-2xl px-4 py-3 md:flex-row md:items-center md:justify-between" data-testid="tf-study-switch">
        <div role="tablist" aria-label="저장된 10층 연구 선택" className="seg self-start">
          <button role="tab" aria-selected={!robust} onClick={() => pick(false)} data-testid="tf-study-basic">기본 연구 · 400셀</button>
          <button role="tab" aria-selected={robust} onClick={() => pick(true)} data-testid="tf-study-robust">강건성·공정성 보완 · 352셀</button>
        </div>
        <p className="flex gap-1.5 text-[12.5px] leading-relaxed text-ink-3 md:max-w-[86ch]" data-testid="tf-study-note">
          <Info size={13} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            {robust
              ? '4방식을 같은 재시도 예산·같은 0.5초 대기로 비교한 별도 사전등록 실험입니다.'
              : '기본 연구(ten_floor_main_study): Fixed+Retry 와 EXIT-LINK 2방식을 비교한 사전등록 실험(기본 320셀 + 재시작 보완 80셀)입니다.'}{' '}
            두 연구는 별개 실행이며 수치를 합치거나 400셀 → 352셀을 성능 향상으로 해석하지 않습니다.
          </span>
        </p>
      </div>
      <div key={robust ? 'robust' : 'basic'} className="page-enter">
        {robust ? (
          <Suspense fallback={<div className="glass rounded-2xl px-5 py-10 text-center text-[13px] text-ink-3" data-testid="tf-robust-loading">352셀 보완 연구 데이터를 불러오는 중…</div>}>
            <TenFloorRobustResults />
          </Suspense>
        ) : (
          <TenFloorResults />
        )}
      </div>
    </div>
  );
}
