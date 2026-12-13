"use client";

import Link from "next/link";
import { FundSummary, formatPercent } from "@/services/fund";
import { Badge } from "./ui/badge";
import { DataFreshnessBadge, formatSnapshotAt } from "./data-freshness";

interface FundRankingsProps {
  funds: FundSummary[];
}

export function FundRankings({ funds }: FundRankingsProps) {
  if (funds.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-10 text-muted-foreground">
        <p className="text-sm">暂无排行数据</p>
        <p className="mt-1 text-xs">当前没有可展示的排行结果</p>
      </div>
    );
  }

  // 恢复的持久化快照是上次成功数据，必须披露生成时间，不得冒充实时榜单。
  const snapshotAt = funds.find((f) => f.snapshotAt)?.snapshotAt;

  return (
    <div className="overflow-x-auto">
      {snapshotAt ? (
        <p className="px-3 py-2 text-xs text-muted-foreground">
          上次成功数据 · 生成于 {formatSnapshotAt(snapshotAt)}
        </p>
      ) : null}
      {/* 窄屏隐藏代码/类型/风险列（信息下沉为名称子行），table-fixed 定宽保住
          收益与数据状态列；宽屏恢复全列横滚下限。 */}
      <table className="w-full text-sm max-sm:table-fixed sm:min-w-[680px]">
        <thead>
          <tr className="border-b border-border text-left text-muted-foreground">
            <th className="w-10 py-2 text-center font-medium sm:w-auto sm:px-3 sm:text-left">排名</th>
            <th className="px-2 py-2 font-medium sm:px-3">基金名称</th>
            <th className="hidden px-3 py-2 font-medium sm:table-cell">代码</th>
            <th className="hidden px-3 py-2 font-medium sm:table-cell">类型</th>
            <th className="w-20 whitespace-nowrap py-2 text-right font-medium sm:w-auto sm:px-3">近一年收益</th>
            <th className="hidden px-3 py-2 text-right font-medium sm:table-cell">风险等级</th>
            <th className="w-24 whitespace-nowrap px-2 py-2 font-medium sm:w-auto sm:px-3">数据状态</th>
          </tr>
        </thead>
        <tbody>
          {funds.map((fund, index) => {
            // 近一年收益在历史不足一年时后端返回 null。绝不能 `?? 0`：
            // 那会把"算不出来"渲染成绿色的 "+0.00%" —— 一个看起来真实的收益数字。
            const ret = fund.oneYearReturn;
            return (
            <tr
              key={fund.code || `fund-${index}`}
              className="border-b border-border last:border-0 transition-colors hover:bg-muted/40"
            >
              <td className="py-2.5 text-center sm:px-3 sm:text-left">
                <span
                  className={`inline-flex h-5 w-5 items-center justify-center rounded-full text-xs font-semibold ${
                    index < 3 ? "bg-foreground text-background" : "bg-muted text-muted-foreground"
                  }`}
                >
                  {index + 1}
                </span>
              </td>
              <td className="px-2 py-2.5 sm:max-w-[220px] sm:px-3">
                <Link
                  prefetch={false}
                  href={`/fund/${fund.code}`}
                  className="block font-medium [overflow-wrap:anywhere] hover:text-accent sm:truncate"
                  title={fund.name ?? undefined}
                >
                  {fund.name ?? "—"}
                  {[fund.code, fund.type, fund.riskLevel].filter(Boolean).length > 0 && (
                    <span className="mt-1 block text-xs font-normal text-muted-foreground sm:hidden">
                      {[fund.code, fund.type, fund.riskLevel].filter(Boolean).join(" · ")}
                    </span>
                  )}
                </Link>
              </td>
              <td className="hidden whitespace-nowrap px-3 py-2.5 tabular-nums text-muted-foreground sm:table-cell">{fund.code}</td>
              <td className="hidden whitespace-nowrap px-3 py-2.5 text-muted-foreground sm:table-cell">{fund.type ?? "—"}</td>
              <td
                className={`whitespace-nowrap py-2.5 text-right font-medium tabular-nums sm:px-3 ${
                  ret == null || ret === 0
                    ? "text-muted-foreground"
                    : ret > 0
                      ? "text-positive"
                      : "text-negative"
                }`}
              >
                {formatPercent(ret)}
              </td>
              <td className="hidden px-3 py-2.5 text-right sm:table-cell">
                <Badge variant="outline">{fund.riskLevel ?? "—"}</Badge>
              </td>
              <td className="px-2 py-2.5 align-top sm:px-3">
                <DataFreshnessBadge status={fund.navStatus} navDate={fund.navDate} compact />
              </td>
            </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
