import { describe, expect, it } from "vitest";

import type { ComparisonResult } from "@/services/fund";
import {
  buildWorkbenchReport,
  escapeMarkdownCell,
  reportAnomalies,
  reportFilename,
} from "./report-logic";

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
        name: "甲|基金",
        status: "available",
        unavailable_reason: null,
        nav_status: "stale",
        data_start: "2010-01-04",
        data_end: "2026-12-08",
        observations_total: 3000,
        observations_in_range: 730,
        in_range_start: null,
        in_range_end: null,
        observations_common: 720,
        dropped_by_intersection: 10,
        duplicates_removed: 2,
        invalid_rows_removed: 1,
        metrics: {
          total_return: 0.25,
          annualized_return: null,
          annualized_volatility: null,
          volatility_sample_count: 1,
          max_drawdown: -0.2,
          max_drawdown_peak_date: "2024-05-20",
          max_drawdown_trough_date: "2024-09-13",
        },
        drawdown_episodes: [
          {
            peak_date: "2024-05-20",
            trough_date: "2024-09-13",
            recovery_date: null,
            max_drawdown: -0.2,
            decline_days: 116,
            recovery_days: null,
            underwater_days: 935,
            recovered: false,
            note: "截至数据结束日（2026-12-11）尚未恢复至前高",
          },
        ],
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
        observations_total: null,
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
          max_drawdown: 0,
          max_drawdown_peak_date: null,
          max_drawdown_trough_date: null,
        },
        drawdown_episodes: [],
        series: [],
      },
    ],
    definitions: ["共同区间取交集。", "本比较不构成买卖建议。"],
    generated_at: "2026-12-12T20:00:00+08:00",
  };
}

const EXPORTED_AT = new Date("2026-12-12T12:30:00Z"); // 北京时间 20:30

