import type { ComparisonFund, ComparisonResult } from "@/services/fund";
import type { ResearchNote } from "./notes-logic";
import {
  commonIntervalLabel,
  formatGeneratedAt,
  formatMetricPercent,
  fundStatusLabel,
  navStatusLabel,
  rangeLabel,
  requestedIntervalLabel,
} from "./workbench-logic";

/**
 * 可复核研究报告导出（纯逻辑，可单测）：把工作台当前比较结果整理成
 * Markdown。数字与页面同源同格式化；null 明说不可用、缺失明说未知，
 * 不补零、不虚构来源/抓取时间/计算规则版本。
 */

/** Markdown 表格单元格转义：反斜杠先转义，竖线与换行不能破坏表格结构。 */
export function escapeMarkdownCell(text: string): string {
  return text
    .replace(/\\/g, "\\\\")
    .replace(/\|/g, "\\|")
    .replace(/\r\n|\r|\n/g, " ");
}

/**
 * 正文内联文本转义：基金名、异常原因、接口口径、用户笔记都是
 * 不可信文本，不能让其中的 Markdown 语法生成图片/链接/标题。
 */
export function escapeMarkdownText(text: string): string {
  return text.replace(/([\\`*_\[\]!<>#|])/g, "\\$1");
}

function cell(text: string): string {
  return escapeMarkdownCell(text);
}

function fundLabel(fund: ComparisonFund): string {
  return fund.name ? `${fund.name}（${fund.code}）` : `${fund.code}（名称未知）`;
}

function metricText(
  fund: ComparisonFund,
  pick: (metrics: NonNullable<ComparisonFund["metrics"]>) => number | null
): string {
  if (fund.status === "unavailable") return "不可用";
  if (!fund.metrics) return "未计算（不可比）";
  return formatMetricPercent(pick(fund.metrics));
}

function peakTroughText(fund: ComparisonFund): string {
  if (!fund.metrics) return fund.status === "unavailable" ? "不可用" : "未计算（不可比）";
  if (
    fund.metrics.max_drawdown === 0 &&
    !fund.metrics.max_drawdown_peak_date &&
    !fund.metrics.max_drawdown_trough_date
  ) {
    // 旧接口可能把微小回撤舍入为零且省略峰谷字段；事件表有
    // 记录时不能反过来说未出现回撤。
    return fund.drawdown_episodes.length > 0
      ? "峰谷日期未知（后端未提供）"
      : "样本期内未出现回撤，无峰谷日期";
  }
  const peak = fund.metrics.max_drawdown_peak_date ?? "未知（后端未提供）";
  const trough = fund.metrics.max_drawdown_trough_date ?? "未知（后端未提供）";
  return `峰值日 ${peak}，谷底日 ${trough}`;
}

/** 数据异常/不可用项清单：只列接口真实报告的状态，不推断原因。 */
export function reportAnomalies(result: ComparisonResult): string[] {
  const items: string[] = [];
  if (result.status === "not_comparable") {
    items.push(
      `当前选择不可比：${result.reason ?? "共同观测不足，无法在同一口径下比较"}。指标未计算，不补零。`
    );
  }
  for (const fund of result.funds) {
    const label = fundLabel(fund);
    if (fund.status === "unavailable") {
      items.push(`${label} 不可用：${fund.unavailable_reason ?? "原因未登记"}。`);
    }
    if (!fund.name) items.push(`${fund.code} 基金名称未知（接口未提供）。`);
    if (!fund.data_start || !fund.data_end) {
      items.push(`${label} 数据覆盖起止未登记。`);
    }
    if (fund.nav_status && fund.nav_status !== "fresh") {
      // data_end 是该基金自身覆盖终点，共同区间指标的实际截止是
      // common_end_date，两者可能不同，不能混写；未计算指标时不声称基于。
      const metricCutoff =
        fund.metrics && result.common_end_date
          ? `，共同区间指标计算截至 ${result.common_end_date}`
          : "";
      items.push(
        `${label} 净值状态为「${navStatusLabel(fund.nav_status)}」；该基金数据覆盖截至 ${fund.data_end ?? "未知日期"}${metricCutoff}。`
      );
    }
    if (fund.duplicates_removed > 0) {
      items.push(`${label} 清洗时移除重复日期 ${fund.duplicates_removed} 条。`);
    }
    if (fund.invalid_rows_removed > 0) {
      items.push(`${label} 清洗时移除无效行 ${fund.invalid_rows_removed} 条。`);
    }
    if (fund.dropped_by_intersection > 0) {
      items.push(
        `${label} 有 ${fund.dropped_by_intersection} 个区间内观测日不在共同日期上，已被交集剔除。`
      );
    }
    if (fund.metrics) {
      if (fund.metrics.annualized_return == null) {
        items.push(`${label} 年化收益不可用（区间日差非正或数值溢出时后端不计算）。`);
      }
      if (fund.metrics.annualized_volatility == null) {
        items.push(
          `${label} 年化波动率不可用（单日收益样本 ${fund.metrics.volatility_sample_count} 个，不足 2 个）。`
        );
      }
    }
  }
  return items;
}

export interface WorkbenchReportInput {
  result: ComparisonResult;
  /** 导出时刻（前端生成报告的时间，与接口数据生成时间分开标注）。 */
  exportedAt: Date;
  /** 本地研究笔记（用户填写）；为空时不写入报告。 */
  note?: ResearchNote | null;
}

export function buildWorkbenchReport({
  result,
  exportedAt,
  note,
}: WorkbenchReportInput): string {
  const lines: string[] = [];
  lines.push("# 基金研究对比报告（共同区间）");
  lines.push("");
  lines.push(`- 导出时间：${formatGeneratedAt(exportedAt.toISOString())}`);
  lines.push(`- 数据生成时间（接口）：${formatGeneratedAt(result.generated_at)}`);
  lines.push(
    `- 请求区间：${rangeLabel(result.requested_range)}（${requestedIntervalLabel(result)}）`
  );
  lines.push(
    "- 计算规则版本：后端比较接口未提供版本号，本报告不虚构版本；口径以接口返回的口径说明原文为准（见「指标与口径」）。"
  );
  lines.push(
    "- 本报告只描述已发生的历史数据与计算口径，不构成买卖建议，也不预测未来表现。"
  );
  lines.push("");

  lines.push("## 基金与数据覆盖");
  lines.push("");
  lines.push(
    "| 基金 | 状态 | 数据覆盖（真实观测） | 净值状态 | 全部观测 | 区间内观测 | 共同观测 | 交集剔除 |"
  );
  lines.push("|---|---|---|---|---:|---:|---:|---:|");
  for (const fund of result.funds) {
    const coverage =
      fund.data_start && fund.data_end
        ? `${fund.data_start} — ${fund.data_end}`
        : "未登记";
    // observations_total 为 null 表示取数失败、数量未知，不补零；
    // 不可用基金若已取得观测，后端如实报告真实计数。
    const counts = [
      fund.observations_total == null ? "未知" : String(fund.observations_total),
      String(fund.observations_in_range),
      String(fund.observations_common),
      String(fund.dropped_by_intersection),
    ];
    lines.push(
      `| ${cell(fundLabel(fund))} | ${fundStatusLabel(fund)} | ${coverage} | ${navStatusLabel(fund.nav_status)} | ${counts.join(" | ")} |`
    );
  }
  lines.push("");

  lines.push("## 共同区间");
  lines.push("");
  lines.push(`- 请求区间：${requestedIntervalLabel(result)}`);
  lines.push(`- 共同区间（真实观测交集）：${commonIntervalLabel(result)}`);
  lines.push(
    `- 共同观测数：${result.common_observations} 个（至少需要 ${result.min_common_observations} 个）`
  );
  lines.push(
    "- 共同区间取各可用基金在请求范围内真实观测日期的交集；某只基金历史较短或数据终点较早时，共同区间会被它截短。"
  );
  lines.push("");

  lines.push("## 指标与口径（共同区间）");
  lines.push("");
  lines.push(`| 指标 | ${result.funds.map((f) => cell(fundLabel(f))).join(" | ")} |`);
  lines.push(`|---|${result.funds.map(() => "---:").join("|")}|`);
  const metricRows: [string, (fund: ComparisonFund) => string][] = [
    ["区间总收益（分红再投资）", (f) => metricText(f, (m) => m.total_return)],
    ["年化收益", (f) => metricText(f, (m) => m.annualized_return)],
    ["年化波动率", (f) => metricText(f, (m) => m.annualized_volatility)],
    [
      "波动率单日样本数",
      (f) =>
        f.metrics
          ? `${f.metrics.volatility_sample_count} 个`
          : f.status === "unavailable"
            ? "不可用"
            : "未计算（不可比）",
    ],
    ["最大回撤", (f) => metricText(f, (m) => m.max_drawdown)],
    ["最大回撤峰谷日期", peakTroughText],
  ];
  for (const [label, render] of metricRows) {
    lines.push(`| ${label} | ${result.funds.map((f) => cell(render(f))).join(" | ")} |`);
  }
  lines.push("");
  lines.push("口径说明（接口原文）：");
  lines.push("");
  for (const definition of result.definitions) {
    lines.push(`- ${escapeMarkdownText(definition)}`);
  }
  lines.push("");
  lines.push(
    "补充说明（前端，非接口原文）：历史最大回撤不是未来损失上限；年化收益是按区间日差折算的数学换算，不表示每年实际获得该收益。"
  );
  lines.push("");

  lines.push("## 回撤事件（共同区间内最深至多 3 次）");
  lines.push("");
  for (const fund of result.funds) {
    lines.push(`### ${escapeMarkdownText(fundLabel(fund))}`);
    lines.push("");
    if (fund.status === "unavailable") {
      lines.push(`不可用，未计算回撤事件。${escapeMarkdownText(fund.unavailable_reason ?? "")}`);
    } else if (result.status === "not_comparable") {
      lines.push("不可比，未计算回撤事件。");
    } else if (fund.drawdown_episodes.length === 0) {
      lines.push("共同区间内未记录到回撤事件（曲线未跌破此前高点）。");
    } else {
      lines.push("| 峰值日 | 谷底日 | 修复日 | 最大回撤 | 下跌天数 | 修复天数 | 水下天数 |");
      lines.push("|---|---|---|---:|---:|---:|---:|");
      for (const episode of fund.drawdown_episodes) {
        const recovery =
          episode.recovered && episode.recovery_date
            ? episode.recovery_date
            : `尚未修复${episode.note ? `（${episode.note}）` : ""}`;
        lines.push(
          `| ${episode.peak_date} | ${episode.trough_date} | ${cell(recovery)} | ${formatMetricPercent(episode.max_drawdown)} | ${episode.decline_days} | ${episode.recovery_days ?? "—（未修复）"} | ${episode.underwater_days} |`
        );
      }
      lines.push("");
      lines.push(
        "回撤按自然日计时；未修复时水下天数统计至共同区间最后一日，不推导预计恢复日。"
      );
    }
    lines.push("");
  }

  lines.push("## 数据异常与不可用项");
  lines.push("");
  const anomalies = reportAnomalies(result);
  if (anomalies.length === 0) {
    lines.push("- 接口未报告数据异常或不可用项。");
  } else {
    for (const item of anomalies) lines.push(`- ${escapeMarkdownText(item)}`);
  }
  lines.push("");

  lines.push("## 来源与获取方式");
  lines.push("");
  lines.push(
    "- 净值历史由后端经公开接口（东方财富等，经 AKShare）获取，收益与风险指标按分红再投资总收益指数计算。"
  );
  lines.push(
    "- 比较接口未逐只提供数据源名称与抓取时间，本报告不标注逐只抓取时间（未知）；各基金数据观测日期见「基金与数据覆盖」，接口数据生成时间见报告头。"
  );
  lines.push("- 数据源状态总览见应用内「数据状态」页。");
  lines.push("");

  if (note && (note.conclusion.trim() || note.limitations.trim())) {
    lines.push("## 研究笔记（本地填写）");
    lines.push("");
    if (note.updatedAt) {
      lines.push(`- 笔记更新时间：${formatGeneratedAt(note.updatedAt)}`);
      lines.push("");
    }
    if (note.conclusion.trim()) {
      lines.push("结论：");
      lines.push("");
      for (const line of note.conclusion.trim().split(/\r\n|\r|\n/)) {
        lines.push(`> ${escapeMarkdownText(line)}`);
      }
      lines.push("");
    }
    if (note.limitations.trim()) {
      lines.push("限制：");
      lines.push("");
      for (const line of note.limitations.trim().split(/\r\n|\r|\n/)) {
        lines.push(`> ${escapeMarkdownText(line)}`);
      }
      lines.push("");
    }
  }

  lines.push("## 复核说明");
  lines.push("");
  lines.push(
    "- 本报告数字与导出时工作台页面同源同口径；「不可用」表示没有可靠数据支撑，不表示数值为 0；「未知/未登记」表示接口未提供该字段。"
  );
  lines.push(
    `- 复核入口：工作台链接参数 funds=${result.funds.map((f) => f.code).join(",")}&range=${result.requested_range}。`
  );
  lines.push("");
  return lines.join("\n");
}

/** 报告文件名：基金代码 + 区间 + 北京时间导出时刻，便于归档复核。 */
export function reportFilename(result: ComparisonResult, exportedAt: Date): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(exportedAt);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  const stamp = `${get("year")}${get("month")}${get("day")}-${get("hour")}${get("minute")}`;
  const codes = result.funds.map((fund) => fund.code).join("-");
  return `fund-research-report-${codes}-${result.requested_range}-${stamp}.md`;
}
