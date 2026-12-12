import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  COMMENTARY_SECTIONS,
  apiErrorMessage,
  extractApiDetail,
  isCommentaryUnavailable,
  isServiceUnavailableError,
  comparableIntervalLabel,
  countConclusions,
  createLatestRequestGuard,
  fetchUntilNonEmpty,
  formatCurrency,
  formatPercent,
  formatPercentValue,
  FUND_DETAIL_MAX_RETRIES,
  fundDetailRetryDelay,
  isFundNotFoundError,
  parsePositiveNumber,
  plainBacktestSummary,
  plainHistoryFrequencySummary,
  realizedProfit,
  resolvePortfolioOverviewState,
  shouldRetryFundDetail,
  sumNullable,
  todayInShanghai,
  profitToneClass,
  escapeCsvCell,
  validateHoldingEditForm,
  validateSellForm,
  validateTradeDate,
  type PortfolioOverview,
} from "./fund";

describe("交易表单校验", () => {
  const today = "2026-03-01";
  const edit = { buyDate: "2026-02-28", buyAmount: "100", buyNav: "1.25", shares: "80", fee: "" };
  const sell = {
    buyDate: edit.buyDate,
    sellDate: today,
    sellNav: "1.5",
    useManualAmount: false,
    sellAmount: "1abc",
  };

  it("只接受完整的有限正数", () => {
    expect(parsePositiveNumber("1.25")).toBe(1.25);
    for (const raw of ["", " ", "0", "-1", "1abc", "Infinity", "NaN", "1e999"]) {
      expect(parsePositiveNumber(raw)).toBeNull();
    }
  });

  it("日期必须真实、格式完整且不晚于今天", () => {
    expect(validateTradeDate(today, "买入日期", today)).toBeNull();
    expect(validateTradeDate("2024-02-29", "买入日期", today)).toBeNull();
    for (const raw of ["", "2026-2-01", "2026-02-30", "2026-03-02", "0000-01-01"]) {
      expect(validateTradeDate(raw, "买入日期", today)).toContain("买入日期");
    }
  });

  it("编辑时转换数值，空手续费按零处理", () => {
    expect(validateHoldingEditForm(edit, today)).toEqual({
      value: { buy_date: edit.buyDate, buy_amount: 100, buy_nav: 1.25, shares: 80, fee: 0 },
    });
    expect(validateHoldingEditForm({ ...edit, fee: "0.5" }, today)).toMatchObject({ value: { fee: 0.5 } });
  });

  it("编辑错误指明具体字段", () => {
    for (const [field, raw, label] of [
      ["buyDate", "2026-02-30", "买入日期"],
      ["buyAmount", "0", "买入金额"],
      ["buyNav", "1abc", "买入净值"],
      ["shares", "-1", "份额"],
      ["fee", "-1", "手续费"],
      ["fee", "Infinity", "手续费"],
      ["fee", "1abc", "手续费"],
    ]) {
      expect(validateHoldingEditForm({ ...edit, [field]: raw }, today)).toEqual({
        error: expect.stringContaining(label),
      });
    }
  });

  it("自动计算时忽略手动金额，允许同日卖出", () => {
    expect(validateSellForm({ ...sell, sellDate: sell.buyDate }, today)).toEqual({
      value: { sell_date: sell.buyDate, sell_nav: 1.5, sell_amount: null },
    });
  });

  it("手动登记时必须提供有效正金额", () => {
    const manual = { ...sell, useManualAmount: true };
    expect(validateSellForm({ ...manual, sellAmount: "119.5" }, today)).toEqual({
      value: { sell_date: today, sell_nav: 1.5, sell_amount: 119.5 },
    });
    for (const raw of ["", "0", "-1", "1abc", "Infinity", "NaN"]) {
      expect(validateSellForm({ ...manual, sellAmount: raw }, today)).toEqual({
        error: expect.stringContaining("卖出金额"),
      });
      expect(validateSellForm({ ...sell, sellNav: raw }, today)).toEqual({
        error: expect.stringContaining("卖出净值"),
      });
    }
  });

  it("卖出日期不能早于买入日期或晚于今天", () => {
    for (const sellDate of ["2026-02-27", "2026-03-02", "2026-02-30"]) {
      expect(validateSellForm({ ...sell, sellDate }, today)).toEqual({
        error: expect.stringContaining("卖出日期"),
      });
    }
  });
});

