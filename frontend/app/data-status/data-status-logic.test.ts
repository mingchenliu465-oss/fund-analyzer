import { describe, expect, it } from "vitest";
import {
  formatStatusTime,
  moduleStatusLabel,
  moduleStatusTone,
  orUnknown,
  snapshotLabel,
} from "./data-status-logic";

describe("模块状态文案", () => {
  it("三态映射，未知值如实保留", () => {
    expect(moduleStatusLabel("available")).toBe("可用");
    expect(moduleStatusLabel("stale")).toContain("旧数据");
    expect(moduleStatusLabel("unavailable")).toBe("暂无可用数据");
    expect(moduleStatusLabel("weird")).toContain("weird");
  });

  it("语气分级", () => {
    expect(moduleStatusTone("available")).toBe("ok");
    expect(moduleStatusTone("stale")).toBe("warn");
    expect(moduleStatusTone("unavailable")).toBe("bad");
    expect(moduleStatusTone("weird")).toBe("bad");
  });
});

describe("null 如实展示", () => {
  it("orUnknown 不编造", () => {
    expect(orUnknown(null)).toBe("未登记/未知");
    expect(orUnknown(undefined)).toBe("未登记/未知");
    expect(orUnknown("")).toBe("未登记/未知");
    expect(orUnknown(0)).toBe("0");
    expect(orUnknown("2026-12-11")).toBe("2026-12-11");
  });

  it("时间格式化带时区，null 与坏值如实处理", () => {
    expect(formatStatusTime(null)).toBe("未登记/未知");
    expect(formatStatusTime("not-a-date")).toBe("not-a-date");
    const text = formatStatusTime("2026-12-12T12:00:00+00:00");
    expect(text).toContain("20:00:00");
    expect(text).toContain("北京时间");
  });

  it("快照标注", () => {
    expect(snapshotLabel(true)).toContain("快照");
    expect(snapshotLabel(false)).toBe("未标为快照");
  });
});

describe("moduleStatusLabel 读取失败", () => {
  it("状态读取失败标未知，不归类暂无数据", () => {
    expect(moduleStatusLabel("unavailable", "状态读取失败：ValueError")).toContain("读取失败");
    expect(moduleStatusLabel("unavailable", null)).toBe("暂无可用数据");
  });
});
