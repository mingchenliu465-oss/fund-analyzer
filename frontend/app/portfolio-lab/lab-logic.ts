import {
  escapeCsvCell,
  todayInShanghai,
  type ComparisonRange,
  type PortfolioLabPayload,
  type PortfolioLabRebalance,
  type PortfolioLabResult,
} from "@/services/fund";
import { escapeMarkdownText } from "../workbench/report-logic";
import {
  DEFAULT_RANGE, RANGE_OPTIONS, formatGeneratedAt, formatMetricPercent, navStatusLabel, rangeLabel,
} from "../workbench/workbench-logic";

export const MAX_FUNDS = 6;
export const REBALANCE = {
  none: "不调仓，自然漂移",
  monthly: "每月",
  quarterly: "每季",
  yearly: "每年",
} satisfies Record<PortfolioLabRebalance, string>;

export const DISCLAIMER = "基于假设权重与假设金额的历史情景模拟，不涉及真实持仓，不构成买卖建议，不预测未来。";

// 编辑器和链接使用百分数，只有构建请求时才转为小数。
export interface LabDraft {
  items: { code: string; percent: string }[];
  range: ComparisonRange;
  rebalance: PortfolioLabRebalance;
  amount: string;
}

function isRange(value: unknown): value is ComparisonRange {
  return RANGE_OPTIONS.some((o) => o.value === value);
}

function isRebalance(value: unknown): value is PortfolioLabRebalance {
  return typeof value === "string" && Object.hasOwn(REBALANCE, value);
}

// 数字字段限长：防超长粘贴拖慢校验、撑爆分享链接。金额/权重正常输入远短于此。
const MAX_DECIMAL_LENGTH = 24;

// 十进制文本转定点整数，避免浮点舍入把越界值判成边界内（如 99.8999999999999%）。
function decimalScaled(value: string, allowExponent = false): { units: bigint; scale: number } | null {
  if (typeof value !== "string" || value.length > MAX_DECIMAL_LENGTH ||
      !(allowExponent ? /^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/ : /^(?:\d+(?:\.\d*)?|\.\d+)$/).test(value)) return null;
  const [mantissa, exponentText] = value.split("e");
  const [integer, fraction = ""] = mantissa.split(".");
  const exponent = exponentText ? Number(exponentText) : 0;
  const units = BigInt((integer || "0") + fraction);
  const scale = fraction.length - exponent;
  return scale >= 0 ? { units, scale } : { units: units * BigInt(10) ** BigInt(-scale), scale: 0 };
}

function formatScaled(units: bigint, scale: number): string {
  const sign = units < BigInt(0) ? "-" : "";
  const digits = (units < BigInt(0) ? -units : units).toString().padStart(scale + 1, "0");
  return scale ? `${sign}${digits.slice(0, -scale)}.${digits.slice(-scale)}` : `${sign}${digits}`;
}

function positiveDecimal(value: string) {
  const parsed = decimalScaled(value);
  return !!parsed && parsed.units > BigInt(0);
}

export function validAmount(value: string) {
  const parsed = decimalScaled(value);
  if (!parsed) return false;
  const unit = BigInt(10) ** BigInt(parsed.scale);
  // 0.01 至 10 亿元，全部在十进制文本上比较，1000000000.00000001 不会被浮点吞掉。
  return parsed.units * BigInt(100) >= unit && parsed.units <= BigInt(1000000000) * unit;
}

// 在十进制文本上移位后只转一次数值，避免 39.9 / 100 低于 0.399。
function percentToWeight(percent: string) {
  return Number(`${percent}e-2`);
}

function validItem(item: LabDraft["items"][number]) {
  return !!item && typeof item.code === "string" && /^\d{6}$/.test(item.code) &&
    positiveDecimal(item.percent) && percentToWeight(item.percent) > 0;
}

