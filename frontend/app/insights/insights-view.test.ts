import { describe, expect, it } from "vitest";

import {
  isConcentrationUnavailable,
  isInsightsEmpty,
  isInsightsUnavailable,
  returnToneClass,
  signedCurrencyOrUnavailable,
  signedPercentOrUnavailable,
} from "./insights-view";

describe("insights 展示判定", () => {
  it("unavailable 不是 empty：有持仓但净值不可用不得误报无持仓", () => {
    expect(isInsightsEmpty("empty")).toBe(true);
    expect(isInsightsEmpty("unavailable")).toBe(false);
    expect(isInsightsUnavailable("unavailable")).toBe(true);
    expect(isInsightsUnavailable("partial")).toBe(false);
  });

  it("headline 收益 null 显示不可用，不渲染 −¥0.00 / −0.00%", () => {
    expect(signedCurrencyOrUnavailable(null)).toBe("不可用");
    expect(signedPercentOrUnavailable(null)).toBe("不可用");
    expect(signedCurrencyOrUnavailable(Number.NaN)).toBe("不可用");
  });

  it("真实收益照常带符号展示，0 是真实的 0", () => {
    expect(signedCurrencyOrUnavailable(0)).toContain("0.00");
    expect(signedCurrencyOrUnavailable(0)).not.toBe("不可用");
    expect(signedPercentOrUnavailable(-1.23)).toBe("-1.23%");
    expect(signedPercentOrUnavailable(1.23)).toBe("+1.23%");
  });

  it("null 收益用中性色，不冒充下跌", () => {
    expect(returnToneClass(null)).toBe("text-muted-foreground");
    expect(returnToneClass(1)).toBe("text-positive");
    expect(returnToneClass(-1)).toBe("text-negative");
    expect(returnToneClass(0)).toBe("text-muted-foreground");
  });

  it("集中度不可用时 HHI/占比占位 0 不得展示", () => {
    expect(isConcentrationUnavailable("unavailable", "不可用")).toBe(true);
    expect(isConcentrationUnavailable("ready", "不可用")).toBe(true);
    expect(isConcentrationUnavailable("partial", "中")).toBe(false);
    expect(isConcentrationUnavailable("ready", "低")).toBe(false);
  });
});