describe("comparableIntervalLabel", () => {
  it("起止日齐全时显示可比区间", () => {
    expect(comparableIntervalLabel("2025-01-02", "2025-12-31")).toBe("2025-01-02 至 2025-12-31");
  });

  it("任一日期为 null 时不显示区间", () => {
    expect(comparableIntervalLabel(null, "2025-12-31")).toBeNull();
    expect(comparableIntervalLabel("2025-01-02", null)).toBeNull();
    expect(comparableIntervalLabel(null, null)).toBeNull();
  });

  it("任一日期为空串时不显示区间", () => {
    expect(comparableIntervalLabel("", "2025-12-31")).toBeNull();
    expect(comparableIntervalLabel("2025-01-02", "")).toBeNull();
  });
});

// 持仓页周期切换/连续刷新竞态：旧响应（成功或失败）不得覆盖新选择。
describe("createLatestRequestGuard", () => {
  it("请求序号逐次递增，只有最新发出的序号有效", () => {
    const guard = createLatestRequestGuard();
    expect(guard.isLatest(0)).toBe(false);
    const first = guard.next();
    expect(guard.isLatest(first)).toBe(true);
    const second = guard.next();
    expect(second).toBe(first + 1);
    expect(guard.isLatest(first)).toBe(false);
    expect(guard.isLatest(second)).toBe(true);
    expect(guard.isLatest(second + 1)).toBe(false);
  });

  it("不同请求流的序号互不影响", () => {
    const history = createLatestRequestGuard();
    const attribution = createLatestRequestGuard();
    const historyToken = history.next();
    const attributionToken = attribution.next();
    history.next();
    expect(history.isLatest(historyToken)).toBe(false);
    expect(attribution.isLatest(attributionToken)).toBe(true);
  });
});

describe("resolvePortfolioOverviewState", () => {
  const portfolio: PortfolioOverview = {
    holdingCount: 1,
    totalAssets: 100,
    todayReturn: null,
    todayReturnPct: null,
    cumulativeReturn: null,
    cumulativeReturnPct: null,
    allocation: [],
    riskLevel: null,
    riskScore: null,
  };
  const query = { isPending: false, isError: false, data: portfolio };

  it("首次加载且无数据时返回 loading", () => {
    expect(resolvePortfolioOverviewState({ ...query, isPending: true, data: undefined })).toBe("loading");
  });

  it("请求失败且无数据时返回 error", () => {
    expect(resolvePortfolioOverviewState({ ...query, isError: true, data: undefined })).toBe("error");
  });

  it("持仓数为 0 时返回 empty，优先于总资产缺失", () => {
    const data = { ...portfolio, holdingCount: 0, totalAssets: null };
    expect(resolvePortfolioOverviewState({ ...query, data })).toBe("empty");
  });

  it("确有持仓但总资产无法计算时返回 incomplete", () => {
    const data = { ...portfolio, totalAssets: null };
    expect(resolvePortfolioOverviewState({ ...query, data })).toBe("incomplete");
  });

  it("确有持仓且真实市值为 0 时返回 ready", () => {
    const data = { ...portfolio, totalAssets: 0 };
    expect(resolvePortfolioOverviewState({ ...query, data })).toBe("ready");
  });

  it("后台刷新失败时继续展示已有的完整持仓数据", () => {
    expect(resolvePortfolioOverviewState({ ...query, isError: true })).toBe("ready");
  });
});

