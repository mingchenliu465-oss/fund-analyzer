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

  const valid = points
    .filter((point) => Number.isFinite(point.close) && point.close > 0)
    .sort((a, b) => a.date.localeCompare(b.date));
  if (valid.length < 2) return null;

  // N 个收盘价只能计算 N - 1 个交易日间隔，历史不足时保留实际区间。
  const available = valid.length - 1;
  const actual = Math.min(sessions, available);
  const start = valid[available - actual];
  const latest = valid[available];
  return {
    value: latest.close / start.close - 1,
    sessions: actual,
    startDate: start.date,
    endDate: latest.date,
    complete: available >= sessions,
  };
}
