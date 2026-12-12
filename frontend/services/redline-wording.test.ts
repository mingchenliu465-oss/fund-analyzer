import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// 产品红线防回归：用户可见文案不得出现买卖/仓位/配置/定投/观望建议、
// 涨跌预测或排名式推荐，也不得按指标判断适合哪类投资者。
// 自动枚举全部页面与组件源码的非注释行，新文件自动纳入扫描；
// 持仓录入里的“定投/卖出”是用户自己的交易记录功能，不在此列。
const BANNED = [
  "配置建议",
  "优化建议",
  "建议加仓",
  "建议减仓",
  "建议买入",
  "建议卖出",
  "建议持有",
  "调整仓位",
  "坚持定投",
  "定期再平衡",
  "可适度增加",
  "适合能承受",
  "长期投资者",
  "建议结合持有期限",
  "继续持有或调整",
  "预计上涨",
  "预计下跌",
  "将会上涨",
  "将会下跌",
  "优先推荐",
  "排名第一",
  "值得买入",
  "抄底",
  "逃顶",
];

function collectTsx(dir: string): string[] {
  return readdirSync(join(process.cwd(), dir), { withFileTypes: true }).flatMap(
    (entry) => {
      const path = `${dir}/${entry.name}`;
      if (entry.isDirectory()) return collectTsx(path);
      return entry.name.endsWith(".tsx") ? [path] : [];
    }
  );
}

const FILES = [...collectTsx("app"), ...collectTsx("components")];

function visibleSource(file: string): string {
  return readFileSync(join(process.cwd(), file), "utf8")
    .split("\n")
    .filter((line) => !line.trimStart().startsWith("//"))
    .join("\n");
}

describe("红线文案不得复现", () => {
  it("扫描范围覆盖全部页面与组件", () => {
    expect(FILES.length).toBeGreaterThan(15);
    expect(FILES).toContain("components/data-freshness.tsx");
  });

  it("违规样例确实能触发禁词命中（防测试假绿）", () => {
    const sample = "建议买入该基金，预计上涨，优先推荐排名第一的基金。";
    expect(BANNED.some((phrase) => sample.includes(phrase))).toBe(true);
  });

  for (const file of FILES) {
    it(file, () => {
      const visible = visibleSource(file);
      for (const phrase of BANNED) {
        expect(visible, `${file} 出现红线文案: ${phrase}`).not.toContain(phrase);
      }
    });
  }
});