describe("buildWorkbenchReport", () => {
  it("包含基金信息/共同区间/指标口径/回撤事件/异常/来源/生成时间", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    expect(report).toContain("# 基金研究对比报告（共同区间）");
    expect(report).toContain("导出时间：2026/12/12 20:30:00（北京时间）");
    expect(report).toContain("数据生成时间（接口）");
    expect(report).toContain("## 基金与数据覆盖");
    expect(report).toContain("2010-01-04 — 2026-12-08");
    expect(report).toContain("## 共同区间");
    expect(report).toContain("2023-12-13 — 2026-12-11");
    expect(report).toContain("共同观测数：720 个");
    expect(report).toContain("## 指标与口径（共同区间）");
    expect(report).toContain("共同区间取交集。");
    expect(report).toContain("## 回撤事件");
    expect(report).toContain("尚未修复");
    expect(report).toContain("## 数据异常与不可用项");
    expect(report).toContain("## 来源与获取方式");
    expect(report).toContain("不构成买卖建议");
  });

  it("数字与页面同格式化，null 明说不可用不补零", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    expect(report).toContain("+25.00%");
    expect(report).toContain("-20.00%");
    // 年化收益/波动率 null → 不可用；不可用基金整列不可用
    expect(report).toContain("| 年化收益 | 不可用 | 不可用 | +3.20% |");
    expect(report).toContain("| 年化波动率 | 不可用 | 不可用 | +14.00% |");
    expect(report).not.toContain("| 年化收益 | 0");
  });

  it("计算规则版本如实标注未提供，不虚构", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    expect(report).toContain("后端比较接口未提供版本号");
    expect(report).toContain("未逐只提供数据源名称与抓取时间");
  });

  it("基金名竖线转义不破坏表格（覆盖表与指标表头逐行断言）", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    const lines = report.split("\n");
    const coverageRow = lines.find((line) => line.includes("甲\\|基金（110022） | 可参与比较"));
    expect(coverageRow).toBeDefined();
    const metricHeader = lines.find((line) => line.startsWith("| 指标 |"));
    expect(metricHeader).toContain("甲\\|基金（110022）");
    expect(escapeMarkdownCell("a|b\nc")).toBe("a\\|b c");
    expect(escapeMarkdownCell("a\rb")).toBe("a b");
  });

  it("指标表逐行精确断言（防全文包含假绿）", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    const lines = report.split("\n");
    expect(lines).toContain("| 区间总收益（分红再投资） | +25.00% | 不可用 | +10.00% |");
    expect(lines).toContain("| 最大回撤 | -20.00% | 不可用 | 0.00% |");
    expect(lines).toContain(
      "| 最大回撤峰谷日期 | 峰值日 2024-05-20，谷底日 2024-09-13 | 不可用 | 样本期内未出现回撤，无峰谷日期 |"
    );
  });

  it("取数失败基金全部观测标未知，不写占位零值", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    const row = report
      .split("\n")
      .find((line) => line.includes("161725（名称未知）"));
    expect(row).toContain("未登记 | 未登记 | 未知 | 0 | 0 | 0 |");
    
  });

  it("净值滞后异常区分自身覆盖终点与共同区间指标截止", () => {
    const items = reportAnomalies(makeResult());
    const stale = items.find((item) => item.includes("净值偏旧"));
    expect(stale).toContain("数据覆盖截至 2026-12-08");
    expect(stale).toContain("共同区间指标计算截至 2026-12-11");
  });

  it("前端补充说明不冒充接口原文", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    expect(report).toContain("补充说明（前端，非接口原文）");
    const definitionsBlock = report.split("口径说明（接口原文）：")[1].split("补充说明")[0];
    expect(definitionsBlock).not.toContain("不是未来损失上限");
  });

  it("笔记单独回车不能跳出引用块", () => {
    const report = buildWorkbenchReport({
      result: makeResult(),
      exportedAt: EXPORTED_AT,
      note: { conclusion: "结论\r## 额外章节", limitations: "", updatedAt: null },
    });
    expect(report).toContain("> 结论");
    expect(report).toContain("> \\#\\# 额外章节");
    expect(report.split("\n")).not.toContain("## 额外章节");
  });

  it("无回撤明说无峰谷日期；有回撤披露峰谷日", () => {
    const report = buildWorkbenchReport({ result: makeResult(), exportedAt: EXPORTED_AT });
    expect(report).toContain("峰值日 2024-05-20，谷底日 2024-09-13");
    expect(report).toContain("样本期内未出现回撤，无峰谷日期");
  });

  it("研究笔记写入报告（引用块），空笔记不写入", () => {
    const withNote = buildWorkbenchReport({
      result: makeResult(),
      exportedAt: EXPORTED_AT,
      note: { conclusion: "结论一行\n# 不是标题", limitations: "样本短", updatedAt: "2026-12-12T11:00:00Z" },
    });
    expect(withNote).toContain("## 研究笔记（本地填写）");
    expect(withNote).toContain("> 结论一行");
    expect(withNote).toContain("> \\# 不是标题");
    const without = buildWorkbenchReport({
      result: makeResult(),
      exportedAt: EXPORTED_AT,
      note: { conclusion: "  ", limitations: "", updatedAt: null },
    });
    expect(without).not.toContain("研究笔记（本地填写）");
  });

  it("不可比时报告明说未计算，不制造指标", () => {
    const result = makeResult();
    result.status = "not_comparable";
    result.reason = "共同观测数为 10，至少需要 20 个共同观测才能比较";
    result.funds[0].metrics = null;
    result.funds[2].metrics = null;
    const report = buildWorkbenchReport({ result, exportedAt: EXPORTED_AT });
    expect(report).toContain("当前选择不可比");
    expect(report).toContain("未计算（不可比）");
    expect(report).toContain("不可比，未计算回撤事件");
  });
});

describe("reportAnomalies", () => {
  it("逐项列出不可用/滞后/清洗/剔除/null 指标", () => {
    const items = reportAnomalies(makeResult());
    const joined = items.join("\n");
    expect(joined).toContain("净值数据获取失败：超时");
    expect(joined).toContain("名称未知");
    expect(joined).toContain("净值偏旧");
    expect(joined).toContain("重复日期 2 条");
    expect(joined).toContain("无效行 1 条");
    expect(joined).toContain("交集剔除");
    expect(joined).toContain("年化收益不可用");
    expect(joined).toContain("年化波动率不可用（单日收益样本 1 个");
  });

  it("无异常时返回空清单", () => {
    const result = makeResult();
    result.funds = [result.funds[2]];
    result.funds[0].dropped_by_intersection = 0;
    expect(reportAnomalies(result)).toEqual([]);
  });
});

describe("reportFilename", () => {
  it("代码+区间+北京时间戳", () => {
    expect(reportFilename(makeResult(), EXPORTED_AT)).toBe(
      "fund-research-report-110022-161725-000001-3Y-20261212-2030.md"
    );
  });
});

describe("Markdown 注入防护", () => {
  it("笔记与基金名中的 Markdown 语法被转义", async () => {
    const { escapeMarkdownText, escapeMarkdownCell } = await import("./report-logic");
    expect(escapeMarkdownText("![示例](sample.png)")).toContain("\\!\\[");
    expect(escapeMarkdownText("## 插入标题")).toContain("\\#\\#");
    expect(escapeMarkdownCell("甲\\|乙")).toBe("甲\\\\\\|乙");
  });
});
