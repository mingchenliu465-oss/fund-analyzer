import { describe, expect, it } from "vitest";
import type { ComparisonFund, ComparisonResult } from "@/services/fund";
import {
  buildChartRows,
  buildWorkbenchSearch,
  commonIntervalLabel,
  formatMetricPercent,
  limitingFundNotes,
  metricTone,
  navStatusLabel,
  normalizeCode,
  parseWorkbenchParams,
  requestedIntervalLabel,
} from "./workbench-logic";

function fund(partial: Partial<ComparisonFund>): ComparisonFund {
  return {
    code: "110022",
    name: null,
    status: "available",
    unavailable_reason: null,
    nav_status: "fresh",
    data_start: "2020-01-02",
    data_end: "2026-12-11",
    observations_total: 100,
    observations_in_range: 90,
        in_range_start: null,
        in_range_end: null,
    observations_common: 80,
    dropped_by_intersection: 10,
    duplicates_removed: 0,
    invalid_rows_removed: 0,
    metrics: null,
    drawdown_episodes: [],
    series: [],
    ...partial,
  };
}

function result(partial: Partial<ComparisonResult>): ComparisonResult {
  return {
    status: "ok",
    reason: null,
    requested_range: "3Y",
    requested_start_date: "2023-12-12",
    requested_end_date: "2026-12-12",
    common_start_date: "2023-12-15",
    common_end_date: "2026-12-11",
    common_observations: 700,
    min_common_observations: 20,
    funds: [],
    definitions: [],
    generated_at: "2026-12-12T20:00:00+08:00",
    ...partial,
  };
}

describe("parseWorkbenchParams", () => {
  it("解析分享链接参数", () => {
    expect(parseWorkbenchParams("?funds=110022,161725&range=3Y")).toEqual({
      codes: ["110022", "161725"],
      range: "3Y",
    });
    expect(parseWorkbenchParams("funds=000001&range=ALL")).toEqual({
      codes: ["000001"],
      range: "ALL",
    });
  });

  it("无参数回退默认两只与 3Y", () => {
    expect(parseWorkbenchParams("")).toEqual({
      codes: ["110022", "161725"],
      range: "3Y",
    });
  });

  it("剔除非法代码、去重、截断到 4 只", () => {
    expect(
      parseWorkbenchParams("?funds=110022,!!,110022,161725,000001,510300,159915")
        .codes
    ).toEqual(["110022", "161725", "000001", "510300"]);
  });

  it("funds 为空参数如实还原空选择，不回退默认", () => {
    expect(parseWorkbenchParams("?funds=&range=1Y")).toEqual({
      codes: [],
      range: "1Y",
    });
  });

  it("非法 range 回退 3Y，大小写不敏感", () => {
    expect(parseWorkbenchParams("?funds=110022&range=99Y").range).toBe("3Y");
    expect(parseWorkbenchParams("?funds=110022&range=1y").range).toBe("1Y");
  });

  it("与 buildWorkbenchSearch 往返一致", () => {
    const search = buildWorkbenchSearch(["161725", "110022"], "5Y");
    expect(parseWorkbenchParams(search)).toEqual({
      codes: ["161725", "110022"],
      range: "5Y",
    });
  });
});

describe("normalizeCode", () => {
  it("只接受与后端一致的 6 位数字代码", () => {
    expect(normalizeCode(" 110022 ")).toBe("110022");
    expect(normalizeCode("sh510300")).toBeNull();
    expect(normalizeCode("12345")).toBeNull();
    expect(normalizeCode("1234567")).toBeNull();
    expect(normalizeCode("易方达")).toBeNull();
    expect(normalizeCode("12")).toBeNull();
    expect(normalizeCode("")).toBeNull();
  });
});

describe("指标格式化与配色语义", () => {
  it("小数比率转百分比，null 明说不可用不补零", () => {
    expect(formatMetricPercent(0.12)).toBe("+12.00%");
    expect(formatMetricPercent(-0.182)).toBe("-18.20%");
    expect(formatMetricPercent(0)).toBe("0.00%");
    expect(formatMetricPercent(null)).toBe("不可用");
    expect(formatMetricPercent(undefined)).toBe("不可用");
    expect(formatMetricPercent(Number.NaN)).toBe("不可用");
  });

  it("红涨绿跌、零与缺失中性", () => {
    expect(metricTone(0.01)).toBe("up");
    expect(metricTone(-0.01)).toBe("down");
    expect(metricTone(0)).toBe("flat");
    expect(metricTone(null)).toBe("flat");
  });
});

describe("状态文案", () => {
  it("nav_status 映射，未知值如实保留", () => {
    expect(navStatusLabel("fresh")).toBe("净值较新");
    expect(navStatusLabel("stale")).toBe("净值偏旧");
    expect(navStatusLabel("inactive")).toBe("长期无新净值");
    expect(navStatusLabel(null)).toBe("未登记");
    expect(navStatusLabel("weird")).toContain("weird");
  });
});

describe("limitingFundNotes", () => {
  it("标出起点最晚与终点最早的基金", () => {
    const notes = limitingFundNotes(
      result({
        requested_start_date: "2020-01-01",
        requested_end_date: "2026-12-12",
        funds: [
          fund({ code: "110022", data_start: "2015-01-05", data_end: "2026-12-11" }),
          fund({ code: "161725", data_start: "2021-06-01", data_end: "2026-12-10" }),
        ],
      })
    );
    expect(notes.get("161725")).toHaveLength(2);
    expect(notes.has("110022")).toBe(false);
  });

  it("覆盖完全相同或只有一只可用时不标注", () => {
    expect(
      limitingFundNotes(
        result({ funds: [fund({ code: "110022" }), fund({ code: "161725" })] })
      ).size
    ).toBe(0);
    expect(
      limitingFundNotes(
        result({
          funds: [
            fund({ code: "110022" }),
            fund({ code: "161725", status: "unavailable", data_start: null, data_end: null }),
          ],
        })
      ).size
    ).toBe(0);
  });

  it("历史较短但仍覆盖整个请求区间时不误报限制", () => {
    const notes = limitingFundNotes(
      result({
        requested_start_date: "2023-12-12",
        requested_end_date: "2026-12-12",
        funds: [
          fund({ code: "110022", data_start: "2015-01-05", data_end: "2026-12-12" }),
          fund({ code: "161725", data_start: "2021-06-01", data_end: "2026-12-12" }),
        ],
      })
    );
    expect(notes.size).toBe(0);
  });
});

describe("buildChartRows", () => {
  it("按日期合并，缺失留空不插值", () => {
    const rows = buildChartRows(
      result({
        funds: [
          fund({
            code: "110022",
            series: [
              { date: "2026-01-05", value: 100 },
              { date: "2026-01-06", value: 101.5 },
            ],
          }),
          fund({
            code: "161725",
            series: [{ date: "2026-01-06", value: 99.2 }],
          }),
        ],
      })
    );
    expect(rows).toEqual([
      { date: "2026-01-05", "110022": 100 },
      { date: "2026-01-06", "110022": 101.5, "161725": 99.2 },
    ]);
  });
});

describe("区间文案", () => {
  it("ALL 不限起点如实说明", () => {
    expect(
      requestedIntervalLabel(
        result({ requested_range: "ALL", requested_start_date: null })
      )
    ).toContain("不限");
    expect(requestedIntervalLabel(result({}))).toBe("2023-12-12 — 2026-12-12");
  });

  it("无共同观测明说", () => {
    expect(
      commonIntervalLabel(
        result({ common_start_date: null, common_end_date: null })
      )
    ).toBe("无共同观测日");
  });
});
