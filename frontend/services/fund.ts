/**
 * Fund service layer.
 *
 * Data policy: this module only ever returns real, server-provided data. There is
 * no mock/demo mode and no fabricated fallback. When a request fails it throws;
 * the caller must render an explicit error state ("数据暂时不可用") and must never
 * substitute placeholder or generated numbers.
 *
 * Set NEXT_PUBLIC_API_URL to point to the backend (e.g. http://localhost:8000).
 * When running through Next.js dev server, /api/* is rewritten to the backend
 * automatically via next.config.ts, so the default empty API base works.
 */

export interface FundSummary {
  code: string;
  name: string;
  company: string;
  type: string;
  nav: number | null;
  /** nav 的真实观测日（净值日期/行情日期）；无则为 null。 */
  navDate: string | null;
  /** 新鲜度状态：fresh/stale/inactive/unavailable/unknown；见后端 nav_data_status。 */
  navStatus: string | null;
  /** 仅当本条来自持久化快照恢复（上次成功数据）时有值：快照生成时间。 */
  snapshotAt?: string | null;
  changePct: number | null;
  oneYearReturn: number | null;
  riskLevel: "低" | "中低" | "中" | "中高" | "高" | null;
  size: string;
  heat: number | null;
}

export interface FundReturns {
  daily: number | null;
  weekly: number | null;
  monthly: number | null;
  yearly: number | null;
  /** 近一年收益实际起止观测日（起点为约 365 天前目标日之前最近观测）；
   * yearly 不可用或旧接口无此字段时为 null/缺失，显示未知不反推。 */
  yearlyStartDate?: string | null;
  yearlyEndDate?: string | null;
}

export interface FundMetrics {
  maxDrawdown: number; // e.g. -0.182 for -18.2%
  volatility: number | null; // e.g. 0.164 for 16.4%；单日样本不足时为 null
  /** 收益序列方差为 0 时夏普无定义 —— 后端返回 null，不得显示成 0。 */
  sharpe: number | null;
  /** 只由真实年化波动率推导；波动率不可用时为 null（不按基金类型猜）。 */
  riskLevel: FundSummary["riskLevel"];
  /**
   * 综合风险评分**始终为 null**：它没有可复现的数学定义（无输入指标、
   * 无权重、无阈值依据），后端已停止输出。绝不在前端补一个 0-100 的分数。
   * 真实风险信息看 volatility / maxDrawdown / sharpe。
   */
  riskScore: number | null;
  alpha: number | null;
  beta: number | null;
  sortino: number | null;
  informationRatio: number | null;
  // ── 计算依据（后端与指标同一次计算产出；旧接口/旧快照缺失时显示未知）──
  /** 指标样本的净值观测数（详情页为全部可用历史）。 */
  observations?: number | null;
  /** 剔除跨缺口多日收益后的单日收益样本数（波动率/夏普实际样本）。 */
  dailyReturnSamples?: number | null;
  dataStart?: string | null;
  dataEnd?: string | null;
  /** 无回撤或日期缺失时为 null，不编造峰谷日。 */
  maxDrawdownPeakDate?: string | null;
  maxDrawdownTroughDate?: string | null;
}

export interface Sector {
  name: string;
  weight: number;
  color: string;
}

export interface TopHolding {
  name: string;
  code?: string;
  weight: number;
  /** 后端 TopHolding.change_pct 为 float|None；缺失时为 null，不得当 0。 */
  changePct: number | null;
  assetType?: "股票" | "债券" | "基金" | "其他";
}

/** 详情页单个数据模块的来源披露（后端 dataProvenance）。null 一律显示未知，不补齐。 */
export interface DataProvenanceItem {
  module: string;
  label: string;
  source: string | null;
  /** 上游抓取成功时刻（ISO）；不是净值观测日，也不是页面打开时间。 */
  fetchedAt: string | null;
  /** 数据本身的截至时点（净值观测日/报告期）。 */
  asOf: string | null;
  note: string | null;
}

export interface FundDetail extends FundSummary {
  inceptionDate: string;
  returns: FundReturns;
  metrics: FundMetrics;
  sectors: Sector[];
  tags: string[];
  description: string;
  manager: string;
  /** 基金经理从业天数；数据源未提供时为 null（不做任何估算或补齐）。 */
  managerDays: number | null;
  rating: number | null; // 1 - 5
  topHoldings: TopHolding[];
  investmentStyle: string | null;
  holdingsAsOf?: string | null;
  sectorsAsOf?: string | null;
  dataProvenance?: DataProvenanceItem[];
}

export interface NavPoint {
  date: string; // ISO date or month label
  nav: number;
  normalized: number;
}

export interface KlinePoint {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  /** ETF 成交量；后端为 float|None，非 ETF 或无数据时为 null。 */
  volume: number | null;
  /** ETF 成交额；后端为 float|None，无数据时为 null。 */
  turnover: number | null;
}

export interface DrawdownPoint {
  date: string;
  drawdown: number; // negative, e.g. -0.18
}

export interface ConfidenceInterval {
  lower: number;
  upper: number;
  confidence: number;
}

export interface ReturnOutlier {
  date: string;
  returnPct: number;
  modifiedZScore: number;
}

export interface FundStatisticsAudit {
  code: string;
  period: string;
  status: "available" | "review" | "insufficient" | "unavailable";
  observations: number;
  validReturns: number;
  duplicateDates: number;
  nonPositiveNavs: number;
  dataStart: string | null;
  dataEnd: string | null;
  outliers: ReturnOutlier[];
  volatilityCi: ConfidenceInterval | null;
  notes: string[];
}

export type ResearchPeriod = "1m" | "3m" | "6m" | "1y" | "3y" | "all";

interface CommonInterval {
  commonStartDate: string | null;
  commonEndDate: string | null;
}

interface PerformanceReturns extends CommonInterval {
  annualizedReturn: number | null;
  /** 以下三项收益使用相同的首末共同交易日。 */
  comparableFundReturn: number | null;
  benchmarkReturn: number | null;
  excessReturn: number | null;
}

export interface PeriodComparison extends PerformanceReturns {
  period: ResearchPeriod;
  status: string;
  sampleCount: number;
  fundReturn: number | null;
}

export interface FundPerformance {
  code: string;
  name: string;
  period: ResearchPeriod;
  metricStatus: string;
  metrics: PerformanceReturns & { periodReturn: number | null };
  periodComparisons: PeriodComparison[];
  coverage: CommonInterval & {
    dataStart: string | null;
    dataEnd: string | null;
    sampleCount: number;
    matchedSamples: number;
    qualityStatus: string;
  };
  source: string;
  benchmarkSource: string | null;
  generatedAt: string;
  definitions: string[];
}

export function comparableIntervalLabel(
  commonStartDate: string | null,
  commonEndDate: string | null
): string | null {
  return commonStartDate && commonEndDate ? `${commonStartDate} 至 ${commonEndDate}` : null;
}

export interface MarketIndex {
  code: string;
  name: string;
  value: string;
  change: number;
  up: boolean;
}

const MARKET_INDEX_CODE_BY_NAME: Record<string, string> = {
  上证指数: "sh000001",
  深证成指: "sz399001",
  沪深300: "sh000300",
  创业板指: "sz399006",
  中证500: "sh000905",
  中证全债: "H11001",
};

