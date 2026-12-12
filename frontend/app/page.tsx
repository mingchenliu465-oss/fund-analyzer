"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Search, PieChart } from "lucide-react";
import { PortfolioOverview } from "@/components/portfolio-overview";
import { FundRankings } from "@/components/fund-rankings";
import { RecentWatched } from "@/components/recent-watched";
import { useFundSearch } from "@/hooks/use-fund-search";
import {
  formatPercentValue,
  getMarketIndices,
  getMarketStatus,
  getPortfolioOverview,
  getFundRankingsPatient,
  getRecentlyWatched,
} from "@/services/fund";

const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

function FundSearch() {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const { suggestions, isSearching, searchFailed } = useFundSearch(query, 6);
  const router = useRouter();
  const term = query.trim();

  return (
    <form
      role="search"
      className="relative w-full sm:max-w-sm"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={event => {
        if (event.key === "Escape") setOpen(false);
      }}
      onSubmit={event => {
        event.preventDefault();
        const code = /^\d{6}$/.test(term) ? term : suggestions[0]?.code;
        if (code) router.push(`/fund/${code}`);
        else setOpen(true);
      }}
    >
      <Search className="pointer-events-none absolute left-3 top-3.5 size-4 text-muted-foreground" />
      <input
        type="search"
        aria-label="搜索基金代码或名称"
        value={query}
        autoComplete="off"
        placeholder="搜索基金代码或名称"
        className="h-11 w-full rounded-md border border-border bg-muted/60 pr-3 pl-10 text-base focus:border-accent focus:outline-none sm:text-sm"
        onFocus={() => setOpen(true)}
        onChange={event => {
          setQuery(event.target.value);
          setOpen(true);
        }}
      />
      {open && term && (
        <div className="absolute z-20 mt-1 w-full rounded-md border border-border bg-background p-1 shadow-lg">
          {suggestions.length ? suggestions.map(fund => (
            <Link
              key={fund.code}
              prefetch={false}
              href={`/fund/${fund.code}`}
              onMouseDown={event => event.preventDefault()}
              className="flex items-center justify-between gap-3 px-3 py-3 text-sm hover:bg-muted focus:bg-muted"
            >
              <span className="truncate">{fund.name}</span>
              <span className="text-muted-foreground">{fund.code}</span>
            </Link>
          )) : (
            <p role="status" className="p-3 text-sm text-muted-foreground">
              {isSearching ? "正在搜索…" : searchFailed ? "搜索暂不可用，请稍后重试" : "未找到匹配的基金"}
            </p>
          )}
        </div>
      )}
    </form>
  );
}

function SectionTitle({ title, href, action }: { title: string; href?: string; action?: string }) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-2 border-b border-foreground/70">
      <h2 className="text-xl font-semibold" style={{ fontFamily: SERIF }}>{title}</h2>
      {href && (
        <Link prefetch={false} href={href} className="flex items-center gap-1 py-3 text-sm text-accent hover:underline">
          {action}<ArrowRight className="size-4" />
        </Link>
      )}
    </div>
  );
}

function Loading({ label }: { label: string }) {
  return (
    <div role="status" className="my-4 space-y-3 motion-safe:animate-pulse">
      <span className="sr-only">正在加载{label}</span>
      <div className="h-6 w-2/3 rounded bg-muted" />
      <div className="h-4 rounded bg-muted" />
      <div className="h-4 w-4/5 rounded bg-muted" />
    </div>
  );
}

function Retry({ label, retry }: { label: string; retry: () => void }) {
  return (
    <div role="status" className="py-6 text-center text-sm text-muted-foreground">
      {label}暂不可用
      <button onClick={retry} className="p-3 text-accent hover:underline">重新加载</button>
    </div>
  );
}

