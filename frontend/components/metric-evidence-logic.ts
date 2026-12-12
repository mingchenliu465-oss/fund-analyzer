import {
  formatPercent,
  formatRatio,
  type ComparisonFund,
  type ComparisonResult,
  type FundDetail,
} from "@/services/fund";

/**
 * 指标计算依据（纯逻辑，可单测）：只整理后端已提供/可直接推导的字段，
 * 不在前端重算任何指标。拿不到的字段明说未知，null 结果明说不可用，
 * 绝不用净值日期、当前日期或其它指标反推补齐。
 */

export interface MetricEvidence {
  title: string;
  /** 已格式化结果；不可用时为「不可用」，不补零。 */
  result: string;
  rows: { label: string; value: string }[];
  /** 计算方法一句话（与后端实现口径一致）。 */
  method: string;
  caution: string;
}

const UNKNOWN = "未知（后端未提供）";
const BASIS = "分红再投资总收益指数（分红计入收益，不把除息下跌算成亏损）";

function resultPercent(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? "不可用" : formatPercent(value);
}

function resultRatio(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? "不可用" : formatRatio(value);
}

function intervalLabel(
  start: string | null | undefined,
  end: string | null | undefined
): string {
  if (!start && !end) return UNKNOWN;
  return `${start ?? "未知"} — ${end ?? "未知"}`;
}

function countLabel(value: number | null | undefined, unit: string): string {
  if (value == null || !Number.isFinite(value) || value < 0) return UNKNOWN;
  return `${value} ${unit}`;
}

function peakTroughRows(
  maxDrawdown: number | null | undefined,
  peakDate: string | null | undefined,
  troughDate: string | null | undefined
): { label: string; value: string }[] {
  // 后端约定：样本期内无回撤时峰谷日期为 null，此时明说无峰谷日，
  // 与「有回撤但日期缺失（未知）」是两种不同状态，不能混写。
  // 注意比较接口的回撤值经四舍五入，微小回撤可能显示为 0 却带真实
  // 峰谷日期——有日期时以日期为准，不能误判为无回撤。
  if (maxDrawdown === 0 && !peakDate && !troughDate) {
    return [{ label: "峰谷日期", value: "样本期内未出现回撤，无峰谷日期" }];
  }
  return [
    { label: "峰值日", value: peakDate ?? UNKNOWN },
    { label: "谷底日", value: troughDate ?? UNKNOWN },
  ];
}

export type DetailMetricKind = "maxDrawdown" | "volatility" | "sharpe" | "yearlyReturn";

/** 详情页/对比页指标依据：样本为该基金全部可用净值历史（后端同一次计算）。 */
export function fundDetailEvidence(
  fund: FundDetail,
  kind: DetailMetricKind
): MetricEvidence {
  const metrics = fund.metrics;
  const sampleRows = [
    { label: "统计区间", value: intervalLabel(metrics.dataStart, metrics.dataEnd) },
    { label: "有效观测", value: countLabel(metrics.observations, "条净值观测") },
  ];
  switch (kind) {
    case "maxDrawdown":
      return {
        title: "最大回撤 · 计算依据",
        result: resultPercent(metrics.maxDrawdown),
        rows: [
          ...sampleRows,
          ...peakTroughRows(
            metrics.maxDrawdown,
            metrics.maxDrawdownPeakDate,
            metrics.maxDrawdownTroughDate
          ),
          { label: "计算口径", value: BASIS },
        ],
        method:
          "总收益指数从此前最高点（峰值日）跌到其后最低点（谷底日）的最大跌幅，触及前高即视为修复。",
        caution:
          "历史最大回撤不是未来损失上限；统计区间越长越可能包含更极端阶段，不同基金统计区间不同时不可直接相比。",
      };
    case "volatility":
      return {
        title: "年化波动率 · 计算依据",
        result: resultPercent(metrics.volatility),
        rows: [
          ...sampleRows,
          {
            label: "单日收益样本",
            value: countLabel(metrics.dailyReturnSamples, "个（已剔除跨缺口多日收益）"),
          },
          { label: "计算口径", value: BASIS },
        ],
        method: "单日收益的标准差乘以 √252 年化；跨数据缺口的多日收益不计入样本。",
        caution:
          "波动率描述历史涨跌幅度的离散程度，不表示亏损概率；单日样本少时估计不稳定，样本不足 2 个时后端不计算。",
      };
    case "sharpe":
      return {
        title: "夏普比率 · 计算依据",
        result: resultRatio(metrics.sharpe),
        rows: [
          ...sampleRows,
          {
            label: "单日收益样本",
            value: countLabel(metrics.dailyReturnSamples, "个（已剔除跨缺口多日收益）"),
          },
          { label: "计算口径", value: BASIS },
        ],
        method:
          "（单日收益均值 − 无风险利率 2%÷252）÷ 单日收益标准差，再乘以 √252 年化。",
        caution:
          "无风险利率是固定假设 2%，不是当前市场利率；夏普只描述样本期的风险调整后表现，收益方差为 0 时无定义、显示不可用。",
      };
    case "yearlyReturn":
      return {
        title: "近一年收益 · 计算依据",
        result: resultPercent(fund.returns.yearly),
        rows: [
          {
            label: "统计区间",
            value: intervalLabel(fund.returns.yearlyStartDate, fund.returns.yearlyEndDate),
          },
          // 后端只提供起止观测日，不提供该区间内的观测条数，不拿全历史条数冒充。
          { label: "区间内观测", value: UNKNOWN },
          { label: "计算口径", value: BASIS },
        ],
        method:
          "期末总收益指数与约 365 天前目标日当天或之前最近一次观测的指数之比减 1。",
        caution:
          "起点是目标日当天或之前最近的真实观测日，不一定恰好相隔 365 天；历史收益不代表未来表现。",
      };
  }
}