export interface PeerComparison {
  code: string;
  name: string;
  type: string;
  oneYearReturn: number;
  volatility: number | null;
  sharpe: number | null;
  /** 同类列表没有真实波动率可用于推导等级 -> null。 */
  riskLevel: string | null;
}

export interface ReturnRanking {
  rank: number;
  total: number;
  percentile: number; // 0-100, lower is better
}

export interface PortfolioOverview {
  holdingCount: number;
  totalAssets: number | null;
  /** 后端组合总览不提供日内变动时为 null —— 不填充 0，避免伪装成真实数据。 */
  todayReturn: number | null;
  todayReturnPct: number | null;
  cumulativeReturn: number | null;
  cumulativeReturnPct: number | null;
  allocation: { category: string; weight: number; color: string }[];
  /** 组合层无真实风险指标可用 -> null（不按仓位占比推断）。 */
  riskLevel: string | null;
  /** 综合风险评分始终为 null：无可复现定义。 */
  riskScore: number | null;
}

export function resolvePortfolioOverviewState(input: {
  isPending: boolean;
  isError: boolean;
  data: PortfolioOverview | undefined;
}): "loading" | "error" | "empty" | "incomplete" | "ready" {
  const { data } = input;
  if (!data) {
    return input.isError && !input.isPending ? "error" : "loading";
  }
  // 持仓数为 0 但总资产为正互相矛盾（明细缺失），不能误判为空仓。
  if (data.holdingCount === 0 && (data.totalAssets == null || data.totalAssets === 0)) {
    return "empty";
  }
  if (data.holdingCount === 0) return "incomplete";
  return data.totalAssets == null ? "incomplete" : "ready";
}

export interface MarketStatus {
  /** "休市" 表示非交易日，或交易日历不可用（后端不猜成"交易中"）。 */
  status: "交易中" | "已收盘" | "未开盘" | "午间休市" | "休市";
  session: string;
  updateTime: string;
}

// ── 真实持仓类型 ──

export interface HoldingItem {
  id: number;
  fund_code: string;
  fund_name: string;
  fund_type: string;
  buy_date: string;
  buy_amount: number;
  buy_nav: number;
  shares: number;
  fee: number;
  notes: string;
  is_sold: boolean;
  sell_date: string | null;
  sell_amount: number | null;
  sell_nav: number | null;
  current_nav: number | null;
  current_value: number | null;
  cost: number | null;
  profit: number | null;
  profit_pct: number | null;
  // 已卖记录的已实现收益；已卖时 current_* / profit 恒为 null。
  realized_profit: number | null;
  realized_profit_pct: number | null;
}

export interface HoldingCreate {
  fund_code: string;
  fund_name: string;
  fund_type?: string;
  buy_date: string;
  buy_amount: number;
  buy_nav: number;
  shares: number;
  fee?: number;
  notes?: string;
}

export interface RealPortfolioSummary {
  total_cost: number;
  total_value: number | null;
  total_profit: number | null;
  total_profit_pct: number | null;
  holding_count: number;
  holdings: HoldingItem[];
  has_stale_nav: boolean;
}

export interface PortfolioHistoryPoint {
  date: string;
  total_value: number;
  total_cost: number;
  profit: number;
  profit_rate: number;
}

export type PortfolioHistoryPeriod = "1W" | "1M" | "3M" | "1Y" | "ALL";

export interface AttributionContribution {
  fund_type: string;
  current_value: number;
  nav_stale: boolean;
  fund_code: string;
  fund_name: string;
  shares: number;
  nav: number;
  prev_nav: number;
  change_pct: number;
  contribution: number;
  contribution_rate: number;
}

export interface AttributionSummary {
  status?: "empty" | "complete" | "partial" | "unavailable";
  has_stale_nav: boolean;
  total_assets: number | null;
  today_return: number | null;
  today_return_pct: number | null;
  holding_count: number;
  gainers_count: number;
  losers_count: number;
  top_gainer_name: string | null;
  top_loser_name: string | null;
  note: string;
}

export interface AttributionResult {
  today_return: number | null;
  today_return_pct: number | null;
  yesterday_value: number | null;
  summary: AttributionSummary;
  contributions: AttributionContribution[];
  top_gainer: AttributionContribution | null;
  top_loser: AttributionContribution | null;
}

export interface PortfolioInsightContribution {
  fund_code: string;
  fund_name: string;
  fund_type: string;
  current_value: number;
  change_pct: number;
  contribution: number;
  contribution_rate: number;
  nav_stale: boolean;
}

export interface PortfolioInsights {
  period: string;
  generated_at: string;
  /** ready=完整 / partial=部分净值不可用 / empty=无持仓 / unavailable=全部净值不可用。 */
  data_status: "ready" | "partial" | "empty" | "unavailable" | string;
  headline: {
    /** 全部净值不可用时为 null（未计算），不是 0。 */
    today_return: number | null;
    today_return_pct: number | null;
    sentence: string;
    data_status: string;
  };
  return_explanation: {
    contributions: PortfolioInsightContribution[];
    top_gainers: PortfolioInsightContribution[];
    top_draggers: PortfolioInsightContribution[];
    positive_total: number;
    negative_total: number;
    stale_count: number;
  };
  risk: {
    allocation: { category: string; value: number; weight_pct: number; holding_count: number }[];
    max_holding: { fund_code: string | null; fund_name: string | null; value: number; weight_pct: number };
    /** concentration_level 为「不可用」时以下两项是占位 0，不得当真实集中度展示。 */
    concentration_ratio: number;
    hhi: number;
    concentration_level: string;
    overlap_status: string;
    overlap_pairs: { fund_a: string; fund_b: string; shared_holdings: string[]; overlap_pct: number; data_as_of: string | null }[];
    overlap_coverage?: {
      total_codes: number;
      considered_codes: string[];
      truncated_codes: string[];
      unavailable_codes: string[];
      compared_pair_count: number;
      significant_pair_count?: number;
      skipped_pairs: { fund_a: string; fund_b: string; reason: string }[];
    };
    notes: string[];
  };
  market_comparison: {
    code: string;
    name: string;
    portfolio_start_date: string | null;
    portfolio_end_date: string | null;
    index_start_date: string | null;
    index_end_date: string | null;
    return_method: "modified_dietz" | null;
    net_cash_flow: number | null;
    cash_flow_count: number | null;
    portfolio_return_pct: number | null;
    index_return_pct: number | null;
    relative_return_pct: number | null;
    available: boolean;
    reason: string | null;
  }[];
  history: {
    points: { date: string; total_value: number; profit: number | null; day_change: number | null; day_change_pct: number | null; is_anomaly: boolean }[];
    trend: string;
    anomaly_detected: boolean;
    anomaly_date: string | null;
    anomaly_reason: string | null;
    data_sufficiency: string;
    note: string;
  };
  review_context: { key: string; label: string; value: string; source: string }[];
  notes: string[];
}

export interface HoldStructurePoint {
  date: string;
  fundCount: number;
  institutionPct: number;
  individualPct: number;
  internalPct: number;
  totalShares: number;
}

export interface HoldStructure {
  points: HoldStructurePoint[];
  note: string;
}

export interface SellFormData {
  sell_date: string;
  sell_amount: number | null;
  sell_nav: number;
}

export type NavPeriod = "5D" | "10D" | "20D" | "日K" | "周K" | "月K" | "年K" | "1M" | "3M" | "6M" | "1Y" | "3Y";

