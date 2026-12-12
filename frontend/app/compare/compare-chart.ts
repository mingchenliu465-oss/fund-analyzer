import type { NavPoint } from "@/services/fund";

/**
 * 对比页走势图数据构建（纯函数，可单测）。
 *
 * 数据源必须是净值历史（/nav-history，累计净值归一化），不能用 K 线接口：
 * 开放式基金没有真实 OHLC，后端 K 线接口对它们返回空列表（不伪造 K 线），
 * 于是「一只 ETF + 一只开放基金」只画得出一条线、两只开放基金一条都画不出。
 * 净值口径对 ETF 与开放基金一致（ETF 也不用场内市价，避免折溢价污染对比）。
 *
 * 归一化口径：所有绘入基金共用同一个基准日——各基金在该日都有真实净值
 * 观测，且基准日之后每只至少还有一个观测点；取满足条件的最早共同观测日，
 * 各基金以该日累计净值为 1.0（0%）。绝不让各基金以不同日期为基准放在
 * 同一收益轴上（错开一天的基准会把同一段涨幅画成两个数）。找不到共同
 * 基准日时宁可少绘/不绘并由页面明示，也不硬拼。基准日之前的点不绘入，
 * 避免新基金从成立日算涨幅、老基金从一年前算。缺失交易日保留 null
 * （页面以直线连接相邻真实点，不补造数值）。
 */

export interface CompareSeriesInput {
  id: string;
  points: NavPoint[];
}

export interface CompareChartData {
  /** 按日期升序的行：{ date, [fundId]: 归一化值 | null } */
  rows: Record<string, string | number | null>[];
  /** 可绘基金 id → 共同基准日（所有可绘基金相同） */
  baseDates: Record<string, string>;
  /** 能画出线的基金 id（与共同基准日口径一致） */
  drawableIds: string[];
  /** 共同基准日；无可绘基金时为 null */
  commonStart: string | null;
}

interface CleanSeries {
  id: string;
  /** date → normalized（累计净值口径，>0） */
  byDate: Map<string, number>;
  dates: string[]; // 升序
}

function cleanSeries(input: CompareSeriesInput): CleanSeries {
  const byDate = new Map<string, number>();
  for (const point of input.points) {
    if (!point.date || !Number.isFinite(point.normalized) || point.normalized <= 0) {
      continue;
    }
    // 同日重复点以后到为准（后端按日唯一，这里只作防御）。
    byDate.set(point.date, point.normalized);
  }
  return { id: input.id, byDate, dates: Array.from(byDate.keys()).sort() };
}

/**
 * 为一组基金找共同基准日：所有基金都有观测、且各自在该日之后至少还有
 * 一个观测点的最早日期。单只基金时即其首个观测日（需至少 2 个点）。
 */
function commonBaseDate(series: CleanSeries[]): string | null {
  if (series.length === 0) return null;
  const [first, ...rest] = series;
  for (const date of first.dates) {
    const allObserved = rest.every((s) => s.byDate.has(date));
    if (!allObserved) continue;
    const allContinue = series.every((s) => s.dates[s.dates.length - 1] > date);
    if (allContinue) return date;
  }
  return null;
}

export function buildCompareChart(inputs: CompareSeriesInput[]): CompareChartData {
  const candidates = inputs.map(cleanSeries).filter((s) => s.dates.length >= 2);

  // 优先让尽可能多的基金同基准绘入；某只基金与他人无共同观测日时将其
  // 移出可绘集合（页面明示未绘入），而不是让所有基金各用不同基准。
  // 最大可绘子集必以某个共同观测日为基准：逐日统计在该日有观测、且
  // 之后还有观测的基金集合，取最大者（并列时取输入顺序最靠前的组合，
  // 与原组合枚举的确定性一致）。复杂度 O(日期数×基金数)，避免基金
  // 较多时组合枚举指数爆炸冻结页面。
  let chosen: CleanSeries[] = [];
  let baseDate: string | null = null;
  if (candidates.length > 0) {
    const allDates = Array.from(new Set(candidates.flatMap((s) => s.dates))).sort();
    let bestIndices: number[] = [];
    for (const date of allDates) {
      const eligible = candidates
        .map((series, index) => ({ series, index }))
        .filter(({ series }) => series.byDate.has(date) && series.dates[series.dates.length - 1] > date)
        .map(({ index }) => index);
      const lexicographicallyEarlier =
        eligible.length === bestIndices.length &&
        eligible.some((value, i) => value !== bestIndices[i]) &&
        eligible[eligible.findIndex((value, i) => value !== bestIndices[i])] <
          bestIndices[eligible.findIndex((value, i) => value !== bestIndices[i])];
      if (eligible.length > bestIndices.length || lexicographicallyEarlier) {
        bestIndices = eligible;
      }
    }
    // 只剩单只时仅当最初就只有一只候选才绘（对比页单线无对比意义，
    // 且会掩盖另一只绘不出的事实）；多只候选无共同基准则整图不可用。
    if (bestIndices.length >= 2 || (bestIndices.length === 1 && candidates.length === 1)) {
      chosen = bestIndices.map((index) => candidates[index]);
      baseDate = commonBaseDate(chosen);
    }
  }
  if (baseDate === null || chosen.length === 0) {
    return { rows: [], baseDates: {}, drawableIds: [], commonStart: null };
  }

  const baseDates: Record<string, string> = {};
  const bases = new Map<string, number>();
  for (const series of chosen) {
    baseDates[series.id] = baseDate;
    bases.set(series.id, series.byDate.get(baseDate) as number);
  }

  const allDates = Array.from(
    new Set(chosen.flatMap((s) => s.dates.filter((d) => d >= (baseDate as string)))),
  ).sort();

  const rows = allDates.map((date) => {
    const row: Record<string, string | number | null> = { date };
    for (const series of chosen) {
      const value = series.byDate.get(date);
      row[series.id] =
        value !== undefined ? value / (bases.get(series.id) as number) : null;
    }
    return row;
  });

  return {
    rows,
    baseDates,
    drawableIds: chosen.map((s) => s.id),
    commonStart: baseDate,
  };
}
