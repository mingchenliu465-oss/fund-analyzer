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

  it("过滤非正和非有限收盘价后再判断实际交易日数", () => {
    const points = [0, 100, -1, Number.NaN, 110, Infinity].map((close, index) => ({
      date: `2025-01-0${index + 1}`,
      close,
    }));
    expect(periodReturnInfo(points, 5)).toEqual({
      value: 110 / 100 - 1,
      sessions: 1,
      startDate: "2025-01-02",
      endDate: "2025-01-05",
      complete: false,
    });
  });
});