// Chinese market convention: up = red, down = green.
export const KLINE_UP_COLOR = "#ff3b30";
export const KLINE_DOWN_COLOR = "#00a550";

// ---------------------------------------------------------------------------
// API base
// ---------------------------------------------------------------------------

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

const DEFAULT_TIMEOUT_MS = 30000; // 30 秒超时（后端 akshare 冷启动可能较慢，15s 偏紧）
const FAST_READ_TIMEOUT_MS = 2500;
const DETAIL_TIMEOUT_MS = 30000;
const MARKET_TIMEOUT_MS = 20000;
const RANKINGS_TIMEOUT_MS = 30000; // 排行榜后端冷启动时快照为空/抓取慢，不能用 2.5 秒快速失败

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
  }
}

/** 后端诚实 503：上游故障/数据暂时不可用，绝不能渲染成空列表或「无匹配」。 */
export function isServiceUnavailableError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 503;
}

/** fetchJson 的错误消息内嵌后端 {"detail": ...} 原文，提取出来给用户看原话。 */
export function extractApiDetail(err: unknown): string | null {
  if (!(err instanceof Error)) return null;
  const match = err.message.match(/\{[\s\S]*\}/);
  if (!match) return null;
  try {
    const parsed = JSON.parse(match[0]) as { detail?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail) return parsed.detail;
  } catch {
    // 不是 JSON 就没有可提取的后端原话
  }
  return null;
}

/**
 * 面向用户的错误文案：优先后端 detail 原话（如 503 的「基金列表数据暂时
 * 不可用，请稍后重试」）；超时保留超时说明；其余一律给中性兜底，
 * 不把 "API /path returned 503: {...}" 这种内部格式抛给用户。
 */
export function apiErrorMessage(
  error: unknown,
  fallback = "数据暂时不可用，请稍后重试"
): string {
  const detail = extractApiDetail(error);
  if (detail) return detail;
  if (error instanceof Error && error.message.startsWith("请求超时")) {
    return error.message;
  }
  return fallback;
}

// ── 基金详情请求的失败分类与重试策略 ──
//
// 后端冷启动/超时/5xx/网络中断都只是暂时性失败，不能当成"基金不存在"。
// 只有接口真正返回 HTTP 404 才是"未找到基金"；其余失败按下述节奏自动重试：
// 第 1 次失败后等 1s，第 2 次后等 2s，第 3 次后等 4s，共再试 3 次。
export const FUND_DETAIL_MAX_RETRIES = 3;
export const FUND_DETAIL_RETRY_DELAYS_MS: readonly number[] = [1000, 2000, 4000];

/** 只有真实 HTTP 404 才应呈现为"未找到基金"。 */
export function isFundNotFoundError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/** React Query retry 回调：404 立即放弃，其他失败最多再试 3 次。 */
export function shouldRetryFundDetail(failureCount: number, error: unknown): boolean {
  if (isFundNotFoundError(error)) return false;
  return failureCount < FUND_DETAIL_MAX_RETRIES;
}

/** React Query retryDelay 回调：1s / 2s / 4s 退避。 */
export function fundDetailRetryDelay(failureCount: number): number {
  return (
    FUND_DETAIL_RETRY_DELAYS_MS[failureCount] ??
    FUND_DETAIL_RETRY_DELAYS_MS[FUND_DETAIL_RETRY_DELAYS_MS.length - 1]
  );
}

