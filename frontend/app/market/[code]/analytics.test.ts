import { describe, expect, it } from "vitest";

import { periodReturnInfo } from "./analytics";

function makePoints(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    date: new Date(Date.UTC(2025, 0, index + 1)).toISOString().slice(0, 10),
    close: 100 + index,
  }));
}

describe("periodReturnInfo", () => {
  it("251 个收盘价足以计算完整的 250 个交易日收益", () => {
    const points = makePoints(251);
    expect(periodReturnInfo(points, 250)).toEqual({
      value: 2.5,
      sessions: 250,
      startDate: points[0].date,
      endDate: points[250].date,
      complete: true,
    });
  });

  it("只有 10 个收盘价时保留实际的 9 个交易日，不标为完整一年", () => {
    expect(periodReturnInfo(makePoints(10), 250)).toEqual({
      value: 109 / 100 - 1,
      sessions: 9,
      startDate: "2025-01-01",
      endDate: "2025-01-10",
      complete: false,
    });
  });

  it("只有 1 个收盘价时连日收益也不可算", () => {
    expect(periodReturnInfo(makePoints(1), 1)).toBeNull();
  });

  it("乱序输入按日期升序计算最近的区间，且不修改原数组", () => {
    const points = makePoints(3).reverse();
    expect(periodReturnInfo(points, 1)).toEqual({
      value: 102 / 101 - 1,
      sessions: 1,
      startDate: "2025-01-02",
      endDate: "2025-01-03",
      complete: true,
    });
    expect(points[0].date).toBe("2025-01-03");
  });

  it("端点收盘价非正或非有限时不可算，不用相邻值冒充端点", () => {
    const points = [0, 100, -1, Number.NaN, 110, Infinity].map((close, index) => ({
      date: `2025-01-0${index + 1}`,
      close,
    }));
    expect(periodReturnInfo(points, 5)).toBeNull();
  });

  it("中间交易日缺失仍占一个交易日，不把跨多日收益标成单日", () => {
    const points = [
      { date: "2025-01-06", close: 100 },
      { date: "2025-01-07", close: Number.NaN },
      { date: "2025-01-08", close: 110 },
    ];
    expect(periodReturnInfo(points, 1)).toBeNull();
    expect(periodReturnInfo(points, 2)).toEqual({
      value: 110 / 100 - 1,
      sessions: 2,
      startDate: "2025-01-06",
      endDate: "2025-01-08",
      complete: true,
    });
  });

  it("同一日期重复行情只计一个交易日", () => {
    const points = [
      { date: "2025-01-06", close: 100 },
      { date: "2025-01-06", close: 105 },
    ];
    expect(periodReturnInfo(points, 1)).toBeNull();
  });
});
