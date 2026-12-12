"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { freshnessMeta } from "@/components/data-freshness";
import { FundSearchError } from "@/components/fund-search-error";
import { motion } from "framer-motion";
import { Plus, Search, X, Download, BarChart3 } from "lucide-react";
import Link from "next/link";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  FundDetail,
  FundSummary,
  NavPoint,
  apiErrorMessage,
  createLatestRequestGuard,
  getFundDetail,
  getFundNavHistory,
  searchFunds,
  formatPercent,
  todayInShanghai,
} from "@/services/fund";
import { buildCompareChart } from "./compare-chart";
import { buildCompareCsv, canExportCompareCsv, normalizeSize } from "./compare-csv";
import { MetricEvidenceDetails } from "@/components/metric-evidence";
import {
  fundDetailEvidence,
  type DetailMetricKind,
} from "@/components/metric-evidence-logic";

const COLORS = ["#0071e3", "#ff3b30", "#00a550", "#ff9500", "#af52de", "#5856d6"];

interface CompareFund {
  id: string;
  code: string;
  detail: FundDetail | null;
  /** 总收益指数历史（归一化口径）。不用 K 线：开放基金无真实 OHLC，K 线接口返回空。 */
  navHistory: NavPoint[];
  loading: boolean;
  error: string | null;
}