async function fetchJson<T>(path: string, init?: RequestInit, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<T> {
  const url = `${API_BASE}${path}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(url, {
      signal: controller.signal,
      ...init,
    });
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      throw new ApiError(`API ${path} returned ${res.status}: ${text}`, res.status);
    }
    if (res.status === 204) return undefined as T;
    return res.json() as Promise<T>;
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(`请求超时（${timeoutMs / 1000}秒）: ${path}。请检查网络连接或关闭 VPN 后重试。`);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

export async function searchFunds(query: string): Promise<FundSummary[]> {
  const q = query.trim();
  if (!q) return [];
  return fetchJson<FundSummary[]>(
    `/api/funds/search?q=${encodeURIComponent(q)}`,
    undefined,
    FAST_READ_TIMEOUT_MS
  );
}

export async function getAllFunds(query?: string): Promise<FundSummary[]> {
  const path = query
    ? `/api/funds?q=${encodeURIComponent(query.trim())}&limit=1000`
    : "/api/funds";
  return fetchJson<FundSummary[]>(path);
}

export async function getFundDetail(code: string): Promise<FundDetail> {
  const detail = await fetchJson<FundDetail>(
    `/api/funds/${encodeURIComponent(code.trim().toUpperCase())}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
  return { ...detail, sectors: normalizeSectors(detail.sectors) };
}

/**
 * Keep API inconsistencies from rendering impossible allocation percentages.
 *
 * Only filtering and ordering happen here. The backend already returns the
 * latest report period with its true disclosed weights, so this function must
 * NOT rescale them and must NOT invent an "其他" bucket to force the sum to
 * 100%: the shortfall is the genuinely undisclosed portion of the portfolio.
 * Forcing it to 100% would turn "未披露" into a fabricated sector.
 *
 * The pie renders angle-proportionally, so a partial sum is displayed safely.
 */
export function normalizeSectors(sectors: Sector[] | undefined): Sector[] {
  if (!Array.isArray(sectors)) return [];
  return sectors
    .filter((sector) => Number.isFinite(sector.weight) && sector.weight > 0)
    .map((sector) => ({ ...sector }))
    .sort((a, b) => b.weight - a.weight);
}

export async function getFundNavHistory(
  code: string,
  period: NavPeriod = "1Y"
): Promise<NavPoint[]> {
  return fetchJson<NavPoint[]>(
    `/api/funds/${encodeURIComponent(code.trim().toUpperCase())}/nav-history?period=${encodeURIComponent(period)}`
  );
}

export async function getFundKlineHistory(
  code: string,
  period: NavPeriod = "日K"
): Promise<KlinePoint[]> {
  return fetchJson<KlinePoint[]>(
    `/api/market/kline?code=${encodeURIComponent(
      code.trim().toUpperCase()
    )}&period=${encodeURIComponent(period)}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

export async function getMarketIndexKlineHistory(
  code: string,
  period: NavPeriod = "日K"
): Promise<KlinePoint[]> {
  return fetchJson<KlinePoint[]>(
    `/api/market/indices/${encodeURIComponent(code.trim())}/kline?period=${encodeURIComponent(period)}`,
    undefined,
    MARKET_TIMEOUT_MS
  );
}

export async function getFundDrawdownHistory(
  code: string,
  period: NavPeriod = "1Y"
): Promise<DrawdownPoint[]> {
  return fetchJson<DrawdownPoint[]>(
    `/api/analysis/drawdown/${encodeURIComponent(code.trim().toUpperCase())}?period=${encodeURIComponent(period)}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

export async function getFundStatisticsAudit(
  code: string,
  period: NavPeriod = "1Y"
): Promise<FundStatisticsAudit> {
  return fetchJson<FundStatisticsAudit>(
    `/api/analysis/statistics/${encodeURIComponent(code.trim().toUpperCase())}?period=${encodeURIComponent(period)}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

export async function getFundPerformance(
  code: string,
  period: ResearchPeriod = "1y"
): Promise<FundPerformance> {
  return fetchJson<FundPerformance>(
    `/api/analysis/performance/${encodeURIComponent(code.trim().toUpperCase())}?period=${encodeURIComponent(period)}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

// ---------------------------------------------------------------------------
// 历史指标说明（commentary）：后端基于真实指标的规则化文字，只陈述历史
// 事实。字段名 suitable_for / suggestion 为接口兼容保留，展示标题必须用
// 中性的「历史风险特征」/「指标说明」，不得按字段名直译成适合人群/建议。
// ---------------------------------------------------------------------------

export interface FundCommentary {
  performance: string;
  risk_warning: string;
  suitable_for: string;
  suggestion: string;
}

export const COMMENTARY_SECTIONS: {
  key: keyof FundCommentary;
  title: string;
}[] = [
  { key: "performance", title: "历史收益特征" },
  { key: "risk_warning", title: "回撤与波动" },
  { key: "suitable_for", title: "历史风险特征" },
  { key: "suggestion", title: "指标说明" },
];

/** 后端取不到详情时返回占位文案；详情页已加载成功时这属于暂时不可用，不是「未找到」。 */
export function isCommentaryUnavailable(commentary: FundCommentary): boolean {
  return commentary.performance.startsWith("未找到基金代码");
}

export async function getFundCommentary(code: string): Promise<FundCommentary> {
  return fetchJson<FundCommentary>(
    `/api/analysis/ai/${encodeURIComponent(code.trim().toUpperCase())}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

// ---------------------------------------------------------------------------
// 诚实回测（字段与后端 services/backtest_service.py 的报告 dict 逐一对齐，
// 键名即线上格式，不做改名映射，避免口径在转换中漂移）
// ---------------------------------------------------------------------------

export interface BacktestTrade {
  buy_date: string;
  buy_nav: number;
  sell_date: string | null;
  sell_nav: number | null;
  holding_days: number | null;
  buy_fee: number;
  sell_fee: number | null;
  return_pct: number | null;
  open: boolean;
}

export interface BacktestYearRow {
  year: number;
  strategy_return: number;
  benchmark_return: number;
  excess_return: number;
  strategy_max_drawdown: number;
  strategy_volatility: number | null;
  failed: boolean;
}

export interface BacktestCombo {
  threshold: number;
  hold_months: number;
  total_return: number;
  benchmark_return: number;
  excess_return: number;
  max_drawdown: number;
  volatility: number | null;
  completed_trades: number;
  open_trades: number;
  trades: BacktestTrade[];
  yearly: BacktestYearRow[];
  failed_years: number[];
  conclusion: string;
  conclusion_reason: string;
  equity_monthly: {
    dates: string[];
    strategy: number[];
    benchmark: number[];
  };
}

export interface BacktestReport {
  code: string;
  name: string;
  status: "ok" | "refused";
  refusal_reason: string | null;
  data_start: string | null;
  data_end: string | null;
  eval_start: string | null;
  warmup_days: number;
  combos: BacktestCombo[];
  disclosures: string[];
}

/** 统计 6 种组合各自结论的分布（页面总览用；结论本身由后端固定规则给出）。 */
export function countConclusions(combos: Pick<BacktestCombo, "conclusion">[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const combo of combos) {
    counts[combo.conclusion] = (counts[combo.conclusion] ?? 0) + 1;
  }
  return counts;
}

/**
 * 结论总览的白话复述：只复述计数事实，数字全部来自 countConclusions 的动态结果。
 * 不新造单一总判定、不出现"最优组合"式推荐表述：
 * - 全部成立时只陈述"每种搭配都跑赢了买入持有"；
 * - 0 成立且有不成立时，才说"没通过检验"；
 * - 其余混合情形只报计数，不下合并结论。
 */
export function plainBacktestSummary(counts: Record<string, number>, total: number): string {
  const ok = counts["成立"] ?? 0;
  const fail = counts["不成立"] ?? 0;
  const insuff = counts["证据不足"] ?? 0;
  const base = `这条「跌多了买」的规则，在这只基金上共检验了 ${total} 种搭配：${ok} 种成立、${fail} 种不成立、${insuff} 种证据不足。`;
  if (total > 0 && ok === total) return `${base}每种搭配都跑赢了买入持有。`;
  if (ok === 0 && fail > 0) return `${base}没有一种搭配跑赢买入持有——这条规则在这只基金上没通过检验。`;
  return base;
}

export async function getBacktestReport(code: string): Promise<BacktestReport> {
  try {
    // 全程历史净值冷拉取 + 6 组合计算可能较慢，给足超时，不用默认 30 秒。
    return await fetchJson<BacktestReport>(
      `/api/backtest/${encodeURIComponent(code.trim().toUpperCase())}`,
      undefined,
      120000
    );
  } catch (err) {
    throw new Error(apiErrorMessage(err, "请求失败，请稍后重试"));
  }
}

export async function listPopularFunds(limit = 6): Promise<FundSummary[]> {
  return fetchJson<FundSummary[]>(`/api/funds/popular?limit=${limit}`);
}

export async function getFundRankings(limit = 10): Promise<FundSummary[]> {
  return fetchJson<FundSummary[]>(
    `/api/funds/rankings?limit=${limit}`,
    undefined,
    RANKINGS_TIMEOUT_MS
  );
}

// 冷启动时后端榜单快照先是空的、随后才刷新出数据：空结果不等于"没有数据"。
// 默认最多尝试 5 次、每次间隔 5 秒，拿到首个非空结果就返回。
// 尝试结束后，曾成功响应则返回空数组；全部请求失败则抛出最后一次错误，由页面显示错误态。
export async function fetchUntilNonEmpty<T>(
  fn: () => Promise<T[]>,
  attempts = 5,
  delayMs = 5000
): Promise<T[]> {
  let hasSucceeded = false;
  let lastError: unknown;
  for (let i = 0; i < attempts; i++) {
    try {
      const result = await fn();
      if (result.length > 0) return result;
      hasSucceeded = true;
    } catch (error) {
      lastError = error;
    }
    if (i < attempts - 1) {
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }
  if (hasSucceeded) return [];
  throw lastError;
}

export async function getFundRankingsPatient(limit = 10): Promise<FundSummary[]> {
  return fetchUntilNonEmpty(() => getFundRankings(limit));
}

// ── 最近浏览（本地 localStorage，替代后端"最近关注=持仓"的误导逻辑）──

const RECENT_WATCHED_KEY = "fund_analyzer_recent_watched";
const RECENT_WATCHED_MAX = 6;

export function getBrowsedFunds(): FundSummary[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(RECENT_WATCHED_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as FundSummary[]) : [];
  } catch {
    return [];
  }
}

export function recordBrowsedFund(fund: FundSummary): void {
  if (typeof window === "undefined") return;
  try {
    const existing = getBrowsedFunds().filter((f) => f.code !== fund.code);
    existing.unshift(fund);
    window.localStorage.setItem(
      RECENT_WATCHED_KEY,
      JSON.stringify(existing.slice(0, RECENT_WATCHED_MAX))
    );
  } catch {
    // localStorage 不可用（隐私模式等）时静默忽略
  }
}

export async function getRecentlyWatched(): Promise<FundSummary[]> {
  // 最近浏览 = 用户在详情页查看过的基金（本地记录），而非持仓。
  return getBrowsedFunds();
}

export async function getMarketIndices(): Promise<MarketIndex[]> {
  const rows = await fetchJson<(Omit<MarketIndex, "code"> & { code?: string })[]>(
    "/api/market/indices",
    undefined,
    MARKET_TIMEOUT_MS
  );
  return rows.map((item) => ({
    ...item,
    code: item.code || MARKET_INDEX_CODE_BY_NAME[item.name] || "",
  }));
}

export async function getMarketStatus(): Promise<MarketStatus> {
  // 走后端的唯一真源，不再在前端重复实现交易时段规则。
  // 原来那份本地实现已经漂移出两个 bug：
  //   1) 只判断工作日，漏掉法定节假日 -> 节假日会显示"交易中"；
  //   2) 11:31-12:59 落到最后一个分支，把"午间休市"标成"未开盘"。
  // 后端现在用真实交易日历（tool_trade_date_hist_sina）判断，前端不再猜。
  return fetchJson<MarketStatus>("/api/market/status", undefined, FAST_READ_TIMEOUT_MS);
}

// ── 基金类型 → 颜色映射 ──

const TYPE_COLORS: Record<string, string> = {
  "股票型": "#3b82f6",
  "混合型": "#8b5cf6",
  "债券型": "#10b981",
  "货币型": "#f59e0b",
  "ETF": "#ef4444",
  "ETF联接": "#f97316",
  "QDII": "#06b6d4",
};

function buildPortfolioAllocation(
  holdings: NonNullable<RealPortfolioSummary["holdings"]>,
  totalValue: number | null
): PortfolioOverview["allocation"] {
  if (totalValue == null || totalValue <= 0) return [];

  // 任一持仓缺少市值时，整组仓位比例均不可用。
  const typeValues: Record<string, number> = {};
  for (const h of holdings) {
    if (h.current_value == null) return [];
    const type = h.fund_type || "其他";
    typeValues[type] = (typeValues[type] ?? 0) + h.current_value;
  }

  const allocation: PortfolioOverview["allocation"] = [];
  for (const [category, value] of Object.entries(typeValues)) {
    if (value > 0) {
      allocation.push({
        category,
        weight: Math.round((value / totalValue) * 100),
        color: TYPE_COLORS[category] ?? "#6b7280",
      });
    }
  }
  return allocation.sort((a, b) => b.weight - a.weight);
}

function transformPortfolioToOverview(summary: RealPortfolioSummary): PortfolioOverview {
  const holdings = summary.holdings ?? [];
  const totalValue = summary.total_value;

  // 组合层没有真实风险指标（波动率 / 回撤）可用，因此**不产出**风险等级与评分。
  // 原实现按"股票型仓位占比"查表给 80/60/40/20/10，是没有依据的人为打分，
  // 且与基金详情页口径不一致。宁可显示"暂无"，也不编一个看起来专业的分数。
  const riskLevel: string | null = null;
  const riskScore: number | null = null;

  return {
    holdingCount: summary.holding_count ?? holdings.length,
    totalAssets: totalValue,
    // 不编造日内收益：/api/portfolio 不返回该字段，无数据即 null。
    todayReturn: null,
    todayReturnPct: null,
    cumulativeReturn: summary.total_profit,
    cumulativeReturnPct: summary.total_profit_pct,
    allocation: buildPortfolioAllocation(holdings, totalValue),
    riskLevel,
    riskScore,
  };
}

export async function getPortfolioOverview(): Promise<PortfolioOverview> {
  const summary = await fetchJson<RealPortfolioSummary>(
    "/api/portfolio",
    undefined,
    DETAIL_TIMEOUT_MS
  );
  return transformPortfolioToOverview(summary);
}

export async function getPeerComparison(code: string): Promise<PeerComparison[]> {
  return fetchJson<PeerComparison[]>(
    `/api/analysis/peers/${encodeURIComponent(code.trim().toUpperCase())}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

export async function getPeerComparisonPatient(code: string): Promise<PeerComparison[]> {
  return fetchUntilNonEmpty(() => getPeerComparison(code));
}

// ── 多基金共同区间比较（GET /api/comparison）──
// 字段与后端 comparison_service 一一对应（snake_case 原样保留，避免转写出错）。
// metrics 为 null / series 为空表示不可比或该基金不可用，绝不补零、不排名。

export type ComparisonRange = "1M" | "3M" | "6M" | "1Y" | "3Y" | "5Y" | "ALL";

export interface ComparisonMetrics {
  /** 小数比率，如 0.12 = +12%。 */
  total_return: number;
  annualized_return: number | null;
  /** 单日样本不足时为 null，不得显示成 0。 */
  annualized_volatility: number | null;
  volatility_sample_count: number;
  max_drawdown: number;
  /** 与 max_drawdown 同一次计算的峰谷日期；无回撤/旧接口缺失时为 null/缺失。 */
  max_drawdown_peak_date?: string | null;
  max_drawdown_trough_date?: string | null;
}

export interface DrawdownEpisode {
  peak_date: string;
  trough_date: string;
  /** 未修复时为 null，note 明说截至何时未恢复。 */
  recovery_date: string | null;
  /** 负数小数，如 -0.182。 */
  max_drawdown: number;
  decline_days: number;
  recovery_days: number | null;
  underwater_days: number;
  recovered: boolean;
  note: string | null;
}

export interface ComparisonFund {
  code: string;
  name: string | null;
  status: "available" | "unavailable";
  unavailable_reason: string | null;
  nav_status: string | null;
  data_start: string | null;
  data_end: string | null;
  observations_total: number | null;
  observations_in_range: number;
  in_range_start: string | null;
  in_range_end: string | null;
  observations_common: number;
  dropped_by_intersection: number;
  duplicates_removed: number;
  invalid_rows_removed: number;
  metrics: ComparisonMetrics | null;
  drawdown_episodes: DrawdownEpisode[];
  /** 共同区间交集对齐、起点 100 的归一化曲线。 */
  series: { date: string; value: number }[];
}

export interface ComparisonResult {
  status: "ok" | "not_comparable";
  reason: string | null;
  requested_range: ComparisonRange;
  requested_start_date: string | null;
  requested_end_date: string;
  common_start_date: string | null;
  common_end_date: string | null;
  common_observations: number;
  min_common_observations: number;
  funds: ComparisonFund[];
  definitions: string[];
  generated_at: string;
}

export async function getComparison(
  codes: string[],
  range: ComparisonRange
): Promise<ComparisonResult> {
  const params = new URLSearchParams({ codes: codes.join(","), range });
  const result = await fetchJson<ComparisonResult>(
    `/api/comparison?${params.toString()}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
  // 异常成功响应（结构不对）按接口不可用处理，不让页面渲染崩溃
  // 或静默空白。
  if (!result || !Array.isArray(result.funds) || !Array.isArray(result.definitions)) {
    throw new Error("比较接口返回结构异常");
  }
  return result;
}

// ── 组合实验室（仅历史情景，不读写真实持仓）──

export type PortfolioLabRebalance = "none" | "monthly" | "quarterly" | "yearly";

export interface PortfolioLabPayload {
  items: { code: string; weight: number }[];
  range: ComparisonRange;
  rebalance: PortfolioLabRebalance;
  hypothetical_amount: number;
}

export interface PortfolioLabFund extends Omit<ComparisonFund,
  "metrics" | "drawdown_episodes" | "series" | "observations_in_range" | "observations_common" | "dropped_by_intersection"> {
  // 取数失败时区间内观测数未知；未执行交集前共同/剔除数未计算，均为 null 不是 0。
  observations_in_range: number | null;
  observations_common: number | null;
  dropped_by_intersection: number | null;
  target_weight: number;
  start_weight: number | null;
  end_weight: number | null;
  end_value: number | null;
  contribution: number | null;
  standalone_total_return: number | null;
}

export interface PortfolioLabMetrics extends Required<ComparisonMetrics> {
  start_value: number;
  end_value: number;
  start_balance: number;
  end_balance: number;
}

export interface PortfolioLabCorrelation {
  codes: string[];
  matrix: (number | null)[][];
  sample_counts: number[][];
}

export interface PortfolioLabResult extends Omit<ComparisonResult, "funds" | "common_observations"> {
  rebalance: PortfolioLabRebalance;
  rebalance_dates: string[];
  hypothetical_amount: number;
  funds: PortfolioLabFund[];
  metrics: PortfolioLabMetrics | null;
  drawdown_episodes: DrawdownEpisode[];
  common_observations: number | null;
  yearly: {
    year: number;
    return: number | null;
    base_date: string | null;
    start_date: string;
    end_date: string;
    partial: boolean;
  }[];
  series: { date: string; value: number; normalized: number }[];
  weight_snapshots: { date: string; weights: Record<string, number> }[];
  correlation: PortfolioLabCorrelation | null;
}

function validCorrelation(c: PortfolioLabCorrelation, expected: string[]): boolean {
  const { codes, matrix, sample_counts: counts } = c;
  return Array.isArray(codes) && codes.length === expected.length &&
    new Set(codes).size === codes.length && expected.every((code) => codes.includes(code)) &&
    Array.isArray(matrix) && matrix.length === codes.length &&
    Array.isArray(counts) && counts.length === codes.length &&
    codes.every((code, i) =>
      typeof code === "string" &&
      Array.isArray(matrix[i]) && matrix[i].length === codes.length &&
      Array.isArray(counts[i]) && counts[i].length === codes.length &&
      counts[i].every((v) => Number.isInteger(v) && v >= 0) &&
      matrix[i].every((v, j) => {
        if (v === null) return true;
        // 系数须在 [-1,1]、矩阵对称、对角线为 1，且样本数至少 3 才可能算出。
        return Number.isFinite(v) && v >= -1 && v <= 1 && counts[i][j] >= 3 &&
          matrix[j][i] !== null && Math.abs(matrix[j][i]! - v) <= 1e-6 &&
          (i !== j || v === 1);
      })
    );
}

function validLabResult(r: PortfolioLabResult, payload: PortfolioLabPayload): boolean {
  const text = (v: unknown) => typeof v === "string";
  const textOrNull = (v: unknown) => v === null || text(v);
  const numberOrNull = (v: unknown) => v === null || Number.isFinite(v);
  const countOrNull = (v: unknown) => v === null || (Number.isInteger(v) && (v as number) >= 0);
  if (!r || !Array.isArray(r.funds) || r.funds.length !== payload.items.length ||
      !r.funds.every((f) => f && text(f.code) &&
        (f.status === "available" || f.status === "unavailable") &&
        [f.name, f.unavailable_reason, f.nav_status, f.data_start, f.data_end].every(textOrNull) &&
        countOrNull(f.observations_total) && Number.isFinite(f.target_weight) &&
        [f.observations_in_range, f.observations_common, f.dropped_by_intersection].every(countOrNull)) ||
      !payload.items.every(({ code, weight }) =>
        r.funds.some((f) => f.code === code && f.target_weight === weight)) ||
      r.hypothetical_amount !== payload.hypothetical_amount ||
      !Array.isArray(r.definitions) || !r.definitions.every(text) ||
      !Array.isArray(r.rebalance_dates) || !r.rebalance_dates.every(text) ||
      !Array.isArray(r.drawdown_episodes) || !Array.isArray(r.yearly) ||
      !Array.isArray(r.weight_snapshots) || !Array.isArray(r.series) ||
      !text(r.requested_end_date) || !textOrNull(r.requested_start_date) ||
      !textOrNull(r.common_start_date) || !textOrNull(r.common_end_date) ||
      !countOrNull(r.common_observations) || !Number.isFinite(r.min_common_observations) ||
      !Number.isFinite(r.hypothetical_amount) || !text(r.generated_at) ||
      r.requested_range !== payload.range || r.rebalance !== payload.rebalance) return false;

  if (r.status === "not_comparable") {
    return typeof r.reason === "string" && r.metrics === null && !r.series.length &&
      r.correlation === null && !r.yearly.length && !r.drawdown_episodes.length &&
      !r.rebalance_dates.length;
  }
  const m = r.metrics;
  return r.status === "ok" && !!m && r.correlation !== null &&
    Number.isInteger(r.common_observations) &&
    Math.abs(m.start_value - payload.hypothetical_amount) <= 0.005 + 1e-9 &&
    r.funds.every((f) => f.status === "available" && f.unavailable_reason === null &&
      f.observations_common !== null && f.dropped_by_intersection !== null &&
      f.start_weight === f.target_weight) &&
    [m.start_value, m.end_value, m.start_balance, m.end_balance, m.total_return,
      m.max_drawdown, m.volatility_sample_count].every(Number.isFinite) &&
    textOrNull(m.max_drawdown_peak_date) && textOrNull(m.max_drawdown_trough_date) &&
    numberOrNull(m.annualized_return) && numberOrNull(m.annualized_volatility) &&
    r.funds.every((f) => [f.start_weight, f.end_weight, f.end_value, f.contribution].every(Number.isFinite) &&
      numberOrNull(f.standalone_total_return)) &&
    r.series.length > 0 && r.series.every((p) => p && text(p.date) &&
      Number.isFinite(p.value) && Number.isFinite(p.normalized)) &&
    r.weight_snapshots.every((p) => p && text(p.date) && p.weights &&
      typeof p.weights === "object" && !Array.isArray(p.weights) && Object.values(p.weights).every(Number.isFinite)) &&
    r.yearly.every((y) => y && Number.isInteger(y.year) && numberOrNull(y.return) &&
      textOrNull(y.base_date) && text(y.start_date) && text(y.end_date) && typeof y.partial === "boolean") &&
    r.drawdown_episodes.every((e) => e && text(e.peak_date) && text(e.trough_date) &&
      textOrNull(e.recovery_date) && [e.max_drawdown, e.decline_days, e.underwater_days].every(Number.isFinite) &&
      typeof e.recovered === "boolean" && numberOrNull(e.recovery_days)) &&
    (r.correlation === null || (!!r.correlation && validCorrelation(r.correlation, payload.items.map((i) => i.code))));
}

export async function simulatePortfolioLab(payload: PortfolioLabPayload): Promise<PortfolioLabResult> {
  const result = await fetchJson<PortfolioLabResult>(
    "/api/portfolio-lab/simulate",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    DETAIL_TIMEOUT_MS
  );
  if (!validLabResult(result, payload)) throw new Error("组合模拟接口返回结构异常");
  return result;
}

// ── 数据源状态总览（GET /api/data-status）──
// null 表示该信息未被登记/无法汇总，如实展示「未登记/未知」，不推算补齐。

export interface DataStatusModule {
  module: string;
  label: string;
  status: "available" | "stale" | "unavailable";
  is_snapshot: boolean;
  item_count: number | null;
  last_success_at: string | null;
  latest_observation_date: string | null;
  cache_expires_at: string | null;
  source: string | null;
  note: string | null;
}

export interface DataStatusResult {
  generated_at: string;
  modules: DataStatusModule[];
  snapshot_store: { configured: boolean; note: string };
  definitions: string[];
}

export async function getDataStatus(): Promise<DataStatusResult> {
  const result = await fetchJson<DataStatusResult>(
    "/api/data-status",
    undefined,
    DETAIL_TIMEOUT_MS
  );
  if (!result || !Array.isArray(result.modules)) {
    throw new Error("数据状态接口返回结构异常");
  }
  return result;
}

// ── 真实持仓 API ──

export async function getRealPortfolio(): Promise<RealPortfolioSummary> {
  return fetchJson<RealPortfolioSummary>("/api/portfolio", undefined, DETAIL_TIMEOUT_MS);
}

export async function getPortfolioHistory(
  period: PortfolioHistoryPeriod = "1M"
): Promise<PortfolioHistoryPoint[]> {
  const res = await fetchJson<{ points: PortfolioHistoryPoint[] }>(
    `/api/portfolio/history?period=${period}`
  );
  return res.points ?? [];
}

export async function getPortfolioAttribution(): Promise<AttributionResult> {
  return fetchJson<AttributionResult>("/api/portfolio/attribution");
}

export async function getPortfolioInsights(
  period: PortfolioHistoryPeriod = "1M"
): Promise<PortfolioInsights> {
  return fetchJson<PortfolioInsights>(
    `/api/portfolio/insights?period=${period}`,
    undefined,
    MARKET_TIMEOUT_MS
  );
}

// ── 自动定投 ──
export interface DripCreateInput {
  fund_code: string;
  fund_name: string;
  fund_type?: string;
  amount: number;
  frequency: "daily" | "weekly" | "monthly";
  start_date: string;
  end_date: string;
  day_of_week?: number;
  fee?: number;
  notes?: string;
}

export interface DripResult {
  created: number;
  items: HoldingItem[];
  skipped: { date: string; reason: string }[];
}

export async function autoDrip(data: DripCreateInput): Promise<DripResult> {
  return fetchJson<DripResult>("/api/portfolio/auto-drip", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export interface DailyReviewSegment {
  type: string;
  text: string;
}

export interface DailyReview {
  /** 兼容旧接口：复盘生成日期，不是净值日期 */
  date: string;
  generated_date?: string;
  nav_date?: string | null;
  nav_dates?: string[];
  provider: "llm" | "rules";
  segments: DailyReviewSegment[];
  summary: string;
}

export async function getDailyReview(): Promise<DailyReview> {
  return fetchJson<DailyReview>("/api/review/daily");
}

export async function createHolding(data: HoldingCreate): Promise<HoldingItem> {
  return fetchJson<HoldingItem>("/api/portfolio/holdings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function sellHolding(id: number, data: { sell_date: string; sell_amount: number | null; sell_nav: number }): Promise<HoldingItem> {
  return fetchJson<HoldingItem>(`/api/portfolio/holdings/${id}/sell`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function deleteHolding(id: number): Promise<void> {
  await fetchJson<void>(`/api/portfolio/holdings/${id}`, { method: "DELETE" });
}

export async function updateHolding(id: number, data: HoldingCreate): Promise<HoldingItem> {
  return fetchJson<HoldingItem>(`/api/portfolio/holdings/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function getAllHoldings(): Promise<HoldingItem[]> {
  return fetchJson<HoldingItem[]>("/api/portfolio/holdings?include_sold=true");
}

export async function getHoldStructure(): Promise<HoldStructure> {
  return fetchJson<HoldStructure>(
    "/api/analysis/hold-structure",
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

export async function getReturnRanking(code: string): Promise<ReturnRanking> {
  return fetchJson<ReturnRanking>(
    `/api/analysis/ranking/${encodeURIComponent(code.trim().toUpperCase())}`,
    undefined,
    DETAIL_TIMEOUT_MS
  );
}

// 每个请求流独立维护序号，仅允许最新发起的请求写回结果。
export function createLatestRequestGuard(): {
  next(): number;
  isLatest(token: number): boolean;
} {
  let latest = 0;
  return {
    next() {
      return ++latest;
    },
    isLatest(token: number) {
      return token > 0 && token === latest;
    },
  };
}

export function parsePositiveNumber(raw: string): number | null {
  if (!raw.trim()) return null;
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : null;
}

// 交易日期使用本机日历，避免 UTC 日期在午夜前后相差一天。
export function localTradeDate(date = new Date()): string {
  const year = String(date.getFullYear()).padStart(4, "0");
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function validateTradeDate(raw: string, label: string, today = localTradeDate()): string | null {
  if (!raw) return `请选择${label}`;
  const invalid = `${label}必须为有效日期（yyyy-mm-dd）`;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return invalid;
  const [year, month, day] = raw.split("-").map(Number);
  const date = new Date(0);
  date.setFullYear(year, month - 1, day);
  if (year === 0 || localTradeDate(date) !== raw) return invalid;
  return raw > today ? `${label}不能晚于今天` : null;
}

type TradeValidation<T> = { error: string } | { value: T };

export function validateHoldingEditForm(
  input: { buyDate: string; buyAmount: string; buyNav: string; shares: string; fee: string },
  today = localTradeDate(),
): TradeValidation<{
  buy_date: string;
  buy_amount: number;
  buy_nav: number;
  shares: number;
  fee: number;
}> {
  const error = validateTradeDate(input.buyDate, "买入日期", today);
  if (error) return { error };
  const buyAmount = parsePositiveNumber(input.buyAmount);
  if (buyAmount == null) return { error: "买入金额必须大于 0" };
  const buyNav = parsePositiveNumber(input.buyNav);
  if (buyNav == null) return { error: "买入净值必须大于 0" };
  const shares = parsePositiveNumber(input.shares);
  if (shares == null) return { error: "买入份额必须大于 0" };
  const fee = input.fee.trim() === "" ? 0 : Number(input.fee);
  if (!Number.isFinite(fee) || fee < 0) return { error: "手续费必须为非负数" };
  return { value: { buy_date: input.buyDate, buy_amount: buyAmount, buy_nav: buyNav, shares, fee } };
}

export function validateSellForm(
  input: {
    sellDate: string;
    sellNav: string;
    useManualAmount: boolean;
    sellAmount: string;
    buyDate: string;
  },
  today = localTradeDate(),
): TradeValidation<{ sell_date: string; sell_nav: number; sell_amount: number | null }> {
  const error = validateTradeDate(input.sellDate, "卖出日期", today)
    ?? validateTradeDate(input.buyDate, "买入日期", today);
  if (error) return { error };
  if (input.sellDate < input.buyDate) return { error: "卖出日期不能早于买入日期" };
  const sellNav = parsePositiveNumber(input.sellNav);
  if (sellNav == null) return { error: "卖出净值必须大于 0" };
  const sellAmount = input.useManualAmount ? parsePositiveNumber(input.sellAmount) : null;
  if (input.useManualAmount && sellAmount == null) return { error: "卖出金额必须大于 0" };
  return { value: { sell_date: input.sellDate, sell_nav: sellNav, sell_amount: sellAmount } };
}

// ---------------------------------------------------------------------------
// Formatting helpers (presentational but commonly used alongside service data)
// ---------------------------------------------------------------------------

// 成本或卖出金额缺失时不能补零，否则会把卖出金额或全部成本误算为盈亏。
export function realizedProfit(
  cost: number | null | undefined,
  sellAmount: number | null | undefined,
): { profit: number; profitPct: number | null } | null {
  if (cost == null || sellAmount == null || !Number.isFinite(cost) || !Number.isFinite(sellAmount)) {
    return null;
  }
  const profit = sellAmount - cost;
  return { profit, profitPct: cost > 0 ? (profit / cost) * 100 : null };
}

// 缺失金额不能补零，部分和不能当作完整总额。
export function sumNullable(values: readonly (number | null | undefined)[]): number | null {
  let sum = 0;
  for (const value of values) {
    if (value == null || !Number.isFinite(value)) return null;
    sum += value;
  }
  return sum;
}

/**
 * 把"小数比率"格式化为百分比：0.9802 → "+98.02%"。
 * 只用于 ratio 语义字段（oneYearReturn / volatility / maxDrawdown / alpha / drawdown）。
 */
export function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${(value * 100).toFixed(digits)}%`;
}

/**
 * 把"百分数"字段格式化为百分比：98.02 → "+98.02%"。
 *
 * 后端所有 `*_pct` 字段（total_profit_pct / change_pct / today_return_pct /
 * change_pct / profit_pct）本身就是百分数，必须用这个函数格式化。
 * 不要再对它们写 `* 0.01` 或 `* 100` 之类的换算 —— 单位不一致正是
 * "首页累计收益率放大 100 倍" 的根因。
 */
export function formatPercentValue(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

export function formatRatio(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return value.toFixed(digits);
}

export function formatCurrency(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `¥${value.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export function formatAsset(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const v = value;
  if (v >= 100000000) return `${(v / 100000000).toFixed(2)}亿`;
  if (v >= 10000) return `${(v / 10000).toFixed(2)}万`;
  return v.toFixed(2);
}

// ---------------------------------------------------------------------------
// 历史频率（条目 11 历史频率版原型）：只呈现滚动历史频率，不建模型、
// 不对未来做任何判断。接口与类型由 backend/services/history_frequency.py
// 定义，后端测试守住其完整性。
// ---------------------------------------------------------------------------

export interface FrequencyStat {
  freq: number | null;
  count: number;
  n: number;
}

export interface HistoryFrequencyYearRow {
  year: number;
  n: number;
  positive_12m: FrequencyStat;
  drawdown_gt_10pct: FrequencyStat;
  evidence: "足" | "不足";
}

export interface PaybackStats {
  origins: number;
  events: number;
  recovered: number;
  unrecovered: number;
  unrecovered_share: number | null;
  median_days: number | null;
  p75_days: number | null;
  p90_days: number | null;
  evidence: "足" | "不足";
}

export interface HistoryFrequencyReport {
  code: string;
  name: string;
  status: "ok" | "refused";
  refusal_reason: string | null;
  evidence: "足" | "不足";
  evidence_reason: string | null;
  data_start: string | null;
  data_end: string | null;
  dropped_rows: number;
  origins_6m: number;
  origins_12m: number;
  non_overlapping_blocks_12m: number;
  positive_6m: FrequencyStat | null;
  positive_12m: FrequencyStat | null;
  drawdown_exceed_12m: Record<string, FrequencyStat>;
  payback_5pct: PaybackStats | null;
  yearly: HistoryFrequencyYearRow[];
  disclosures: string[];
}

export async function getHistoryFrequencyReport(code: string): Promise<HistoryFrequencyReport> {
  // 全程历史净值冷拉取 + 全量滚动统计可能较慢，给足超时，不用默认 30 秒。
  return fetchJson<HistoryFrequencyReport>(
    `/api/history-frequency/${encodeURIComponent(code.trim().toUpperCase())}`,
    undefined,
    120000
  );
}

/** 白话结论句：只复述报告里的频率数字，不加任何对未来的判断。
 *  先用人话说清“起点＝过去某一天买入”，再给数字；
 *  12 个月赚钱与跌超 10% 若数的是同一批起点（n 相同），明说“同一批”，
 *  免得读者把两个比例当成两批人。 */
export function plainHistoryFrequencySummary(report: HistoryFrequencyReport): string {
  if (report.status === "refused") {
    return report.refusal_reason ?? "历史不足，拒绝出结论";
  }
  const p12 = report.positive_12m;
  const dd10 = report.drawdown_exceed_12m["10"];
  const payback = report.payback_5pct;
  const parts: string[] = [
    "本页把过去每一个交易日都当成一次“就在那天买入”来数，这样的买入日叫一个起点",
  ];
  const sameBatch = p12?.freq != null && dd10?.freq != null && p12.n === dd10.n;
  if (p12 && p12.freq != null && dd10 && dd10.freq != null && sameBatch) {
    parts.push(
      `在能看满 12 个月的 ${p12.n} 个起点里，拿满一年后赚钱的占 ${(p12.freq * 100).toFixed(1)}%` +
        `（${p12.count}/${p12.n} 个起点）；还是同一批起点，一年内跌超 10% 的占 ${(dd10.freq * 100).toFixed(1)}%` +
        `（${dd10.count}/${dd10.n} 个起点），两个比例数的是同一批买入日`
    );
  } else {
    if (p12 && p12.freq != null) {
      parts.push(
        `持有 12 个月后赚钱的起点占 ${(p12.freq * 100).toFixed(1)}%（${p12.count}/${p12.n} 个起点）`
      );
    }
    if (dd10 && dd10.freq != null) {
      parts.push(
        `一年内跌超 10% 的起点占 ${(dd10.freq * 100).toFixed(1)}%（${dd10.count}/${dd10.n} 个起点）`
      );
    }
  }
  if (payback && payback.events > 0 && payback.unrecovered_share != null) {
    parts.push(
      `再看跌下去的情况：跌破 5% 的起点里，有 ${(payback.unrecovered_share * 100).toFixed(1)}% 在两年内没回本`
    );
  }
  let text = parts.length > 1 ? `${parts.join("。")}。` : "历史起点太少，算不出频率。";
  if (report.evidence === "不足") {
    text += "但起点数不足，只能写证据不足，不能据此下结论。";
  }
  return text;
}

// 盈亏方向：正数红、负数绿、真实零值中性（持平不冒充上涨）。
export function profitToneClass(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value === 0) return "";
  return value > 0 ? "text-positive" : "text-negative";
}

// 中国基金业务日期按 Asia/Shanghai 计算，避免 UTC 日期在凌晨早一天。
export function todayInShanghai(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

// CSV 单元格转义：引号包裹 + 公式注入防护（基金名等文本以 =+-@ 开头时
// Excel 会当公式执行，前置单引号使其按文本处理；纯数字/百分比不改）。
export function escapeCsvCell(value: string): string {
  const dangerous =
    // 制表符/回车/换行开头本身即危险前缀（表格软件可能据此
    // 重新分列/解析公式），不能只当前导空白处理；数字豁免用
    // 严格格式，+1%%、-1.2.3 这类非规范数字不豁免。
    /^[\t\r\n]/.test(value) ||
    (/^\s*[=+\-@|%]/.test(value) &&
      !/^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?%?$/.test(value.trim()));
  const text = dangerous ? `'${value}` : value;
  return `"${text.replace(/"/g, '""')}"`;
}
