"use client";

import type { MetricEvidence } from "./metric-evidence-logic";

/**
 * 指标「计算依据」展开卡（详情/对比/工作台共用）。
 * 用原生 details/summary：可点击、可键盘操作、无额外状态；
 * 内容只展示后端字段整理结果（见 metric-evidence-logic），不重算。
 */
export function MetricEvidenceDetails({
  evidence,
  summaryLabel = "计算依据",
}: {
  evidence: MetricEvidence;
  summaryLabel?: string;
}) {
  return (
    <details className="mt-1.5 text-left">
      <summary className="cursor-pointer text-xs text-muted-foreground underline decoration-dotted underline-offset-4 hover:text-foreground">
        {summaryLabel}
      </summary>
      <div className="mt-2 w-full min-w-0 border border-border bg-muted/30 p-3 text-xs leading-relaxed">
        <p className="font-medium">
          {evidence.title}：<span className="tabular-nums">{evidence.result}</span>
        </p>
        <dl className="mt-2 space-y-1.5">
          {evidence.rows.map((row) => (
            <div key={row.label} className="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-3">
              <dt className="text-muted-foreground">{row.label}</dt>
              <dd className="min-w-0 break-words tabular-nums">{row.value}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-2">
          <span className="text-muted-foreground">方法：</span>
          {evidence.method}
        </p>
        <p className="mt-1">
          <span className="text-muted-foreground">注意：</span>
          {evidence.caution}
        </p>
      </div>
    </details>
  );
}
