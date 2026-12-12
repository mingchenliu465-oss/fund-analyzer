import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// 产品红线防回归：用户可见文案不得出现买卖/仓位/配置/定投/观望建议，
// 也不得按指标判断适合哪类投资者。只扫描页面与组件源码的非注释行；
// 持仓录入里的“定投”是用户自己的交易记录功能，不在此列。
const BANNED = [
  "配置建议",
  "优化建议",
  "建议加仓",
  "建议减仓",
  "调整仓位",
  "坚持定投",
  "定期再平衡",
  "可适度增加",
  "适合能承受",
  "长期投资者",
  "建议结合持有期限",
  "继续持有或调整",
];

const FILES = [
  "app/page.tsx",
  "app/review/page.tsx",
  "app/fund/[id]/page.tsx",
  "app/insights/page.tsx",
  "app/compare/page.tsx",
  "components/nav.tsx",
  "components/fund-rankings.tsx",
  "components/portfolio-overview.tsx",
];

describe("红线文案不得复现", () => {
  for (const file of FILES) {
    it(file, () => {
      const source = readFileSync(join(process.cwd(), file), "utf8");
      const visible = source
        .split("\n")
        .filter((line) => !line.trimStart().startsWith("//"))
        .join("\n");
      for (const phrase of BANNED) {
        expect(visible, `${file} 出现红线文案: ${phrase}`).not.toContain(phrase);
      }
    });
  }
});
