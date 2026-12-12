"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  ShieldAlert,
  Sparkles,
  Target,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  PortfolioHistoryPeriod,
  PortfolioInsights,
  createLatestRequestGuard,
  getPortfolioInsights,
  formatCurrency,
} from "@/services/fund";
import {
  isConcentrationUnavailable,
  isInsightsEmpty,
  isInsightsUnavailable,
  returnToneClass,
  signedCurrencyOrUnavailable,
  signedPercentOrUnavailable,
} from "./insights-view";

const periods: { key: PortfolioHistoryPeriod; label: string }[] = [
  { key: "1W", label: "1周" },
  { key: "1M", label: "1月" },
  { key: "3M", label: "3月" },
  { key: "1Y", label: "1年" },
  { key: "ALL", label: "全部" },
];

function signedPercent(value: number | null) {
  if (value == null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function tone(value: number) {
  return value >= 0 ? "text-positive" : "text-negative";
}

// 贡献金额恒为真实数值（不可用持仓不进 contributions），与 headline 的 null 语义不同。
function signedContribution(value: number) {
  return `${value >= 0 ? "+" : "−"}${formatCurrency(Math.abs(value), 2)}`;
}

export default function PortfolioInsightsPage() {
  const [period, setPeriod] = useState<PortfolioHistoryPeriod>("1M");
  const [data, setData] = useState<PortfolioInsights | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const requests = useRef(createLatestRequestGuard());

  const load = useCallback(() => {
    const guard = requests.current;
    const token = guard.next();
    setLoading(true);
    setError(false);
    getPortfolioInsights(period)
      .then((result) => {
        if (guard.isLatest(token)) setData(result);
      })
      .catch(() => {
        if (!guard.isLatest(token)) return;
        setData(null);
        setError(true);
      })
      .finally(() => {
        if (guard.isLatest(token)) setLoading(false);
      });
  }, [period]);

  useEffect(() => {
    const guard = requests.current;
    // 与持仓页一致：延后一拍发起，避免 effect 内同步 setState 级联渲染。
    const timer = window.setTimeout(load, 0);
    return () => {
      window.clearTimeout(timer);
      guard.next();
    };
  }, [load]);

  if (loading && !data) {
    return <div className="mx-auto max-w-6xl px-6 py-24 text-center text-sm text-muted-foreground">正在整理你的组合数据…</div>;
  }

  if (error || !data) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-24 text-center">
        <AlertTriangle className="mx-auto h-10 w-10 text-muted-foreground/40" />
        <h1 className="mt-4 text-xl font-semibold">暂时无法生成组合洞察</h1>
        <p className="mt-2 text-sm text-muted-foreground">请确认后端服务已启动，或稍后再试。</p>
        <Button onClick={load} variant="outline" className="mt-5 h-9 rounded-xl">重新加载</Button>
      </div>
    );
  }

  const { headline, return_explanation: explanation, risk, market_comparison: markets, history } = data;
  const navUnavailable = data.data_status === "unavailable";
  // unavailable 时 contributions 为空但持仓真实存在，不能误报「还没有组合数据」。
  const showEmpty = isInsightsEmpty(data.data_status) && explanation.contributions.length === 0;
  const unavailable = isInsightsUnavailable(data.data_status);
  const concentrationUnavailable = isConcentrationUnavailable(data.data_status, risk.concentration_level);

  return (
    <div className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
      <section className="mb-8 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="flex items-center gap-2 text-sm font-medium text-accent"><Sparkles className="h-4 w-4" />组合洞察</div>
          <motion.h1 initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">我的组合今天发生了什么？</motion.h1>
          <p className="mt-2 text-muted-foreground">把收益、风险和市场表现放在一起看。</p>
        </div>
        <div className="flex gap-1 rounded-xl border border-border bg-muted/40 p-1">
          {periods.map(({ key, label }) => (
            <button key={key} onClick={() => setPeriod(key)} className={`rounded-lg px-3 py-1.5 text-xs font-medium ${period === key ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>{label}</button>
          ))}
        </div>
      </section>

      {loading ? (
        <div className="py-24 text-center text-sm text-muted-foreground">正在整理你的组合数据…</div>
      ) : showEmpty ? (
        <div className="rounded-2xl border border-dashed border-border bg-muted/30 p-16 text-center">
          <Target className="mx-auto h-10 w-10 text-muted-foreground/40" />
          <h2 className="mt-4 text-lg font-semibold">{navUnavailable ? "持仓净值暂时不可用" : "还没有组合数据"}</h2>
          <p className="mt-2 text-sm text-muted-foreground">{navUnavailable ? "已有持仓，但净值数据暂时取不到，今日收益未计算（不是空仓）。" : "录入真实持仓后，这里会解释每天的收益来源和风险。"}</p>
          <Link href="/portfolio" className="mt-5 inline-block"><Button className="h-9 rounded-xl">去录入持仓</Button></Link>
        </div>
      ) : (
        <>
          <section className="mb-6 rounded-2xl border border-accent/20 bg-accent/5 p-5 sm:p-6">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
              <div><div className="text-xs text-muted-foreground">今日结论</div><div className="mt-1 text-xl font-semibold leading-relaxed">{headline.sentence}</div></div>
              <div className="grid grid-cols-2 gap-3 sm:min-w-[260px]">
                <div className="rounded-xl border border-border bg-background/70 p-3"><div className="text-xs text-muted-foreground">今日收益</div><div className={`mt-1 text-lg font-semibold tabular-nums ${returnToneClass(headline.today_return)}`}>{signedCurrencyOrUnavailable(headline.today_return)}</div></div>
                <div className="rounded-xl border border-border bg-background/70 p-3"><div className="text-xs text-muted-foreground">今日收益率</div><div className={`mt-1 text-lg font-semibold tabular-nums ${returnToneClass(headline.today_return_pct)}`}>{signedPercentOrUnavailable(headline.today_return_pct)}</div></div>
              </div>
            </div>
            {data.data_status === "partial" && <p className="mt-4 border-t border-accent/10 pt-3 text-xs text-amber-700 dark:text-amber-300">部分基金行情待更新，当前解释可能不完整。</p>}
            {unavailable && <p className="mt-4 border-t border-accent/10 pt-3 text-xs text-muted-foreground">全部持仓净值暂时不可用：今日收益、收益来源与集中度均未计算（不是 0，也不是空仓）。净值恢复后这里会自动重新生成。</p>}
          </section>

          <div className="mb-6 grid gap-6 lg:grid-cols-2">
            <section className="rounded-2xl border border-border bg-background p-4 sm:p-5">
              <div className="mb-4 flex items-start justify-between"><div><h2 className="font-semibold">今天的收益来自哪里</h2><p className="mt-1 text-xs text-muted-foreground">按基金贡献排序，正数是帮忙，负数是拖累</p></div><Activity className="h-5 w-5 text-muted-foreground" /></div>
              {explanation.contributions.length === 0 ? (
                <p className="rounded-xl border border-dashed border-border px-3 py-6 text-center text-sm text-muted-foreground">持仓净值不可用，暂无法拆解今日收益来源。</p>
              ) : (
              <div className="space-y-2">
                {explanation.contributions.map((item) => (
                  <div key={item.fund_code} className="flex items-center justify-between rounded-xl border border-border px-3 py-2.5">
                    <div className="min-w-0"><div className="truncate text-sm font-medium">{item.fund_name}</div><div className="text-xs text-muted-foreground">{item.fund_code} · 涨跌 {signedPercent(item.change_pct)}</div></div>
                    <div className={`ml-3 text-right text-sm font-semibold tabular-nums ${tone(item.contribution)}`}>{item.nav_stale ? "待更新" : signedContribution(item.contribution)}<div className="text-xs font-normal text-muted-foreground">贡献占比 {Math.abs(item.contribution_rate * 100).toFixed(1)}%</div></div>
                  </div>
                ))}
              </div>
              )}
            </section>

            <section className="rounded-2xl border border-border bg-background p-4 sm:p-5">
              <div className="mb-4 flex items-start justify-between"><div><h2 className="font-semibold">我的组合有什么风险</h2><p className="mt-1 text-xs text-muted-foreground">基于当前持仓市值计算</p></div><ShieldAlert className="h-5 w-5 text-muted-foreground" /></div>
              <div className="mb-4 grid grid-cols-2 gap-3">
                <div className="rounded-xl bg-muted/40 p-3"><div className="text-xs text-muted-foreground">集中度</div><div className={`mt-1 text-xl font-semibold ${concentrationUnavailable ? "text-muted-foreground" : ""}`}>{concentrationUnavailable ? "不可用" : risk.concentration_level}</div><div className="mt-1 text-xs text-muted-foreground">{concentrationUnavailable ? "净值不可用，未计算 HHI" : `HHI ${risk.hhi.toFixed(0)}`}</div></div>
                <div className="rounded-xl bg-muted/40 p-3"><div className="text-xs text-muted-foreground">最大持仓</div><div className="mt-1 truncate text-sm font-semibold">{concentrationUnavailable ? <span className="text-muted-foreground">不可用</span> : (risk.max_holding.fund_name ?? "—")}</div><div className="mt-1 text-xs text-muted-foreground">{concentrationUnavailable ? "净值不可用，未计算占比" : `占比 ${risk.max_holding.weight_pct.toFixed(1)}%`}</div></div>
              </div>
              {risk.allocation.length === 0 && <p className="text-sm text-muted-foreground">{risk.concentration_level === "无持仓" ? "当前无持有仓位，无资产配置。" : "资产配置暂不可用（持仓净值未取得）。"}</p>}
              <div className="space-y-2.5">
                {risk.allocation.map((item) => <div key={item.category}><div className="mb-1 flex justify-between text-xs"><span>{item.category}</span><span className="tabular-nums">{item.weight_pct.toFixed(1)}%</span></div><div className="h-2 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(100, item.weight_pct)}%` }} /></div></div>)}
              </div>
              {risk.notes.length > 0 && <div className="mt-4 space-y-1 text-xs text-muted-foreground">{risk.notes.map((note) => <p key={note}>· {note}</p>)}</div>}
              <div className="mt-4 border-t border-border pt-3 text-xs text-muted-foreground">基金底层重叠：{risk.overlap_status === "available" ? `${risk.overlap_coverage?.significant_pair_count ?? risk.overlap_pairs.length} 组存在明显重叠` : risk.overlap_status === "partial" ? `仅部分基金对可比，其中 ${risk.overlap_coverage?.significant_pair_count ?? risk.overlap_pairs.length} 组存在明显重叠（未覆盖部分不作判断）` : risk.overlap_status === "period_mismatch" ? "各基金最新报告期不一致，暂不跨期比较" : "暂无足够真实季报数据，暂不判断"}</div>
            </section>
          </div>

          <div className="mb-6 grid gap-6 lg:grid-cols-[1.15fr_.85fr]">
            <section className="rounded-2xl border border-border bg-background p-4 sm:p-5">
              <div className="mb-4 flex items-start justify-between"><div><h2 className="font-semibold">最近组合变化</h2><p className="mt-1 text-xs text-muted-foreground">{history.note}</p></div><BarChart3 className="h-5 w-5 text-muted-foreground" /></div>
              {history.points.length >= 2 ? <div className="h-[220px]"><ResponsiveContainer width="100%" height="100%"><AreaChart data={history.points} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}><defs><linearGradient id="insights-value" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#0071e3" stopOpacity={0.2} /><stop offset="95%" stopColor="#0071e3" stopOpacity={0} /></linearGradient></defs><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" /><XAxis dataKey="date" tick={{ fill: "var(--muted-foreground)", fontSize: 11 }} axisLine={false} tickLine={false} minTickGap={28} /><YAxis tick={{ fill: "var(--muted-foreground)", fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(value) => `¥${Number(value).toLocaleString()}`} /><Tooltip formatter={(value) => [formatCurrency(Number(value), 2), "总资产"]} /><Area type="monotone" dataKey="total_value" stroke="#0071e3" fill="url(#insights-value)" strokeWidth={2} dot={false} /></AreaChart></ResponsiveContainer></div> : <div className="flex h-[220px] items-center justify-center text-sm text-muted-foreground">历史快照还不够，继续使用组合页后这里会逐渐形成趋势。</div>}
              <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground"><span>趋势：{history.trend}</span>{history.anomaly_detected && <span className="text-amber-700 dark:text-amber-300">{history.anomaly_date} 出现异常波动</span>}</div>
            </section>

            <section className="rounded-2xl border border-border bg-background p-4 sm:p-5">
              <div className="mb-4 flex items-start justify-between"><div><h2 className="font-semibold">相对市场表现</h2><p className="mt-1 text-xs text-muted-foreground">区间：{period}</p></div><ArrowUpRight className="h-5 w-5 text-muted-foreground" /></div>
              <div className="space-y-2">{markets.map((market) => <div key={market.code} className="flex items-center justify-between rounded-xl border border-border px-3 py-2.5"><div><div className="text-sm font-medium">{market.name}</div><div className="text-xs text-muted-foreground">组合 {signedPercent(market.portfolio_return_pct)} · 指数 {signedPercent(market.index_return_pct)}</div>{market.portfolio_start_date && market.portfolio_end_date && <div className="text-xs text-muted-foreground">组合估值日 {market.portfolio_start_date} ~ {market.portfolio_end_date}{(market.index_start_date !== market.portfolio_start_date || market.index_end_date !== market.portfolio_end_date) && market.index_start_date && market.index_end_date ? ` · 指数交易日 ${market.index_start_date} ~ ${market.index_end_date}` : ""}</div>}{!market.available && market.reason && <div className="text-xs text-muted-foreground">{market.reason}</div>}</div><div className={`text-right text-sm font-semibold ${market.available ? tone(market.relative_return_pct ?? 0) : "text-muted-foreground"}`}>{market.available ? `相对 ${signedPercent(market.relative_return_pct)}` : "数据不足"}</div></div>)}</div>
            </section>
          </div>

          <section className="rounded-2xl border border-border bg-muted/30 p-4 sm:p-5">
            <div className="flex items-center justify-between gap-2"><div className="flex items-center gap-2"><Sparkles className="h-4 w-4 text-accent" /><h2 className="font-semibold">每日复盘基础</h2><Badge variant="outline" className="text-[10px]">规则分析</Badge></div><Link href="/review" className="text-xs font-medium text-accent hover:underline">查看完整复盘 →</Link></div>
            <p className="mt-1 text-xs text-muted-foreground">当前使用真实持仓、净值和快照生成，暂未接入大模型。</p>
            <div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">{data.review_context.map((fact) => <div key={fact.key} className="rounded-xl border border-border bg-background px-3 py-2.5"><div className="text-xs text-muted-foreground">{fact.label}</div><div className="mt-1 text-sm font-medium">{fact.value}</div></div>)}</div>
          </section>
          <p className="mt-4 text-xs text-muted-foreground">数据说明：场外基金通常为 T-1 净值；{markets.some((market) => market.return_method === "modified_dietz") ? "组合区间收益率采用 Modified Dietz 法，已剔除申购、赎回现金流，指数按组合实际起止估值日对齐（两端最多向前回退 10 个自然日）" : "组合区间收益率当前不可用或口径未确认，不作已剔除现金流的保证"}；历史趋势的相邻快照资产变化仍包含申赎现金流；底层重叠仅在真实季报数据可用时判断。</p>
        </>
      )}
    </div>
  );
}
