import { formatCurrency } from "@/services/fund";

/**
 * 组合洞察页的展示判定（纯函数，可单测）。
 *
 * 后端契约（portfolio_service.insights）：
 * - data_status: ready | partial | empty | unavailable | sold_only（纯已卖：有历史交易、当前无持有仓位，不是空组合）
 * - 全部持仓净值不可用时 headline.today_return / today_return_pct 为 null
 *   （不是 0），contributions 为空，concentration_level 为「不可用」，
 *   concentration_ratio / hhi / max_holding.weight_pct 仍是占位 0。
 * 前端必须把 null 显示为「不可用」且不着涨跌色，绝不能渲染成 −¥0.00；
 * 也不能因为 contributions 为空就误报「还没有组合数据，去录入持仓」。
 */

export type InsightsDataStatus = "ready" | "partial" | "empty" | "unavailable" | string;

export function isInsightsEmpty(status: InsightsDataStatus): boolean {
  return status === "empty";
}

export function isInsightsUnavailable(status: InsightsDataStatus): boolean {
  return status === "unavailable";
}

/** 集中度是否可判断：不可用状态或后端等级为「不可用」时，HHI/占比都是占位 0，不得展示。 */
export function isConcentrationUnavailable(
  status: InsightsDataStatus,
  concentrationLevel: string,
): boolean {
  return isInsightsUnavailable(status) || concentrationLevel === "不可用";
}

/** 带符号金额；null（未计算）显示「不可用」，不补零、不带负号。 */
export function signedCurrencyOrUnavailable(value: number | null): string {
  if (value == null || !Number.isFinite(value)) return "不可用";
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${formatCurrency(Math.abs(value), 2)}`;
}

/** 带符号百分比；null 显示「不可用」。 */
export function signedPercentOrUnavailable(value: number | null): string {
  if (value == null || !Number.isFinite(value)) return "不可用";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

/** 涨跌色：null 与真实零值用中性色，持平不冒充上涨。 */
export function returnToneClass(value: number | null): string {
  if (value == null || !Number.isFinite(value) || value === 0) return "text-muted-foreground";
  return value > 0 ? "text-positive" : "text-negative";
}
