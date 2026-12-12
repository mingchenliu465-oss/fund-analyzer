import type {
  ComparisonFund,
  ComparisonRange,
  ComparisonResult,
} from "@/services/fund";

/** 工作台纯逻辑：URL 参数、格式化、状态文案、曲线合并。全部可单测。 */

export const RANGE_OPTIONS: { value: ComparisonRange; label: string }[] = [
  { value: "1M", label: "1个月" },
  { value: "3M", label: "3个月" },
  { value: "6M", label: "6个月" },
  { value: "1Y", label: "1年" },
  { value: "3Y", label: "3年" },
  { value: "5Y", label: "5年" },
  { value: "ALL", label: "全部" },
];

export const DEFAULT_CODES = ["110022", "161725"];
export const DEFAULT_RANGE: ComparisonRange = "3Y";
export const MIN_FUNDS = 2;
export const MAX_FUNDS = 4;

/** 基金代码与后端校验一致：恰好 6 位数字；存在与否由后端判定。 */
export function normalizeCode(raw: string): string | null {
  const code = raw.trim();
  return /^\d{6}$/.test(code) ? code : null;
}

export interface WorkbenchParams {
  codes: string[];
  range: ComparisonRange;
}

/**
 * 解析 ?funds=110022,161725&range=3Y。
 * 非法代码剔除、去重、截断到 4 只；无有效代码时回退默认两只；
 * 非法 range 回退 3Y。链接里只有基金代码与区间，不含私人数据。
 */
export function parseWorkbenchParams(search: string): WorkbenchParams {
  const params = new URLSearchParams(
    search.startsWith("?") ? search.slice(1) : search
  );
  const seen = new Set<string>();
  const codes: string[] = [];
  for (const part of (params.get("funds") ?? "").split(",")) {
    const code = normalizeCode(part);
    if (code && !seen.has(code)) {
      seen.add(code);
      codes.push(code);
    }
    if (codes.length >= MAX_FUNDS) break;
  }
  const rawRange = (params.get("range") ?? "").toUpperCase();
  // funds 参数存在但为空 = 用户主动清空，如实还原空选择；完全无参数才用默认。
  const fundsPresent = params.has("funds");
  const range = RANGE_OPTIONS.some((o) => o.value === rawRange)
    ? (rawRange as ComparisonRange)
    : DEFAULT_RANGE;
  return { codes: codes.length || fundsPresent ? codes : [...DEFAULT_CODES], range };
}

export function buildWorkbenchSearch(codes: string[], range: ComparisonRange): string {
  const params = new URLSearchParams({ funds: codes.join(","), range });
  return `?${params.toString()}`;
}

export function rangeLabel(range: ComparisonRange): string {
  return RANGE_OPTIONS.find((o) => o.value === range)?.label ?? range;
}

/** 小数比率 → 百分比；null/非有限 → 「不可用」，绝不补零。 */
export function formatMetricPercent(
  value: number | null | undefined,
  digits = 2
): string {
  if (value == null || !Number.isFinite(value)) return "不可用";
  const sign = value > 0 ? "+" : "";
  return `${sign}${(value * 100).toFixed(digits)}%`;
}

/** 涨跌配色语义：红涨绿跌；0 与缺失为中性。 */
export function metricTone(
  value: number | null | undefined
): "up" | "down" | "flat" {
  if (value == null || !Number.isFinite(value) || value === 0) return "flat";
  return value > 0 ? "up" : "down";
}

const NAV_STATUS_LABELS: Record<string, string> = {
  fresh: "净值较新",
  stale: "净值偏旧",
  inactive: "长期无新净值",
  unavailable: "无可靠净值",
  unknown: "新鲜度未知",
};

export function navStatusLabel(status: string | null | undefined): string {
  if (!status) return "未登记";
  return NAV_STATUS_LABELS[status] ?? `未知状态（${status}）`;
}

export function fundStatusLabel(fund: Pick<ComparisonFund, "status">): string {
  return fund.status === "available" ? "可参与比较" : "不可用";
}

/**
 * 哪只基金限制了共同区间：按各基金在请求区间内的实际首末观测
 * （in_range_start/end）归因，不能用完整历史起止——历史长但区间
 * 内首条观测晚的基金才是真正截短者。旧接口无该字段时退回
 * data_start/data_end。并列全部标出；只有一只可用时不标注。
 */
export function limitingFundNotes(
  result: ComparisonResult
): Map<string, string[]> {
  const notes = new Map<string, string[]>();
  const startOf = (f: (typeof result.funds)[number]) =>
    f.in_range_start ?? f.data_start;
  const endOf = (f: (typeof result.funds)[number]) =>
    f.in_range_end ?? f.data_end;
  const available = result.funds.filter(
    (f) => f.status === "available" && startOf(f) && endOf(f)
  );
  if (available.length < 2) return notes;
  const latestStart = available.reduce(
    (max, f) => (startOf(f)! > max ? startOf(f)! : max),
    startOf(available[0])!
  );
  const earliestEnd = available.reduce(
    (min, f) => (endOf(f)! < min ? endOf(f)! : min),
    endOf(available[0])!
  );
  const allSameStart = available.every((f) => startOf(f) === latestStart);
  const allSameEnd = available.every((f) => endOf(f) === earliestEnd);
  const startBinds =
    !allSameStart &&
    (result.requested_start_date == null ||
      latestStart > result.requested_start_date);
  const endBinds = !allSameEnd && earliestEnd < result.requested_end_date;
  for (const fund of available) {
    const list: string[] = [];
    if (startBinds && startOf(fund) === latestStart) {
      list.push("区间内首条观测最晚，共同区间起点受它限制");
    }
    if (endBinds && endOf(fund) === earliestEnd) {
      list.push("区间内末条观测最早，共同区间终点受它限制");
    }
    if (list.length) notes.set(fund.code, list);
  }
  return notes;
}

/** 生成时间按北京时间展示并标明时区；解析失败如实回退原文。 */
export function formatGeneratedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const text = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
  return `${text}（北京时间）`;
}

export interface ChartRow {
  date: string;
  [code: string]: string | number | null;
}

/** 把各基金 series 按日期合并成 recharts 行；缺失日期留 null，不插值补造。 */
export function buildChartRows(result: ComparisonResult): ChartRow[] {
  const byDate = new Map<string, ChartRow>();
  for (const fund of result.funds) {
    for (const point of fund.series) {
      let row = byDate.get(point.date);
      if (!row) {
        row = { date: point.date };
        byDate.set(point.date, row);
      }
      row[fund.code] = point.value;
    }
  }
  return [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date));
}

/** 请求区间文案：ALL 时后端 requested_start_date 为 null，如实说不限起点。 */
export function requestedIntervalLabel(result: ComparisonResult): string {
  const start = result.requested_start_date ?? "不限（全部历史）";
  return `${start} — ${result.requested_end_date}`;
}

export function commonIntervalLabel(result: ComparisonResult): string {
  if (!result.common_start_date || !result.common_end_date) {
    return "无共同观测日";
  }
  return `${result.common_start_date} — ${result.common_end_date}`;
}
