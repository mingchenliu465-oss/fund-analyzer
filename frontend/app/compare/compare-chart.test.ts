import { describe, expect, it } from "vitest";

import { buildCompareChart } from "./compare-chart";
import type { NavPoint } from "@/services/fund";

const pts = (rows: [string, number][]): NavPoint[] =>
  rows.map(([date, normalized]) => ({ date, nav: normalized, normalized }));

describe("buildCompareChart", () => {
  it("两只基金都绘入：共同起点归一化为 1.0", () => {
    const chart = buildCompareChart([
      { id: "a", points: pts([["2026-01-05", 1.0], ["2026-01-06", 1.1], ["2026-01-07", 1.21]]) },
      { id: "b", points: pts([["2026-01-05", 2.0], ["2026-01-06", 1.9], ["2026-01-07", 2.2]]) },
    ]);
    expect(chart.drawableIds).toEqual(["a", "b"]);
    expect(chart.commonStart).toBe("2026-01-05");
    expect(chart.baseDates).toEqual({ a: "2026-01-05", b: "2026-01-05" });
    expect(chart.rows[0]).toEqual({ date: "2026-01-05", a: 1, b: 1 });
    expect(chart.rows[2].a).toBeCloseTo(1.21);
    expect(chart.rows[2].b).toBeCloseTo(1.1);
  });

  it("成立较晚的基金决定共同起点，老基金此前涨幅不计入", () => {
    const chart = buildCompareChart([
      // 老基金在共同起点前已涨 50%，归一化后不得把这段算进来。
      { id: "old", points: pts([["2025-01-02", 1.0], ["2026-01-05", 1.5], ["2026-01-06", 1.65]]) },
      { id: "new", points: pts([["2026-01-05", 1.0], ["2026-01-06", 0.9]]) },
    ]);
    expect(chart.commonStart).toBe("2026-01-05");
    expect(chart.rows.map((r) => r.date)).toEqual(["2026-01-05", "2026-01-06"]);
    expect(chart.rows[0].old).toBe(1);
    expect(chart.rows[1].old).toBeCloseTo(1.1);
  });

  it("净值日期错开时共用同一共同观测日为基准，绝不各用不同基准日", () => {
    // A 缺 01-06、B 缺 01-05：若各以共同起点后首个观测为基准，
    // A 以 01-07、B 以 01-06 归一化，01-08 会画成 +10% vs +32%；
    // 实际共同观测期间两者涨幅相同，必须同基准。
    const chart = buildCompareChart([
      { id: "a", points: pts([["2026-01-05", 1.0], ["2026-01-07", 1.2], ["2026-01-08", 1.32]]) },
      { id: "b", points: pts([["2026-01-06", 1.0], ["2026-01-07", 1.2], ["2026-01-08", 1.32]]) },
    ]);
    expect(chart.commonStart).toBe("2026-01-07");
    expect(chart.baseDates).toEqual({ a: "2026-01-07", b: "2026-01-07" });
    expect(chart.rows[0]).toEqual({ date: "2026-01-07", a: 1, b: 1 });
    expect(chart.rows[1].a).toBeCloseTo(1.1);
    expect(chart.rows[1].b).toBeCloseTo(1.1);
  });

  it("缺失交易日保留 null，不补造数值", () => {
    const chart = buildCompareChart([
      { id: "a", points: pts([["2026-01-05", 1.0], ["2026-01-06", 1.01], ["2026-01-07", 1.02]]) },
      { id: "b", points: pts([["2026-01-05", 1.0], ["2026-01-07", 1.05]]) },
    ]);
    expect(chart.rows[1]).toEqual({ date: "2026-01-06", a: 1.01, b: null });
  });

  it("空历史/单点基金不可绘，其余基金照常成图", () => {
    const chart = buildCompareChart([
      { id: "a", points: pts([["2026-01-05", 1.0], ["2026-01-06", 1.01]]) },
      { id: "empty", points: [] },
      { id: "single", points: pts([["2026-01-05", 1.0]]) },
    ]);
    expect(chart.drawableIds).toEqual(["a"]);
    expect(chart.rows).toHaveLength(2);
  });

  it("两只基金无共同观测日时整图不可用，不硬拼不重叠历史", () => {
    const chart = buildCompareChart([
      { id: "a", points: pts([["2025-06-03", 1.0], ["2025-06-04", 1.01], ["2025-06-05", 1.02]]) },
      // b 成立于 a 停止更新之后，两者无共同观测日。
      { id: "b", points: pts([["2026-01-05", 1.0], ["2026-01-06", 1.01]]) },
    ]);
    expect(chart.drawableIds).toEqual([]);
    expect(chart.rows).toEqual([]);
    expect(chart.commonStart).toBeNull();
  });

  it("三只中一只无共同观测日时移出该只，其余同基准绘入", () => {
    const chart = buildCompareChart([
      { id: "a", points: pts([["2026-01-05", 1.0], ["2026-01-06", 1.01], ["2026-01-07", 1.02]]) },
      { id: "b", points: pts([["2026-01-05", 2.0], ["2026-01-06", 2.02], ["2026-01-07", 2.04]]) },
      { id: "odd", points: pts([["2025-01-02", 1.0], ["2025-01-03", 1.01]]) },
    ]);
    expect(chart.drawableIds).toEqual(["a", "b"]);
    expect(chart.commonStart).toBe("2026-01-05");
  });

  it("无可绘基金时返回空图数据", () => {
    expect(buildCompareChart([])).toEqual({
      rows: [],
      baseDates: {},
      drawableIds: [],
      commonStart: null,
    });
    expect(buildCompareChart([{ id: "a", points: [] }]).rows).toEqual([]);
  });

  it("无效点（非有限/非正）被剔除，不污染归一化", () => {
    const chart = buildCompareChart([
      {
        id: "a",
        points: pts([
          ["2026-01-05", 1.0],
          ["2026-01-06", Number.NaN],
          ["2026-01-07", 0],
          ["2026-01-08", 1.1],
        ]),
      },
    ]);
    expect(chart.rows.map((r) => r.date)).toEqual(["2026-01-05", "2026-01-08"]);
    expect(chart.rows[1].a).toBeCloseTo(1.1);
  });
});

describe("buildCompareChart 规模", () => {
  it("多只基金无共同日时不指数爆炸，快速返回空图", () => {
    const inputs = Array.from({ length: 24 }, (_, i) => ({
      id: `f${i}`,
      points: pts([
        [`20${10 + i}-01-05`, 1.0],
        [`20${10 + i}-01-06`, 1.01],
      ]),
    }));
    const start = performance.now();
    const chart = buildCompareChart(inputs);
    expect(chart.drawableIds).toEqual([]);
    expect(performance.now() - start).toBeLessThan(1000);
  });
});
