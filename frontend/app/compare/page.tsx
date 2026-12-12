"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { freshnessMeta } from "@/components/data-freshness";
import { motion } from "framer-motion";
import { Plus, Search, X, Download, BarChart3 } from "lucide-react";
import Link from "next/link";
import {
  CartesianGrid,
  Legend,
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
  KlinePoint,
  createLatestRequestGuard,
  getFundDetail,
  getFundKlineHistory,
  searchFunds,
  formatPercent,
  escapeCsvCell,
} from "@/services/fund";

const COLORS = ["#0071e3", "#ff3b30", "#00a550", "#ff9500", "#af52de", "#5856d6"];

// The market endpoint keeps the full history for detail-page zooming.  The
// compare view has no range control, so keep only the latest year here.
function keepLatestYear(points: KlinePoint[]): KlinePoint[] {
  if (points.length === 0) return points;

  const timestamp = (date: string) => {
    const value = /^\d{4}-\d{2}$/.test(date) ? `${date}-01` : date;
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : NaN;
  };
  const latest = Math.max(...points.map((point) => timestamp(point.date)));
  if (!Number.isFinite(latest)) return points;

  const cutoff = new Date(latest);
  cutoff.setFullYear(cutoff.getFullYear() - 1);
  return points.filter((point) => timestamp(point.date) >= cutoff.getTime());
}

interface CompareFund {
  id: string;
  code: string;
  detail: FundDetail | null;
  kline: KlinePoint[];
  loading: boolean;
  error: string | null;
}