export function validateWeights(items: LabDraft["items"]) {
  const parts = items.map((item) => decimalScaled(item.percent)).filter((part) => part && part.units > BigInt(0));
  const scale = Math.max(0, ...parts.map((part) => part!.scale));
  const unit = BigInt(10) ** BigInt(scale);
  const totalUnits = parts.reduce((sum, part) => sum + part!.units * BigInt(10) ** BigInt(scale - part!.scale), BigInt(0));
  const differenceUnits = totalUnits - BigInt(100) * unit;
  const total = Number(formatScaled(totalUnits, scale));
  const difference = Number(formatScaled(differenceUnits, scale));
  // 容差判定与展示同源十进制精确值：99.9/100.1 边界内放行，越界一分不放行。
  let withinTolerance = (differenceUnits < BigInt(0) ? -differenceUnits : differenceUnits) * BigInt(10) <= unit;
  if (withinTolerance && items.every(validItem)) {
    // 提交的是 float，后端按 Decimal(str(weight)) 校验；文本精确在边界内、
    // float 转换后越界的输入在这里先拦下，避免前端放行后端 422。
    const weights = items.map((item) => decimalScaled(String(percentToWeight(item.percent)), true)!);
    const wScale = Math.max(0, ...weights.map((w) => w.scale));
    const wUnit = BigInt(10) ** BigInt(wScale);
    const wTotal = weights.reduce((sum, w) => sum + w.units * BigInt(10) ** BigInt(wScale - w.scale), BigInt(0));
    const wDiff = wTotal - wUnit;
    withinTolerance = (wDiff < BigInt(0) ? -wDiff : wDiff) * BigInt(1000) <= wUnit;
  }
  let error = "";
  if (items.length < 2 || items.length > MAX_FUNDS) error = "请选择 2–6 只基金";
  else if (!items.every(validItem)) error = "基金代码须为 6 位数字，每只基金权重须大于 0";
  else if (new Set(items.map((item) => item.code)).size !== items.length) error = "基金代码不能重复";
  else if (!withinTolerance) error = "权重合计须在 100% ± 0.1 个百分点内";
  return { total, difference, error };
}

export function buildPayload(draft: LabDraft): PortfolioLabPayload | null {
  if (validateWeights(draft.items).error || !validAmount(draft.amount) ||
      !isRange(draft.range) || !isRebalance(draft.rebalance)) return null;
  return {
    items: draft.items.map(({ code, percent }) => ({ code, weight: percentToWeight(percent) })),
    range: draft.range,
    rebalance: draft.rebalance,
    hypothetical_amount: Number(draft.amount),
  };
}

export function equalWeights(items: LabDraft["items"]) {
  // 万分之一个百分点为单位均分，余数逐只分配，合计 100%。
  const units = 1_000_000;
  return items.map(({ code }, i) => ({
    code,
    percent: String((Math.floor(units / items.length) + Number(i < units % items.length)) / 10_000),
  }));
}

export function buildLabSearch({ items, range, rebalance, amount }: LabDraft): string {
  const pairs = items.map(({ code, percent }) => `${code}:${percent}`).join(",");
  return `?items=${pairs}&range=${range}&rebalance=${rebalance}&amount=${amount}`;
}

