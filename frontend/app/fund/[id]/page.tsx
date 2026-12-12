"use client";

import { useEffect, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowLeft,
  Search,
  TrendingDown,
  TrendingUp,
  Users,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { KLineChart, isExchangeTradedCode } from "@/components/kline-chart";
import { DrawdownChart } from "@/components/drawdown-chart";
import { RiskIndicatorTable } from "@/components/risk-indicator-table";
import { TopHoldingsTable } from "@/components/top-holdings-table";
import { PeerComparison } from "@/components/peer-comparison";
import { DataFreshnessBadge, FundDataNotes } from "@/components/data-freshness";
import { MetricEvidenceCard } from "@/components/metric-evidence";
import {
  fundDetailEvidence,
  type DetailMetricKind,
} from "@/components/metric-evidence-logic";
import { FundSearchError } from "@/components/fund-search-error";
import { FundCommentarySection } from "@/components/fund-commentary";
import {
  FUND_DETAIL_MAX_RETRIES,
  apiErrorMessage,
  comparableIntervalLabel,
  formatPercent,
  formatRatio,
  fundDetailRetryDelay,
  type FundPerformance,
  getFundCommentary,
  getFundDetail,
  getFundDrawdownHistory,
  getFundKlineHistory,
  getFundNavHistory,
  getFundPerformance,
  getFundStatisticsAudit,
  getHoldStructure,
  getPeerComparisonPatient,
  getReturnRanking,
  HoldStructure,
  isFundNotFoundError,
  KlinePoint,
  NavPeriod,
  recordBrowsedFund,
  type ResearchPeriod,
  shouldRetryFundDetail,
} from "@/services/fund";
import { useFundSearch } from "@/hooks/use-fund-search";

// ── 设计方向：「行情版」──
// 印刷行情表的账本式排版：罫线即结构，衬线只用在报头（基金名与净值大字），
// 正文安静、左对齐、单栏阅读。不用圆角卡片阵列，不用逐节上浮动效。
const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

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
  // 行情条每列太窄，依据卡在条下方全宽面板展开（一次一个）。
  const [openEvidence, setOpenEvidence] = useState<DetailMetricKind | null>(null);
  const {
    suggestions: fundSuggestions,
    searchError,
    isRetryingSearch,
    retrySearch,
  } = useFundSearch(query, 6);
  const suggestions = fundSuggestions.map(({ code: suggestionCode, name }) => ({
    code: suggestionCode,
    name,
  }));

  // ── React Query: 基金详情（5 分钟缓存）──
  // 冷启动/超时/5xx/网络错误都是暂时性失败，自动退避重试（1s/2s/4s，最多再试 3 次）；
  // 只有 HTTP 404 才表示基金不存在，不做重试。重试期间查询仍处于 pending，页面显示加载态。
  const {
    data: fund,
    isLoading: fundLoading,
    error: fundError,
    failureCount: fundFailureCount,
    refetch: refetchFund,
  } = useQuery({
    queryKey: ["fundDetail", code],
    queryFn: () => getFundDetail(code),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
    retry: shouldRetryFundDetail,
    retryDelay: fundDetailRetryDelay,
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
  const {
    data: klineData = [],
    isFetching: klineFetching,
    isSuccess: klineSuccess,
    fetchStatus: klineFetchStatus,
    isError: klineError,
    error: klineErrorObj,
    refetch: refetchKline,
  } = useQuery({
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
  const {
    data: navData = [],
    isFetching: navFetching,
    isSuccess: navSuccess,
    fetchStatus: navFetchStatus,
    isError: navError,
    error: navErrorObj,
    refetch: refetchNav,
  } = useQuery({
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
  const chartSuccess = exchangeTraded ? klineSuccess : navSuccess;
  const chartPaused =
    (exchangeTraded ? klineFetchStatus : navFetchStatus) === "paused";
  const chartError = exchangeTraded ? klineError : navError;
  const chartErrorObj = exchangeTraded ? klineErrorObj : navErrorObj;
  const refetchChart = exchangeTraded ? refetchKline : refetchNav;

  // ── React Query: 回撤数据（按 code + period 缓存，进入页面自动加载）──
  const {
    data: drawdownData = [],
    isLoading: drawdownLoading,
    isError: drawdownError,
  } = useQuery({
    queryKey: ["drawdown", code, period],
    queryFn: () => getFundDrawdownHistory(code, period),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
    placeholderData: keepPreviousData,
  });

  const {
    data: statisticsAudit = null,
    isLoading: statisticsAuditLoading,
    isError: statisticsAuditError,
  } = useQuery({
    queryKey: ["statisticsAudit", code, period],
    queryFn: () => getFundStatisticsAudit(code, period),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
  });

  const performanceQuery = useQuery({
    queryKey: ["fundPerformance", code],
    queryFn: () => getFundPerformance(code),
    enabled: !!code,
    staleTime: 30 * 60 * 1000,
    retry: 0,
  });

  // 历史指标说明（commentary）：中性标题展示，失败报错+重试。
  const commentaryQuery = useQuery({
    queryKey: ["fundCommentary", code],
    queryFn: () => getFundCommentary(code),
    enabled: !!fund && fund.code === code,
    staleTime: 5 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 同类对比 ──
  const {
    data: peers = [],
    isLoading: peersLoading,
    isError: peersError,
    isFetching: peersFetching,
    refetch: peersRefetch,
  } = useQuery({
    queryKey: ["peers", code],
    queryFn: () => getPeerComparisonPatient(code),
    enabled: !!code,
    staleTime: 30 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 收益排名 ──
  const {
    data: ranking = null,
    isLoading: rankingLoading,
    isError: rankingError,
  } = useQuery({
    queryKey: ["ranking", code],
    queryFn: () => getReturnRanking(code),
    enabled: !!code,
    staleTime: 30 * 60 * 1000,
    retry: 0,
  });

  // ── React Query: 持有人结构 ──
  const {
    data: holdStructure = null,
    isLoading: holdStructureLoading,
    isError: holdStructureError,
  } = useQuery<HoldStructure | null>({
    queryKey: ["holdStructure"],
    queryFn: getHoldStructure,
    enabled: !!code,
    staleTime: 2 * 60 * 60 * 1000, // 2 小时（季报数据）
    retry: 0,
  });

  if (!code) {
    return (
      <div className="mx-auto max-w-5xl px-4 py-20 text-center sm:px-6">
        <h1 className="text-2xl font-semibold">缺少基金代码</h1>
        <p className="mt-2 text-muted-foreground">请在 URL 中输入基金代码，例如 /fund/000300。</p>
        <Link href="/" className="mt-6 inline-block">
          <Button className="h-12 bg-foreground px-6 text-background hover:bg-foreground/90">
            <ArrowLeft className="mr-2 h-4 w-4" /> 返回首页
          </Button>
        </Link>
      </div>
    );
  }

  if (!fund && fundLoading) {
    return (
      <div className="mx-auto max-w-5xl px-4 py-20 text-center text-muted-foreground sm:px-6">
        {fundFailureCount > 0
          ? `数据加载暂时失败，正在自动重试（第 ${Math.min(fundFailureCount, FUND_DETAIL_MAX_RETRIES)}/${FUND_DETAIL_MAX_RETRIES} 次）…`
          : "加载中…"}
      </div>
    );
  }

  if (!fund && fundError) {
    // 只有接口真正返回 404 才是"未找到基金"。超时、网络错误、5xx、请求被中止等
    // 暂时性失败在自动重试用尽后，只能诚实地显示"暂时不可用"并提供手动重试。
    const notFound = isFundNotFoundError(fundError);
    return (
      <div className="mx-auto max-w-5xl px-4 py-20 text-center sm:px-6">
        <AlertTriangle className="mx-auto h-12 w-12 text-warning" />
        <h1 className="mt-4 text-2xl font-semibold">
          {notFound ? `未找到基金 ${code}` : "基金数据暂时不可用"}
        </h1>
        <p className="mt-2 text-muted-foreground">
          {notFound
            ? "请检查基金代码是否正确，或返回首页搜索。"
            : "可能是网络波动或服务暂时不可用，请稍后重试。"}
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          {!notFound && (
            <Button
              onClick={() => {
                void refetchFund();
              }}
              className="h-12 bg-foreground px-6 text-background hover:bg-foreground/90"
            >
              重试
            </Button>
          )}
          <Link href="/" className="inline-block">
            <Button className="h-12 bg-foreground px-6 text-background hover:bg-foreground/90">
              <ArrowLeft className="mr-2 h-4 w-4" /> 返回首页
            </Button>
          </Link>
        </div>
      </div>
    );
  }

  if (!fund || fundLoading) {
    return (
      <div className="mx-auto max-w-5xl px-4 py-20 text-center text-muted-foreground sm:px-6">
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
  // 修复口径与回撤事件一致：触及前高才算修复；距前高 0.5% 内
  // 只能说接近前高，不能标已修复。
  const recoveryStatus = latestDrawdown >= -1e-9 ? "已修复" : latestDrawdown >= -0.005 ? "接近前高（尚未修复）" : latestDrawdown > fund.metrics.maxDrawdown + 0.01 ? "正在修复中" : "回撤中";
  const recoveryClass = recoveryStatus === "已修复" ? "text-positive" : "text-negative";
  // 只陈述历史回撤事实，不判断适合哪类投资者（产品红线）。
  const diagnosis = `样本期内历史最大回撤为 ${formatPercent(fund.metrics.maxDrawdown)}，年化波动率为 ${formatPercent(fund.metrics.volatility)}。不同统计区间的收益与回撤结果可能存在差异。`;

  // 标签里常混入与类型同名的词（如类型“股票型”又出现在 tags 中），报头只显示一次。
  const displayTags = fund.tags.filter((t) => t !== fund.type);

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 sm:px-6 sm:py-10">
      {/* 顶栏：返回 + 切换基金搜索 */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <Link
          href="/"
          className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="mr-1 h-4 w-4" /> 返回首页
        </Link>
        <div className="relative w-full sm:max-w-xs">
          <div className="relative">
            <Search className="absolute left-0 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索基金代码 / 名称切换"
              className="h-10 rounded-none border-0 border-b border-border bg-transparent pl-6 text-sm shadow-none placeholder:text-muted-foreground/60 focus-visible:ring-0"
            />
          </div>
          {searchError && (
            <FundSearchError
              message={searchError}
              onRetry={retrySearch}
              isRetrying={isRetryingSearch}
            />
          )}
          {suggestions.length > 0 && (
            <div className="absolute z-20 mt-2 w-full border border-border bg-background p-1 shadow-lg">
              {suggestions.map((s) => (
                <Link
                  key={s.code}
                  href={`/fund/${s.code}`}
                  onClick={() => {
                    setQuery("");
                  }}
                  className="flex items-center justify-between px-3 py-2.5 text-sm hover:bg-muted"
                >
                  <span className="font-medium">{s.name}</span>
                  <span className="text-muted-foreground">{s.code}</span>
                </Link>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* 报头：名称与最新净值 */}
      <header className="mt-8 border-b-2 border-foreground pb-6">
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-5">
          <div className="min-w-0">
            <h1
              className="text-3xl font-semibold leading-tight tracking-tight sm:text-4xl"
              style={{ fontFamily: SERIF }}
            >
              {fund.name}
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
              代码 {fund.code} · {fund.type} · {fund.company}
              <br className="sm:hidden" />
              <span className="hidden sm:inline"> · </span>
              基金经理 {fund.manager}
              {typeof managerDays === "number" && (
                <>（从业 {managerDays.toLocaleString()} 天）</>
              )}
              <span className="hidden sm:inline"> · </span>
              <br className="sm:hidden" />
              风险等级 {fund.metrics.riskLevel ?? "暂无"}
              {fund.rating != null && <> · 评级 {fund.rating} 星</>}
              {displayTags.length > 0 && (
                <>
                  <span className="hidden sm:inline"> · </span>
                  <br className="sm:hidden" />
                  {displayTags.join("、")}
                </>
              )}
            </p>
          </div>
          <div className="shrink-0 text-left sm:text-right">
            <div className="text-xs text-muted-foreground">
              {fund.navDate ? `净值 · ${fund.navDate}` : "净值"}
            </div>
            <div className="mt-1.5 flex sm:justify-end">
              <DataFreshnessBadge status={fund.navStatus} snapshotAt={fund.snapshotAt} />
            </div>
            <div className="mt-1 flex items-baseline gap-3 sm:justify-end">
              <span
                className="text-5xl font-semibold tabular-nums leading-none"
                style={{ fontFamily: SERIF }}
              >
                {fund.nav == null ? "—" : fund.nav.toFixed(4)}
              </span>
              <span
                className={`flex items-center gap-0.5 text-lg font-medium tabular-nums ${
                  !hasChange
                    ? "text-muted-foreground"
                    : isUp
                      ? "text-positive"
                      : "text-negative"
                }`}
              >
                {!hasChange ? null : isUp ? (
                  <TrendingUp className="h-4 w-4" />
                ) : (
                  <TrendingDown className="h-4 w-4" />
                )}
                {hasChange ? formatPercent(changePct * 0.01) : "—"}
              </span>
            </div>
            <div className="mt-1 text-xs text-muted-foreground">日涨跌幅</div>
          </div>
        </div>
      </header>

      <FundDataNotes fund={fund} statisticsAudit={statisticsAudit} exchangeTraded={exchangeTraded} />

      <section className="mt-8">
        <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
          区间业绩与可比口径（近一年）
        </h2>
        {performanceQuery.isPending ? (
          <p className="mt-3 text-sm text-muted-foreground">加载中…</p>
        ) : performanceQuery.isError || !performanceQuery.data ? (
          <div className="mt-3 flex items-center gap-3 text-sm text-muted-foreground">
            <p>区间业绩数据暂时不可用</p>
            <button
              type="button"
              onClick={() => void performanceQuery.refetch()}
              disabled={performanceQuery.isFetching}
              className="font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
            >
              重试
            </button>
          </div>
        ) : (
          <PerformanceDetails data={performanceQuery.data} />
        )}
      </section>

      {/* 历史表现：一句白话事实陈述 */}
      <section className="mt-6 flex gap-4">
        <div className="w-[3px] shrink-0 bg-positive" aria-hidden />
        <div>
          <p className="text-[15px] leading-relaxed">{diagnosis}</p>
          <p className="mt-1.5 text-xs text-muted-foreground">
            根据历史数据生成，仅帮助理解，不构成买卖建议。
          </p>
        </div>
      </section>

      <FundCommentarySection
        commentary={commentaryQuery.data}
        isLoading={commentaryQuery.isPending}
        isError={commentaryQuery.isError}
        isFetching={commentaryQuery.isFetching}
        onRetry={() => void commentaryQuery.refetch()}
      />

      {/* 行情条：关键数字排成一行账目 */}
      <section className="mt-8 grid grid-cols-2 gap-px border border-border bg-border sm:grid-cols-4 lg:grid-cols-8">
        <QuoteCell label="日收益" value={formatPercent(fund.returns.daily)} tone={returnTone(fund.returns.daily)} note={fund.returns.daily == null ? "数据不足" : undefined} />
        <QuoteCell label="周收益" value={formatPercent(fund.returns.weekly)} tone={returnTone(fund.returns.weekly)} note={fund.returns.weekly == null ? "数据不足" : undefined} />
        <QuoteCell label="月收益" value={formatPercent(fund.returns.monthly)} tone={returnTone(fund.returns.monthly)} note={fund.returns.monthly == null ? "数据不足" : undefined} />
        <QuoteCell label="近一年收益" value={formatPercent(fund.returns.yearly)} tone={returnTone(fund.returns.yearly)} note={fund.returns.yearly == null ? "历史不足一年" : "近 12 个月"} evidenceKind="yearlyReturn" openEvidence={openEvidence} onToggleEvidence={setOpenEvidence} />
        <QuoteCell label="回撤修复" value={recoveryStatus} tone={recoveryClass} note="按最近净值与历史高点" />
        <QuoteCell label="最大回撤" value={formatPercent(fund.metrics.maxDrawdown)} tone="text-negative" note="样本期极端情况" evidenceKind="maxDrawdown" openEvidence={openEvidence} onToggleEvidence={setOpenEvidence} />
        <QuoteCell label="夏普比率" value={formatRatio(fund.metrics.sharpe)} note="风险调整后收益" evidenceKind="sharpe" openEvidence={openEvidence} onToggleEvidence={setOpenEvidence} />
        <QuoteCell label="波动率" value={formatPercent(fund.metrics.volatility)} note="年度波动幅度" evidenceKind="volatility" openEvidence={openEvidence} onToggleEvidence={setOpenEvidence} />
      </section>
      {openEvidence && (
        <div className="mt-3">
          <MetricEvidenceCard evidence={fundDetailEvidence(fund, openEvidence)} />
        </div>
      )}

      {/* 基本资料 */}
      <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-4 sm:grid-cols-4">
        <FactItem label="基金规模" value={fund.size} />
        <FactItem label="成立时间" value={fund.inceptionDate} />
        {/* 投资风格当前一律为 null（无真实持仓风格数据）-> 显示"—"，不猜。 */}
        <FactItem label="投资风格" value={fund.investmentStyle ?? "—"} />
        <FactItem
          label="基金经理"
          value={
            // 原代码写的是 `managerDays !== undefined`，而后端给的是 null ——
            // 于是 null 走进 toLocaleString() 分支，整个页面渲染中断（Runtime Error）。
            typeof managerDays === "number"
              ? `${fund.manager} · 从业 ${managerDays.toLocaleString()} 天`
              : fund.manager
          }
        />
      </dl>
      {ranking ? (
        ranking.rank > 0 && (
          <p className="mt-4 text-sm text-muted-foreground">
            近一年收益在同类中排第{" "}
            <span className="font-semibold tabular-nums text-foreground">{ranking.rank}</span>
            {" / "}
            <span className="tabular-nums">{ranking.total}</span> 名
            {ranking.percentile != null && <>，位于前 {ranking.percentile}%</>}。
          </p>
        )
      ) : rankingLoading ? (
        <p className="mt-4 text-sm text-muted-foreground">加载中…</p>
      ) : rankingError ? (
        <p className="mt-4 text-sm text-muted-foreground">数据暂时不可用，请重新加载。</p>
      ) : null}

      {/* 走势图 */}
      <section className="mt-12">
        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-border pb-3">
          <div>
            <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
              {exchangeTraded ? "K线走势" : "净值走势"}
            </h2>
            <p className="mt-1 text-xs text-muted-foreground">
              {fund.type === "ETF"
                ? "红涨绿跌 · OHLC 蜡烛图 · 场内行情数据（可能延迟）"
                : isLof
                  ? "红涨绿跌 · OHLC 蜡烛图 · 场内交易价格（非净值）"
                  : "净值折线 · 日/周/月度净值点 · T-1净值，交易日盘后更新"}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            {/* 周期（日/周/月K 仅场内有意义；场外净值只有时间范围） */}
            {exchangeTraded && (
              <div className="flex items-center gap-3 text-sm">
                {PERIODS.map((p) => (
                  <button
                    key={p.key}
                    onClick={() => setPeriod(p.key)}
                    disabled={klineFetching}
                    className={`border-b-2 pb-0.5 transition-colors ${
                      period === p.key
                        ? "border-foreground font-medium text-foreground"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            )}
            {/* 时间范围 */}
            <div className="flex items-center gap-3 text-sm">
              {RANGES.map((r) => (
                <button
                  key={r.key}
                  onClick={() => setChartRange(r.key)}
                  disabled={chartFetching}
                  className={`border-b-2 pb-0.5 transition-colors ${
                    chartRange === r.key
                      ? "border-foreground font-medium text-foreground"
                      : "border-transparent text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {r.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="mt-3 h-[340px] w-full">
          {chartError ? (
            <div
              role="alert"
              className="flex h-full flex-col items-center justify-center gap-2 text-sm text-muted-foreground"
            >
              <p>
                {exchangeTraded ? "行情数据暂时不可用" : "净值历史暂时不可用"}：
                {apiErrorMessage(chartErrorObj, "请稍后重试")}
              </p>
              <button
                type="button"
                onClick={() => void refetchChart()}
                disabled={chartFetching}
                className="font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
              >
                {chartFetching ? "重试中…" : "重试"}
              </button>
            </div>
          ) : chartData.length > 0 ? (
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
              {!chartSuccess
                ? // 尚未成功返回（含离线暂停 isPending+paused）不是
                  // 空数据：只有成功返回空数组才能显示暂无观测点。
                  chartPaused
                  ? "网络暂停，恢复后自动加载…"
                  : "加载中…"
                : exchangeTraded
                  ? "暂无行情数据。"
                  : "所选周期内暂无净值观测点。"}
            </div>
          )}
        </div>
        <p className="mt-2 border-t border-border pt-2 text-[11px] leading-relaxed text-muted-foreground">
          {fund.type === "ETF"
            ? "ETF 为场内行情数据（含开/高/低/收与成交量），经东方财富等公开接口获取，可能延迟，不保证盘中实时；场内价格与基金净值是两个口径。"
            : isLof
              ? "LOF 在交易所挂牌交易，此处展示场内行情（开/高/低/收与成交量）；场内价格与基金净值是两个数，差额为折溢价，净值见页面上方。数据源不可用时此处不会显示任何替代数据。"
              : "场外基金每个交易日仅一个单位净值，此处展示净值走势（非 K 线）；净值为 T-1，交易日盘后更新。数据源不可用时此处不会显示任何替代数据。"}
        </p>
      </section>

      {/* 回撤 + 风险指标 */}
      <div className="mt-12 grid gap-10 lg:grid-cols-2">
        <section>
          <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
            历史最大回撤
          </h2>
          <p className="mt-2 text-xs text-muted-foreground">基于选定周期计算的滚动回撤</p>
          <div className="mt-2 h-[260px]">
            {drawdownData.length > 0 ? (
              <DrawdownChart data={drawdownData} />
            ) : (
              <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                {drawdownLoading
                  ? "加载中…"
                  : drawdownError
                    ? "数据暂时不可用，请重新加载。"
                    : "暂无数据"}
              </div>
            )}
          </div>
        </section>

        <section>
          <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
            风险指标
          </h2>
          <p className="mt-2 text-xs text-muted-foreground">综合评估基金风险收益特征</p>
          <div className="mt-3">
            <RiskIndicatorTable metrics={fund.metrics} />
          </div>
          <div className="mt-5 border-t border-border pt-4">
            {statisticsAudit ? (
              <>
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-semibold">数据质量与统计区间</h3>
                    <p className="mt-1 text-xs text-muted-foreground">
                      基于总收益指数；极端收益只提示复核，不会修改历史数据。
                    </p>
                  </div>
                  <Badge variant={statisticsAudit.status === "review" ? "warning" : statisticsAudit.status === "available" ? "positive" : "outline"}>
                    {statisticsAudit.status === "review" ? "需要复核" : statisticsAudit.status === "available" ? "数据可用" : "数据不足"}
                  </Badge>
                </div>
                <div className="mt-3 grid grid-cols-3 gap-px border border-border bg-border text-xs">
                  <div className="bg-background p-2.5">
                    <span className="block text-muted-foreground">净值观测</span>
                    <strong className="mt-1 block tabular-nums">{statisticsAudit.observations}</strong>
                  </div>
                  <div className="bg-background p-2.5">
                    <span className="block text-muted-foreground">极端日收益</span>
                    <strong className="mt-1 block tabular-nums">{statisticsAudit.outliers.length}</strong>
                  </div>
                  <div className="bg-background p-2.5">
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
              </>
            ) : statisticsAuditLoading ? (
              <p className="text-sm text-muted-foreground">加载中…</p>
            ) : statisticsAuditError ? (
              <p className="text-sm text-muted-foreground">数据暂时不可用，请重新加载。</p>
            ) : null}
          </div>
        </section>
      </div>

      {/* 行业分布 + 重仓方向 */}
      <div className="mt-12 grid gap-10 lg:grid-cols-2">
        <section>
          <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
            行业分布
          </h2>
          <p className="mt-2 text-xs text-muted-foreground">
            按行业/资产类别划分的持仓占比
            {fund.sectorsAsOf ? ` · 数据截至 ${fund.sectorsAsOf}` : ""}
          </p>
          <div className="mt-3">
            {fund.sectors.length > 0 ? (
              fund.sectors.map((item, index) => (
                <div
                  key={`${item.name}-${index}`}
                  className="flex items-center gap-3 border-b border-border/60 py-2 last:border-0"
                >
                  <span className="w-28 shrink-0 truncate text-sm">{item.name}</span>
                  <div className="h-2 flex-1 bg-muted">
                    <div
                      className="h-full"
                      style={{
                        width: `${Math.min(Math.max(item.weight, 0), 100)}%`,
                        backgroundColor: item.color,
                      }}
                    />
                  </div>
                  <span className="w-16 shrink-0 text-right text-sm tabular-nums">
                    {item.weight}%
                  </span>
                </div>
              ))
            ) : (
              <p className="py-6 text-sm text-muted-foreground">暂无真实数据。</p>
            )}
          </div>
        </section>

        <section>
          <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
            重仓方向
          </h2>
          <p className="mt-2 text-xs text-muted-foreground">
            前十大持仓 / 股票、债券及基金资产
            {fund.holdingsAsOf ? ` · 数据截至 ${fund.holdingsAsOf}` : ""}
          </p>
          <div className="mt-2">
            <TopHoldingsTable holdings={fund.topHoldings} />
          </div>
        </section>
      </div>

      {/* Peer comparison */}
      <section className="mt-12">
        <h2 className="border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
          同类基金对比
        </h2>
        <p className="mt-2 text-xs text-muted-foreground">与相同类型基金的近一年收益、风险指标对比</p>
        <div className="mt-3">
          {peersError ? (
            <div className="flex h-[260px] flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
              <p>同类对比加载失败</p>
              <button
                type="button"
                onClick={() => peersRefetch()}
                disabled={peersFetching}
                className="font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
              >
                {peersFetching ? "重试中…" : "重试"}
              </button>
            </div>
          ) : peersLoading ? (
            <div className="flex h-[260px] items-center justify-center text-sm text-muted-foreground">
              加载中…
            </div>
          ) : (
            <PeerComparison data={peers} targetCode={fund.code} />
          )}
        </div>
      </section>

      {/* Hold Structure (全市场机构/个人持仓趋势) */}
      {(holdStructureLoading || holdStructureError || (holdStructure && holdStructure.points.length > 0)) && (
        <section className="mt-12">
          <h2 className="flex items-center gap-2 border-b border-border pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
            <Users className="h-4 w-4 text-muted-foreground" />
            持有人结构
          </h2>
          {holdStructure && holdStructure.points.length > 0 ? (
            <>
              <p className="mt-2 text-xs text-muted-foreground">{holdStructure.note}</p>
              <div className="mt-3 h-[240px] w-full">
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
            </>
          ) : (
            <p className="mt-2 text-sm text-muted-foreground">
              {holdStructureLoading ? "加载中…" : "数据暂时不可用，请重新加载。"}
            </p>
          )}
        </section>
      )}

      {/* 页脚：去对比 */}
      <footer className="mt-14 flex flex-col items-start justify-between gap-3 border-t-2 border-foreground pt-5 sm:flex-row sm:items-center">
        <div>
          <p className="text-base font-semibold">想对比多只基金？</p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            将 {fund.name} 加入对比，看看它在同类中的表现。
          </p>
        </div>
        <Link
          href="/compare"
          className="shrink-0 text-sm font-medium underline underline-offset-4 hover:text-accent"
        >
          去对比
        </Link>
      </footer>
    </div>
  );
}

const PERIOD_LABELS: Record<ResearchPeriod, string> = {
  "1m": "近1月",
  "3m": "近3月",
  "6m": "近6月",
  "1y": "近1年",
  "3y": "近3年",
  all: "成立以来",
};

function returnTone(value: number | null) {
  return value == null ? "text-muted-foreground" : value >= 0 ? "text-positive" : "text-negative";
}

function renderReturn(value: number | null) {
  return <span className={returnTone(value)}>{formatPercent(value)}</span>;
}

function PerformanceDetails({ data }: { data: FundPerformance }) {
  const { metrics, coverage, periodComparisons, definitions } = data;
  const commonInterval = comparableIntervalLabel(metrics.commonStartDate, metrics.commonEndDate);

  return (
    <div className="text-sm tabular-nums">
      <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1 border-b border-border py-3">
        <p>基金自身区间收益 {renderReturn(metrics.periodReturn)}</p>
        <p className="text-muted-foreground">
          自身区间：{comparableIntervalLabel(coverage.dataStart, coverage.dataEnd) ?? "—"}
        </p>
      </div>
      <p className="mt-3">可比区间：{commonInterval ?? "共同交易日不足，未计算可比收益"}</p>
      <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1">
        <p>可比基金收益 {renderReturn(metrics.comparableFundReturn)}</p>
        <p>沪深300基准收益 {renderReturn(metrics.benchmarkReturn)}</p>
        <p>超额收益 {renderReturn(metrics.excessReturn)}</p>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
        超额收益 = 可比区间基金收益 − 同区间沪深300基准收益，两者起止日相同。
      </p>

      <div className="mt-4 overflow-x-auto">
        <table className="w-full whitespace-nowrap text-right">
          <thead className="border-y border-border text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="py-2 text-left">周期</th>
              <th scope="col" className="pl-4">自身区间收益</th>
              <th scope="col" className="pl-4">可比基金收益</th>
              <th scope="col" className="pl-4">基准收益</th>
              <th scope="col" className="pl-4">超额收益</th>
              <th scope="col" className="pl-4">可比区间</th>
            </tr>
          </thead>
          <tbody>
            {periodComparisons.map((row) => (
              <tr key={row.period} className="border-b border-border/60">
                <th scope="row" className="py-2 text-left font-medium">{PERIOD_LABELS[row.period]}</th>
                <td className="pl-4">{renderReturn(row.fundReturn)}</td>
                <td className="pl-4">{renderReturn(row.comparableFundReturn)}</td>
                <td className="pl-4">{renderReturn(row.benchmarkReturn)}</td>
                <td className="pl-4">{renderReturn(row.excessReturn)}</td>
                <td className="pl-4">
                  {comparableIntervalLabel(row.commonStartDate, row.commonEndDate) ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {definitions.length > 0 && (
        <ul className="mt-3 list-disc space-y-1 pl-4 text-xs leading-relaxed text-muted-foreground">
          {definitions.map((definition, index) => (
            <li key={index}>{definition}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function QuoteCell({
  label,
  value,
  tone,
  note,
  evidenceKind,
  openEvidence,
  onToggleEvidence,
}: {
  label: string;
  value: string;
  tone?: string;
  note?: string;
  /** 有后端数据支撑的关键指标可展开计算依据；卡片在行情条下方全宽展示。 */
  evidenceKind?: DetailMetricKind;
  openEvidence?: DetailMetricKind | null;
  onToggleEvidence?: (kind: DetailMetricKind | null) => void;
}) {
  const expanded = evidenceKind != null && openEvidence === evidenceKind;
  return (
    <div className="bg-background px-3 py-3.5">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={`mt-1 text-lg font-semibold tabular-nums ${tone ?? ""}`}>{value}</div>
      {note && <div className="mt-0.5 text-[11px] text-muted-foreground">{note}</div>}
      {evidenceKind && onToggleEvidence && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => onToggleEvidence(expanded ? null : evidenceKind)}
          className="mt-1.5 text-xs text-muted-foreground underline decoration-dotted underline-offset-4 hover:text-foreground"
        >
          {expanded ? "收起依据" : "计算依据"}
        </button>
      )}
    </div>
  );
}

function FactItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-sm font-medium">{value}</dd>
    </div>
  );
}
