import { describe, expect, it } from "vitest";

import type { ComparisonResult, FundDetail } from "@/services/fund";
import {
  commonSpanDays,
  comparisonEvidence,
  fundDetailEvidence,
} from "./metric-evidence-logic";

function makeFund(overrides: Partial<FundDetail> = {}): FundDetail {
  return {
    code: "110022",
    name: "测试基金",
    company: "测试公司",
    type: "混合型",
    nav: 1.5,
    navDate: "2026-12-11",
    navStatus: "fresh",
    changePct: 0.5,
    oneYearReturn: 0.1,
    riskLevel: "中",
    size: "10亿",
    heat: null,
    inceptionDate: "2010-01-01",
    returns: {
      daily: 0.005,
      weekly: 0.01,
      monthly: 0.02,
      yearly: 0.1234,
      yearlyStartDate: "2025-12-10",
      yearlyEndDate: "2026-12-11",
    },
    metrics: {
      maxDrawdown: -0.321,
      volatility: 0.18,
      sharpe: 0.85,
      riskLevel: "中高",
      riskScore: null,
      alpha: null,
      beta: null,
      sortino: null,
      informationRatio: null,
      observations: 3000,
      dailyReturnSamples: 2950,
      dataStart: "2010-01-04",
      dataEnd: "2026-12-11",
      maxDrawdownPeakDate: "2021-02-18",
      maxDrawdownTroughDate: "2022-10-31",
    },
    sectors: [],
    tags: [],
    description: "",
    manager: "某经理",
    managerDays: null,
    rating: null,
    topHoldings: [],
    investmentStyle: null,
    ...overrides,
  };
}

function rowValue(
  evidence: ReturnType<typeof fundDetailEvidence>,
  label: string
): string | undefined {
  return evidence.rows.find((row) => row.label === label)?.value;
}

describe("fundDetailEvidence", () => {
  it("最大回撤：结果/区间/观测/峰谷日齐全，注意含未来损失上限提醒", () => {
    const evidence = fundDetailEvidence(makeFund(), "maxDrawdown");
    expect(evidence.result).toBe("-32.10%");
    expect(rowValue(evidence, "统计区间")).toBe("2010-01-04 — 2026-12-11");
    expect(rowValue(evidence, "有效观测")).toContain("3000");
    expect(rowValue(evidence, "峰值日")).toBe("2021-02-18");
    expect(rowValue(evidence, "谷底日")).toBe("2022-10-31");
    expect(evidence.caution).toContain("不是未来损失上限");
  });

  it("旧接口缺证据字段时明说未知，不反推", () => {
    const fund = makeFund();
    delete fund.metrics.observations;
    delete fund.metrics.dataStart;
    delete fund.metrics.dataEnd;
    fund.metrics.maxDrawdownPeakDate = null;
    fund.metrics.maxDrawdownTroughDate = null;
    const evidence = fundDetailEvidence(fund, "maxDrawdown");
    expect(rowValue(evidence, "统计区间")).toContain("未知");
    expect(rowValue(evidence, "有效观测")).toContain("未知");
    expect(rowValue(evidence, "峰值日")).toContain("未知");
  });

  it("无回撤与日期缺失是两种状态：前者明说无峰谷日", () => {
    const fund = makeFund();
    fund.metrics.maxDrawdown = 0;
    fund.metrics.maxDrawdownPeakDate = null;
    fund.metrics.maxDrawdownTroughDate = null;
    const evidence = fundDetailEvidence(fund, "maxDrawdown");
    expect(rowValue(evidence, "峰谷日期")).toContain("未出现回撤");
    expect(rowValue(evidence, "峰值日")).toBeUndefined();
  });

  it("波动率 null 显示不可用且样本如实披露", () => {
    const fund = makeFund();
    fund.metrics.volatility = null;
    fund.metrics.dailyReturnSamples = 1;
    const evidence = fundDetailEvidence(fund, "volatility");
    expect(evidence.result).toBe("不可用");
    expect(rowValue(evidence, "单日收益样本")).toContain("1 个");
  });

  it("夏普方法披露无风险利率固定假设", () => {
    const evidence = fundDetailEvidence(makeFund(), "sharpe");
    expect(evidence.result).toBe("0.85");
    expect(evidence.method).toContain("2%");
    expect(evidence.caution).toContain("固定假设");
  });

  it("近一年收益用实际起止观测日，区间观测数未知不拿全历史冒充", () => {
    const evidence = fundDetailEvidence(makeFund(), "yearlyReturn");
    expect(evidence.result).toBe("+12.34%");
    expect(rowValue(evidence, "统计区间")).toBe("2025-12-10 — 2026-12-11");
    expect(rowValue(evidence, "区间内观测")).toContain("未知");
    expect(evidence.caution).toContain("不一定恰好相隔 365 天");
    expect(evidence.method).toContain("目标日当天或之前");
  });
});