export function parseLabParams(search: string) {
  if (search.length > 4096) {
    return {
      draft: { items: [], range: DEFAULT_RANGE, rebalance: "none", amount: "100000" } as LabDraft,
      warnings: ["分享链接过长，已忽略全部参数"],
      autoRun: false,
    };
  }
  const params = new URLSearchParams(search);
  const warnings: string[] = [];
  const items: LabDraft["items"] = [];
  const range = params.get("range") ?? DEFAULT_RANGE;
  const rebalance = params.get("rebalance") ?? "none";
  const amount = params.get("amount") ?? "100000";
  if (!isRange(range)) warnings.push("区间无效，已使用近 3 年");
  if (!isRebalance(rebalance)) warnings.push("再平衡方式无效，已使用自然漂移");
  if (!validAmount(amount)) warnings.push("金额无效，已使用 100000 元");
  if (["items", "range", "rebalance", "amount"].some((key) => params.getAll(key).length > 1)) {
    warnings.push("重复参数仅保留第一项");
  }
  if (params.has("items")) {
    const parts = params.get("items")!.split(",");
    for (const part of parts) {
      const [code, percent, extra] = part.split(":");
      if (items.length === MAX_FUNDS) break;
      if (extra === undefined && validItem({ code, percent }) && !items.some((i) => i.code === code)) {
        items.push({ code, percent });
      }
    }
    if (items.length !== parts.length) warnings.push("已忽略无效、重复或超过 6 只的基金项");
    const { error } = validateWeights(items);
    if (error) warnings.push(error);
  }
  const draft: LabDraft = {
    items,
    range: isRange(range) ? range : DEFAULT_RANGE,
    rebalance: isRebalance(rebalance) ? rebalance : "none",
    amount: validAmount(amount) ? amount : "100000",
  };
  return { draft, warnings, autoRun: items.length > 0 && !warnings.length };
}

export interface LabScenario extends LabDraft {
  name: string;
}

// 只持久化白名单内的输入。损坏的情景整条跳过，避免删掉单只基金后改变原情景。
function scenarioFields({ name, items, range, rebalance, amount }: LabScenario): LabScenario {
  return { name: name.trim(), items: items.map(({ code, percent }) => ({ code, percent })), range, rebalance, amount };
}

export function serializeScenarios(scenarios: LabScenario[]): string {
  return JSON.stringify(scenarios.map(scenarioFields));
}

// 旧版本保存、现行规则下无法解析的记录：写入新情景时原样保留，不静默永久删除。
export function preservedScenarioRecords(raw: string | null): unknown[] {
  if (raw === null) return [];
  try {
    const records = JSON.parse(raw);
    if (!Array.isArray(records)) return [];
    const seen = new Set<string>();
    return records.filter((record) => {
      const parsed = parseScenarios(JSON.stringify([record])).scenarios;
      if (!parsed.length) return true;
      if (seen.has(parsed[0].name)) return true;
      seen.add(parsed[0].name);
      return false;
    });
  } catch {
    return [];
  }
}

export function serializeScenariosPreserving(scenarios: LabScenario[], raw: string | null): string {
  return JSON.stringify([...scenarios.map(scenarioFields), ...preservedScenarioRecords(raw)]);
}

export function parseScenarios(raw: string | null) {
  const scenarios: LabScenario[] = [];
  if (raw === null) return { scenarios, corrupt: false };
  try {
    const records = JSON.parse(raw);
    if (!Array.isArray(records)) return { scenarios, corrupt: true };
    for (const record of records) {
      if (typeof record?.name !== "string" || !record.name.trim() || record.name.trim().length > 100 ||
          scenarios.some((s) => s.name === record.name.trim()) ||
          !Array.isArray(record.items) || record.items.length > MAX_FUNDS ||
          !record.items.every(validItem) || !buildPayload(record)) continue;
      scenarios.push(scenarioFields(record));
    }
    return { scenarios, corrupt: scenarios.length !== records.length };
  } catch {
    return { scenarios, corrupt: true };
  }
}

const yuan = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const money = (value: number | null) => value == null ? "—" : yuan.format(value);
const percent = (value: number | null) => value == null ? "—" : `${(value * 100).toFixed(2)}%`;
const change = (value: number | null, points = false) => ({
  value,
  text: value == null ? "—" : formatMetricPercent(value).replace("%", points ? "" : "%"),
});

// 任一基金不可用时，后端在求交集前返回，所有行的共同和剔除数都是占位值。
export function hasUnavailableFund(r: PortfolioLabResult) {
  return r.funds.some((f) => f.status === "unavailable");
}