export default function HomePage() {
  const rankings = useQuery({
    queryKey: ["rankings", 8],
    queryFn: () => getFundRankingsPatient(8),
    staleTime: 30 * 60_000,
  });
  const recent = useQuery({
    queryKey: ["recentlyWatched"],
    queryFn: getRecentlyWatched,
    staleTime: 0,
  });
  const indices = useQuery({
    queryKey: ["marketIndices"],
    queryFn: getMarketIndices,
    staleTime: 2 * 60_000,
  });
  const { data: status } = useQuery({
    queryKey: ["marketStatus"],
    queryFn: getMarketStatus,
    staleTime: 5 * 60_000,
  });
  const portfolio = useQuery({
    queryKey: ["portfolioOverview"],
    queryFn: getPortfolioOverview,
    staleTime: 5 * 60_000,
  });
  const empty = portfolio.data?.totalAssets === 0;

  return (
    <div className="mx-auto max-w-7xl px-4 py-5 sm:px-7 sm:py-8 xl:px-10">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="shrink-0">
          <h1 className="text-3xl font-semibold tracking-tight" style={{ fontFamily: SERIF }}>投资总览</h1>
          <p className="mt-2 text-xs text-muted-foreground">
            <span suppressHydrationWarning>{new Date().toLocaleDateString("zh-CN", { dateStyle: "full" })}</span>
            {status && <span className="ml-3 font-medium text-accent">{status.status}</span>}
          </p>
        </div>
        <FundSearch />
      </header>

      <section aria-label="市场指数" className="mt-6 border-y border-border bg-muted/40">
        {indices.isPending ? <Loading label="市场指数" /> : indices.isError || !indices.data.length ? (
          <Retry label="市场指数" retry={() => indices.refetch()} />
        ) : (
          <div className="grid grid-cols-2 gap-px bg-border min-[370px]:grid-cols-3 xl:grid-cols-6">
            {indices.data.map(item => (
              <Link
                key={item.code || item.name}
                prefetch={false}
                href={`/market/${item.code}`}
                className="bg-background px-2 py-3 tabular-nums hover:bg-muted sm:px-4 sm:py-4"
              >
                <span className="block text-xs text-muted-foreground">{item.name}</span>
                <span className="my-1 block text-base font-semibold sm:text-xl">{item.value}</span>
                <span className={`block text-sm font-medium ${item.change > 0 ? "text-positive" : item.change < 0 ? "text-negative" : "text-muted-foreground"}`}>
                  {formatPercentValue(item.change)}
                </span>
              </Link>
            ))}
          </div>
        )}
      </section>
      {status && <p className="mt-2 text-right text-xs text-muted-foreground">{status.session} · {status.updateTime}</p>}

      <div className="mt-6 grid gap-6 lg:grid-cols-3 lg:gap-9">
        <section className="min-w-0 lg:col-span-2">
          <SectionTitle title="我的组合" href="/portfolio" action={empty ? "录入持仓" : "查看组合"} />
          {portfolio.isPending ? <Loading label="我的组合" /> : portfolio.isError ? (
            <Retry label="组合数据" retry={() => portfolio.refetch()} />
          ) : empty ? (
            <div className="flex min-h-36 items-center justify-center gap-4 bg-muted/40 px-3">
              <PieChart className="size-9 shrink-0 text-accent" strokeWidth={1.3} />
              <div>
                <p className="font-medium">暂无持仓记录</p>
                <p className="mt-1 text-sm text-muted-foreground">录入交易后可查看市值、累计收益和仓位分布。</p>
              </div>
            </div>
          ) : <PortfolioOverview data={portfolio.data} />}
        </section>
        <section className="min-w-0">
          <SectionTitle title="最近浏览" />
          <div className="max-h-60 overflow-y-auto">
            {recent.isPending ? <Loading label="最近浏览" /> : <RecentWatched funds={recent.data ?? []} />}
          </div>
        </section>
      </div>

      <section className="mt-7">
        <SectionTitle title="近一年收益排行" href="/fund" action="全部基金" />
        {rankings.isPending ? <Loading label="基金排行" /> : rankings.isError || !rankings.data.length ? (
          <Retry label="基金排行" retry={() => rankings.refetch()} />
        ) : <FundRankings funds={rankings.data} />}
      </section>
    </div>
  );
}
