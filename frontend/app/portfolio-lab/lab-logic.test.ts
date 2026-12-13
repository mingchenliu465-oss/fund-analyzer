import { afterEach, describe, expect, it, vi } from "vitest";
import {
  apiErrorMessage, simulatePortfolioLab, type PortfolioLabResult,
} from "@/services/fund";
import {
  buildLabCsv, buildLabReport, buildLabSearch, buildPayload, equalWeights, labFilename,
  labSummary, labTables, parseLabParams, parseScenarios, serializeScenarios, validateWeights,
} from "./lab-logic";

const link = "?items=110022:60,161725:40&range=3Y&rebalance=monthly&amount=100000";
const { draft } = parseLabParams(link);
const payload = {
  items: [{ code: "110022", weight: 0.6 }, { code: "161725", weight: 0.4 }],
  range: "3Y", rebalance: "monthly", hypothetical_amount: 100000,
} as const;
const scenario = { name: "情景一", ...draft };
const now = new Date("2026-12-11T16:01:02Z");

describe("组合参数", () => {
  it("有效链接预填并自动运行，百分数仅在发送时换算", () => {
    expect(parseLabParams(link).autoRun).toBe(true);
    expect(buildLabSearch(draft)).toBe(link);
    expect(buildPayload(draft)).toEqual(payload);
    expect(parseLabParams(encodeURI(link).replaceAll(":", "%3A").replace(",", "%2C")).draft).toEqual(draft);
    expect(parseLabParams("")).toMatchObject({ draft: { items: [], amount: "100000" }, autoRun: false, warnings: [] });
  });

  it.each([
    ["39.9", 0.399], ["40.1", 0.401], ["39.965", 0.39965], ["40", 0.4],
  ] as const)("容差内保留权重 %s 和余额", (percent, weight) => {
    const items = [draft.items[0], { code: "000001", percent }];
    expect(validateWeights(items).error).toBe("");
    expect(buildPayload({ ...draft, items })?.items[1].weight).toBe(weight);
  });

  it.each(["39.89999", "40.1001", "0", "-1", "", "NaN", "Infinity", "0x28", "40%"])("禁止无效权重 %s", (percent) => {
    const items = [draft.items[0], { code: "000001", percent }];
    expect(validateWeights(items).error).toBeTruthy();
    expect(buildPayload({ ...draft, items })).toBeNull();
  });

  it("校验代码、数量、差额方向和等权舍入", () => {
    const items = Array.from({ length: 7 }, (_, i) => ({ code: `00000${i}`, percent: "" }));
    for (const n of [2, 3, 4, 5, 6]) {
      expect(validateWeights(equalWeights(items.slice(0, n)))).toEqual({ total: 100, difference: 0, error: "" });
    }
    for (const rows of [[], items.slice(0, 1), items, [items[0], items[0]], [items[0], { code: "12A", percent: "" }]]) {
      expect(validateWeights(equalWeights(rows)).error).toBeTruthy();
    }
    expect(validateWeights(draft.items.slice(0, 1)).difference).toBe(-40);
    expect(validateWeights([...draft.items, { code: "000001", percent: "2" }]).difference).toBe(2);
  });

  it("非法项和重复代码不污染有效输入，也不静默运行", () => {
    const parsed = parseLabParams("?items=110022:60,110022:5,xxxx:40,000000:-1,161725:40&range=X&rebalance=constructor&amount=1e10");
    expect(parsed.draft).toEqual({ ...draft, rebalance: "none" });
    expect(parsed.warnings).toHaveLength(4);
    expect(parsed.autoRun).toBe(false);
    expect(parseLabParams("?items=000001:50,000002:45").autoRun).toBe(false);
    expect(parseLabParams("?items=000001:50,000002:50&amount=1000000000").autoRun).toBe(true);
    for (const amount of ["", "0", "-1", "1000000000.01", "Infinity"]) {
      expect(buildPayload({ ...draft, amount })).toBeNull();
    }
  });
});

