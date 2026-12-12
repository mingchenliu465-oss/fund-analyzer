"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Download, Link2, RefreshCw, Search, X } from "lucide-react";
import {
  apiErrorMessage,
  getComparison,
  searchFunds,
  type ComparisonFund,
  type ComparisonRange,
} from "@/services/fund";
import {
  MAX_FUNDS,
  MIN_FUNDS,
  RANGE_OPTIONS,
  buildChartRows,
  buildWorkbenchSearch,
  commonIntervalLabel,
  formatGeneratedAt,
  formatMetricPercent,
  fundStatusLabel,
  limitingFundNotes,
  metricTone,
  navStatusLabel,
  normalizeCode,
  parseWorkbenchParams,
  rangeLabel,
  requestedIntervalLabel,
} from "./workbench-logic";
import { WorkbenchNotes } from "./notes";
import { MetricEvidenceDetails } from "@/components/metric-evidence";
import {
  comparisonEvidence,
  type ComparisonMetricKind,
} from "@/components/metric-evidence-logic";
import { noteStorageKey, parseStoredNoteResult } from "./notes-logic";
import { buildWorkbenchReport, reportFilename } from "./report-logic";

/** 线条配色沿用全局变量语义（前景/红/警告/绿），图例标明每条线是哪只基金。 */
const LINE_COLORS = ["var(--foreground)", "#ff453a", "#ff9f0a", "#30d158"];

const toneClass = (value: number | null | undefined) =>
  metricTone(value) === "up"
    ? "text-positive"
    : metricTone(value) === "down"
      ? "text-negative"
      : "text-foreground";

function WorkbenchInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  // URL 参数是选择状态的唯一事实源（?funds=110022,161725&range=3Y）：
  // 地址栏、分享链接、实际比较永远一致；无参数时用默认两只 + 3Y。
  const { codes, range } = useMemo(
    () => parseWorkbenchParams(searchParams.toString()),
    [searchParams]
  );
  const [pickedNames, setPickedNames] = useState<Record<string, string>>({});
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [copied, setCopied] = useState<"idle" | "done" | "failed">("idle");
  const [reportMessage, setReportMessage] = useState<string | null>(null);
  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (debounceTimer.current) clearTimeout(debounceTimer.current);
    },
    []
  );

  const applySelection = (nextCodes: string[], nextRange: ComparisonRange) => {
    setCopied("idle");
    router.replace(`/workbench${buildWorkbenchSearch(nextCodes, nextRange)}`, {
      scroll: false,
    });
  };

  const comparison = useQuery({
    queryKey: ["workbench-comparison", codes, range],
    queryFn: () => getComparison(codes, range),
    enabled: codes.length >= MIN_FUNDS,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
  const result = comparison.data;

  // 名称来源：搜索挑选时记下的 + 接口返回的（URL 直达时靠后者回填）。
  const names = useMemo(() => {
    const merged = { ...pickedNames };
    for (const fund of result?.funds ?? []) {
      if (fund.name) merged[fund.code] = fund.name;
    }
    return merged;
  }, [pickedNames, result]);

  // 搜索添加：复用现有基金搜索接口，失败报错不装无匹配。
  const searchQuery = useQuery({
    queryKey: ["workbench-search", debouncedQuery],
    queryFn: () => searchFunds(debouncedQuery),
    enabled: debouncedQuery.length > 0,
    retry: false,
  });
  const searchActive = debouncedQuery.length > 0 && debouncedQuery === query.trim();
  const suggestions = searchActive ? (searchQuery.data ?? []).slice(0, 8) : [];
  const searching = searchActive && searchQuery.isFetching;
  const searchError =
    searchActive && searchQuery.isPaused
      ? "当前离线，搜索已暂停；恢复网络后重试。"
      : searchActive && searchQuery.isError
      ? apiErrorMessage(searchQuery.error, "基金搜索暂时不可用，请稍后重试")
      : null;

  const onQueryChange = (value: string) => {
    setQuery(value);
    if (debounceTimer.current) clearTimeout(debounceTimer.current);
    debounceTimer.current = setTimeout(() => setDebouncedQuery(value.trim()), 250);
  };

  const full = codes.length >= MAX_FUNDS;
  const addFund = (rawCode: string, name?: string) => {
    const code = normalizeCode(rawCode);
    if (!code || full || codes.includes(code)) return;
    if (name) setPickedNames((prev) => ({ ...prev, [code]: name }));
    if (debounceTimer.current) clearTimeout(debounceTimer.current);
    setQuery("");
    setDebouncedQuery("");
    applySelection([...codes, code], range);
  };
  const removeFund = (code: string) =>
    applySelection(
      codes.filter((c) => c !== code),
      range
    );
  const changeRange = (next: ComparisonRange) => applySelection(codes, next);

  const fundLabel = (code: string) =>
    names[code] ? `${names[code]}（${code}）` : code;
  const colorOf = (code: string) =>
    LINE_COLORS[Math.max(0, codes.indexOf(code)) % LINE_COLORS.length];

  const chartRows = useMemo(
    () => (result && result.status === "ok" ? buildChartRows(result) : []),
    [result]
  );
  const limiting = useMemo(
    () => (result ? limitingFundNotes(result) : new Map<string, string[]>()),
    [result]
  );
  const unavailableFunds = result?.funds.filter((f) => f.status === "unavailable") ?? [];

  // 导出可复核研究报告（Markdown）：数字与当前页面结果同源，
  // 含已保存的本地研究笔记（未保存草稿不写入，按钮旁已注明）。
  const exportReport = () => {
    if (!result) return;
    let note = null;
    let noteReadFailed = false;
    try {
      const parsedNote = parseStoredNoteResult(
        window.localStorage.getItem(
          noteStorageKey(
            result.funds.map((fund) => fund.code),
            result.requested_range
          )
        )
      );
      note = parsedNote.note;
      // 笔记损坏不能误报为无笔记。
      noteReadFailed = parsedNote.corrupt;
    } catch {
      // 读取失败不能静默当作没有笔记：导出后明说报告未含笔记。
      note = null;
      noteReadFailed = true;
    }
    const exportedAt = new Date();
    const markdown = buildWorkbenchReport({ result, exportedAt, note });
    const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = reportFilename(result, exportedAt);
    anchor.click();
    URL.revokeObjectURL(url);
    setReportMessage(
      noteReadFailed
        ? "报告已导出，但本地研究笔记读取失败，本报告未包含研究笔记。"
        : note && (note.conclusion.trim() || note.limitations.trim())
          ? "报告已导出（含已保存的研究笔记）。"
          : "报告已导出（无已保存的研究笔记）。"
    );
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(
        `${window.location.origin}/workbench${buildWorkbenchSearch(codes, range)}`
      );
      setCopied("done");
    } catch {
      setCopied("failed");
    }
  };

  const metricCell = (
    fund: ComparisonFund,
    kind: ComparisonMetricKind,
    pick: (m: NonNullable<ComparisonFund["metrics"]>) => number | null,
    unavailableText = "不可用"
  ) => {
    // 每个指标都可展开计算依据（结果/共同区间/样本/口径/注意）；
    // 不可用/不可比时依据卡明说状态，不补零。result 存在时才渲染本表。
    const evidence = result ? (
      <MetricEvidenceDetails evidence={comparisonEvidence(result, fund, kind)} />
    ) : null;
    if (fund.status === "unavailable") {
      return (
        <>
          <span className="text-muted-foreground">不可用</span>
          {evidence}
        </>
      );
    }
    if (!fund.metrics) {
      return (
        <>
          <span className="text-muted-foreground">未计算（不可比）</span>
          {evidence}
        </>
      );
    }
    const value = pick(fund.metrics);
    if (value == null) {
      return (
        <>
          <span className="text-muted-foreground">{unavailableText}</span>
          {evidence}
        </>
      );
    }
    return (
      <>
        <span className={toneClass(value)}>{formatMetricPercent(value)}</span>
        {evidence}
      </>
    );
  };

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6">
      <header className="mb-5">
        <h1 className="text-2xl font-semibold tracking-tight">研究工作台</h1>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
          选 2–4 只基金，在它们真实观测日的共同区间上同口径比较：归一化走势、收益与风险指标、回撤事件。
          全部为接口真实数据，无演示数据；指标只描述已发生的历史，不构成买卖建议。
        </p>
      </header>

      {/* 选基金 + 区间 */}
      <section
        aria-label="选择基金与区间"
        className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
      >
        <div className="flex flex-wrap items-center gap-2">
          {codes.map((code) => (
            <span
              key={code}
              className="inline-flex items-center gap-2 rounded-full border border-border bg-muted/50 py-1 pl-3 pr-1.5 text-sm"
            >
              <span
                aria-hidden
                className="h-2.5 w-2.5 shrink-0 rounded-full"
                style={{ backgroundColor: colorOf(code) }}
              />
              {fundLabel(code)}
              <button
                type="button"
                aria-label={`移除 ${fundLabel(code)}`}
                onClick={() => removeFund(code)}
                className="rounded-full p-1 text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          ))}
          <span className="text-xs text-muted-foreground">
            已选 {codes.length} / {MAX_FUNDS} 只（至少 {MIN_FUNDS} 只才能比较）
          </span>
        </div>

        <div className="relative mt-4 max-w-md">
          <div className="flex items-center gap-2 rounded-xl border border-border px-3">
            <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
            <input
              aria-label="搜索基金名称或代码添加"
              placeholder={full ? "已选满 4 只，移除后可再添加" : "搜索名称 / 代码添加基金"}
              value={query}
              disabled={full}
              onChange={(e) => onQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                const code = normalizeCode(query);
                if (code) addFund(code);
              }}
              className="w-full bg-transparent py-2.5 text-sm outline-none placeholder:text-muted-foreground disabled:opacity-50"
            />
          </div>
          {searching && (
            <p role="status" className="mt-2 text-xs text-muted-foreground">
              正在搜索…
            </p>
          )}
          {searchError && (
            <p role="alert" className="mt-2 text-xs text-positive">
              搜索失败：{searchError}
            </p>
          )}
          {suggestions.length > 0 && (
            <ul className="absolute z-20 mt-2 w-full rounded-2xl border border-border bg-background p-2 shadow-lg">
              {suggestions.map((s) => {
                const selected = codes.includes(s.code);
                return (
                  <li key={s.code}>
                    <button
                      type="button"
                      disabled={selected || full}
                      onClick={() => addFund(s.code, s.name)}
                      className="flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-sm hover:bg-muted disabled:opacity-50"
                    >
                      <span className="font-medium">{s.name}</span>
                      <span className="text-xs text-muted-foreground">
                        {s.code}
                        {selected ? " · 已选" : ""}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {searchActive && !searching && !searchError && searchQuery.data?.length === 0 && (
            <p className="mt-2 text-xs text-muted-foreground">
              没有匹配的基金。若已知代码，可直接输入代码后按回车添加。
            </p>
          )}
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <div className="flex flex-wrap gap-1" role="group" aria-label="比较区间">
            {RANGE_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={range === option.value}
                onClick={() => changeRange(option.value)}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                  range === option.value
                    ? "bg-foreground font-medium text-background"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground"
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => void copyLink()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
          >
            <Link2 className="h-3.5 w-3.5" />
            {copied === "done"
              ? "链接已复制"
              : copied === "failed"
                ? "复制失败，请手动复制地址栏"
                : "复制分享链接"}
          </button>
          <span className="text-xs text-muted-foreground">
            链接只含基金代码与区间，不含个人数据。
          </span>
        </div>
      </section>

      {codes.length < MIN_FUNDS && (
        <div className="rounded-2xl border border-dashed border-border bg-muted/40 p-8 text-center">
          <p className="text-sm font-medium">还差 {MIN_FUNDS - codes.length} 只基金</p>
          <p className="mt-1 text-xs text-muted-foreground">
            比较至少需要 {MIN_FUNDS} 只基金的共同观测区间，请在上方搜索添加。
          </p>
        </div>
      )}

      {codes.length >= MIN_FUNDS && comparison.isFetching && result && !comparison.isError && (
        <p role="status" className="mb-3 text-xs text-muted-foreground">
          正在更新数据，下方为上一次结果…
        </p>
      )}

      {codes.length >= MIN_FUNDS && comparison.isPending && (
        <p role="status" className="py-10 text-center text-sm text-muted-foreground">
          {comparison.isPaused
            ? "当前离线，请求已暂停；恢复网络后会自动重试。"
            : "正在读取共同区间数据…"}
        </p>
      )}

      {codes.length >= MIN_FUNDS && comparison.isError && (
        <div role="alert" className="rounded-2xl border border-border bg-muted/40 p-8 text-center">
          <p className="text-sm font-medium">比较数据暂时不可用</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {apiErrorMessage(comparison.error, "接口暂时不可用，请稍后重试。")}
            这里不会用演示数据顶替。
          </p>
          <button
            type="button"
            onClick={() => void comparison.refetch()}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-border px-4 py-2 text-sm hover:bg-muted"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 重试
          </button>
        </div>
      )}

      {result && !comparison.isError && codes.length >= MIN_FUNDS && (
        <>
          {result.status === "not_comparable" && (
            <div role="alert" className="mb-5 rounded-2xl border border-warning/50 bg-muted/40 p-4 sm:p-5">
              <p className="text-sm font-medium">当前选择不可比</p>
              <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
                {result.reason ?? "共同观测不足，无法在同一口径下比较。"}
                下方仍展示各基金的真实覆盖情况，不补零、不制造指标。
              </p>
              <button
                type="button"
                onClick={() => void comparison.refetch()}
                className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted"
              >
                <RefreshCw className="h-3.5 w-3.5" /> 重新读取
              </button>
            </div>
          )}

          {unavailableFunds.length > 0 && (
            <div className="mb-5 rounded-2xl border border-border bg-muted/40 p-4 sm:p-5">
              <p className="text-sm font-medium">有基金不可用</p>
              <ul className="mt-1 space-y-1 text-sm text-muted-foreground">
                {unavailableFunds.map((fund) => (
                  <li key={fund.code}>
                    {fundLabel(fund.code)}：{fund.unavailable_reason ?? "原因未登记"}
                  </li>
                ))}
              </ul>
              <button
                type="button"
                onClick={() => void comparison.refetch()}
                className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted"
              >
                <RefreshCw className="h-3.5 w-3.5" /> 重试读取
              </button>
            </div>
          )}

          <div className="mb-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={exportReport}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
            >
              <Download className="h-3.5 w-3.5" />
              导出研究报告（Markdown）
            </button>
            <span className="text-xs text-muted-foreground">
              含基金信息、共同区间、指标与口径、回撤事件、数据异常项与已保存的研究笔记；数字与本页一致，不可用项明说不可用。
            </span>
            {reportMessage && (
              <span role="status" className="text-xs text-muted-foreground">
                {reportMessage}
              </span>
            )}
          </div>

          {/* 共同有效区间（常驻） */}
          <section
            aria-label="共同有效区间"
            className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <h2 className="text-base font-semibold tracking-tight">共同有效区间</h2>
            <dl className="mt-3 grid grid-cols-2 gap-3 text-sm lg:grid-cols-4">
              <div>
                <dt className="text-xs text-muted-foreground">
                  请求区间（{rangeLabel(result.requested_range)}）
                </dt>
                <dd className="mt-1 font-medium tabular-nums">{requestedIntervalLabel(result)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">共同区间（真实观测交集）</dt>
                <dd className="mt-1 font-medium tabular-nums">{commonIntervalLabel(result)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">共同观测数</dt>
                <dd className="mt-1 font-medium tabular-nums">
                  {result.common_observations} 个
                  <span className="ml-1 text-xs font-normal text-muted-foreground">
                    （至少需要 {result.min_common_observations} 个）
                  </span>
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">数据生成时间</dt>
                <dd className="mt-1 font-medium tabular-nums">
                  {formatGeneratedAt(result.generated_at)}
                </dd>
              </div>
            </dl>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-3 font-medium">基金</th>
                    <th className="py-2 pr-3 font-medium">状态</th>
                    <th className="py-2 pr-3 font-medium">数据覆盖</th>
                    <th className="py-2 pr-3 font-medium">净值状态</th>
                    <th className="py-2 pr-3 font-medium">区间内观测</th>
                    <th className="py-2 pr-3 font-medium">交集剔除</th>
                    <th className="py-2 font-medium">说明</th>
                  </tr>
                </thead>
                <tbody>
                  {result.funds.map((fund) => (
                    <tr key={fund.code} className="border-b border-border/60 align-top">
                      <td className="py-2.5 pr-3 font-medium">{fundLabel(fund.code)}</td>
                      <td className="py-2.5 pr-3">{fundStatusLabel(fund)}</td>
                      <td className="py-2.5 pr-3 tabular-nums">
                        {fund.data_start && fund.data_end
                          ? `${fund.data_start} — ${fund.data_end}`
                          : "未登记"}
                      </td>
                      <td className="py-2.5 pr-3">{navStatusLabel(fund.nav_status)}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{fund.status === "unavailable" ? "未知" : fund.observations_in_range}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{fund.status === "unavailable" ? "未知" : fund.dropped_by_intersection}</td>
                      <td className="py-2.5 text-muted-foreground">
                        {fund.status === "unavailable"
                          ? fund.unavailable_reason ?? "原因未登记"
                          : (limiting.get(fund.code) ?? []).join("；") || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              共同区间取各可用基金在请求范围内真实观测日期的交集；某只基金历史较短或数据终点较早时，
              共同区间会被它截短，上表已标明。交集剔除是该基金在区间内有观测、但不在共同日期上的天数。
            </p>
          </section>

          {/* 归一化曲线 */}
          {result.status === "ok" && chartRows.length > 1 && (
            <section
              aria-label="归一化走势"
              className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
            >
              <h2 className="text-base font-semibold tracking-tight">归一化走势（起点 = 100）</h2>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                分红再投资总收益指数在共同区间起点统一设为 100，只展示相对走势；红涨绿跌不适用于线条本身，
                每条线对应哪只基金看图例。
              </p>
              <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                {result.funds
                  .filter((f) => f.series.length > 0)
                  .map((fund) => (
                    <li key={fund.code} className="inline-flex items-center gap-1.5">
                      <span
                        aria-hidden
                        className="h-2.5 w-2.5 shrink-0 rounded-full"
                        style={{ backgroundColor: colorOf(fund.code) }}
                      />
                      {fundLabel(fund.code)}
                    </li>
                  ))}
              </ul>
              <div className="mt-3 h-[360px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartRows} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                    <XAxis
                      dataKey="date"
                      axisLine={false}
                      tickLine={false}
                      tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                      dy={8}
                      minTickGap={40}
                    />
                    <YAxis
                      axisLine={false}
                      tickLine={false}
                      tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                      domain={["auto", "auto"]}
                      tickFormatter={(v: number) => String(Number(v.toFixed(2)))}
                    />
                    <Tooltip
                      contentStyle={{
                        background: "var(--background)",
                        border: "1px solid var(--border)",
                        borderRadius: "12px",
                      }}
                      formatter={(value, name) => [
                        Number(value).toFixed(2),
                        fundLabel(String(name)),
                      ]}
                    />
                    <ReferenceLine y={100} stroke="var(--border)" />
                    {result.funds
                      .filter((f) => f.series.length > 0)
                      .map((fund) => (
                        <Line
                          key={fund.code}
                          type="linear"
                          dataKey={fund.code}
                          name={fund.code}
                          stroke={colorOf(fund.code)}
                          strokeWidth={2}
                          dot={false}
                          connectNulls={false}
                        />
                      ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </section>
          )}

          {/* 同口径指标表 */}
          <section
            aria-label="同口径指标"
            className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <h2 className="text-base font-semibold tracking-tight">同口径指标（共同区间）</h2>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[560px] text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-3 font-medium">指标</th>
                    {result.funds.map((fund) => (
                      <th key={fund.code} className="py-2 pr-3 font-medium">
                        {fundLabel(fund.code)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="tabular-nums">
                  <tr className="border-b border-border/60">
                    <td className="py-2.5 pr-3">区间总收益（分红再投资）</td>
                    {result.funds.map((fund) => (
                      <td key={fund.code} className="py-2.5 pr-3">
                        {metricCell(fund, "totalReturn", (m) => m.total_return)}
                      </td>
                    ))}
                  </tr>
                  <tr className="border-b border-border/60">
                    <td className="py-2.5 pr-3">年化收益</td>
                    {result.funds.map((fund) => (
                      <td key={fund.code} className="py-2.5 pr-3">
                        {metricCell(fund, "annualizedReturn", (m) => m.annualized_return)}
                      </td>
                    ))}
                  </tr>
                  <tr className="border-b border-border/60">
                    <td className="py-2.5 pr-3">年化波动率</td>
                    {result.funds.map((fund) => (
                      <td key={fund.code} className="py-2.5 pr-3">
                        {metricCell(
                          fund,
                          "annualizedVolatility",
                          (m) => m.annualized_volatility,
                          fund.metrics
                            ? `不可用（单日样本 ${fund.metrics.volatility_sample_count} 个，不足 2 个）`
                            : "不可用"
                        )}
                        {fund.metrics?.annualized_volatility != null && (
                          <span className="ml-1 text-xs text-muted-foreground">
                            （样本 {fund.metrics.volatility_sample_count}）
                          </span>
                        )}
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-3">最大回撤</td>
                    {result.funds.map((fund) => (
                      <td key={fund.code} className="py-2.5 pr-3">
                        {metricCell(fund, "maxDrawdown", (m) => m.max_drawdown)}
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              所有指标只在共同区间按同一口径计算；缺失或不可用如实标注，不补零、不按指标排名。
              波动率剔除跨缺口的多日收益，样本数见括号。
            </p>
          </section>

          {/* 回撤解剖 */}
          <section
            aria-label="回撤事件"
            className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <h2 className="text-base font-semibold tracking-tight">
              回撤解剖（共同区间内最深至多 3 次）
            </h2>
            <div className="mt-4 space-y-6">
              {result.funds.map((fund) => (
                <div key={fund.code}>
                  <h3 className="text-sm font-medium">{fundLabel(fund.code)}</h3>
                  {fund.status === "unavailable" ? (
                    <p className="mt-1 text-sm text-muted-foreground">
                      不可用，未计算回撤事件。{fund.unavailable_reason ?? ""}
                    </p>
                  ) : result.status === "not_comparable" ? (
                    <p className="mt-1 text-sm text-muted-foreground">
                      不可比，未计算回撤事件。
                    </p>
                  ) : fund.drawdown_episodes.length === 0 ? (
                    <p className="mt-1 text-sm text-muted-foreground">
                      共同区间内未记录到回撤事件（曲线未跌破此前高点）。
                    </p>
                  ) : (
                    <div className="mt-2 overflow-x-auto">
                      <table className="w-full min-w-[640px] text-left text-sm">
                        <thead>
                          <tr className="border-b border-border text-xs text-muted-foreground">
                            <th className="py-2 pr-3 font-medium">峰值日</th>
                            <th className="py-2 pr-3 font-medium">谷底日</th>
                            <th className="py-2 pr-3 font-medium">修复日</th>
                            <th className="py-2 pr-3 font-medium">最大回撤</th>
                            <th className="py-2 pr-3 font-medium">下跌天数</th>
                            <th className="py-2 pr-3 font-medium">修复天数</th>
                            <th className="py-2 font-medium">水下天数</th>
                          </tr>
                        </thead>
                        <tbody className="tabular-nums">
                          {fund.drawdown_episodes.map((episode) => (
                            <tr
                              key={`${episode.peak_date}-${episode.trough_date}`}
                              className="border-b border-border/60 align-top"
                            >
                              <td className="py-2.5 pr-3">{episode.peak_date}</td>
                              <td className="py-2.5 pr-3">{episode.trough_date}</td>
                              <td className="py-2.5 pr-3">
                                {episode.recovered && episode.recovery_date ? (
                                  episode.recovery_date
                                ) : (
                                  <span className="text-warning">
                                    尚未修复
                                    {episode.note ? (
                                      <span className="block text-xs text-muted-foreground">
                                        {episode.note}
                                      </span>
                                    ) : null}
                                  </span>
                                )}
                              </td>
                              <td className="py-2.5 pr-3 text-negative">
                                {formatMetricPercent(episode.max_drawdown)}
                              </td>
                              <td className="py-2.5 pr-3">{episode.decline_days}</td>
                              <td className="py-2.5 pr-3">
                                {episode.recovery_days ?? "—（未修复）"}
                              </td>
                              <td className="py-2.5">{episode.underwater_days}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ))}
            </div>
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
              回撤按自然日计时：下跌天数从峰值到谷底，修复天数从谷底回到前高，水下天数从峰值到修复
              （未修复时统计至共同区间最后一日，不推导预计恢复日）。
            </p>
          </section>

          {/* 口径说明 */}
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
            <p className="mt-3 text-xs text-muted-foreground">
              数据状态见
              <Link
                href="/data-status"
                className="mx-1 underline underline-offset-2 hover:text-foreground"
              >
                数据状态页
              </Link>
              ；单只基金详情可从基金分析页进入。
            </p>
          </section>
        </>
      )}

      {codes.length >= MIN_FUNDS && (
        <WorkbenchNotes
          key={noteStorageKey(codes, range)}
          codes={codes}
          range={range}
          onApplySelection={applySelection}
        />
      )}
    </div>
  );
}

export default function WorkbenchPage() {
  return (
    <Suspense
      fallback={
        <p role="status" className="py-10 text-center text-sm text-muted-foreground">
          正在打开研究工作台…
        </p>
      }
    >
      <WorkbenchInner />
    </Suspense>
  );
}