export function labSummary(r: PortfolioLabResult) {
  const skipped = hasUnavailableFund(r);
  const interval = r.common_start_date && r.common_end_date
    ? `${r.common_start_date} 至 ${r.common_end_date}` : "无共同区间";
  const rebalances = r.status !== "ok" ? "未计算" : `${r.rebalance_dates.length} 次`;
  return [
    ["共同区间", skipped ? "未计算" : interval],
    ["共同观测数", skipped || r.common_observations === null ? "未计算" : `${r.common_observations} 个（至少需 ${r.min_common_observations} 个）`],
    [`请求区间（${rangeLabel(r.requested_range)}）`, `${r.requested_start_date ?? "不限起点"} 至 ${r.requested_end_date}`],
    ["再平衡", `${REBALANCE[r.rebalance]} · ${rebalances}`],
  ];
}

export function labMetrics(m: NonNullable<PortfolioLabResult["metrics"]>) {
  return [
    { label: "区间总收益", ...change(m.total_return), note: "按共同区间计算" },
    { label: "年化收益", ...change(m.annualized_return),
      note: m.annualized_return == null ? "当前区间或样本不满足年化计算条件" : "按共同区间折算" },
    { label: "年化波动率", text: percent(m.annualized_volatility), value: null,
      note: `样本数 ${m.volatility_sample_count}${m.annualized_volatility == null ? "，无法计算" : ""}` },
    { label: "最大回撤", ...change(m.max_drawdown),
      note: `峰值日 ${m.max_drawdown_peak_date ?? "—"} · 谷底日 ${m.max_drawdown_trough_date ?? "—"}` },
    { label: "期末假设价值（元）", text: money(m.end_value), value: null,
      note: `期初 ${money(m.start_value)} 元` },
    ...(m.start_balance !== 0 || m.end_balance !== 0 ? [{
      label: "期末不计息余额（元）", text: money(m.end_balance), value: null,
      note: `期初 ${money(m.start_balance)} 元，来自权重合计与 100% 的差额`,
    }] : []),
  ];
}

type Cell = string | number | ReturnType<typeof change>;
export interface LabTable {
  title: string;
  headers: string[];
  rows: Cell[][];
  note?: string;
  empty?: string;
}

const UNRECOVERED = "截至数据结束日尚未恢复";

// 页面和 Markdown 使用相同的行、单位、空值与说明。
export function labTables(r: PortfolioLabResult): LabTable[] {
  const skipped = hasUnavailableFund(r);
  const fundName = (f: PortfolioLabResult["funds"][number]) => f.name ? `${f.name}（${f.code}）` : f.code;
  const coverage: LabTable = {
    title: "数据覆盖",
    headers: ["基金", "观测总数", "区间内", "共同", "被交集剔除", "数据起止", "净值状态", "说明"],
    rows: r.funds.map((f) => [
      fundName(f), f.observations_total ?? "未知", f.observations_in_range ?? "未知",
      skipped ? "未计算" : f.observations_common ?? "未计算",
      skipped ? "未计算" : f.dropped_by_intersection ?? "未计算",
      `${f.data_start ?? "—"} 至 ${f.data_end ?? "—"}`,
      navStatusLabel(f.nav_status), f.unavailable_reason ?? (f.status === "unavailable" ? "不可用" : "—"),
    ]),
    note: "共同观测取各基金在请求区间内真实观测日期的交集。",
  };
  if (r.status !== "ok") return [coverage];
  const c = r.correlation;
  return [
    {
      title: "贡献分解",
      headers: ["基金", "目标权重", "期末权重", "期末价值（元）", "贡献（百分点）", "自身区间收益"],
      rows: r.funds.map((f) => [
        fundName(f), percent(f.target_weight), percent(f.end_weight), money(f.end_value),
        change(f.contribution, true), change(f.standalone_total_return),
      ]),
      note: "各贡献之和等于组合总收益（舍入前）。",
    },
    {
      title: "回撤解剖",
      headers: ["峰值日", "谷底日", "深度", "下跌天数", "恢复天数", "恢复日", "水下天数"],
      rows: r.drawdown_episodes.map((e) => [
        e.peak_date, e.trough_date, change(e.max_drawdown), e.decline_days,
        e.recovered ? e.recovery_days ?? "—" : UNRECOVERED, e.recovery_date ?? "—", e.underwater_days,
      ]),
      empty: "共同区间内未记录到回撤事件。",
    },
    {
      title: "分年度收益",
      headers: ["年份", "收益", "基数日", "起始日", "结束日", "覆盖情况"],
      rows: r.yearly.map((y) => [y.year, change(y.return), y.base_date ?? "—", y.start_date, y.end_date, y.partial ? "非完整年" : "完整年"]),
      empty: "本区间无分年度数据。",
    },
    {
      title: "相关性矩阵",
      headers: ["基金代码", ...c?.codes ?? []],
      rows: c?.codes.map((code, i) => [code, ...c.matrix[i].map((value, j) =>
        `${value == null ? "—" : value.toFixed(3)}（${c.sample_counts[i][j]}）`
      )]) ?? [],
      note: "括号内为每对基金的样本数。— 表示无法计算。历史相关不代表未来对冲。",
      empty: "本区间无可用相关性数据。",
    },
    coverage,
  ];
}

