import { describe, expect, it } from "vitest";

import { formatSnapshotAt, freshnessMeta, provenanceRowText } from "./data-freshness";

describe("freshnessMeta 五态", () => {
  it.each([
    ["fresh", "更新正常"],
    ["stale", "更新滞后"],
    ["inactive", "长期未更新"],
    ["unavailable", "暂无可用数据"],
    ["unknown", "新鲜度未知"],
  ])("%s -> %s", (status, label) => {
    const meta = freshnessMeta(status);
    expect(meta.key).toBe(status);
    expect(meta.label).toBe(label);
    expect(meta.description.length).toBeGreaterThan(0);
  });

  it("缺失或未识别状态降级为 unknown，绝不冒充 fresh", () => {
    for (const status of [null, undefined, "", "FRESH", "live", "constructor", "toString", "__proto__"]) {
      expect(freshnessMeta(status).key).toBe("unknown");
    }
  });

  it("stale 说明不把滞后说成快照", () => {
    expect(freshnessMeta("stale").description).not.toContain("快照");
  });
});

describe("formatSnapshotAt", () => {
  it("截断到分钟并把 T 换成空格", () => {
    expect(formatSnapshotAt("2026-12-12T14:30:45+08:00")).toBe("2026-12-12 14:30");
  });

  it("缺失时返回 null，不用当前时间补齐", () => {
    expect(formatSnapshotAt(null)).toBeNull();
    expect(formatSnapshotAt(undefined)).toBeNull();
    expect(formatSnapshotAt("")).toBeNull();
  });
});

describe("formatSnapshotAt 时区", () => {
  it("UTC 时间戳转换为北京时间", () => {
    expect(formatSnapshotAt("2026-12-11T18:30:00Z")).toBe("2026-12-12 02:30");
  });
});


describe("provenanceRowText 按模块来源披露", () => {
  it("来源/抓取时间/数据截至分开写，抓取时间转北京时间", () => {
    const text = provenanceRowText({
      module: "nav",
      label: "净值与收益/风险指标",
      source: "东方财富（AKShare fund_open_fund_info_em，单位净值+累计净值）",
      fetchedAt: "2026-12-12T06:30:00Z",
      asOf: "2026-12-11",
      note: "收益按累计净值计算。",
    });
    expect(text).toContain("来源：东方财富");
    expect(text).toContain("抓取时间：2026-12-12 14:30");
    expect(text).toContain("数据截至：2026-12-11");
    expect(text).toContain("收益按累计净值计算。");
  });

  it("缺失来源/抓取时间写未知，不用数据截至或当前时间补齐", () => {
    const text = provenanceRowText({
      module: "holdings",
      label: "前十大持仓",
      source: null,
      fetchedAt: null,
      asOf: "2026年2季度股票投资明细",
      note: "持仓数据暂未取到。",
    });
    expect(text).toContain("来源：未知");
    expect(text).toContain("抓取时间：未知");
    expect(text).toContain("数据截至：2026年2季度股票投资明细");
  });

  it("持仓/行业报告期缺失明说数据截至未知，基本信息不硬凑", () => {
    const holdings = provenanceRowText({
      module: "holdings", label: "前十大持仓", source: "东方财富",
      fetchedAt: "2026-12-12T06:30:00Z", asOf: null, note: null,
    });
    expect(holdings).toContain("数据截至：未知");
    const basic = provenanceRowText({
      module: "basic", label: "基本信息", source: "东方财富",
      fetchedAt: "2026-12-12T06:30:00Z", asOf: null, note: null,
    });
    expect(basic).not.toContain("数据截至");
  });
});