function makeResult(): ComparisonResult {
  return {
    status: "ok",
    reason: null,
    requested_range: "3Y",
    requested_start_date: "2023-12-12",
    requested_end_date: "2026-12-12",
    common_start_date: "2023-12-13",
    common_end_date: "2026-12-11",
    common_observations: 720,
    min_common_observations: 20,
    funds: [
      {
        code: "110022",
        name: "甲基金",
        status: "available",
        unavailable_reason: null,
        nav_status: "fresh",
        data_start: "2010-01-04",
        data_end: "2026-12-11",
        observations_total: 3000,
        observations_in_range: 730,
        in_range_start: null,
        in_range_end: null,
        observations_common: 720,
        dropped_by_intersection: 10,
        duplicates_removed: 0,
        invalid_rows_removed: 0,
        metrics: {
          total_return: 0.25,
          annualized_return: 0.077,
          annualized_volatility: 0.16,
          volatility_sample_count: 715,
          max_drawdown: -0.2,
          max_drawdown_peak_date: "2024-05-20",
          max_drawdown_trough_date: "2024-09-13",
        },
        drawdown_episodes: [],
        series: [],
      },
      {
        code: "161725",
        name: null,
        status: "unavailable",
        unavailable_reason: "净值数据获取失败：超时",
        nav_status: null,
        data_start: null,
        data_end: null,
        observations_total: 0,
        observations_in_range: 0,
        in_range_start: null,
        in_range_end: null,
        observations_common: 0,
        dropped_by_intersection: 0,
        duplicates_removed: 0,
        invalid_rows_removed: 0,
        metrics: null,
        drawdown_episodes: [],
        series: [],
      },
      {
        // 第二只可用基金：后端要求至少两只可用才返回 ok，
        // fixture 必须是后端能真实产生的响应形状。
        code: "000001",
        name: "乙基金",
        status: "available",
        unavailable_reason: null,
        nav_status: "fresh",
        data_start: "2001-12-18",
        data_end: "2026-12-11",
        observations_total: 5000,
        observations_in_range: 725,
        in_range_start: null,
        in_range_end: null,
        observations_common: 720,
        dropped_by_intersection: 5,
        duplicates_removed: 0,
        invalid_rows_removed: 0,
        metrics: {
          total_return: 0.1,
          annualized_return: 0.032,
          annualized_volatility: 0.14,
          volatility_sample_count: 718,
          max_drawdown: -0.15,
          max_drawdown_peak_date: "2024-05-20",
          max_drawdown_trough_date: "2024-08-01",
        },
        drawdown_episodes: [],
        series: [],
      },
    ],
    definitions: ["口径一"],
    generated_at: "2026-12-12T20:00:00+08:00",
  };
}

describe("comparisonEvidence", () => {
  it("共同区间指标：区间/共同观测/交集剔除/峰谷日齐全", () => {
    const result = makeResult();
    const evidence = comparisonEvidence(result, result.funds[0], "maxDrawdown");
    expect(evidence.result).toBe("-20.00%");
    expect(rowValue(evidence, "共同区间")).toBe("2023-12-13 — 2026-12-11");
    expect(rowValue(evidence, "共同观测")).toContain("720");
    expect(rowValue(evidence, "交集剔除")).toContain("10");
    expect(rowValue(evidence, "峰值日")).toBe("2024-05-20");
    expect(evidence.caution).toContain("不是未来损失上限");
  });

  it("年化收益披露自然日差并提醒折算放大", () => {
    const result = makeResult();
    const evidence = comparisonEvidence(result, result.funds[0], "annualizedReturn");
    expect(commonSpanDays(result)).toBe(1094);
    expect(rowValue(evidence, "区间自然日差")).toContain("1094 天");
    expect(evidence.caution).toContain("数学折算");
  });

  it("不可用基金：结果不可用并明说原因，不补零", () => {
    const result = makeResult();
    const evidence = comparisonEvidence(result, result.funds[1], "totalReturn");
    expect(evidence.result).toBe("不可用");
    expect(rowValue(evidence, "状态")).toContain("净值数据获取失败");
    expect(evidence.caution).toContain("不表示该指标为 0");
    // 不可用基金未参与共同区间计算，依据卡不得混入其它基金的共同样本。
    expect(rowValue(evidence, "共同观测")).toBeUndefined();
    expect(rowValue(evidence, "共同区间")).toBeUndefined();
  });

  it("波动率 null 显示不可用，样本数如实", () => {
    const result = makeResult();
    result.funds[0].metrics!.annualized_volatility = null;
    result.funds[0].metrics!.volatility_sample_count = 1;
    const evidence = comparisonEvidence(
      result,
      result.funds[0],
      "annualizedVolatility"
    );
    expect(evidence.result).toBe("不可用");
    expect(rowValue(evidence, "单日收益样本")).toContain("1 个");
  });

  it("微小回撤舍入为 0 但带峰谷日期时以日期为准，不误判无回撤", () => {
    const result = makeResult();
    result.funds[0].metrics!.max_drawdown = 0;
    const evidence = comparisonEvidence(result, result.funds[0], "maxDrawdown");
    expect(rowValue(evidence, "峰值日")).toBe("2024-05-20");
    expect(rowValue(evidence, "峰谷日期")).toBeUndefined();
  });

  it("commonSpanDays 对缺失/倒置日期返回 null", () => {
    const result = makeResult();
    result.common_start_date = null;
    expect(commonSpanDays(result)).toBeNull();
    result.common_start_date = "2026-12-12";
    result.common_end_date = "2026-12-11";
    expect(commonSpanDays(result)).toBeNull();
  });
});
