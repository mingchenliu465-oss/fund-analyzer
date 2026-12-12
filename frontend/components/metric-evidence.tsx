"use client";

import type { MetricEvidence } from "./metric-evidence-logic";

/**
 * 指标「计算依据」展开卡（详情/对比/工作台共用）。
 * 内容只展示后端字段整理结果（见 metric-evidence-logic），不重算。
 * 宽列用 MetricEvidenceDetails（原生 details，可键盘操作）；
 * 窄列（如详情页 8 列行情条）由页面在全宽面板中渲染 MetricEvidenceCard，
 * 避免依据卡被挤成竖排不可读。
 */
export function MetricEvidenceCard({ evidence }: { evidence: MetricEvidence }) {
  return (
    <div className="w-full min-w-0 border border-border bg-muted/30 p-3 text-left text-xs font-normal leading-relaxed text-foreground">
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
  );
}

export function MetricEvidenceDetails({
  evidence,
  summaryLabel = "计算依据",
}: {
  evidence: MetricEvidence;
  summaryLabel?: string;
}) {
  return (
    <details className="mt-1.5 text-left">
      <summary className="cursor-pointer text-xs font-normal text-muted-foreground underline decoration-dotted underline-offset-4 hover:text-foreground">
        {summaryLabel}
      </summary>
      <div className="mt-2">
        <MetricEvidenceCard evidence={evidence} />
      </div>
    </details>
  );
}
