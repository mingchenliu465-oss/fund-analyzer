"use client";

import { type PortfolioOverview, formatCurrency, formatPercentValue } from "@/services/fund";

function returnColor(value: number | null) {
  if (!value) return "";
  return value > 0 ? "text-positive" : "text-negative";
}

export function PortfolioOverview({ data }: { data: PortfolioOverview }) {
  return (
    <div className="py-5 tabular-nums">
      <dl className="grid grid-cols-2 gap-4">
        <div className="col-span-2 sm:col-span-1">
          <dt className="text-xs text-muted-foreground">持仓市值</dt>
          <dd className="mt-1 text-3xl font-semibold tracking-tight [overflow-wrap:anywhere]">
            {formatCurrency(data.totalAssets)}
          </dd>
        </div>
        <div className="col-span-2 sm:col-span-1">
          <dt className="text-xs text-muted-foreground">累计收益</dt>
          <dd className="mt-1 flex flex-wrap items-baseline gap-x-3">
            <span className={`text-2xl font-semibold [overflow-wrap:anywhere] ${returnColor(data.cumulativeReturn)}`}>
              {formatCurrency(data.cumulativeReturn)}
            </span>
            <span className={`text-sm ${returnColor(data.cumulativeReturnPct)}`}>
              {formatPercentValue(data.cumulativeReturnPct)}
            </span>
          </dd>
        </div>
        {data.todayReturn != null && (
          <div><dt>今日收益</dt><dd>{formatCurrency(data.todayReturn)} · {formatPercentValue(data.todayReturnPct)}</dd></div>
        )}
        {data.riskScore != null && (
          <div><dt>风险评分</dt><dd>{data.riskScore} {data.riskLevel}</dd></div>
        )}
      </dl>
      {data.totalAssets == null && (
        <p className="mt-3 text-sm text-muted-foreground">持仓估值不完整，部分汇总数据暂不可用。</p>
      )}
      {data.allocation.length > 0 && (
        <div className="mt-6">
          <h3 className="text-xs text-muted-foreground">仓位分布</h3>
          <div aria-hidden="true" className="my-3 flex h-3 gap-px overflow-hidden rounded-sm bg-muted">
            {data.allocation.map(item => (
              <div key={item.category} style={{ flex: item.weight, backgroundColor: item.color }} />
            ))}
          </div>
          <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
            {data.allocation.map(item => (
              <li key={item.category} className="flex items-center gap-2">
                <span className="size-2 rounded-full" style={{ backgroundColor: item.color }} />
                {item.category} <strong>{item.weight}%</strong>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
