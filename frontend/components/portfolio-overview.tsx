"use client";

import { type PortfolioOverview, formatCurrency, formatPercentValue } from "@/services/fund";
import { RiskScore } from "./risk-score";

// ── 「行情版」（与基金详情页同一套语言）：核心数字用衬线，罫线分节，不用圆角卡片 ──
const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

interface PortfolioOverviewProps {
  data: PortfolioOverview;
}

// 收益为 0 或缺失（null）都用中性色：`>= 0` 会把 0、乃至 null（null >= 0 为
// true）染成红色上涨，把"算不出/恰好持平"伪装成上涨。
function returnColor(value: number | null): string | undefined {
  if (!value) return undefined;
  return value > 0 ? "text-positive" : "text-negative";
}

export function PortfolioOverview({ data }: PortfolioOverviewProps) {
  const hasToday = data.todayReturn !== null && data.todayReturnPct !== null;

  return (
    <div className="mt-3">
      {/* 行情条：关键数字排成一行账目；持仓市值最大、累计收益次之（数字层级） */}
      <dl className="grid grid-cols-2 gap-px border border-border bg-border sm:grid-cols-4">
        <QuoteCell
          label="持仓市值"
          value={formatCurrency(data.totalAssets)}
          note={`${data.holdingCount} 只持仓`}
          emphasis="primary"
        />
        <QuoteCell
          label="今日收益"
          value={hasToday ? formatCurrency(data.todayReturn) : "—"}
          tone={hasToday ? returnColor(data.todayReturn) : undefined}
          note={
            hasToday
              ? `${formatPercentValue(data.todayReturnPct)} · 今日变动`
              : "数据源未提供日内收益"
          }
        />
        <QuoteCell
          label="累计收益"
          value={formatCurrency(data.cumulativeReturn)}
          tone={returnColor(data.cumulativeReturn)}
          note={
            data.cumulativeReturn == null
              ? "持仓估值不完整"
              : formatPercentValue(data.cumulativeReturnPct)
          }
          emphasis="secondary"
        />
        <QuoteCell
          label="风险评分"
          value={data.riskScore == null ? "—" : (data.riskLevel ?? "—")}
          note={data.riskScore == null ? "无可复现的综合评分" : `评分 ${data.riskScore}`}
        />
      </dl>

      {/* 仓位比例 */}
      <div className="mt-5 border-t border-border pt-4">
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-sm font-semibold">仓位比例</h3>
          <RiskScore score={data.riskScore} label={data.riskLevel} size={72} stroke={6} />
        </div>
        <div className="mt-3">
          {data.allocation.length > 0 ? (
            data.allocation.map((item) => (
              <div
                key={item.category}
                className="flex items-center gap-3 border-b border-border/60 py-2 last:border-0"
              >
                <span className="w-24 shrink-0 truncate text-sm text-muted-foreground">
                  {item.category}
                </span>
                <div className="h-2 flex-1 bg-muted">
                  <div
                    className="h-full"
                    style={{ width: `${item.weight}%`, backgroundColor: item.color }}
                  />
                </div>
                <span className="w-14 shrink-0 text-right text-sm tabular-nums">
                  {item.weight}%
                </span>
              </div>
            ))
          ) : (
            <p className="py-4 text-sm text-muted-foreground">暂无真实持仓数据。</p>
          )}
        </div>
      </div>
    </div>
  );
}

function QuoteCell({
  label,
  value,
  tone,
  note,
  emphasis,
}: {
  label: string;
  value: string;
  tone?: string;
  note?: string;
  emphasis?: "primary" | "secondary";
}) {
  const valueSize =
    emphasis === "primary" ? "text-3xl" : emphasis === "secondary" ? "text-2xl" : "text-lg";
  return (
    <div className="bg-background px-3 py-3.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd
        className={`mt-1 font-semibold tabular-nums [overflow-wrap:anywhere] ${valueSize} ${tone ?? ""}`}
        style={{ fontFamily: SERIF }}
      >
        {value}
      </dd>
      {note && <dd className="mt-0.5 text-[11px] tabular-nums text-muted-foreground">{note}</dd>}
    </div>
  );
}
