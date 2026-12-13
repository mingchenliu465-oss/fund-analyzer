"use client";

import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  ArrowRight,
  BarChart3,
  FileText,
  History,
  PieChart,
  Scale,
  Search,
  Sparkles,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import Link from "next/link";
import { PortfolioOverview } from "@/components/portfolio-overview";
import { FundRankings } from "@/components/fund-rankings";
import { RecentWatched } from "@/components/recent-watched";
import { useFundSearch } from "@/hooks/use-fund-search";
import { FundSearchError } from "@/components/fund-search-error";
import {
  MarketStatus,
  PortfolioOverview as PortfolioOverviewData,
  formatPercent,
  getMarketIndices,
  getMarketStatus,
  getPortfolioOverview,
  getFundRankingsPatient,
  getRecentlyWatched,
  resolvePortfolioOverviewState,
} from "@/services/fund";

// ── 设计方向：「行情版」（与基金详情页同一套语言）──
// 印刷行情表的账本式排版：罫线即结构，衬线只用在报头标题与核心大数字。
// 不用圆角卡片阵列，不用阴影，不用逐节上浮动效。
const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

// ── React Query staleTime 配置 ──

const STALE_TIME = {
  rankings: 30 * 60 * 1000,       // 基金排行榜：30 分钟（每日更新一次）
  marketIndices: 2 * 60 * 1000,    // 市场指数：2 分钟（实时变动）
  marketStatus: 5 * 60 * 1000,     // 市场状态：5 分钟（仅在开盘/午休/收盘时切换）
  recentlyWatched: 0,              // 最近浏览：本地 localStorage，每次进入首页都读取最新
  portfolioOverview: 5 * 60 * 1000,// 组合总览：5 分钟（基于持仓 + 净值变化）
} as const;

const quickLinks = [
  {
    href: "/fund",
    title: "基金分析",
    desc: "查询单只基金业绩与风险",
    icon: BarChart3,
  },
  {
    href: "/portfolio",
    title: "投资组合",
    desc: "记录并跟踪持仓结构",
    icon: PieChart,
  },
  {
    href: "/insights",
    title: "组合洞察",
    desc: "解释组合今天为什么变化",
    icon: Sparkles,
  },
  {
    href: "/review",
    title: "投资复盘",
    desc: "回顾历史收益与持仓结构",
    icon: FileText,
  },
];

const researchLinks = [
  {
    href: "/compare",
    title: "基金对比",
    desc: "通过指标表横向比较多只基金的历史表现与风险，支持导出 CSV。",
    icon: Scale,
  },
  {
    href: "/backtest",
    title: "诚实回测",
    desc: "用历史数据检验投资策略，回测结果不代表未来收益。",
    icon: History,
  },
  {
    href: "/history-frequency",
    title: "历史频率",
    desc: "查看历史样本中各类结果的出现频率，历史频率不等于未来概率。",
    icon: BarChart3,
  },
];

const PORTFOLIO_SUBTITLES = {
  loading: "加载中",
  error: "数据暂时不可用",
  empty: "暂无持仓记录",
  incomplete: "持仓估值不完整",
  ready: "真实持仓数据",
} as const;

function RefreshNotice({
  name,
  hasData = true,
  updatedAt,
  isFetching,
  refetch,
}: {
  name: string;
  hasData?: boolean;
  updatedAt: number;
  isFetching: boolean;
  refetch: () => void;
}) {
  return (
    <div role="status" className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-y border-border py-2 text-xs text-muted-foreground">
      <span>{name}：{hasData ? "后台刷新失败，当前显示上次成功数据" : "数据暂时不可用，请重新加载。"}</span>
      {hasData && updatedAt > 0 && (
        <span className="tabular-nums">
          上次更新时间：{new Date(updatedAt).toLocaleTimeString("zh-CN", {
            hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
          })}
        </span>
      )}
      <button
        type="button"
        disabled={isFetching}
        onClick={() => refetch()}
        className="font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
      >
        {isFetching ? "重试中…" : "重试"}
      </button>
    </div>
  );
}