describe("情景存储", () => {
  it("仅存输入字段，可同时保存多个名称", () => {
    const rich = { ...scenario, metrics: {}, items: draft.items.map((i) => ({ ...i, name: "基金名" })) };
    const second = { ...scenario, name: "情景二" };
    const raw = serializeScenarios([rich, second]);
    expect(JSON.parse(raw)).toEqual([scenario, second]);
    expect(parseScenarios(raw)).toEqual({ scenarios: [scenario, second], corrupt: false });
  });

  it("坏 JSON、无效字段和重复名称不影响其他情景", () => {
    expect(parseScenarios(null)).toEqual({ scenarios: [], corrupt: false });
    for (const raw of ["{", "{}", "null", "1", ""]) {
      expect(parseScenarios(raw)).toEqual({ scenarios: [], corrupt: true });
    }
    const records = [null, { ...scenario, items: [null] }, { ...scenario, name: " " },
      { ...scenario, amount: -1 }, { ...scenario, rebalance: "weekly" }, scenario, scenario];
    expect(parseScenarios(JSON.stringify(records))).toEqual({ scenarios: [scenario], corrupt: true });
  });
});

function result(): PortfolioLabResult {
  return {
    status: "ok", reason: null, requested_range: "3Y", requested_start_date: "2023-12-11",
    requested_end_date: "2026-12-11", common_start_date: "2026-11-30", common_end_date: "2026-12-01",
    common_observations: 2, min_common_observations: 2, hypothetical_amount: 100000,
    rebalance: "monthly", rebalance_dates: ["2026-12-01"], generated_at: now.toISOString(),
    funds: payload.items.map(({ code, weight }, i) => ({
      code, name: i ? ' =SUM(1,2)"' : "甲|基金\n# 标题", status: "available", unavailable_reason: null,
      nav_status: "fresh", data_start: "2020-01-01", data_end: "2026-12-01", observations_total: 1100,
      observations_in_range: 700, observations_common: 2, dropped_by_intersection: 698,
      in_range_start: "2026-11-30", in_range_end: "2026-12-01", duplicates_removed: 0, invalid_rows_removed: 0,
      target_weight: weight, start_weight: weight, end_weight: weight, end_value: 99000 * weight,
      contribution: i ? -0.01 : 0, standalone_total_return: i ? -0.025 : 0,
    })),
    metrics: {
      start_value: 100000, end_value: 99000, start_balance: 0, end_balance: 0,
      total_return: -0.01, annualized_return: null, annualized_volatility: null, volatility_sample_count: 1,
      max_drawdown: -0.01, max_drawdown_peak_date: "2026-11-30", max_drawdown_trough_date: "2026-12-01",
    },
    drawdown_episodes: [{
      peak_date: "2026-11-30", trough_date: "2026-12-01", max_drawdown: -0.01, decline_days: 1,
      recovered: false, recovery_days: null, recovery_date: null, underwater_days: 1, note: null,
    }],
    yearly: [{ year: 2026, base_date: null, start_date: "2026-11-30", end_date: "2026-12-01", return: null, partial: true }],
    series: [{ date: "2026-11-30", value: 100000, normalized: 100 }, { date: "2026-12-01", value: 99000, normalized: 99 }],
    weight_snapshots: [],
    correlation: { codes: ["110022", "161725"], matrix: [[1, null], [null, 1]], sample_counts: [[3, 1], [1, 3]] },
    definitions: ["口径原文。", "![示例](x)"],
  };
}