export default function ComparePage() {
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<FundSummary[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchRetryKey, setSearchRetryKey] = useState(0);
  const [searchRetrying, setSearchRetrying] = useState(false);
  const [funds, setFunds] = useState<CompareFund[]>([]);
  const [addingCount, setAddingCount] = useState(0);
  const adding = addingCount > 0;
  const suggestionGuard = useRef(createLatestRequestGuard());
  const fundIds = useRef(new Map<string, string>());
  const nextId = useRef(0);

  // Search suggestions：失败（含后端 503）报错+重试，不装无匹配；
  // 真实无匹配是成功返回空数组，不显示错误。
  const searchQueryRef = useRef("");
  useEffect(() => {
    const guard = suggestionGuard.current;
    const token = guard.next();
    setSuggestions([]);
    // 区分改查询与重试同一查询：重试时保留错误提示并显示重试中，
    // 不能一点击就把错误组件卸载、整个防抖+请求期间空白。
    if (searchQueryRef.current !== query) {
      searchQueryRef.current = query;
      setSearchError(null);
    }
    if (!query.trim()) {
      setSearchError(null);
      setSearchRetrying(false);
      return;
    }
    setSearchRetrying(true);
    const t = setTimeout(() => {
      searchFunds(query)
        .then((r) => {
          if (guard.isLatest(token)) {
            setSuggestions(r.slice(0, 6));
            setSearchError(null);
          }
        })
        .catch((err: unknown) => {
          if (!guard.isLatest(token)) return;
          setSuggestions([]);
          setSearchError(
            apiErrorMessage(err, "基金搜索暂时不可用，请稍后重试")
          );
        })
        .finally(() => {
          if (guard.isLatest(token)) setSearchRetrying(false);
        });
    }, 250);
    return () => {
      clearTimeout(t);
      guard.next();
    };
  }, [query, searchRetryKey]);

  const loadFund = async (id: string, upper: string) => {
    setAddingCount((count) => count + 1);
    try {
      const [detail, navHistory] = await Promise.all([
        getFundDetail(upper),
        getFundNavHistory(upper, "1Y"),
      ]);
      setFunds((prev) =>
        prev.map((f) =>
          f.id === id
            ? { ...f, detail, navHistory, loading: false, error: null }
            : f
        )
      );
    } catch (err) {
      // 净值历史/详情 503 等失败如实报错（后端原话），不渲染空曲线装无数据。
      setFunds((prev) =>
        prev.map((f) =>
          f.id === id
            ? {
                ...f,
                loading: false,
                error: `加载失败：${apiErrorMessage(err, "数据暂时不可用，请稍后重试")}`,
              }
            : f
        )
      );
    } finally {
      setAddingCount((count) => count - 1);
    }
  };

  const addFund = async (code: string) => {
    const upper = code.trim().toUpperCase();
    if (!upper || fundIds.current.has(upper)) return;

    const id = `f${++nextId.current}`;
    fundIds.current.set(upper, id);
    setFunds((prev) => [...prev, { id, code: upper, detail: null, navHistory: [], loading: true, error: null }]);
    suggestionGuard.current.next();
    setQuery("");
    setSuggestions([]);
    setSearchError(null);
    await loadFund(id, upper);
  };

  const retryFund = (fund: CompareFund) => {
    if (fund.loading) return;
    setFunds((prev) =>
      prev.map((f) => (f.id === fund.id ? { ...f, loading: true, error: null } : f))
    );
    void loadFund(fund.id, fund.code);
  };

  const removeFund = (id: string) => {
    fundIds.current.forEach((currentId, code) => {
      if (currentId === id) fundIds.current.delete(code);
    });
    setFunds((prev) => prev.filter((f) => f.id !== id));
  };

  // 走势图：净值历史共同区间归一化（见 compare-chart.ts 的口径说明）。
  const chart = useMemo(
    () =>
      buildCompareChart(
        funds.map((fund) => ({ id: fund.id, points: fund.navHistory })),
      ),
    [funds],
  );
  const chartData = chart.rows;
  const drawableFunds = funds.filter((fund) => chart.drawableIds.includes(fund.id));
  // 已加载完成却画不出线的基金必须明说，不能静默少一条线。
  const undrawableFunds = funds.filter(
    (fund) => !fund.loading && !fund.error && !chart.drawableIds.includes(fund.id),
  );
  const fundColor = (fund: CompareFund) =>
    COLORS[funds.findIndex((f) => f.id === fund.id) % COLORS.length];
  const fundLabel = (fund: CompareFund) =>
    `${fund.detail?.name?.trim() || fund.code}（${fund.code}）`;

  const metricRow = (
    label: string,
    getValue: (detail: FundDetail) => string | number | null | undefined,
    format?: (value: number) => string,
    signed = false,
    // 有后端数据支撑的关键指标可展开计算依据；各基金样本区间可能不同，
    // 依据卡逐只披露统计区间/样本，避免把不同口径数字直接相比。
    evidenceKind?: DetailMetricKind
  ) => ({
    label,
    cells: funds.map((fund) => {
      const value = fund.detail ? getValue(fund.detail) : null;
      const available =
        typeof value === "number"
          ? Number.isFinite(value)
          : typeof value === "string" && value.trim() !== "";
      return {
        text: available
          ? typeof value === "number"
            ? (format ? format(value) : String(value))
            : String(value)
          : "",
        className:
          available && signed && typeof value === "number"
            ? value > 0
              ? "text-positive"
              : value < 0
                ? "text-negative"
                : ""
            : "",
        evidence:
          evidenceKind && fund.detail
            ? fundDetailEvidence(fund.detail, evidenceKind)
            : null,
      };
    }),
  });

  const comparisonRows = [
    metricRow("类型", (d) => d.type),
    metricRow("净值", (d) => d.nav, (v) => v.toFixed(4)),
    metricRow("净值日期", (d) => d.navDate),
    // stale 只表示观测日滞后，不等于快照恢复；统一用五态中文标签。
    metricRow("数据状态", (d) => freshnessMeta(d.navStatus).label),
    metricRow("日收益", (d) => d.returns?.daily, formatPercent, true),
    metricRow("周收益", (d) => d.returns?.weekly, formatPercent, true),
    metricRow("月收益", (d) => d.returns?.monthly, formatPercent, true),
    metricRow("年收益", (d) => d.returns?.yearly, formatPercent, true, "yearlyReturn"),
    metricRow("最大回撤", (d) => d.metrics?.maxDrawdown, formatPercent, true, "maxDrawdown"),
    metricRow("波动率", (d) => d.metrics?.volatility, formatPercent, false, "volatility"),
    metricRow("夏普比率", (d) => d.metrics?.sharpe, (v) => v.toFixed(2), false, "sharpe"),
    metricRow("风险等级", (d) => d.riskLevel),
    metricRow("规模", (d) => normalizeSize(d.size)),
  ];

  const csvFunds = funds.map((fund) => ({
    code: fund.code,
    name: fund.detail?.name,
    loading: fund.loading,
    error: fund.error,
    hasDetail: fund.detail != null,
  }));
  const canExport = canExportCompareCsv(csvFunds);

  const exportCsv = () => {
    if (!canExport) return;
    const csv = buildCompareCsv(
      csvFunds,
      comparisonRows.map((row) => ({
        label: row.label,
        cells: row.cells.map((cell) => cell.text),
      })),
    );
    const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `基金对比-${todayInShanghai()}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
      {/* Header */}
      <section className="mb-8">
        <motion.h1
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease: [0.23, 1, 0.32, 1] }}
          className="text-2xl font-semibold tracking-tight sm:text-3xl"
        >
          基金对比
        </motion.h1>
        <motion.p
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.05, ease: [0.23, 1, 0.32, 1] }}
          className="mt-2 text-muted-foreground"
        >
          同时比较多只基金，从收益、风险与性价比中做出更理性的选择
        </motion.p>
      </section>

      {/* Search & Add */}
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.1, ease: [0.23, 1, 0.32, 1] }}
        className="mb-6 flex flex-col gap-3 sm:flex-row"
      >
        <div className="relative flex-1">
          <Search className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入基金代码 / 名称加入对比"
            className="h-11 rounded-2xl border-border bg-background pl-11 text-base shadow-sm placeholder:text-muted-foreground/60"
          />
          {searchError && (
            <FundSearchError
              message={searchError}
              onRetry={() => setSearchRetryKey((key) => key + 1)}
              isRetrying={searchRetrying}
              className="rounded-2xl"
            />
          )}
          {suggestions.length > 0 && (
            <div className="absolute z-20 mt-2 w-full rounded-2xl border border-border bg-background p-2 shadow-lg">
              {suggestions.map((s) => (
                <button
                  key={s.code}
                  onClick={() => addFund(s.code)}
                  className="flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-sm hover:bg-muted"
                >
                  <span className="font-medium">{s.name}</span>
                  <span className="text-xs text-muted-foreground">{s.code}</span>
                </button>
              ))}
            </div>
          )}
        </div>
        <Button
          onClick={() => query.trim() && addFund(query.trim())}
          disabled={!query.trim() || adding}
          className="h-11 rounded-2xl px-6"
        >
          <Plus className="mr-2 h-4 w-4" />
          添加
        </Button>
      </motion.div>

      {/* Chart */}
      {funds.length > 0 && funds.every((f) => !f.loading) && chartData.length === 0 && (
        <div className="mb-6 rounded-2xl border border-dashed border-border bg-muted/40 p-8 text-center">
          <p className="text-sm font-medium">收益走势暂不可用</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {funds.some((f) => f.error)
              ? "有基金数据加载失败（见下方指标对比中的错误提示），可重试后再看走势；失败不等于没有净值历史。"
              : "已添加基金没有可共用的净值观测日作同一基准（或净值历史不足），不绘制推测曲线。"}
          </p>
        </div>
      )}
      {chartData.length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.15, ease: [0.23, 1, 0.32, 1] }}
          className="mb-6 rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-4">
            <h3 className="text-base font-semibold tracking-tight">收益走势对比</h3>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              总收益指数归一化（分红再投资计入，不会画出假下跌）：所有基金共用同一基准日
              {chart.commonStart ? ` ${chart.commonStart} ` : " "}
              （该日各基金均有真实净值观测）并以该日为 0%，纵轴为相对基准日的累计涨跌；
              ETF 亦按净值口径，不用场内市价。缺失交易日以直线连接相邻真实观测点，不补造数据。
            </p>
            <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
              {drawableFunds.map((fund) => (
                <li key={fund.id} className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: fundColor(fund) }}
                  />
                  {fundLabel(fund)} · 基准日 {chart.baseDates[fund.id]}
                </li>
              ))}
            </ul>
            {undrawableFunds.length > 0 && (
              <p className="mt-2 text-xs text-muted-foreground">
                未绘入走势：{undrawableFunds.map((fund) => fundLabel(fund)).join("、")}
                （净值历史不足或与其它基金无共同观测日，下方指标表仍可查看）。
              </p>
            )}
          </div>
          <div className="h-[360px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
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
                  tickFormatter={(v) => `${((v - 1) * 100).toFixed(0)}%`}
                />
                <Tooltip
                  contentStyle={{
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: "12px",
                    boxShadow: "0 8px 30px rgba(0,0,0,0.08)",
                  }}
                  itemStyle={{ fontSize: 13 }}
                  formatter={(value, name) => [
                    `${((Number(value) - 1) * 100).toFixed(2)}%`,
                    name,
                  ]}
                />
                {drawableFunds.map((fund) => (
                  <Line
                    key={fund.id}
                    type="linear"
                    dataKey={fund.id}
                    name={fundLabel(fund)}
                    stroke={fundColor(fund)}
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 4, strokeWidth: 0, fill: fundColor(fund) }}
                    connectNulls
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </motion.div>
      )}

      {/* Fund cards + comparison table */}
      {funds.length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.2, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-2"
        >
          <div className="flex items-center justify-between gap-3 px-4 py-3">
            <h3 className="text-base font-semibold tracking-tight">指标对比</h3>
            <Button onClick={exportCsv} disabled={!canExport} variant="outline" size="sm" className="rounded-lg">
              <Download className="mr-2 h-4 w-4" />
              导出 CSV
            </Button>
          </div>
          <p className="px-4 pb-3 text-xs text-muted-foreground">
            各基金的指标口径与数据日期可能不同，不可直接排名；数据状态为「更新滞后」表示净值观测日期滞后（不等于快照恢复，快照会单独标注生成时间）；缺失指标显示「不可用」，导出时留空。用 Excel 查看时请从「数据 → 从文本/CSV」导入并关闭自动类型检测，保留基金代码前导零。{!canExport && " 有基金加载中、失败或缺详情时暂不可导出，请重试或移除后再导出。"}
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <caption className="sr-only">基金指标对比，行是指标，列是基金</caption>
              <thead>
                <tr className="border-b border-border text-left text-muted-foreground">
                  <th scope="col" className="whitespace-nowrap px-4 py-3 font-medium">指标</th>
                  {funds.map((fund, i) => (
                    <th
                      key={fund.id}
                      scope="col"
                      className="min-w-[200px] px-4 py-3 align-top font-normal"
                    >
                      <div className="flex items-center gap-3">
                        <span
                          className="h-3 w-3 rounded-full flex-shrink-0"
                          style={{ backgroundColor: COLORS[i % COLORS.length] }}
                        />
                        <div className="text-foreground">
                          {fund.detail ? (
                            <Link
                              href={`/fund/${fund.code}`}
                              className="font-medium hover:text-accent"
                            >
                              {fund.detail.name?.trim() || "不可用"}
                            </Link>
                          ) : (
                            <span className="font-medium">不可用</span>
                          )}
                          <div className="text-xs text-muted-foreground">{fund.code}</div>
                          {fund.loading && <div className="text-xs text-muted-foreground">加载中…</div>}
                          {fund.error && (
                            <div className="text-negative text-xs">
                              {fund.error}{" "}
                              <button
                                type="button"
                                onClick={() => retryFund(fund)}
                                className="font-medium text-accent hover:underline"
                              >
                                重试
                              </button>
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="mt-2 flex items-center justify-end gap-1">
                        {fund.detail && (
                          <Link href={`/fund/${fund.code}`}>
                            <Button variant="outline" size="sm" className="h-7 rounded-lg text-xs">
                              <BarChart3 className="mr-1 h-3 w-3" />
                              详情
                            </Button>
                          </Link>
                        )}
                        <button
                          onClick={() => removeFund(fund.id)}
                          className="inline-flex items-center justify-center rounded-full p-2 text-muted-foreground transition-colors hover:bg-muted hover:text-negative"
                          aria-label={`移除 ${fund.code}`}
                        >
                          <X className="h-4 w-4" />
                        </button>
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {comparisonRows.map((row) => (
                  <tr
                    key={row.label}
                    className="border-b border-border last:border-0 transition-colors hover:bg-muted/40"
                  >
                    <th scope="row" className="whitespace-nowrap px-4 py-3 text-left font-medium">
                      {row.label}
                    </th>
                    {row.cells.map((cell, i) => (
                      <td
                        key={funds[i].id}
                        className={`px-4 py-3 text-right tabular-nums font-medium ${cell.className}`}
                      >
                        {cell.text ? (
                          row.label === "类型" ? (
                            <Badge variant="outline">{cell.text}</Badge>
                          ) : (
                            cell.text
                          )
                        ) : (
                          <span className="text-muted-foreground">不可用</span>
                        )}
                        {cell.evidence && (
                          <MetricEvidenceDetails evidence={cell.evidence} />
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </motion.div>
      )}

      {/* Empty state */}
      {funds.length === 0 && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.25, ease: [0.23, 1, 0.32, 1] }}
          className="mt-6 rounded-2xl border border-dashed border-border bg-muted/40 p-12 text-center"
        >
          <BarChart3 className="mx-auto mb-3 h-10 w-10 text-muted-foreground/40" />
          <p className="text-sm text-muted-foreground">
            搜索并添加基金，至少添加两只基金进行对比分析
          </p>
        </motion.div>
      )}

      {/* Loading state for individual fund */}
      {funds.some((f) => f.loading) && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className="mt-6 rounded-2xl border border-border bg-background p-4 text-center text-sm text-muted-foreground"
        >
          正在加载基金数据...
        </motion.div>
      )}
    </div>
  );
}