// 骨架屏：role=status + sr-only 文案 + motion-safe 脉冲，替代纯文字「加载中…」，
// 减少布局跳动且尊重减少动效偏好（improve/frontend 批次 A 摘取）。
function Loading({ label }: { label: string }) {
  return (
    <div role="status" className="space-y-3 px-1 py-6 motion-safe:animate-pulse">
      <span className="sr-only">正在加载{label}</span>
      <div className="h-6 w-2/3 bg-muted" />
      <div className="h-4 bg-muted" />
      <div className="h-4 w-4/5 bg-muted" />
    </div>
  );
}

// 搜索框壳（improve/frontend 批次 A）：开合状态、失焦关闭、Esc 关闭、44px 高、
// 移动端 16px 字号防 iOS 聚焦缩放；状态机嫁接 V4 hook——失败保留后端原话+重试，
// 只补「正在搜索/未找到匹配」中间态。回车不直跳任何基金。
function FundSearch() {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const suppressFocusOpen = useRef(false);
  const { suggestions, searchError, isSearching, isRetryingSearch, retrySearch } =
    useFundSearch(query, 6);
  const term = query.trim();

  return (
    <form
      role="search"
      className="relative mt-6 max-w-xl"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        // Esc 只关面板：阻止 type=search 的默认清空，输入法组词中不接管；
        // 焦点在结果/重试按钮上时送回输入框，避免面板卸载后焦点丢失，
        // 且这次聚焦不重新打开面板（再次点击输入框可重开）。
        if (event.key !== "Escape" || !open || event.nativeEvent.isComposing) return;
        event.preventDefault();
        setOpen(false);
        if (document.activeElement !== inputRef.current) {
          suppressFocusOpen.current = true;
          inputRef.current?.focus();
        }
      }}
      onSubmit={(event) => event.preventDefault()}
    >
      <Search className="pointer-events-none absolute left-0 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
      <input
        ref={inputRef}
        type="search"
        aria-label="搜索基金代码或名称"
        value={query}
        autoComplete="off"
        placeholder="输入基金代码 / 名称，例如 000001 或 华夏成长"
        className="h-11 w-full border-0 border-b border-border bg-transparent pl-6 text-base shadow-none outline-none placeholder:text-muted-foreground/60 focus:border-foreground sm:text-sm"
        onFocus={() => {
          if (suppressFocusOpen.current) {
            suppressFocusOpen.current = false;
            return;
          }
          setOpen(true);
        }}
        onClick={() => {
          suppressFocusOpen.current = false;
          setOpen(true);
        }}
        onChange={(event) => {
          setQuery(event.target.value);
          setOpen(true);
        }}
      />
      {open && term && (
        <div className="absolute z-20 mt-2 w-full border border-border bg-background p-1 shadow-lg">
          {searchError ? (
            <FundSearchError
              message={searchError}
              onRetry={retrySearch}
              isRetrying={isRetryingSearch}
            />
          ) : suggestions.length > 0 ? (
            suggestions.map((fund) => (
              <Link
                key={fund.code}
                prefetch={false}
                href={`/fund/${fund.code}`}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  setQuery("");
                  setOpen(false);
                }}
                className="flex items-center justify-between gap-3 px-3 py-3 text-sm hover:bg-muted focus:bg-muted"
              >
                <span className="min-w-0 truncate font-medium">{fund.name}</span>
                <span className="shrink-0 text-muted-foreground">{fund.code}</span>
              </Link>
            ))
          ) : (
            <p role="status" className="p-3 text-sm text-muted-foreground">
              {isSearching ? "正在搜索…" : "未找到匹配的基金"}
            </p>
          )}
        </div>
      )}
    </form>
  );
}

