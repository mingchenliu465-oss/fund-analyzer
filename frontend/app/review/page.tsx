"use client";

import { useEffect, useState } from "react";
import { MetricCard } from "@/components/metric-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { motion } from "framer-motion";
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Briefcase,
  FileText,
  Lightbulb,
  Sparkles,
  Target,
  TrendingUp,
  Trophy,
} from "lucide-react";
import Link from "next/link";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  DailyReview,
  HoldingItem,
  RealPortfolioSummary,
  getAllHoldings,
  getDailyReview,
  getRealPortfolio,
  formatCurrency,
  formatPercentValue,
  realizedProfit,
  sumNullable,
  profitToneClass,
} from "@/services/fund";

export default function ReviewPage() {
  const [portfolio, setPortfolio] = useState<RealPortfolioSummary | null>(null);
  const [allHoldings, setAllHoldings] = useState<HoldingItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dailyReview, setDailyReview] = useState<DailyReview | null>(null);

  useEffect(() => {
    Promise.all([getRealPortfolio(), getAllHoldings()])
      .then(([summary, holdings]) => {
        setPortfolio(summary);
        setAllHoldings(holdings);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "数据暂时不可用，请重新加载。");
      })
      .finally(() => setLoading(false));
    // 复盘生成失败时保持 null（页面显示"暂无"），不使用任何占位文案数据。
    getDailyReview()
      .then(setDailyReview)
      .catch(() => setDailyReview(null));
  }, []);

  // ── Derived data ──

  const activeHoldings = (portfolio?.holdings ?? []).filter((h) => !h.is_sold);
  const soldHoldings = allHoldings.filter((h) => h.is_sold);
  const totalValue = portfolio?.total_value ?? null;
  const totalProfit = portfolio?.total_profit ?? null;
  const totalProfitPct = portfolio?.total_profit_pct ?? null;
  const hasData = activeHoldings.length > 0 || soldHoldings.length > 0;

  // 市值缺失的持仓不能补零绘制，否则会在曲线上产生虚假的零值。
  const chartData = activeHoldings
    .filter(
      (h): h is HoldingItem & { current_value: number } => !!h.buy_date && h.current_value != null
    )
    .map((h) => ({
      name: h.fund_name.length > 8 ? h.fund_name.slice(0, 8) + "…" : h.fund_name,
      value: h.current_value,
    }))
    .sort((a, b) => b.value - a.value);

  // Calculate type allocation for attribution
  const typeMap: Record<string, {
    value: number | null;
    cost: number | null;
    profit: number | null;
    count: number;
  }> = Object.create(null);
  for (const h of activeHoldings) {
    const t = h.fund_type || "其他";
    const group = (typeMap[t] ??= { value: 0, cost: 0, profit: 0, count: 0 });
    // 各字段独立累计，任一持仓缺失该项时不能用部分和冒充该类总额。
    group.value = sumNullable([group.value, h.current_value]);
    group.cost = sumNullable([group.cost, h.cost]);
    group.profit = sumNullable([group.profit, h.profit]);
    group.count += 1;
  }

  const attributionData = Object.entries(typeMap).map(([name, d]) => ({
    name,
    value: totalValue != null && totalValue > 0 && d.value != null
      ? Math.round((d.value / totalValue) * 100)
      : null,
    profit: d.profit,
    profitPct: d.cost != null && d.cost > 0 && d.profit != null ? (d.profit / d.cost) * 100 : null,
    count: d.count,
  }));

  // Generate insights
  const insights: { icon: typeof Trophy; title: string; content: string }[] = [];
  if (hasData) {
    // 收益缺失（profit_pct 为 null）的持仓不得参与"最好/最差"评选：
    // 用 ?? 0 排序会把"没数据"当成 0% 混进排名，文案还会把缺失说成具体涨幅。
    const ratedHoldings = activeHoldings.filter(
      (h): h is HoldingItem & { profit_pct: number } => h.profit_pct != null
    );
    const bestHolding = [...ratedHoldings].sort((a, b) => b.profit_pct - a.profit_pct)[0];
    const worstHolding = [...ratedHoldings].sort((a, b) => a.profit_pct - b.profit_pct)[0];

    if (bestHolding && bestHolding.profit_pct > 0) {
      insights.push({
        icon: Trophy,
        title: "最佳表现",
        content: `${bestHolding.fund_name} 盈利 ${bestHolding.profit_pct.toFixed(2)}%，是收益率可计算的持仓中表现最好的基金。`,
      });
    }
    if (worstHolding && worstHolding.profit_pct < 0) {
      insights.push({
        icon: Target,
        title: "收益最低",
        content: `${worstHolding.fund_name} 亏损 ${Math.abs(worstHolding.profit_pct).toFixed(2)}%，是收益率可计算的持仓中收益率最低的一只。`,
      });
    }
    // 估值缺失不能补零，否则部分市值会扭曲结构占比。
    const valuesComplete = activeHoldings.every(
      (h) => h.current_value != null && Number.isFinite(h.current_value)
    );
    const valueForTypes = (types: string[]) =>
      sumNullable(types.filter((t) => typeMap[t]).map((t) => typeMap[t].value));
    // ETF/ETF联接只是交易形式，底层可能是债券/商品，不能一律算权益类。
    const stockValue = valueForTypes(["股票型"]);
    const bondValue = valueForTypes(["债券型", "货币型"]);
    if (totalValue == null || !valuesComplete || stockValue == null || bondValue == null) {
      insights.push({
        icon: Lightbulb,
        title: "持仓结构",
        content: "估值不完整，暂无法计算持仓结构占比。",
      });
    } else if (totalValue > 0) {
      const stockPct = (stockValue / totalValue) * 100;
      const bondPct = (bondValue / totalValue) * 100;
      // 只陈述当前持仓结构事实，不给出目标比例或调仓方向（产品红线）。
      insights.push({
        icon: Lightbulb,
        title: "持仓结构",
        content: `权益类占当前持仓市值 ${stockPct.toFixed(0)}%，固收类占 ${bondPct.toFixed(0)}%（其余为其他类型或未分类）。以上为当前结构描述，不构成投资建议。`,
      });
    }
  }

  // ── Loading state ──
  if (loading) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-20 text-center">
        <div className="mx-auto h-8 w-8 animate-spin rounded-full border-2 border-foreground/20 border-t-foreground" />
        <p className="mt-4 text-sm text-muted-foreground">加载投资数据…</p>
      </div>
    );
  }

  // ── Error state ──
  if (error) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-20 text-center">
        <FileText className="mx-auto h-12 w-12 text-muted-foreground/30" />
        <h1 className="mt-4 text-xl font-semibold">数据加载失败</h1>
        <p className="mt-2 text-sm text-muted-foreground">{error}</p>
        <Button
          onClick={() => window.location.reload()}
          variant="outline"
          className="mt-4 h-10 rounded-xl"
        >
          重新加载
        </Button>
      </div>
    );
  }

  // ── Empty state ──
  if (!hasData) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
        <section className="mb-12">
          <motion.h1
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, ease: [0.23, 1, 0.32, 1] }}
            className="text-2xl font-semibold tracking-tight sm:text-3xl"
          >
            投资复盘
          </motion.h1>
          <motion.p
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, delay: 0.05, ease: [0.23, 1, 0.32, 1] }}
            className="mt-2 text-muted-foreground"
          >
            回顾历史收益、收益来源与持仓结构
          </motion.p>
        </section>
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.1 }}
          className="rounded-2xl border border-dashed border-border bg-muted/40 p-16 text-center"
        >
          <Briefcase className="mx-auto mb-4 h-12 w-12 text-muted-foreground/30" />
          <h3 className="text-lg font-medium">暂无持仓数据</h3>
          <p className="mt-2 text-sm text-muted-foreground">
            录入真实交易记录后，这里将展示你的历史收益与持仓结构分析。
          </p>
          <Link href="/portfolio" className="mt-4 inline-block">
            <Button className="h-10 rounded-xl">去录入持仓</Button>
          </Link>
        </motion.div>
      </div>
    );
  }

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
          投资复盘
        </motion.h1>
        <motion.p
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.05, ease: [0.23, 1, 0.32, 1] }}
          className="mt-2 text-muted-foreground"
        >
          基于真实持仓数据的投资表现回顾
        </motion.p>
      </section>

      {/* AI 每日复盘 */}
      <motion.section
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.12, ease: [0.23, 1, 0.32, 1] }}
        className="mb-8"
      >
        <div className="rounded-2xl border border-border bg-background p-4 sm:p-5">
          <div className="mb-3 flex items-start justify-between">
            <div>
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-accent" />
                <h3 className="text-base font-semibold tracking-tight">AI 每日复盘</h3>
                <Badge variant="outline" className="text-[10px]">
                  {dailyReview?.provider === "llm" ? "智能生成" : "自动生成"}
                </Badge>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                {dailyReview?.generated_date || dailyReview?.date
                  ? `复盘生成于 ${dailyReview.generated_date ?? dailyReview.date} · `
                  : ""}
                {dailyReview?.nav_dates && dailyReview.nav_dates.length > 1
                  ? `净值日期 ${dailyReview.nav_dates[0]} 至 ${dailyReview.nav_dates[dailyReview.nav_dates.length - 1]} · `
                  : dailyReview?.nav_date
                    ? `净值日期 ${dailyReview.nav_date} · `
                    : ""}
                基于你的真实持仓与最近净值区间收益归因自动生成，仅供参考
              </p>
            </div>
          </div>
          {dailyReview && dailyReview.segments.length > 0 ? (
            <div className="space-y-2.5">
              {dailyReview.segments.map((seg, i) => (
                <div
                  key={i}
                  className="flex items-start gap-2.5 rounded-xl border border-border bg-muted/20 px-3 py-2.5 text-sm"
                >
                  <span className="mt-0.5 shrink-0 rounded-md bg-muted px-1.5 text-[10px] font-medium text-muted-foreground">
                    {seg.type}
                  </span>
                  <span className="leading-relaxed text-foreground/90">{seg.text}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">暂无复盘内容。</p>
          )}
        </div>
      </motion.section>

      {/* Metrics cards */}
      <div className="mb-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          title="持仓市值"
          value={totalValue != null ? formatCurrency(totalValue, 0) : "不可用"}
          trend="neutral"
          subtitle={`${activeHoldings.length} 只基金`}
          icon={Briefcase}
          delay={0.1}
        />
        <MetricCard
          title="浮动盈亏"
          value={totalProfit != null ? formatCurrency(totalProfit, 0) : "不可用"}
          trend={totalProfit == null || totalProfit === 0 ? "neutral" : totalProfit > 0 ? "up" : "down"}
          trendValue={
            totalProfit != null && totalProfitPct != null
              ? formatPercentValue(totalProfitPct)
              : undefined
          }
          subtitle="累计未实现"
          icon={TrendingUp}
          delay={0.15}
        />
        <MetricCard
          title="已平仓数量"
          value={`${soldHoldings.length} 笔`}
          trend="neutral"
          subtitle="历史交易记录"
          icon={Activity}
          delay={0.2}
        />
        <MetricCard
          title="持仓类型"
          value={`${Object.keys(typeMap).length} 种`}
          trend="neutral"
          subtitle="资产类别分布"
          icon={Target}
          delay={0.25}
        />
      </div>

      {/* Attribution + Chart */}
      <div className="mb-8 grid gap-6 lg:grid-cols-2">
        {/* Holdings breakdown */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.3, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-4">
            <h3 className="text-base font-semibold tracking-tight">持仓明细</h3>
            <p className="text-xs text-muted-foreground">各基金当前市值</p>
          </div>
          <div className="h-[280px]">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                <XAxis
                  dataKey="name"
                  axisLine={false}
                  tickLine={false}
                  tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                  dy={8}
                />
                <YAxis
                  axisLine={false}
                  tickLine={false}
                  tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                  tickFormatter={(v) => `¥${(v / 10000).toFixed(0)}万`}
                />
                <Tooltip
                  contentStyle={{
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: "12px",
                    boxShadow: "0 8px 30px rgba(0,0,0,0.08)",
                  }}
                  itemStyle={{ fontSize: 13 }}
                  formatter={(value) => [formatCurrency(Number(value), 0), undefined]}
                />
                <Area
                  type="monotone"
                  dataKey="value"
                  stroke="#0071e3"
                  fill="#0071e3"
                  fillOpacity={0.08}
                  strokeWidth={2}
                  dot={{ r: 3, fill: "#0071e3" }}
                  name="当前市值"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </motion.div>

        {/* Type attribution */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.35, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-4">
            <h3 className="text-base font-semibold tracking-tight">资产类型分布</h3>
            <p className="text-xs text-muted-foreground">按基金类型的仓位与盈亏分析</p>
          </div>
          <div className="space-y-3">
            {attributionData.length > 0 ? (
              attributionData.map((item) => (
                <div
                  key={item.name}
                  className="flex items-center justify-between rounded-xl border border-border p-3"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium">{item.name}</span>
                      <Badge variant="outline" className="text-[10px]">
                        {item.count} 只
                      </Badge>
                    </div>
                    <div className="mt-0.5 flex items-center gap-3 text-xs text-muted-foreground">
                      <span>{item.value != null ? `占比 ${item.value}%` : "占比不可用"}</span>
                      <span
                        className={`font-medium ${
                          profitToneClass(item.profit)
                        }`}
                      >
                        {item.profit != null
                          ? `${item.profit > 0 ? "+" : ""}${formatCurrency(item.profit, 0)}`
                          : "不可用"}
                      </span>
                    </div>
                  </div>
                  {/* Mini progress bar */}
                  <div className="ml-3 h-1.5 w-16 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-accent"
                      style={{ width: `${item.value != null ? Math.min(100, item.value) : 0}%` }}
                    />
                  </div>
                </div>
              ))
            ) : (
              <p className="py-8 text-center text-sm text-muted-foreground">暂无数据</p>
            )}
          </div>
        </motion.div>
      </div>

      {/* Trade history */}
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.4, ease: [0.23, 1, 0.32, 1] }}
        className="mb-8 rounded-2xl border border-border bg-background p-2"
      >
        <div className="px-4 py-4">
          <h3 className="text-base font-semibold tracking-tight">交易记录</h3>
          <p className="text-xs text-muted-foreground">
            {allHoldings.length > 0
              ? `共 ${allHoldings.length} 笔交易（含 ${soldHoldings.length} 笔已平仓）`
              : "暂无交易记录"}
          </p>
        </div>
        {allHoldings.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-muted-foreground">
                  <th className="px-4 py-3 font-medium">基金</th>
                  <th className="px-4 py-3 font-medium">买入日期</th>
                  <th className="px-4 py-3 font-medium">卖出日期</th>
                  <th className="px-4 py-3 text-right font-medium">成本</th>
                  <th className="px-4 py-3 text-right font-medium">市值/卖出金额</th>
                  <th className="px-4 py-3 text-right font-medium">盈亏</th>
                  <th className="px-4 py-3 text-center font-medium">状态</th>
                </tr>
              </thead>
              <tbody>
                {allHoldings.slice(0, 20).map((h) => {
                  const realized = h.is_sold ? realizedProfit(h.cost, h.sell_amount) : null;
                  const profit = h.is_sold ? realized?.profit ?? null : h.profit;
                  const profitPct = h.is_sold ? realized?.profitPct ?? null : h.profit_pct;
                  const displayValue = h.is_sold ? h.sell_amount : h.current_value;
                  return (
                    <tr
                      key={h.id}
                      className="border-b border-border last:border-0 transition-colors hover:bg-muted/40"
                    >
                      <td className="px-4 py-3">
                        <div className="font-medium">{h.fund_name}</div>
                        <div className="text-xs text-muted-foreground">{h.fund_code}</div>
                      </td>
                      <td className="px-4 py-3 text-muted-foreground">{h.buy_date}</td>
                      <td className="px-4 py-3 text-muted-foreground">
                        {h.is_sold ? h.sell_date : "—"}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {h.cost != null ? formatCurrency(h.cost, 0) : "不可用"}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {displayValue != null ? formatCurrency(displayValue, 0) : "不可用"}
                      </td>
                      <td
                        className={`px-4 py-3 text-right tabular-nums font-medium ${
                          profitToneClass(profit)
                        }`}
                      >
                        {profit != null ? (
                          <>
                            {profit > 0 ? "+" : ""}{formatCurrency(profit, 0)}
                            {profitPct != null && (
                              <div className="text-xs">({formatPercentValue(profitPct)})</div>
                            )}
                          </>
                        ) : (
                          "不可用"
                        )}
                      </td>
                      <td className="px-4 py-3 text-center">
                        {h.is_sold ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-negative/10 px-2.5 py-1 text-xs font-medium text-negative">
                            <ArrowDownRight className="h-3 w-3" />
                            已平仓
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full bg-positive/10 px-2.5 py-1 text-xs font-medium text-positive">
                            <ArrowUpRight className="h-3 w-3" />
                            持有中
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="py-12 text-center text-sm text-muted-foreground">
            暂无交易记录，前往
            <Link href="/portfolio" className="mx-1 text-accent hover:underline">
              投资组合
            </Link>
            录入持仓
          </div>
        )}
      </motion.div>

      {/* Insights */}
      {insights.length > 0 && (
        <section>
          <motion.h2
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, delay: 0.45, ease: [0.23, 1, 0.32, 1] }}
            className="mb-4 text-lg font-semibold tracking-tight"
          >
            投资洞察
          </motion.h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {insights.map((item, index) => (
              <motion.div
                key={item.title}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{
                  duration: 0.5,
                  delay: 0.5 + index * 0.05,
                  ease: [0.23, 1, 0.32, 1],
                }}
                className="rounded-2xl border border-border bg-muted/40 p-5"
              >
                <div className="mb-3 flex h-9 w-9 items-center justify-center rounded-xl bg-background">
                  <item.icon className="h-4 w-4 text-foreground" />
                </div>
                <h4 className="mb-1.5 font-semibold text-sm">{item.title}</h4>
                <p className="text-sm leading-relaxed text-muted-foreground">{item.content}</p>
              </motion.div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
