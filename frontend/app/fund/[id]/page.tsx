"use client";

import { useEffect, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Percent,
  Search,
  Star,
  TrendingDown,
  TrendingUp,
  User,
  Zap,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { MetricCard } from "@/components/metric-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { KLineChart, isExchangeTradedCode } from "@/components/kline-chart";
import { DrawdownChart } from "@/components/drawdown-chart";
import { RiskIndicatorTable } from "@/components/risk-indicator-table";
import { TopHoldingsTable } from "@/components/top-holdings-table";
import { PeerComparison } from "@/components/peer-comparison";
import {
  ApiError,
  HoldStructure,
  NavPeriod,
  formatCurrency,
  formatPercent,
  formatRatio,
  getFundDetail,
  getFundDrawdownHistory,
  getFundKlineHistory,
  getFundNavHistory,
  KlinePoint,
  getFundStatisticsAudit,
  getHoldStructure,
  getPeerComparison,
  getReturnRanking,
  recordBrowsedFund,
} from "@/services/fund";
import { useFundSearch } from "@/hooks/use-fund-search";

import { Users } from "lucide-react";

// ── K 线周期与时间范围（标准基金看板：周期 × 时间 双维度）──

const PERIODS: { key: NavPeriod; label: string }[] = [
  { key: "日K", label: "日K" },
  { key: "周K", label: "周K" },
  { key: "月K", label: "月K" },
];

type ChartRange = "1M" | "3M" | "6M" | "1Y" | "3Y";

const RANGES: { key: ChartRange; label: string }[] = [
  { key: "1M", label: "1月" },
  { key: "3M", label: "3月" },
  { key: "6M", label: "6月" },
  { key: "1Y", label: "1年" },
  { key: "3Y", label: "3年" },
];

export default function FundDetailPage() {
  const params = useParams();
  const rawId = params?.id;
  const code = typeof rawId === "string" ? rawId.toUpperCase() : "";

  const [period, setPeriod] = useState<NavPeriod>("日K");
  const [chartRange, setChartRange] = useState<ChartRange>("1Y");
  const [query, setQuery] = useState("");
  const [sectorLegendPortal, setSectorLegendPortal] = useState<HTMLDivElement | null>(null);
  // Deep analysis uses several slower endpoints. Keep it opt-in so the core
  // fund page becomes useful as soon as the detail request is ready.
  const [analysisEnabled, setAnalysisEnabled] = useState(false);
  const { suggestions: fundSuggestions } = useFundSearch(query, 6);
  const suggestions = fundSuggestions.map(({ code: suggestionCode, name }) => ({
    code: suggestionCode,
    name,
  }));

  // ── React Query: 基金详情（5 分钟缓存）──
  const {
    data: fund,
    isLoading: fundLoading,
    error: fundError,
  } = useQuery({
    queryKey: ["fundDetail", code],
    queryFn: () => getFundDetail(code),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
  });

  // 查看基金详情后，记录到"最近浏览"（供首页面板展示）
  useEffect(() => {
    if (fund) recordBrowsedFund(fund);
  }, [fund]);

  // 场内交易（ETF/LOF）走市价 K 线，场外基金只有净值。LOF 的类型字段
  // 不是 "ETF"，靠代码段识别（与 KLineChart 的渲染判定共用同一真源）。
  const exchangeTraded = fund?.type === "ETF" || isExchangeTradedCode(code);
  const isLof = exchangeTraded && fund?.type !== "ETF";

  // ── React Query: K 线/净值走势数据（按 code + period 缓存，range 为纯视图状态）──
  const { data: klineData = [], isFetching: klineFetching, isError: klineError } = useQuery({
    queryKey: ["kline", code, period],
    queryFn: () => getFundKlineHistory(code, period),
    enabled: !!fund && fund.code === code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
    placeholderData: keepPreviousData,
  });

  // 场外基金没有场内行情、永远拿不到 K 线：走势图改用净值历史画折线，
  // 数据走 /nav-history（按 chartRange 取点）。此前页面只查 K 线，场外
  // 基金这块必然恒空，与卡片文案承诺的“净值折线”不符。
  const { data: navData = [], isFetching: navFetching, isError: navError } = useQuery({
    queryKey: ["nav-history", code, chartRange],
    queryFn: () => getFundNavHistory(code, chartRange),
    enabled: !!fund && fund.code === code && !exchangeTraded,
    staleTime: 5 * 60 * 1000,
    retry: 0,
    placeholderData: keepPreviousData,
  });

  // 折线模式只读 close：把单位净值如实映射为折线点（OHLC 全等净值，
  // 不构造任何不存在的开/高/低），成交量为 null（场外无场内成交量）。
  const chartData: KlinePoint[] = exchangeTraded
    ? klineData
    : navData.map((p) => ({
        date: p.date,
        open: p.nav,
        high: p.nav,
        low: p.nav,
        close: p.nav,
        volume: null,
        turnover: null,
      }));
  const chartFetching = exchangeTraded ? klineFetching : navFetching;
  const chartError = exchangeTraded ? klineError : navError;

  // ── React Query: 回撤数据（按 code + period 缓存）──
  const { data: drawdownData = [] } = useQuery({
    queryKey: ["drawdown", code, period],
    queryFn: () => getFundDrawdownHistory(code, period),
    enabled: analysisEnabled && !!code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
    placeholderData: keepPreviousData,
  });

  const { data: statisticsAudit = null } = useQuery({
    queryKey: ["statisticsAudit", code, period],
    queryFn: () => getFundStatisticsAudit(code, period),
    enabled: analysisEnabled && !!code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 同类对比 ──
  const { data: peers = [] } = useQuery({
    queryKey: ["peers", code],
    queryFn: () => getPeerComparison(code),
    enabled: analysisEnabled && !!code,
    staleTime: 30 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 收益排名 ──
  const { data: ranking = null } = useQuery({
    queryKey: ["ranking", code],
    queryFn: () => getReturnRanking(code),
    enabled: analysisEnabled && !!code,
    staleTime: 30 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 持有人结构 ──
  const { data: holdStructure = null } = useQuery<HoldStructure | null>({
    queryKey: ["holdStructure"],
    queryFn: getHoldStructure,
    enabled: analysisEnabled && !!code,
    staleTime: 2 * 60 * 60 * 1000, // 2 小时（季报数据）
    retry: 0,
  });

  if (!code) {
    return (
      <div className="mx-auto max-w-7xl px-4 py-20 text-center sm:px-6">
        <h1 className="text-2xl font-semibold">缺少基金代码</h1>
        <p className="mt-2 text-muted-foreground">请在 URL 中输入基金代码，例如 /fund/000300。</p>
        <Link href="/" className="mt-6 inline-block">
          <Button className="h-12 rounded-2xl bg-foreground px-6 text-background hover:bg-foreground/90">
            <ArrowLeft className="mr-2 h-4 w-4" /> 返回首页
          </Button>
        </Link>
      </div>
    );
  }

  if (!fund && (fundError || fund === null)) {
    const notFound = fundError instanceof ApiError && fundError.status === 404;
    return (
      <div className="mx-auto max-w-7xl px-4 py-20 text-center sm:px-6">
        <AlertTriangle className="mx-auto h-12 w-12 text-warning" />
        <h1 className="mt-4 text-2xl font-semibold">
          {notFound ? `未找到基金 ${code}` : "基金数据暂时不可用"}
        </h1>
        <p className="mt-2 text-muted-foreground">
          {notFound ? "请检查基金代码是否正确，或返回首页搜索。" : "请稍后重试。"}
        </p>
        <Link href="/" className="mt-6 inline-block">
          <Button className="h-12 rounded-2xl bg-foreground px-6 text-background hover:bg-foreground/90">
            <ArrowLeft className="mr-2 h-4 w-4" /> 返回首页
          </Button>
        </Link>
      </div>
    );
  }

  if (!fund || fundLoading) {
    return (
      <div className="mx-auto max-w-7xl px-4 py-20 text-center text-muted-foreground sm:px-6">
        加载中…
      </div>
    );
  }

  // 涨跌幅缺失时后端返回 null。绝不能只写 `>= 0`：null >= 0 在 JS 里为 true，
  // 会渲染成"上涨箭头 + 绿色 +0.00%"，把"拿不到行情"伪装成真实的持平报价。
  const changePct = fund.changePct;
  const hasChange = changePct != null;
  const isUp = hasChange && changePct >= 0;
  // 数据源未提供基金经理任职天数时不显示，绝不用成立日期估算。
  // 注意：后端返回的是 **null**（字段存在、值为 null），不是 undefined。
  const managerDays = fund.managerDays;
  const latestDrawdown = drawdownData.length ? drawdownData[drawdownData.length - 1].drawdown : fund.metrics.maxDrawdown;
  const recoveryStatus = latestDrawdown >= -0.005 ? "已修复" : latestDrawdown > fund.metrics.maxDrawdown + 0.01 ? "正在修复中" : "回撤中";
  const recoveryClass = recoveryStatus === "已修复" ? "text-positive" : "text-negative";
  const diagnosis = fund.metrics.maxDrawdown <= -0.2
    ? "历史波动较大，适合能承受明显回撤的长期投资者。"
    : fund.metrics.maxDrawdown <= -0.1
      ? "收益和波动较为均衡，建议结合持有期限观察。"
      : "历史回撤相对温和，但仍需关注收益是否匹配预期。";

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-8">
      <section className="mb-6 rounded-2xl border border-accent/20 bg-accent/5 p-5 sm:p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div><div className="flex items-center gap-2 text-sm font-semibold"><Zap className="h-4 w-4 text-accent" />基金诊断</div><p className="mt-2 text-sm leading-relaxed text-muted-foreground">{diagnosis}</p></div>
          <div className="grid grid-cols-2 gap-3 text-sm sm:min-w-[250px]"><div className="rounded-xl border border-border bg-background/70 p-3"><span className="block text-xs text-muted-foreground">近一年收益</span><strong className={fund.oneYearReturn == null ? "mt-1 block text-muted-foreground" : fund.oneYearReturn >= 0 ? "mt-1 block text-positive" : "mt-1 block text-negative"}>{formatPercent(fund.oneYearReturn)}</strong></div><div className="rounded-xl border border-border bg-background/70 p-3"><span className="block text-xs text-muted-foreground">最大回撤</span><strong className="mt-1 block text-negative">{formatPercent(fund.metrics.maxDrawdown)}</strong></div></div>
        </div>
        <p className="mt-4 border-t border-accent/10 pt-3 text-xs text-muted-foreground">根据历史数据生成，仅帮助理解，不构成买卖建议。</p>
      </section>
      {/* Header */}
      <section className="mb-6">
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease: [0.23, 1, 0.32, 1] }}
        >
          <Link
            href="/"
            className="mb-3 inline-flex items-center text-sm font-medium text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="mr-1 h-4 w-4" /> 返回首页
          </Link>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{fund.name}</h1>
              <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                <Badge variant="default" className="font-medium">{fund.code}</Badge>
                <span className="text-muted-foreground">{fund.type}</span>
                <span className="text-muted-foreground">·</span>
                <span className="text-muted-foreground">{fund.company}</span>
                <span className="text-muted-foreground">·</span>
                <Badge variant={getRiskBadgeVariant(fund.metrics.riskScore)}>
                  风险 {fund.metrics.riskLevel ?? "暂无"}
                </Badge>
                <Badge variant="outline" className="inline-flex items-center gap-1">
                  <User className="h-3 w-3" />
                  {fund.manager}
                </Badge>
                <Badge variant="outline" className="inline-flex items-center gap-1">
                  <Star className="h-3 w-3 fill-warning text-warning" />
                  {fund.rating} 星
                </Badge>
                {fund.tags.map((tag) => (
                  <Badge key={tag} variant="outline">
                    {tag}
                  </Badge>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-4 text-right">
              <div>
                <div className="text-xs text-muted-foreground">最新净值</div>
                <div className="text-2xl font-semibold tabular-nums">{formatCurrency(fund.nav, 4)}</div>
              </div>
              <div>
                <div className="text-xs text-muted-foreground">日涨跌幅</div>
                <div
                  className={`flex items-center justify-end gap-1 text-2xl font-semibold tabular-nums ${
                    !hasChange
                      ? "text-muted-foreground"
                      : isUp
                        ? "text-positive"
                        : "text-negative"
                  }`}
                >
                  {!hasChange ? null : isUp ? (
                    <TrendingUp className="h-5 w-5" />
                  ) : (
                    <TrendingDown className="h-5 w-5" />
                  )}
                  {hasChange ? formatPercent(changePct * 0.01) : "—"}
                </div>
              </div>
            </div>
          </div>
        </motion.div>

        {/* Inline search */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.05, ease: [0.23, 1, 0.32, 1] }}
          className="relative mt-4 max-w-xl"
        >
          <div className="relative">
            <Search className="absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索基金代码 / 名称切换"
              className="h-11 rounded-2xl border-border bg-background pl-11 text-base shadow-sm placeholder:text-muted-foreground/60"
            />
          </div>
          {suggestions.length > 0 && (
            <div className="absolute z-20 mt-2 w-full rounded-2xl border border-border bg-background p-2 shadow-lg">
              {suggestions.map((s) => (
                <Link
                  key={s.code}
                  href={`/fund/${s.code}`}
                  onClick={() => {
                    setQuery("");
                  }}
                  className="flex items-center justify-between rounded-xl px-3 py-2.5 text-sm hover:bg-muted"
                >
                  <span className="font-medium">{s.name}</span>
                  <span className="text-muted-foreground">{s.code}</span>
                </Link>
              ))}
            </div>
          )}
        </motion.div>
      </section>

      {/* Meta info */}
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.08, ease: [0.23, 1, 0.32, 1] }}
        className="mb-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4"
      >
        <MetaItem label="基金规模" value={fund.size} />
        <MetaItem label="成立时间" value={fund.inceptionDate} />
        {/* 投资风格当前一律为 null（无真实持仓风格数据）-> 显示"—"，不猜。 */}
        <MetaItem label="投资风格" value={fund.investmentStyle ?? "—"} />
        <MetaItem
          label="基金经理"
          value={
            // 原代码写的是 `managerDays !== undefined`，而后端给的是 null ——
            // 于是 null 走进 toLocaleString() 分支，整个页面渲染中断（Runtime Error）。
            typeof managerDays === "number"
              ? `${fund.manager} · 从业 ${managerDays.toLocaleString()} 天`
              : fund.manager
          }
        />
      </motion.div>

      {/* Return metric cards */}
      <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <MetricCard
          title="近一年收益"
          value={formatPercent(fund.returns.yearly)}
          // 历史不足一年时 yearly 为 null。绝不能 `>= 0`：null >= 0 为 true，
          // 会显示成上涨，并标注"跑赢基准"—— 一个从未计算过的基准比较。
          trend={fund.returns.yearly == null ? "neutral" : fund.returns.yearly >= 0 ? "up" : "down"}
          trendValue={fund.returns.yearly == null ? "历史不足一年" : fund.returns.yearly >= 0 ? undefined : "近一年为负"}
          subtitle="近12个月"
          icon={TrendingUp}
          delay={0.1}
        />
        <div className="rounded-2xl border border-border bg-background p-4">
          <div className="text-xs text-muted-foreground">回撤修复</div>
          <div className={`mt-1 text-xl font-semibold ${recoveryClass}`}>{recoveryStatus}</div>
          <p className="mt-1 text-xs text-muted-foreground">根据最新净值相对历史高点判断</p>
        </div>
        <MetricCard
          title="最大回撤"
          value={formatPercent(fund.metrics.maxDrawdown)}
          trend="down"
          trendValue="历史极端情况"
          subtitle="成立以来"
          icon={TrendingDown}
          delay={0.15}
        />
        <MetricCard
          title="夏普比率"
          value={formatRatio(fund.metrics.sharpe)}
          trend="neutral"
          subtitle="风险调整后收益"
          icon={Zap}
          delay={0.2}
        />
        <MetricCard
          title="波动率"
          value={formatPercent(fund.metrics.volatility)}
          trend="neutral"
          subtitle="年度波动幅度"
          icon={Percent}
          delay={0.25}
        />
      </div>

      {/* Return breakdown + ranking */}
      <div className="mb-5 grid gap-4 lg:grid-cols-4">
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.28, ease: [0.23, 1, 0.32, 1] }}
          className="grid grid-cols-3 gap-3 lg:col-span-3"
        >
          {[
            { label: "日收益", value: fund.returns.daily },
            { label: "周收益", value: fund.returns.weekly },
            { label: "月收益", value: fund.returns.monthly },
          ].map((item) => (
            <div
              key={item.label}
              className="rounded-2xl border border-border bg-background p-4"
            >
              <div className="text-xs text-muted-foreground">{item.label}</div>
              <div
                className={`mt-1 text-xl font-semibold tabular-nums ${
                  item.value == null
                    ? "text-muted-foreground"
                    : item.value >= 0
                      ? "text-positive"
                      : "text-negative"
                }`}
              >
                {/* 历史不足时后端返回 null。旧代码直接 item.value >= 0，
                    null 会被强制转成 0 并渲染成绿色的 "+0.00%" —— 把"算不出来"
                    伪装成一个真实的持平收益。 */}
                {formatPercent(item.value)}
              </div>
            </div>
          ))}
        </motion.div>

        {ranking && ranking.rank > 0 && (
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, delay: 0.3, ease: [0.23, 1, 0.32, 1] }}
            className="flex flex-col justify-center rounded-2xl border border-border bg-background p-4"
          >
            <div className="text-xs text-muted-foreground">收益排名</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">
              #{ranking.rank}
              <span className="text-sm font-normal text-muted-foreground">
                {" "}
                / {ranking.total}
              </span>
            </div>
            <div className="text-xs text-muted-foreground">前 {ranking.percentile ?? '--'}%（近一年收益）</div>
          </motion.div>
        )}
      </div>

      {/* K-line chart */}
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.32, ease: [0.23, 1, 0.32, 1] }}
        className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
      >
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-base font-semibold tracking-tight">
              {exchangeTraded ? "K线走势" : "净值走势"}
            </h3>
            <p className="text-xs text-muted-foreground">
              {fund.type === "ETF"
                ? "红涨绿跌 · OHLC 蜡烛图 · 实时行情"
                : isLof
                  ? "红涨绿跌 · OHLC 蜡烛图 · 场内交易价格（非净值）"
                  : "净值折线 · 日/周/月度净值点 · T-1净值，交易日盘后更新"}
            </p>
          </div>
          <div className="flex flex-col gap-2">
            {/* 周期（日/周/月K 仅场内有意义；场外净值只有时间范围） */}
            {exchangeTraded && (
            <div className="flex flex-wrap gap-1 rounded-xl border border-border bg-muted/40 p-1">
              {PERIODS.map((p) => (
                <button
                  key={p.key}
                  onClick={() => setPeriod(p.key)}
                  disabled={klineFetching}
                  className={`rounded-lg px-3 py-1 text-xs font-medium transition-colors ${
                    period === p.key
                      ? "bg-background shadow-sm text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            )}
            {/* 时间范围 */}
            <div className="flex flex-wrap gap-1 rounded-xl border border-border bg-muted/40 p-1">
              {RANGES.map((r) => (
                <button
                  key={r.key}
                  onClick={() => setChartRange(r.key)}
                  disabled={chartFetching}
                  className={`rounded-lg px-3 py-1 text-xs font-medium transition-colors ${
                    chartRange === r.key
                      ? "bg-background shadow-sm text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {r.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="h-[320px] w-full">
          {chartData.length > 0 ? (
            <KLineChart
              key={exchangeTraded ? `${code}-${period}` : `${code}-nav-${chartRange}`}
              data={chartData}
              fundType={fund.type}
              code={code}
              period={exchangeTraded ? period : "日K"}
              chartRange={chartRange}
              chartMode={exchangeTraded ? undefined : "line"}
            />
          ) : (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              {chartError ? "数据暂时不可用，请重新加载。" : "暂无真实数据。"}
            </div>
          )}
        </div>
        <p className="mt-2 text-[11px] text-muted-foreground">
          {fund.type === "ETF"
            ? "ETF 为场内实时行情（含开/高/低/收与成交量），盘中实时更新。"
            : isLof
              ? "LOF 在交易所挂牌交易，此处展示场内行情（开/高/低/收与成交量）；场内价格与基金净值是两个数，差额为折溢价，净值见页面上方。数据源不可用时此处不会显示任何替代数据。"
              : "场外基金每个交易日仅一个单位净值，此处展示净值走势（非 K 线）；净值为 T-1，交易日盘后更新。数据源不可用时此处不会显示任何替代数据。"}
        </p>
      </motion.div>

      {/* Drawdown + Risk indicators */}
      <div className="mb-5 grid gap-4 lg:grid-cols-2">
        {analysisEnabled ? (
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, delay: 0.35, ease: [0.23, 1, 0.32, 1] }}
            className="rounded-2xl border border-border bg-background p-4 sm:p-5"
          >
            <div className="mb-3">
              <h3 className="text-base font-semibold tracking-tight">历史最大回撤</h3>
              <p className="text-xs text-muted-foreground">基于选定周期计算的滚动回撤</p>
            </div>
            <div className="h-[260px]">
              {drawdownData.length > 0 ? (
                <DrawdownChart data={drawdownData} />
              ) : (
                <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                  暂无数据
                </div>
              )}
            </div>
          </motion.div>
        ) : (
          <div className="flex min-h-[340px] flex-col justify-center rounded-2xl border border-dashed border-border bg-muted/20 p-6">
            <div className="text-sm font-semibold">深度分析</div>
            <p className="mt-2 max-w-sm text-sm text-muted-foreground">
              回撤曲线、同类对比和持有人结构需要额外读取数据。核心行情已经加载，点击后再加载这些分析。
            </p>
            <Button
              onClick={() => setAnalysisEnabled(true)}
              className="mt-5 w-fit rounded-xl bg-foreground text-background hover:bg-foreground/90"
            >
              加载深度分析 <ArrowRight className="ml-2 h-4 w-4" />
            </Button>
          </div>
        )}

        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.38, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-3">
            <h3 className="text-base font-semibold tracking-tight">风险指标</h3>
            <p className="text-xs text-muted-foreground">综合评估基金风险收益特征</p>
          </div>
          <RiskIndicatorTable metrics={fund.metrics} />
          {analysisEnabled && statisticsAudit && (
            <div className="mt-4 border-t border-border pt-4">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h4 className="text-sm font-semibold">数据质量与统计区间</h4>
                  <p className="mt-1 text-xs text-muted-foreground">
                    基于累计净值；极端收益只提示复核，不会修改历史数据。
                  </p>
                </div>
                <Badge variant={statisticsAudit.status === "review" ? "warning" : statisticsAudit.status === "available" ? "positive" : "outline"}>
                  {statisticsAudit.status === "review" ? "需要复核" : statisticsAudit.status === "available" ? "数据可用" : "数据不足"}
                </Badge>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
                <div className="rounded-lg border border-border p-2">
                  <span className="block text-muted-foreground">净值观测</span>
                  <strong className="mt-1 block tabular-nums">{statisticsAudit.observations}</strong>
                </div>
                <div className="rounded-lg border border-border p-2">
                  <span className="block text-muted-foreground">极端日收益</span>
                  <strong className="mt-1 block tabular-nums">{statisticsAudit.outliers.length}</strong>
                </div>
                <div className="rounded-lg border border-border p-2">
                  <span className="block text-muted-foreground">重复日期</span>
                  <strong className="mt-1 block tabular-nums">{statisticsAudit.duplicateDates}</strong>
                </div>
              </div>
              {statisticsAudit.volatilityCi ? (
                <p className="mt-3 text-xs text-muted-foreground">
                  年化波动率 95% 区间：{formatPercent(statisticsAudit.volatilityCi.lower)} ～ {formatPercent(statisticsAudit.volatilityCi.upper)}
                </p>
              ) : (
                <p className="mt-3 text-xs text-muted-foreground">有效日收益不足，暂无法估计波动率区间。</p>
              )}
            </div>
          )}
        </motion.div>
      </div>

      {/* Sector + Holdings */}
      <div className="mb-5 grid gap-4 lg:grid-cols-2">
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.41, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-3">
            <h3 className="text-base font-semibold tracking-tight">行业分布</h3>
            <p className="text-xs text-muted-foreground">按行业/资产类别划分的持仓占比</p>
          </div>
          <div>
            <ResponsiveContainer width="100%" height={204}>
              <PieChart>
                <Pie
                  data={fund.sectors}
                  cx="50%"
                  cy="50%"
                  innerRadius={55}
                  outerRadius={90}
                  paddingAngle={2}
                  dataKey="weight"
                  strokeWidth={0}
                >
                  {fund.sectors.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={entry.color} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: "12px",
                    boxShadow: "0 8px 30px rgba(0,0,0,0.08)",
                  }}
                  itemStyle={{ color: "var(--foreground)", fontSize: 13 }}
                  formatter={(value, name) => [`${value}%`, name]}
                />
                {sectorLegendPortal && (
                  <Legend
                    portal={sectorLegendPortal}
                    iconType="circle"
                    labelStyle={{ overflowWrap: "anywhere" }}
                    formatter={(value: string) => (
                      <span className="text-xs text-muted-foreground">{value}</span>
                    )}
                  />
                )}
              </PieChart>
            </ResponsiveContainer>
            {/* Let the legend's wrapped rows take up space below the plot. */}
            <div ref={setSectorLegendPortal} />
          </div>
          <div className="mt-2 grid grid-cols-2 gap-2">
            {fund.sectors.map((item, index) => (
              <div
                key={`${item.name}-${index}`}
                className="flex items-center justify-between rounded-lg border border-border p-2"
              >
                <div className="flex items-center gap-2">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: item.color }}
                  />
                  <span className="text-xs">{item.name}</span>
                </div>
                <span className="text-xs font-medium tabular-nums">{item.weight}%</span>
              </div>
            ))}
          </div>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.44, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-3">
            <h3 className="text-base font-semibold tracking-tight">重仓方向</h3>
            <p className="text-xs text-muted-foreground">前十大持仓 / 股票、债券及基金资产</p>
          </div>
          <TopHoldingsTable holdings={fund.topHoldings} />
        </motion.div>
      </div>

      {/* Peer comparison */}
      {analysisEnabled && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.47, ease: [0.23, 1, 0.32, 1] }}
          className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-3">
            <h3 className="text-base font-semibold tracking-tight">同类基金对比</h3>
            <p className="text-xs text-muted-foreground">与相同类型基金的近一年收益、风险指标对比</p>
          </div>
          <PeerComparison data={peers} targetCode={fund.code} />
        </motion.div>
      )}

      {/* Hold Structure (全市场机构/个人持仓趋势) */}
      {holdStructure && holdStructure.points.length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.49, ease: [0.23, 1, 0.32, 1] }}
          className="mb-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
        >
          <div className="mb-3">
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-muted-foreground" />
              <h3 className="text-base font-semibold tracking-tight">持有人结构</h3>
            </div>
            <p className="text-xs text-muted-foreground">{holdStructure.note}</p>
          </div>
          <div className="h-[240px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart
                data={holdStructure.points.map((p) => ({
                  date: p.date.slice(0, 7),
                  "机构持有": p.institutionPct,
                  "个人持有": p.individualPct,
                  "内部持有": p.internalPct,
                }))}
                margin={{ top: 8, right: 8, bottom: 0, left: -16 }}
              >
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
                  domain={[0, 100]}
                  tickFormatter={(v) => `${v}%`}
                />
                <Tooltip
                  contentStyle={{
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: "12px",
                    boxShadow: "0 8px 30px rgba(0,0,0,0.08)",
                  }}
                  itemStyle={{ fontSize: 13 }}
                  formatter={(value) => [`${Number(value).toFixed(1)}%`, undefined]}
                />
                <Legend
                  verticalAlign="top"
                  height={30}
                  iconType="circle"
                  formatter={(value: string) => (
                    <span className="text-xs text-muted-foreground">{value}</span>
                  )}
                />
                <Area
                  type="monotone"
                  dataKey="机构持有"
                  stroke="#0071e3"
                  fill="#0071e3"
                  fillOpacity={0.08}
                  strokeWidth={2}
                  dot={false}
                />
                <Area
                  type="monotone"
                  dataKey="个人持有"
                  stroke="#ff9500"
                  fill="#ff9500"
                  fillOpacity={0.08}
                  strokeWidth={2}
                  dot={false}
                />
                <Area
                  type="monotone"
                  dataKey="内部持有"
                  stroke="#af52de"
                  fill="#af52de"
                  fillOpacity={0.06}
                  strokeWidth={2}
                  dot={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </motion.div>
      )}

      {/* CTA */}
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.5, ease: [0.23, 1, 0.32, 1] }}
        className="flex flex-col items-start justify-between gap-4 rounded-2xl border border-border bg-muted/40 p-4 sm:flex-row sm:items-center sm:p-5"
      >
        <div>
          <h4 className="text-base font-semibold">想对比多只基金？</h4>
          <p className="text-xs text-muted-foreground">将 {fund.name} 加入对比，看看它在同类中的表现。</p>
        </div>
        <Link href="/compare">
          <Button className="h-10 rounded-xl bg-foreground px-5 text-sm font-medium text-background hover:bg-foreground/90">
            去对比
            <ArrowRight className="ml-2 h-4 w-4" />
          </Button>
        </Link>
      </motion.div>
    </div>
  );
}

function MetaItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-border bg-background p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-sm font-medium">{value}</div>
    </div>
  );
}

function getRiskBadgeVariant(score: number | null): "positive" | "warning" | "negative" | "default" {
  // 没有真实评分时使用中性样式：绝不把 null 当成 0（那会显示成"风险最低"）。
  if (score == null || isNaN(score) || score < 0) return "default";
  if (score < 30) return "positive";
  if (score < 60) return "warning";
  if (score < 80) return "default";
  return "negative";
}