export type ComparisonMetricKind =
  | "totalReturn"
  | "annualizedReturn"
  | "annualizedVolatility"
  | "maxDrawdown";

/** 共同区间首尾自然日差（由后端给出的共同起止日直接推导，不重算指标）。 */
export function commonSpanDays(result: ComparisonResult): number | null {
  if (!result.common_start_date || !result.common_end_date) return null;
  const start = Date.parse(`${result.common_start_date}T00:00:00Z`);
  const end = Date.parse(`${result.common_end_date}T00:00:00Z`);
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return null;
  return Math.round((end - start) / 86_400_000);
}

/** 工作台指标依据：样本为各基金真实观测日的共同区间交集。 */
export function comparisonEvidence(
  result: ComparisonResult,
  fund: ComparisonFund,
  kind: ComparisonMetricKind
): MetricEvidence {
  const titles: Record<ComparisonMetricKind, string> = {
    totalReturn: "区间总收益 · 计算依据",
    annualizedReturn: "年化收益 · 计算依据",
    annualizedVolatility: "年化波动率 · 计算依据",
    maxDrawdown: "最大回撤 · 计算依据",
  };
  const baseRows = [
    {
      label: "共同区间",
      value: intervalLabel(result.common_start_date, result.common_end_date),
    },
    { label: "共同观测", value: countLabel(fund.observations_common, "个共同观测日") },
    {
      label: "交集剔除",
      value: countLabel(
        fund.dropped_by_intersection,
        "个该基金观测日（不在共同日期上）"
      ),
    },
    { label: "计算口径", value: BASIS },
  ];
  const metrics = fund.metrics;
  if (!metrics) {
    // 不可用基金没有参与共同区间计算，不能把其它基金的共同样本
    // 写进它的依据卡；只披露自身状态与覆盖。
    const rows =
      fund.status === "unavailable"
        ? [
            {
              label: "状态",
              value: `该基金不可用：${fund.unavailable_reason ?? "原因未登记"}`,
            },
            {
              label: "数据覆盖",
              value: intervalLabel(fund.data_start, fund.data_end),
            },
            { label: "计算口径", value: BASIS },
          ]
        : [
            { label: "状态", value: "当前选择不可比，未计算该指标" },
            ...baseRows,
          ];
    return {
      title: titles[kind],
      result: "不可用",
      rows,
      method: "指标只在共同区间按同一口径计算；不可用或不可比时不补零、不制造指标。",
      caution: "不可用表示没有可靠数据支撑，不表示该指标为 0。",
    };
  }
  switch (kind) {
    case "totalReturn":
      return {
        title: titles[kind],
        result: resultPercent(metrics.total_return),
        rows: baseRows,
        method: "共同区间期末总收益指数与期初指数之比减 1。",
        caution: "只描述共同区间内已发生的历史收益，不代表未来表现；换区间结果会不同。",
      };
    case "annualizedReturn": {
      const span = commonSpanDays(result);
      return {
        title: titles[kind],
        result: resultPercent(metrics.annualized_return),
        rows: [
          ...baseRows,
          {
            label: "区间自然日差",
            value: span == null ? UNKNOWN : `${span} 天（共同区间首尾）`,
          },
        ],
        method: "按共同区间首尾自然日差、每年 365.25 天把区间总收益几何折算成年率。",
        caution:
          "年化是数学折算，不表示每年实际获得该收益；区间越短，折算的放大效应越明显。",
      };
    }
    case "annualizedVolatility":
      return {
        title: titles[kind],
        result: resultPercent(metrics.annualized_volatility),
        rows: [
          ...baseRows,
          {
            label: "单日收益样本",
            value: countLabel(
              metrics.volatility_sample_count,
              "个（已剔除跨缺口多日收益）"
            ),
          },
        ],
        method: "共同区间内单日收益的标准差乘以 √252 年化；跨缺口多日收益不计入。",
        caution:
          "波动率描述历史涨跌幅度的离散程度，不表示亏损概率；单日样本少于 2 个时后端不计算、显示不可用。",
      };
    case "maxDrawdown":
      return {
        title: titles[kind],
        result: resultPercent(metrics.max_drawdown),
        rows: [
          ...baseRows,
          ...peakTroughRows(
            metrics.max_drawdown,
            metrics.max_drawdown_peak_date,
            metrics.max_drawdown_trough_date
          ),
        ],
        method:
          "共同区间内总收益指数从此前最高点（峰值日）跌到其后最低点（谷底日）的最大跌幅。",
        caution:
          "历史最大回撤不是未来损失上限；它只覆盖共同区间，区间外的更深回撤不在此数内。",
      };
  }
}
