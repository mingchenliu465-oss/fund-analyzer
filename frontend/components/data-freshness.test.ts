import { describe, expect, it } from "vitest";

import { formatSnapshotAt, freshnessMeta } from "./data-freshness";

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
