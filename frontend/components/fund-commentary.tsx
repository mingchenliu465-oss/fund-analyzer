"use client";

import {
  COMMENTARY_SECTIONS,
  isCommentaryUnavailable,
  type FundCommentary,
} from "@/services/fund";

/**
 * 历史指标说明（commentary）：只陈述历史收益/回撤/波动等事实。
 * 展示标题用中性的「历史风险特征」/「指标说明」——后端字段名
 * suitable_for / suggestion 只是接口兼容保留，不得直译成
 * 适合人群或操作建议。取不到时报错+重试，不渲染占位文案。
 */
export function FundCommentarySection({
  commentary,
  isLoading,
  isError,
  isFetching,
  onRetry,
}: {
  commentary: FundCommentary | null | undefined;
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  onRetry: () => void;
}) {
  const unavailable =
    isError || (commentary != null && isCommentaryUnavailable(commentary));
  return (
    <section className="mt-8">
      <h2 className="border-b border-border pb-3 text-xl font-semibold">
        历史指标说明
      </h2>
      {isLoading ? (
        <p className="mt-3 text-sm text-muted-foreground">加载中…</p>
      ) : unavailable || !commentary ? (
        <div className="mt-3 flex items-center gap-3 text-sm text-muted-foreground">
          <p>历史指标说明暂时不可用</p>
          <button
            type="button"
            onClick={onRetry}
            disabled={isFetching}
            className="font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isFetching ? "重试中…" : "重试"}
          </button>
        </div>
      ) : (
        <>
          <dl className="mt-2">
            {COMMENTARY_SECTIONS.map(({ key, title }) => (
              <div
                key={key}
                className="grid grid-cols-[7rem_1fr] gap-x-4 border-b border-border/60 py-2.5 text-sm last:border-0"
              >
                <dt className="text-muted-foreground">{title}</dt>
                <dd className="leading-relaxed">{commentary[key]}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
            以上为基于历史净值指标的文字说明，统计结果受样本区间与数据完整性影响，不代表未来表现。
          </p>
        </>
      )}
    </section>
  );
}
