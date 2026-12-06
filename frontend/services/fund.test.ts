import { describe, expect, it } from "vitest";

import {
  ApiError,
  FUND_DETAIL_MAX_RETRIES,
  formatCurrency,
  formatPercent,
  formatPercentValue,
  fundDetailRetryDelay,
  isFundNotFoundError,
  shouldRetryFundDetail,
} from "./fund";

// 两种百分比语义必须分清（这是"首页累计收益率被放大 100 倍"的根因）：
// - formatPercent      接收小数比率：0.9802 -> +98.02%
// - formatPercentValue 接收百分数：  98.02  -> +98.02%（后端所有 *_pct 字段）
describe("formatPercent / formatPercentValue 语义不得混用", () => {
  it("同一个涨幅用对函数时结果一致", () => {
    expect(formatPercent(0.9802)).toBe("+98.02%");
    expect(formatPercentValue(98.02)).toBe("+98.02%");
    expect(formatPercent(0.9802)).toBe(formatPercentValue(98.02));
  });

  it("负数不加正号", () => {
    expect(formatPercent(-0.05)).toBe("-5.00%");
    expect(formatPercentValue(-5)).toBe("-5.00%");
  });

  it("零就是 0.00%，不带符号", () => {
    expect(formatPercent(0)).toBe("0.00%");
    expect(formatPercentValue(0)).toBe("0.00%");
  });
});

describe("缺失值必须显示为 —，不得伪装成 0", () => {
  it("null / undefined / NaN 都返回 —", () => {
    for (const missing of [null, undefined, Number.NaN]) {
      expect(formatPercent(missing)).toBe("—");
      expect(formatPercentValue(missing)).toBe("—");
      expect(formatCurrency(missing)).toBe("—");
    }
  });
});

describe("formatCurrency", () => {
  it("带千分位与两位小数", () => {
    expect(formatCurrency(1234.5)).toBe("¥1,234.50");
    expect(formatCurrency(0)).toBe("¥0.00");
  });
});

// 详情页冷启动误报"未找到基金"的根因：把任何失败都当成 404。
// 只有接口真正返回 HTTP 404 才是未找到；超时/网络/5xx/中止都属于暂时性失败。
describe("基金详情错误分类：只有 HTTP 404 才算未找到", () => {
  it("ApiError 404 判定为未找到", () => {
    expect(isFundNotFoundError(new ApiError("not found", 404))).toBe(true);
  });

  it("非 404 的 ApiError（5xx/4xx）不算未找到", () => {
    for (const status of [400, 401, 403, 429, 500, 502, 503, 504]) {
      expect(isFundNotFoundError(new ApiError(`status ${status}`, status))).toBe(false);
    }
  });

  it("超时、网络错误、请求中止等普通错误不算未找到", () => {
    expect(isFundNotFoundError(new Error("请求超时（30秒）"))).toBe(false);
    expect(isFundNotFoundError(new TypeError("Failed to fetch"))).toBe(false);
    expect(isFundNotFoundError(new DOMException("aborted", "AbortError"))).toBe(false);
    expect(isFundNotFoundError(null)).toBe(false);
    expect(isFundNotFoundError(undefined)).toBe(false);
  });
});

describe("基金详情重试策略：非 404 失败退避重试，最多再试 3 次", () => {
  it("404 立即放弃，不重试", () => {
    expect(shouldRetryFundDetail(0, new ApiError("not found", 404))).toBe(false);
  });

  it("暂时性失败在前 3 次失败后继续重试，第 4 次失败后停止", () => {
    const timeout = new Error("请求超时");
    expect(FUND_DETAIL_MAX_RETRIES).toBe(3);
    for (let failed = 0; failed < FUND_DETAIL_MAX_RETRIES; failed++) {
      expect(shouldRetryFundDetail(failed, timeout)).toBe(true);
    }
    expect(shouldRetryFundDetail(FUND_DETAIL_MAX_RETRIES, timeout)).toBe(false);
  });

  it("5xx 与网络错误同样会重试", () => {
    expect(shouldRetryFundDetail(0, new ApiError("bad gateway", 502))).toBe(true);
    expect(shouldRetryFundDetail(0, new TypeError("Failed to fetch"))).toBe(true);
  });

  it("退避间隔依次为 1s、2s、4s", () => {
    expect([0, 1, 2].map(fundDetailRetryDelay)).toEqual([1000, 2000, 4000]);
  });
});
