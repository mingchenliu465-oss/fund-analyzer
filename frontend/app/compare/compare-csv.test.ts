import { describe, expect, it } from "vitest";
import {
  buildCompareCsv,
  canExportCompareCsv,
  normalizeSize,
} from "./compare-csv";

const ok = { code: "000001", name: "华夏成长", loading: false, error: null, hasDetail: true };

describe("compare csv", () => {
  it("加载中/失败/缺详情/空列表不可导出", () => {
    expect(canExportCompareCsv([ok])).toBe(true);
    expect(canExportCompareCsv([])).toBe(false);
    expect(canExportCompareCsv([{ ...ok, loading: true }])).toBe(false);
    expect(canExportCompareCsv([{ ...ok, error: "加载失败" }])).toBe(false);
    expect(canExportCompareCsv([{ ...ok, hasDetail: false }])).toBe(false);
  });

  it("规模占位符按不可用", () => {
    expect(normalizeSize("-")).toBeNull();
    expect(normalizeSize(" - ")).toBeNull();
    expect(normalizeSize("")).toBeNull();
    expect(normalizeSize("12.3亿")).toBe("12.3亿");
  });

  it("代码前导零与缺失留空原样保留在 CSV 文本", () => {
    const csv = buildCompareCsv([ok], [{ label: "年收益", cells: [""] }]);
    expect(csv).toContain('"000001"');
    expect(csv.split("\r\n")[2]).toBe('"年收益",""');
  });
});
