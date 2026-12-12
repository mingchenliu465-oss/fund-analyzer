"use client";

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { apiErrorMessage, getDataStatus } from "@/services/fund";
import {
  formatStatusTime,
  moduleStatusLabel,
  moduleStatusTone,
  orUnknown,
  snapshotLabel,
} from "./data-status-logic";

const toneClass = (status: string) =>
  moduleStatusTone(status) === "ok"
    ? "text-negative"
    : moduleStatusTone(status) === "warn"
      ? "text-warning"
      : "text-positive";

export default function DataStatusPage() {
  const status = useQuery({
    queryKey: ["data-status"],
    queryFn: getDataStatus,
    staleTime: 60 * 1000,
    retry: false,
  });
  const result = status.data;

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6">
      <header className="mb-5">
        <h1 className="text-2xl font-semibold tracking-tight">数据状态</h1>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
          五个数据模块当前是可用数据、已过期的旧数据，还是暂无可用数据。
          本页只读后端已登记的状态，不触发上游抓取；「未登记/未知」表示该信息没有被记录或无法统一汇总，不代表数据不存在。
        </p>
      </header>

      {status.isPending && (
        <p role="status" className="py-10 text-center text-sm text-muted-foreground">
          {status.isPaused
            ? "当前离线，请求已暂停；恢复网络后会自动重试。"
            : "正在读取数据状态…"}
        </p>
      )}

      {status.isError && (
        <div role="alert" className="rounded-2xl border border-border bg-muted/40 p-8 text-center">
          <p className="text-sm font-medium">数据状态暂时不可用</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {apiErrorMessage(status.error, "接口暂时不可用，请稍后重试。")}
          </p>
          <button
            type="button"
            onClick={() => void status.refetch()}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-border px-4 py-2 text-sm hover:bg-muted"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 重试
          </button>
        </div>
      )}

      {result && !status.isError && (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
            <span>
              状态生成时间：
              <span className="font-medium text-foreground">
                {formatStatusTime(result.generated_at)}
              </span>
            </span>
            <button
              type="button"
              disabled={status.isFetching}
              onClick={() => void status.refetch()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {status.isFetching ? "刷新中…" : "刷新"}
            </button>
          </div>

          <section
            aria-label="五模块状态"
            className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-3 font-medium">模块</th>
                    <th className="py-2 pr-3 font-medium">状态</th>
                    <th className="py-2 pr-3 font-medium">最近成功</th>
                    <th className="py-2 pr-3 font-medium">最近观测</th>
                    <th className="py-2 pr-3 font-medium">是否快照</th>
                    <th className="py-2 pr-3 font-medium">条目数</th>
                    <th className="py-2 font-medium">说明</th>
                  </tr>
                </thead>
                <tbody>
                  {result.modules.map((mod) => (
                    <tr key={mod.module} className="border-b border-border/60 align-top">
                      <td className="py-3 pr-3">
                        <span className="font-medium">{mod.label}</span>
                        <span className="block text-xs text-muted-foreground">
                          {orUnknown(mod.source)}
                        </span>
                      </td>
                      <td className={`py-3 pr-3 font-medium ${toneClass(mod.status)}`}>
                        {moduleStatusLabel(mod.status, mod.note)}
                      </td>
                      <td className="py-3 pr-3 tabular-nums">
                        {formatStatusTime(mod.last_success_at)}
                      </td>
                      <td className="py-3 pr-3 tabular-nums">
                        {orUnknown(mod.latest_observation_date)}
                      </td>
                      <td className="py-3 pr-3">{snapshotLabel(mod.is_snapshot)}</td>
                      <td className="py-3 pr-3 tabular-nums">{orUnknown(mod.item_count)}</td>
                      <td className="py-3 text-muted-foreground">{orUnknown(mod.note)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              「最近成功」是成功抓取或保存的时刻，「最近观测」是数据本身的日期，两者不同；
              旧数据表示正在展示上次成功的数据而非当前数据；「是否快照」为「未标为快照」时，个别模块（如持仓）仍可能包含恢复的数据，见口径说明。缓存过期时刻未在本表展示，
              以各模块说明为准。
            </p>
          </section>

          <section
            aria-label="快照库"
            className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <h2 className="text-base font-semibold tracking-tight">持久化快照库</h2>
            <p className="mt-2 text-sm">
              {result.snapshot_store.configured ? "已配置" : "未配置"}
              <span className="ml-2 text-muted-foreground">
                {result.snapshot_store.note}
              </span>
            </p>
          </section>

          <section
            aria-label="口径说明"
            className="rounded-2xl border border-border bg-muted/30 p-4 sm:p-5"
          >
            <h2 className="text-sm font-semibold">口径说明</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed text-muted-foreground">
              {result.definitions.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