export default function ComparePage() {
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<FundSummary[]>([]);
  const [funds, setFunds] = useState<CompareFund[]>([]);
  const [addingCount, setAddingCount] = useState(0);
  const adding = addingCount > 0;
  const suggestionGuard = useRef(createLatestRequestGuard());
  const fundIds = useRef(new Map<string, string>());
  const nextId = useRef(0);

  // Search suggestions
  useEffect(() => {
    const guard = suggestionGuard.current;
    const token = guard.next();
    setSuggestions([]);
    if (!query.trim()) return;
    const t = setTimeout(() => {
      // 搜索失败时不显示任何建议（不编造候选基金）。
      searchFunds(query)
        .then((r) => {
          if (guard.isLatest(token)) setSuggestions(r.slice(0, 6));
        })
        .catch(() => {
          if (guard.isLatest(token)) setSuggestions([]);
        });
    }, 250);
    return () => {
      clearTimeout(t);
      guard.next();
    };
  }, [query]);

  const addFund = async (code: string) => {
    const upper = code.trim().toUpperCase();
    if (!upper || fundIds.current.has(upper)) return;

    const id = `f${++nextId.current}`;
    fundIds.current.set(upper, id);
    setFunds((prev) => [...prev, { id, code: upper, detail: null, kline: [], loading: true, error: null }]);
    suggestionGuard.current.next();
    setQuery("");
    setSuggestions([]);
    setAddingCount((count) => count + 1);

    try {
      const [detail, kline] = await Promise.all([
        getFundDetail(upper),
        getFundKlineHistory(upper, "1Y"),
      ]);
      const recentKline = keepLatestYear(kline);
      setFunds((prev) =>
        prev.map((f) =>
          f.id === id
            ? { ...f, detail, kline: recentKline, loading: false, error: null }
            : f
        )
      );
    } catch (err) {
      setFunds((prev) =>
        prev.map((f) =>
          f.id === id
            ? { ...f, loading: false, error: `加载失败: ${err instanceof Error ? err.message : "未知错误"}` }
            : f
        )
      );
    } finally {
      setAddingCount((count) => count - 1);
    }
  };

  const removeFund = (id: string) => {
    fundIds.current.forEach((currentId, code) => {
      if (currentId === id) fundIds.current.delete(code);
    });
    setFunds((prev) => prev.filter((f) => f.id !== id));
  };

  // Build comparison chart data from kline points
  const chartData = useMemo(() => {
    if (funds.length === 0 || funds.every((f) => f.kline.length === 0)) return [];

    // Build a date-indexed series for every fund.  Do not align by array index:
    // funds often have different inception dates or missing trading days, so
    // the i-th point in one series is not necessarily the same date as the
    // i-th point in another series.
    const series = funds.map((fund) => {
      const byDate = new Map<string, number>();
      let firstClose: number | null = null;

      for (const point of fund.kline) {
        if (!point.date || !Number.isFinite(point.close)) continue;
        byDate.set(point.date, point.close);
        if (firstClose === null && point.close !== 0) firstClose = point.close;
      }

      return { fund, byDate, firstClose };
    });

    // Use the union of actual dates so newer funds start at their real
    // inception date instead of being shifted onto the longest series.
    const dates = Array.from(
      new Set(series.flatMap(({ byDate }) => Array.from(byDate.keys())))
    ).sort();

    return dates.map((date) => {
      const entry: Record<string, string | number | null> = { date };
      for (const { fund, byDate, firstClose } of series) {
        const close = byDate.get(date);
        entry[fund.id] =
          close !== undefined && firstClose !== null ? close / firstClose : null;
      }
      return entry;
    });
  }, [funds]);

  const metricRow = (
    label: string,
    getValue: (detail: FundDetail) => string | number | null | undefined,
    format?: (value: number) => string,
    signed = false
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
    metricRow("年收益", (d) => d.returns?.yearly, formatPercent, true),
    metricRow("最大回撤", (d) => d.metrics?.maxDrawdown, formatPercent, true),
    metricRow("波动率", (d) => d.metrics?.volatility, formatPercent),
    metricRow("夏普比率", (d) => d.metrics?.sharpe, (v) => v.toFixed(2)),
    metricRow("风险等级", (d) => d.riskLevel),
    metricRow("规模", (d) => d.size),
  ];

  const exportCsv = () => {
    const rows = [
      ["基金代码", ...funds.map((fund) => fund.code)],
      ["基金名称", ...funds.map((fund) => fund.detail?.name?.trim() || "")],
      ...comparisonRows.map((row) => [row.label, ...row.cells.map((cell) => cell.text)]),
    ];
    const csv = rows
      .map((row) => row.map(escapeCsvCell).join(","))
      .join("\r\n");
    const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const now = new Date();
    const date = [
      now.getFullYear(),
      String(now.getMonth() + 1).padStart(2, "0"),
      String(now.getDate()).padStart(2, "0"),
    ].join("-");
    link.href = url;
    link.download = `基金对比-${date}.csv`;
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
      {chartData.length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.15, ease: [0.23, 1, 0.32, 1] }}
          className="mb-6 rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-4">
            <h3 className="text-base font-semibold tracking-tight">收益走势对比</h3>
            <p className="text-xs text-muted-foreground">净值归一化走势（全部从 1.0 开始）</p>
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
                  formatter={(value) => [
                    `${((Number(value) - 1) * 100).toFixed(2)}%`,
                    undefined,
                  ]}
                />
                <Legend
                  verticalAlign="top"
                  height={36}
                  iconType="circle"
                  formatter={(value: string) => {
                    const fund = funds.find((f) => f.id === value);
                    return <span className="text-xs">{fund?.detail?.name ?? value}</span>;
                  }}
                />
                {funds
                  .filter((f) => f.kline.length > 0)
                  .map((fund, i) => (
                    <Line
                      key={fund.id}
                      type="monotone"
                      dataKey={fund.id}
                      stroke={COLORS[i % COLORS.length]}
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 4, strokeWidth: 0, fill: COLORS[i % COLORS.length] }}
                      connectNulls={false}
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
            <Button onClick={exportCsv} variant="outline" size="sm" className="rounded-lg">
              <Download className="mr-2 h-4 w-4" />
              导出 CSV
            </Button>
          </div>
          <p className="px-4 pb-3 text-xs text-muted-foreground">
            各基金的指标口径与数据日期可能不同，不可直接排名；数据状态为「更新滞后」表示净值观测日期滞后（不等于快照恢复，快照会单独标注生成时间）；缺失指标显示「不可用」，导出时留空。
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
                          {fund.error && <div className="text-negative text-xs">{fund.error}</div>}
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
