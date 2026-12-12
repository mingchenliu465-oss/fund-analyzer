"use client";

import Link from "next/link";
import { FundSummary, formatCurrency, formatPercent } from "@/services/fund";
import { Badge } from "./ui/badge";
import { TrendingDown, TrendingUp } from "lucide-react";

interface RecentWatchedProps {
  funds: FundSummary[];
}

export function RecentWatched({ funds }: RecentWatchedProps) {
  if (funds.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-10 text-muted-foreground">
        <p className="text-sm">暂无浏览记录</p>
        <p className="mt-1 text-xs">搜索并查看基金后将在此显示</p>
      </div>
    );
  }

  return (
    <div>
      {funds.map((fund) => {
        // 涨跌幅缺失时后端返回 null。`?? 0` 会渲染成"上涨箭头 + +0.00%"，
        // 把"拿不到行情"伪装成一个真实的持平报价。
        const chg = fund.changePct;
        return (
        <Link
          key={fund.code}
          prefetch={false}
          href={`/fund/${fund.code}`}
          className="flex items-center justify-between gap-3 border-b border-border/60 py-2.5 transition-colors last:border-0 hover:bg-muted/40"
        >
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-medium">{fund.name ?? "—"}</div>
            <div className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground">
              <span>{fund.code}</span>
              <span>·</span>
              <Badge variant="outline">{fund.type ?? "—"}</Badge>
            </div>
          </div>
          <div className="shrink-0 text-right">
            <div className="text-sm font-medium tabular-nums">{formatCurrency(fund.nav, 4)}</div>
            <div
              className={`inline-flex items-center gap-0.5 text-xs font-medium tabular-nums ${
                chg == null
                  ? "text-muted-foreground"
                  : chg >= 0
                    ? "text-positive"
                    : "text-negative"
              }`}
            >
              {chg == null ? null : chg >= 0 ? (
                <TrendingUp className="h-3 w-3" />
              ) : (
                <TrendingDown className="h-3 w-3" />
              )}
              {chg == null ? "—" : formatPercent(chg * 0.01)}
            </div>
          </div>
        </Link>
        );
      })}
    </div>
  );
}