function md(value: Cell) {
  const text = typeof value === "object" ? value.text : String(value);
  return escapeMarkdownText(text.replace(/[\r\n]+/g, " "));
}

export function buildLabReport(r: PortfolioLabResult, exportedAt: Date): string {
  const lines = [
    "# 组合实验室 · 历史情景报告", "", DISCLAIMER, "",
    `- 导出时间 ${formatGeneratedAt(exportedAt.toISOString())}`,
    `- 数据生成时间 ${md(formatGeneratedAt(r.generated_at))}`,
    `- 假设金额 ${money(r.hypothetical_amount)} 元`,
    ...labSummary(r).map(([title, detail]) => `- ${title} ${md(detail)}`),
  ];
  if (r.status === "ok" && r.rebalance_dates.length) lines.push(`- 再平衡日期 ${md(r.rebalance_dates.join("、"))}`);
  if (r.status === "ok" && r.metrics) {
    lines.push("", "## 组合指标", "", ...labMetrics(r.metrics).map((m) =>
      `- ${m.label} ${m.text}（${md(m.note)}）`));
  } else {
    lines.push("", `不可比 · ${md(r.reason ?? "未计算指标")}`);
  }
  for (const table of labTables(r)) {
    lines.push("", `## ${table.title}`, "");
    if (table.rows.length) {
      const row = (cells: Cell[]) => `| ${cells.map(md).join(" | ")} |`;
      lines.push(row(table.headers), row(table.headers.map(() => "---")), ...table.rows.map(row));
    } else lines.push(table.empty ?? "—");
    if (table.note) lines.push("", table.note);
  }
  lines.push("", "## 口径说明", "", ...r.definitions.map((d) => `- ${md(d)}`), "");
  return lines.join("\n");
}

export function buildLabCsv(r: PortfolioLabResult): string {
  const points = (v: number | null) => v == null ? "" : String(Number((v * 100).toPrecision(15)));
  const rows = [
    ["日期", "组合假设价值（元）", "归一化价值"],
    ...r.series.map((p) => [p.date, String(p.value), String(p.normalized)]),
    [],
    ["基金代码", "基金名称", "目标权重（%）", "期末权重（%）", "期末价值（元）", "贡献（百分点）", "自身区间收益（%）"],
    ...r.funds.map((f) => [
      f.code, f.name ?? "", points(f.target_weight), points(f.end_weight), String(f.end_value ?? ""),
      points(f.contribution), points(f.standalone_total_return),
    ]),
  ];
  return rows.map((row) => row.map(escapeCsvCell).join(",")).join("\r\n");
}

export function labFilename(format: "md" | "csv", now: Date) {
  return `组合实验室-${todayInShanghai(now)}.${format}`;
}