describe("导出", () => {
  it("交集为空时保留真实零值，有不可用基金时整组交集和再平衡均未计算", () => {
    const r = result();
    r.status = "not_comparable";
    r.metrics = r.correlation = null;
    r.series = [];
    r.common_start_date = r.common_end_date = null;
    r.common_observations = 0;
    r.rebalance_dates = [];
    for (const fund of r.funds) {
      fund.observations_common = 0;
      fund.dropped_by_intersection = fund.observations_in_range;
    }
    expect(Object.fromEntries(labSummary(r))["共同观测数"]).toContain("0 个");
    expect(labTables(r)[0].rows[0].slice(3, 5)).toEqual([0, 700]);

    r.funds[1].observations_in_range = null;
    r.funds[1].status = "unavailable";
    r.funds[1].unavailable_reason = "净值数据获取失败";
    expect(Object.fromEntries(labSummary(r))).toMatchObject({
      共同区间: "未计算", 共同观测数: "未计算", 再平衡: "每月 · 未计算",
    });
    expect(labTables(r)[0].rows.map((row) => row.slice(2, 5))).toEqual([
      [700, "未计算", "未计算"], ["未知", "未计算", "未计算"],
    ]);
    const report = buildLabReport(r, now);
    expect(report).toContain("净值数据获取失败");
    expect(report).toContain("| 700 | 未计算 | 未计算 |");
    expect(report).not.toContain("0 次");
  });

  it("Markdown 与页面表格同源，缺失、零、贡献单位、口径和转义可核对", () => {
    const report = buildLabReport(result(), now);
    for (const part of ["共同观测数 2", "再平衡日期 2026-12-01", "年化收益 —", "年化波动率 —",
      "峰值日 2026-11-30", "贡献（百分点）", "| -1.00 | -2.50% |", "| 0.00 | 0.00% |",
      "截至数据结束日尚未恢复", "| 2026 | — |", "非完整年", "—（1）", "历史相关不代表未来对冲",
      "数据覆盖", "口径原文。", "甲\\|基金 \\# 标题", "\\!\\[示例\\]"]) expect(report).toContain(part);
    expect(report).not.toContain("不计息余额");
    const r = result();
    r.metrics!.start_balance = 10;
    expect(buildLabReport(r, now)).toContain("不计息余额");
  });

  it("CSV 包含 series 和贡献，防公式注入并保留数值与代码前导零", () => {
    const r = result();
    r.funds[0].code = "000001";
    const csv = buildLabCsv(r);
    expect(csv).toContain('"2026-12-01","99000","99"\r\n\r\n"基金代码"');
    expect(csv).toContain('"000001","甲|基金\n# 标题"');
    expect(csv).toContain(`"' =SUM(1,2)""","40","40","39600","-1","-2.5"`);
    expect(labFilename("csv", now)).toBe("组合实验室-2026-12-12.csv");
    expect(labFilename("md", now)).toBe("组合实验室-2026-12-12.md");
  });
});

