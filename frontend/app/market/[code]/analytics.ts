export function periodReturnInfo(
  points: { date: string; close: number }[],
  sessions: number
): {
  value: number;
  sessions: number;
  startDate: string;
  endDate: string;
  complete: boolean;
} | null {
  if (!Number.isInteger(sessions) || sessions < 1) return null;

  // 按交易日去重（同日保留最后一条），无效收盘价保留占位：
  // 缺失行情仍占一个交易日，不能把跨多日收益标成单日收益。
  const byDate = new Map<string, number>();
  for (const point of points) {
    if (point.date) byDate.set(point.date, point.close);
  }
  const sequence = [...byDate.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, close]) => ({ date, close }));
  if (sequence.length < 2) return null;

  // N 个交易日观测只能计算 N - 1 个交易日间隔，历史不足时保留实际区间。
  const available = sequence.length - 1;
  const actual = Math.min(sessions, available);
  const start = sequence[available - actual];
  const latest = sequence[available];
  const usable = (close: number) => Number.isFinite(close) && close > 0;
  // 区间端点缺失时收益不可算，不用相邻有效值冒充端点。
  if (!usable(start.close) || !usable(latest.close)) return null;
  return {
    value: latest.close / start.close - 1,
    sessions: actual,
    startDate: start.date,
    endDate: latest.date,
    complete: available >= sessions,
  };
}