// 排行/同类冷启动等待：成功空响应是真空，全部失败必须抛错，
// 否则页面会把后端不可用误报成「暂无数据」且无重试入口。
describe("fetchUntilNonEmpty 区分真空与失败", () => {
  it("首试非空立即返回，不再重试", async () => {
    const fn = vi.fn(async () => [1]);
    await expect(fetchUntilNonEmpty(fn, 3, 0)).resolves.toEqual([1]);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("先空后非空，拿到非空结果立即返回", async () => {
    const fn = vi.fn(async () => [1]).mockResolvedValueOnce([]);
    await expect(fetchUntilNonEmpty(fn, 3, 0)).resolves.toEqual([1]);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("全部请求成功但结果为空，尝试完后返回空数组", async () => {
    const fn = vi.fn(async () => [] as number[]);
    await expect(fetchUntilNonEmpty(fn, 3, 0)).resolves.toEqual([]);
    expect(fn).toHaveBeenCalledTimes(3);
  });

  it("全部请求失败，抛出最后一次错误", async () => {
    const lastError = new Error("最后一次失败");
    const fn = vi
      .fn(async () => [1])
      .mockRejectedValueOnce(new Error("首次失败"))
      .mockRejectedValueOnce(lastError);
    await expect(fetchUntilNonEmpty(fn, 2, 0)).rejects.toBe(lastError);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("先失败后成功返回空数组，不抛错", async () => {
    const fn = vi.fn(async () => [] as number[]).mockRejectedValueOnce(new Error("首次失败"));
    await expect(fetchUntilNonEmpty(fn, 2, 0)).resolves.toEqual([]);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("先成功返回空数组后失败，仍返回空数组", async () => {
    const fn = vi
      .fn(async () => [] as number[])
      .mockResolvedValueOnce([])
      .mockRejectedValueOnce(new Error("最后一次失败"));
    await expect(fetchUntilNonEmpty(fn, 2, 0)).resolves.toEqual([]);
    expect(fn).toHaveBeenCalledTimes(2);
  });
});

describe("realizedProfit", () => {
  it("按卖出金额与成本计算盈亏，收益率以百分数表示", () => {
    expect(realizedProfit(100, 125)).toEqual({ profit: 25, profitPct: 25 });
  });

  it("成本或卖出金额缺失、非有限时不计算盈亏", () => {
    for (const missing of [null, undefined, Number.NaN, Infinity, -Infinity]) {
      expect(realizedProfit(missing, 100)).toBeNull();
      expect(realizedProfit(100, missing)).toBeNull();
    }
  });

  it("成本非正时只计算金额", () => {
    expect(realizedProfit(0, 50)).toEqual({ profit: 50, profitPct: null });
    expect(realizedProfit(-10, 50)).toEqual({ profit: 60, profitPct: null });
  });

  it("保留真实的零盈亏和零卖出金额", () => {
    expect(realizedProfit(100, 100)).toEqual({ profit: 0, profitPct: 0 });
    expect(realizedProfit(100, 0)).toEqual({ profit: -100, profitPct: -100 });
  });
});

describe("sumNullable", () => {
  it("所有金额可用时求和", () => {
    expect(sumNullable([10, 0, -3])).toBe(7);
  });

  it("任一金额缺失或非有限时不返回部分和", () => {
    for (const missing of [null, undefined, Number.NaN, Infinity, -Infinity]) {
      expect(sumNullable([10, missing, 20])).toBeNull();
    }
  });

  it("空数组的总和为零", () => {
    expect(sumNullable([])).toBe(0);
  });
});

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

describe("countConclusions（回测总览的结论分布）", () => {
  it("按结论原文计数，不合并、不改名", () => {
    const combos = [
      { conclusion: "不成立" },
      { conclusion: "不成立" },
      { conclusion: "证据不足" },
      { conclusion: "成立" },
      { conclusion: "不成立" },
      { conclusion: "证据不足" },
    ];
    expect(countConclusions(combos)).toEqual({ 不成立: 3, 证据不足: 2, 成立: 1 });
  });

  it("空组合返回空对象", () => {
    expect(countConclusions([])).toEqual({});
  });
});

describe("plainBacktestSummary（结论总览的白话复述，只复述计数）", () => {
  it("0 成立且有不成立时，明说没通过检验，数字来自动态计数", () => {
    const text = plainBacktestSummary({ 不成立: 4, 证据不足: 2 }, 6);
    expect(text).toContain("共检验了 6 种搭配：0 种成立、4 种不成立、2 种证据不足");
    expect(text).toContain("没通过检验");
  });

  it("全部成立时只陈述每种都跑赢，不造新判定词", () => {
    const text = plainBacktestSummary({ 成立: 6 }, 6);
    expect(text).toContain("6 种成立、0 种不成立、0 种证据不足");
    expect(text).toContain("每种搭配都跑赢了买入持有");
    expect(text).not.toContain("没通过检验");
  });

  it("混合情形只报计数，不下合并结论、不推荐最优", () => {
    const text = plainBacktestSummary({ 成立: 2, 不成立: 3, 证据不足: 1 }, 6);
    expect(text).toContain("2 种成立、3 种不成立、1 种证据不足");
    expect(text).not.toContain("没通过检验");
    expect(text).not.toContain("每种搭配都跑赢");
    expect(text).not.toContain("最优");
    expect(text).not.toContain("推荐");
  });
});

describe("formatCurrency", () => {
  it("带千分位与两位小数", () => {
    expect(formatCurrency(1234.5)).toBe("¥1,234.50");
    expect(formatCurrency(0)).toBe("¥0.00");
  });
});

describe("plainHistoryFrequencySummary 只复述数字，不加对未来的判断", () => {
  const base = {
    code: "161725",
    name: "测试基金",
    status: "ok" as const,
    refusal_reason: null,
    evidence: "足" as const,
    evidence_reason: null,
    data_start: "2015-05-27",
    data_end: "2026-11-06",
    dropped_rows: 0,
    origins_6m: 2656,
    origins_12m: 2530,
    non_overlapping_blocks_12m: 11,
    positive_6m: { freq: 0.5184, count: 1377, n: 2656 },
    positive_12m: { freq: 0.5569, count: 1409, n: 2530 },
    drawdown_exceed_12m: {
      "5": { freq: 0.9579, count: 2423, n: 2530 },
      "10": { freq: 0.7645, count: 1934, n: 2530 },
      "15": { freq: 0.3139, count: 794, n: 2530 },
    },
    payback_5pct: {
      origins: 2785,
      events: 2036,
      recovered: 1275,
      unrecovered: 761,
      unrecovered_share: 0.3738,
      median_days: 108,
      p75_days: 169,
      p90_days: 290,
      evidence: "足" as const,
    },
    yearly: [],
    disclosures: [],
  };

  it("正常报告复述三个核心数字", () => {
    const text = plainHistoryFrequencySummary(base);
    expect(text).toContain("55.7%");
    expect(text).toContain("1409/2530");
    expect(text).toContain("76.4%");
    expect(text).toContain("37.4%");
    expect(text).not.toContain("证据不足");
  });

  it("先解释起点是什么，两个比例同批时明说同一批", () => {
    const text = plainHistoryFrequencySummary(base);
    expect(text).toContain("就在那天买入");
    expect(text).toContain("同一批起点");
  });

  it("证据不足时追加降级句", () => {
    const text = plainHistoryFrequencySummary({ ...base, evidence: "不足" as const });
    expect(text).toContain("只能写证据不足");
  });

  it("拒绝出结论时原样返回拒绝原因", () => {
    const text = plainHistoryFrequencySummary({
      ...base,
      status: "refused" as const,
      refusal_reason: "可用历史仅约 1.5 年，不足 3 年，按数据纪律拒绝出结论",
    });
    expect(text).toContain("不足 3 年");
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

describe("profitToneClass / todayInShanghai / escapeCsvCell", () => {
  it("真实零盈亏中性，正红负绿，缺失中性", () => {
    expect(profitToneClass(0)).toBe("");
    expect(profitToneClass(1)).toBe("text-positive");
    expect(profitToneClass(-1)).toBe("text-negative");
    expect(profitToneClass(null)).toBe("");
  });

  it("北京时间凌晨按上海日期，不用 UTC 日期", () => {
    // 2026-12-11T16:30Z = 北京时间 2026-12-12 00:30
    expect(todayInShanghai(new Date("2026-12-11T16:30:00Z"))).toBe("2026-12-12");
  });

  it("CSV 公式注入防护且不改纯数字百分比", () => {
    expect(escapeCsvCell("=HYPERLINK(\"x\")")).toBe('"\'=HYPERLINK(""x"")"');
    expect(escapeCsvCell("-1.23%")).toBe('"-1.23%"');
    expect(escapeCsvCell("普通基金")).toBe('"普通基金"');
    // 前导空白/竖线同样能触发表格公式解析，不得绕过。
    expect(escapeCsvCell(" =2+2")).toBe("\"' =2+2\"");
    expect(escapeCsvCell("|calc")).toBe("\"'|calc\"");
    // 制表符/回车开头本身是危险前缀；非规范数字不豁免。
    expect(escapeCsvCell("\t普通基金")).toBe("\"'\t普通基金\"");
    expect(escapeCsvCell("\r普通基金")).toBe("\"'\r普通基金\"");
    expect(escapeCsvCell("+1%%")).toBe("\"'+1%%\"");
    expect(escapeCsvCell("-1.2.3")).toBe("\"'-1.2.3\"");
    expect(escapeCsvCell("1,234.56")).toBe('"1,234.56"');
  });

  it("持仓数为 0 但总资产为正时判 incomplete 不判 empty", () => {
    const data = {
      holdingCount: 0,
      totalAssets: 10000,
      todayReturn: null,
      todayReturnPct: null,
      cumulativeReturn: null,
      cumulativeReturnPct: null,
      allocation: [],
      riskLevel: null,
      riskScore: null,
    } as PortfolioOverview;
    expect(
      resolvePortfolioOverviewState({ isPending: false, isError: false, data })
    ).toBe("incomplete");
  });
});


describe("503 诚实错误文案", () => {
  const unavailable = new ApiError(
    'API /api/funds/search?q=x returned 503: {"detail":"基金列表数据暂时不可用，请稍后重试"}',
    503
  );

  it("识别 503 为数据暂时不可用", () => {
    expect(isServiceUnavailableError(unavailable)).toBe(true);
    expect(isServiceUnavailableError(new ApiError("nope", 404))).toBe(false);
    expect(isServiceUnavailableError(new Error("boom"))).toBe(false);
  });

  it("提取后端 detail 原话，不把内部格式抛给用户", () => {
    expect(extractApiDetail(unavailable)).toBe("基金列表数据暂时不可用，请稍后重试");
    expect(apiErrorMessage(unavailable)).toBe("基金列表数据暂时不可用，请稍后重试");
    expect(apiErrorMessage(unavailable)).not.toContain("API /api");
  });

  it("无 detail 时给中性兜底，超时保留超时说明", () => {
    expect(apiErrorMessage(new ApiError("API /x returned 500: oops", 500))).toBe(
      "数据暂时不可用，请稍后重试"
    );
    expect(apiErrorMessage(new Error("请求超时（30秒）: /x"))).toContain("请求超时");
    expect(extractApiDetail(new Error("plain"))).toBeNull();
  });
});

describe("commentary 中性展示标题", () => {
  it("suitable_for/suggestion 只用历史风险特征/指标说明标题", () => {
    const titles = Object.fromEntries(COMMENTARY_SECTIONS.map((s) => [s.key, s.title]));
    expect(titles.suitable_for).toBe("历史风险特征");
    expect(titles.suggestion).toBe("指标说明");
    for (const { title } of COMMENTARY_SECTIONS) {
      expect(title).not.toContain("适合");
      expect(title).not.toContain("建议");
    }
  });

  it("后端占位文案判定为暂时不可用", () => {
    expect(
      isCommentaryUnavailable({
        performance: "未找到基金代码 000001 的数据。",
        risk_warning: "暂无数据",
        suitable_for: "暂无数据",
        suggestion: "请确认基金代码是否正确。",
      })
    ).toBe(true);
    expect(
      isCommentaryUnavailable({
        performance: "测试基金 近一年收益率 +1.00%，录得正收益。",
        risk_warning: "最大回撤 -1.0%。",
        suitable_for: "风险等级为「低」。",
        suggestion: "指标说明。",
      })
    ).toBe(false);
  });
});