describe("组合模拟接口", () => {
  afterEach(() => vi.unstubAllGlobals());

  function respond(body: unknown, status = 200) {
    const fetchMock = vi.fn(async () => Response.json(body, { status }));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  it("发送 JSON POST 并保留不可比原因和覆盖信息", async () => {
    const r = result();
    const mock = respond(r);
    await expect(simulatePortfolioLab(buildPayload(draft)!)).resolves.toEqual(r);
    expect(mock).toHaveBeenCalledWith(expect.stringContaining("/api/portfolio-lab/simulate"),
      expect.objectContaining({ method: "POST", body: JSON.stringify(payload), headers: { "Content-Type": "application/json" } }));
    const unavailable = { ...r, status: "not_comparable", reason: "共同观测不足", metrics: null, series: [], correlation: null, yearly: [], drawdown_episodes: [], rebalance_dates: [], common_observations: null };
    respond(unavailable);
    const data = await simulatePortfolioLab(buildPayload(draft)!);
    expect(data.reason).toBe(unavailable.reason);
    expect(labTables(data).map((t) => t.title)).toEqual(["数据覆盖"]);
  });

  it("自身区间收益允许 null，拒绝非数值和缺失的必填数值", async () => {
    const r = result();
    r.funds[0].standalone_total_return = null;
    respond(r);
    const data = await simulatePortfolioLab(buildPayload(draft)!);
    expect(labTables(data)[0].rows[0][5]).toEqual({ value: null, text: "—" });
    for (const bad of [{ standalone_total_return: "0" }, { standalone_total_return: undefined }, { contribution: null }]) {
      respond({ ...r, funds: [{ ...r.funds[0], ...bad }, r.funds[1]] });
      await expect(simulatePortfolioLab(buildPayload(draft)!)).rejects.toThrow("结构异常");
    }
  });

  it("422 提取中文原文，异常成功响应拒绝展示", async () => {
    respond({ detail: "权重合计有误" }, 422);
    await expect(simulatePortfolioLab(buildPayload(draft)!).catch((e) => apiErrorMessage(e))).resolves.toBe("权重合计有误");
    const tampered = [
      { ...result(), hypothetical_amount: 200000 },
      { ...result(), funds: result().funds.map((f) => ({ ...f, target_weight: 0.5 })) },
      { ...result(), funds: [{ ...result().funds[0], status: "unavailable" }, result().funds[1]] },
      { ...result(), funds: [{ ...result().funds[0], status: "weird" }, result().funds[1]] },
      { ...result(), correlation: { codes: ["110022", "999999"], matrix: [[1, 0], [0, 1]], sample_counts: [[3, 3], [3, 3]] } },
      { ...result(), correlation: { codes: ["110022", "161725"], matrix: [[1, 1.2], [1.2, 1]], sample_counts: [[3, 3], [3, 3]] } },
      { ...result(), correlation: { codes: ["110022", "161725"], matrix: [[1, 0], [0, 1]], sample_counts: [[3, -1], [-1, 3]] } },
    ];
    for (const bad of [null, {}, { ...result(), funds: [] }, { ...result(), series: [] },
      { ...result(), metrics: null }, { ...result(), correlation: { codes: ["1"], matrix: [], sample_counts: [] } },
      ...tampered]) {
      respond(bad);
      await expect(simulatePortfolioLab(buildPayload(draft)!)).rejects.toThrow("结构异常");
    }
  });
});

describe("复审边界", () => {
  it("权重容差按十进制精确判定，越界不被舍入放行", async () => {
    const { validAmount } = await import("./lab-logic");
    for (const percent of ["39.8999999999999", "40.1000000000001"]) {
      const items = [draft.items[0], { code: "000001", percent }];
      expect(validateWeights(items).error).toContain("± 0.1");
      expect(buildPayload({ ...draft, items })).toBeNull();
    }
    expect(validateWeights([draft.items[0], { code: "000001", percent: "39.9" }]).error).toBe("");
    // 金额上下限按十进制文本比较，浮点吞不掉超限尾数
    expect(validAmount("1000000000")).toBe(true);
    expect(validAmount("1000000000.00000001")).toBe(false);
    expect(validAmount("0.01")).toBe(true);
    expect(validAmount("0.009")).toBe(false);
    expect(validAmount("0".repeat(30) + "1")).toBe(false);
    expect(buildPayload({ ...draft, amount: "0.001" })).toBeNull();
  });

  it("超长分享链接整组忽略，不自动运行", () => {
    const parsed = parseLabParams(`?items=110022:60,161725:40&note=${"x".repeat(5000)}`);
    expect(parsed.autoRun).toBe(false);
    expect(parsed.draft.items).toEqual([]);
    expect(parsed.warnings[0]).toContain("过长");
  });

  it("剪贴板失败时给出规范链接手动复制，不夹带地址栏参数", async () => {
    const { copyLabLink, labSubmission } = await import("./lab-state");
    vi.stubGlobal("window", { location: { origin: "https://example.test" } });
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn(async () => { throw new Error("denied"); }) } });
    const actions: unknown[] = [];
    await copyLabLink(labSubmission(draft)!, 1, (a) => actions.push(a));
    expect(actions[1]).toMatchObject({
      type: "copied",
      manualLink: `https://example.test/portfolio-lab${link}`,
    });
    vi.unstubAllGlobals();
  });
});


describe("复审第二轮", () => {
  it("文本精确在边界内但 float 转换后越界的权重被拦下", () => {
    const items = [
      { code: "110022", percent: "60.000000000000004" },
      { code: "161725", percent: "40.099999999999996" },
    ];
    expect(validateWeights(items).error).toContain("± 0.1");
    expect(buildPayload({ ...draft, items })).toBeNull();
  });

  it("旧版无法解析的情景记录在写入时保留", async () => {
    const { preservedScenarioRecords, serializeScenariosPreserving } = await import("./lab-logic");
    const legacy = { ...scenario, name: "旧情景", amount: "0.005" };
    const raw = JSON.stringify([scenario, legacy]);
    expect(preservedScenarioRecords(raw)).toEqual([legacy]);
    const written = JSON.parse(serializeScenariosPreserving([scenario], raw));
    expect(written).toEqual([scenario, legacy]);
  });
});