export default function HomePage() {
  // ── React Query: 数据请求自动缓存、去重、后台更新 ──

  const {
    data: rankings = [],
    isError: rankingsFailed,
    dataUpdatedAt: rankingsUpdatedAt,
    isPending: rankingsPending,
    isFetching: rankingsFetching,
    refetch: rankingsRefetch,
  } = useQuery({
    queryKey: ["rankings", 8],
    queryFn: () => getFundRankingsPatient(8),
    staleTime: STALE_TIME.rankings,
  });

  const { data: recentWatched = [] } = useQuery({
    queryKey: ["recentlyWatched"],
    queryFn: getRecentlyWatched,
    staleTime: STALE_TIME.recentlyWatched,
  });

  const {
    data: marketIndices = [],
    isError: indicesFailed,
    dataUpdatedAt: indicesUpdatedAt,
    isFetching: indicesFetching,
    refetch: indicesRefetch,
    isPending: indicesPending,
  } = useQuery({
    queryKey: ["marketIndices"],
    queryFn: getMarketIndices,
    staleTime: STALE_TIME.marketIndices,
  });

  const {
    data: marketStatus = null,
    isError: marketStatusFailed,
    dataUpdatedAt: marketStatusUpdatedAt,
    isFetching: marketStatusFetching,
    refetch: marketStatusRefetch,
  } = useQuery<MarketStatus | null>({
    queryKey: ["marketStatus"],
    queryFn: getMarketStatus,
    staleTime: STALE_TIME.marketStatus,
  });

  const {
    data: portfolio,
    isPending: portfolioPending,
    isError: portfolioFailed,
    dataUpdatedAt: portfolioUpdatedAt,
    isFetching: portfolioFetching,
    refetch: portfolioRefetch,
  } = useQuery<PortfolioOverviewData>({
    queryKey: ["portfolioOverview"],
    queryFn: getPortfolioOverview,
    staleTime: STALE_TIME.portfolioOverview,
  });
  const portfolioState = resolvePortfolioOverviewState({
    data: portfolio,
    isPending: portfolioPending,
    isError: portfolioFailed,
  });

  // 报头日期行：只取本机日期，不请求后端、不推断交易日历。
  const todayLabel = new Date().toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
    weekday: "long",
  });

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-10">
      {/* 报头：衬线大标题 + 日期/市场状态行 + 搜索，罫线收束 */}
      <header className="border-b-2 border-foreground pb-6">
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-5">
          <div className="min-w-0">
            <h1
              className="text-3xl font-semibold leading-tight tracking-tight sm:text-4xl"
              style={{ fontFamily: SERIF }}
            >
              AI 基金投资分析助手
            </h1>
            <p className="mt-3 max-w-xl text-sm leading-relaxed text-muted-foreground">
              专业、克制、优雅地理解基金表现。输入代码，查看历史业绩、风险指标与数据说明。
            </p>
          </div>
          <div className="shrink-0 text-left sm:text-right">
            <div className="text-xs text-muted-foreground">
              <span suppressHydrationWarning>{todayLabel}</span>
              {marketStatus && (
                <span className="font-medium text-foreground"> · {marketStatus.status}</span>
              )}
            </div>
            {marketStatus && (
              <div className="mt-1 text-xs text-muted-foreground">
                {marketStatus.session} · {marketStatus.updateTime}
              </div>
            )}
          </div>
        </div>
        {marketStatusFailed && (
          <RefreshNotice
            name="市场状态"
            hasData={marketStatus != null}
            updatedAt={marketStatusUpdatedAt}
            isFetching={marketStatusFetching}
            refetch={marketStatusRefetch}
          />
        )}

        <FundSearch />
      </header>

      {/* 市场指数：全宽网格（improve/frontend 批次 A），保留 V4 标题/「今日收盘」标注/错误处理 */}
      <section className="mt-8" aria-label="市场指数表现">
        <div className="border-b border-border pb-3">
          <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
            市场指数表现
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">主要宽基指数收盘情况</p>
        </div>
        {indicesFailed && marketIndices.length > 0 && (
          <RefreshNotice
            name="市场指数"
            updatedAt={indicesUpdatedAt}
            isFetching={indicesFetching}
            refetch={indicesRefetch}
          />
        )}
        {indicesPending ? (
          <Loading label="市场指数" />
        ) : marketIndices.length > 0 ? (
          <div className="mt-2 grid grid-cols-2 gap-px border border-border bg-border min-[370px]:grid-cols-3 xl:grid-cols-6">
            {marketIndices.map((item) => {
              // 涨跌为 0 用中性色、不带箭头：后端 up 布尔会把 0 染成红色上涨。
              const tone =
                item.change > 0
                  ? "text-positive"
                  : item.change < 0
                    ? "text-negative"
                    : "text-muted-foreground";
              const cell = (
                <>
                  <span className="block truncate text-sm">{item.name}</span>
                  <span className="block text-[11px] text-muted-foreground">今日收盘</span>
                  <span
                    className="mt-1 block text-xl font-semibold tabular-nums"
                    style={{ fontFamily: SERIF }}
                  >
                    {item.value}
                  </span>
                  <span
                    className={`mt-0.5 inline-flex items-center gap-0.5 text-xs font-medium tabular-nums ${tone}`}
                  >
                    {item.change > 0 ? (
                      <TrendingUp className="h-3 w-3" />
                    ) : item.change < 0 ? (
                      <TrendingDown className="h-3 w-3" />
                    ) : null}
                    {formatPercent(item.change * 0.01)}
                  </span>
                </>
              );
              const cellClass =
                "bg-background px-3 py-3 transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/20";
              // code 为空/纯空白（服务层回填也无此指数）时不渲染链接，避免链到 /market/。
              const code = item.code?.trim();
              return code ? (
                <Link
                  key={code}
                  prefetch={false}
                  href={`/market/${code}`}
                  aria-label={`查看${item.name}市场详情`}
                  className={cellClass}
                >
                  {cell}
                </Link>
              ) : (
                <div key={item.name} className={cellClass}>
                  {cell}
                </div>
              );
            })}
          </div>
        ) : (
          <div className="flex flex-col items-center justify-center py-8 text-muted-foreground">
            <p className="text-sm">{indicesFailed ? "数据暂时不可用，请重新加载。" : "暂无真实指数数据。"}</p>
            <p className="mt-1 text-xs">未使用任何替代数据</p>
          </div>
        )}
      </section>

      <section className="mt-8">
        <h2 className="border-b border-foreground pb-3 text-xl font-semibold" style={{ fontFamily: SERIF }}>
          V4 研究入口
        </h2>
        <div className="grid grid-cols-1 gap-px border border-t-0 border-border bg-border md:grid-cols-3">
          {researchLinks.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="group flex flex-col gap-2 bg-background p-4 transition-colors hover:bg-muted/40 sm:p-5"
            >
              <span className="flex items-center gap-2.5 text-base font-semibold" style={{ fontFamily: SERIF }}>
                <item.icon className="h-4 w-4 shrink-0" strokeWidth={1.5} />
                {item.title}
                <ArrowRight className="ml-auto h-4 w-4 text-muted-foreground transition-colors group-hover:text-foreground" />
              </span>
              <span className="text-sm leading-relaxed text-muted-foreground">{item.desc}</span>
            </Link>
          ))}
        </div>
      </section>

      {/* 快速入口：罫线账本条 */}
      <section className="mt-8">
        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-border pb-3">
          <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
            快速入口
          </h2>
          <p className="text-xs text-muted-foreground">按功能进入</p>
        </div>
        <div className="grid grid-cols-1 gap-px border border-t-0 border-border bg-border sm:grid-cols-2 lg:grid-cols-4">
          {quickLinks.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="group flex items-start gap-3 bg-background p-4 transition-colors hover:bg-muted/40"
            >
              <item.icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
              <span className="min-w-0">
                <span className="block text-sm font-medium">{item.title}</span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{item.desc}</span>
              </span>
            </Link>
          ))}
        </div>
      </section>

      {/* 我的组合总览 */}
      <section className="mt-10">
        <div className="min-w-0">
          <div className="flex flex-wrap items-end justify-between gap-3 border-b border-border pb-3">
            <div>
              <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
                我的组合总览
              </h2>
              <p className="mt-1 text-xs text-muted-foreground">
                {PORTFOLIO_SUBTITLES[portfolioState]}
              </p>
            </div>
            {portfolioState !== "loading" && portfolioState !== "error" && (
              <Link href="/portfolio">
                <Button variant="outline" size="sm" className="h-8 rounded-none px-3">
                  {portfolioState === "empty" ? "录入持仓" : "查看详情"}
                  <ArrowRight className="ml-1 h-3 w-3" />
                </Button>
              </Link>
            )}
          </div>
          {portfolioFailed && portfolio != null && (
            <RefreshNotice
              name="组合总览"
              updatedAt={portfolioUpdatedAt}
              isFetching={portfolioFetching}
              refetch={portfolioRefetch}
            />
          )}
          {portfolioState === "loading" ? (
            <Loading label="组合总览" />
          ) : portfolioState === "error" ? (
            <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
              <PieChart className="mb-3 h-10 w-10 opacity-30" />
              <p className="text-sm font-medium">数据暂时不可用，请重新加载。</p>
              <p className="mt-1 text-xs">未使用任何替代数据</p>
              <Button size="sm" className="mt-3 h-8 rounded-none px-3" onClick={() => portfolioRefetch()}>
                重试
              </Button>
            </div>
          ) : portfolioState === "incomplete" ? (
            <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
              <PieChart className="mb-3 h-10 w-10 opacity-30" />
              <p className="text-sm font-medium">持仓估值不完整</p>
              <p className="mt-1 text-xs">已有持仓，部分净值暂不可用，总资产暂无法计算。</p>
              <Link href="/portfolio" className="mt-3 text-sm font-medium text-accent hover:underline">
                查看持仓
              </Link>
            </div>
          ) : portfolioState === "empty" ? (
            <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
              <PieChart className="mb-3 h-10 w-10 opacity-30" />
              <p className="text-sm font-medium">暂无持仓数据</p>
              <p className="mt-1 text-xs">前往投资组合页面录入真实交易</p>
              <Link href="/portfolio" className="mt-3">
                <Button size="sm" className="h-8 rounded-none px-3">
                  开始录入
                  <ArrowRight className="ml-1 h-3 w-3" />
                </Button>
              </Link>
            </div>
          ) : portfolioState === "ready" && portfolio ? (
            <PortfolioOverview data={portfolio} />
          ) : null}
        </div>

      </section>

      {/* 近一年收益排行 + 最近浏览 */}
      <section className="mt-10 grid gap-10 lg:grid-cols-3">
        <div className="min-w-0 lg:col-span-2">
          <div className="flex flex-wrap items-end justify-between gap-3 border-b border-border pb-3">
            <div>
              <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
                近一年收益排行
              </h2>
              <p className="mt-1 text-xs text-muted-foreground">
                {rankingsFailed && rankings.length === 0 ? "数据暂时不可用，请重新加载。" : "按近一年收益排序"}
              </p>
            </div>
            <Link
              href="/fund"
              className="flex items-center text-xs font-medium text-accent hover:underline"
            >
              查看全部
              <ArrowRight className="ml-1 h-3 w-3" />
            </Link>
          </div>
          {rankingsFailed && rankings.length > 0 && (
            <RefreshNotice
              name="基金排行榜"
              updatedAt={rankingsUpdatedAt}
              isFetching={rankingsFetching}
              refetch={rankingsRefetch}
            />
          )}
          <div className="mt-2">
            {rankingsFailed && rankings.length === 0 ? (
              <div className="flex flex-col items-center justify-center gap-2 py-10 text-muted-foreground">
                <p className="text-sm">排行数据加载失败</p>
                <button
                  type="button"
                  onClick={() => rankingsRefetch()}
                  disabled={rankingsFetching}
                  className="text-sm font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {rankingsFetching ? "重试中…" : "重试"}
                </button>
              </div>
            ) : rankingsPending && rankings.length === 0 ? (
              <Loading label="基金排行" />
            ) : (
              <FundRankings funds={rankings} />
            )}
          </div>
        </div>

        <div className="min-w-0">
          <div className="border-b border-border pb-3">
            <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>
              最近浏览
            </h2>
            <p className="mt-1 text-xs text-muted-foreground">近期查看过的基金</p>
          </div>
          <div className="mt-2">
            <RecentWatched funds={recentWatched} />
          </div>
        </div>
      </section>
    </div>
  );
}
