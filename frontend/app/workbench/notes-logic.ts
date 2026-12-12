import type { ComparisonRange } from "@/services/fund";
import { MAX_FUNDS, MIN_FUNDS, RANGE_OPTIONS, normalizeCode } from "./workbench-logic";

/** 研究笔记纯逻辑：localStorage 键、导出/导入校验。笔记只存本机，不上云。 */

export interface ResearchNote {
  conclusion: string;
  limitations: string;
  updatedAt: string | null;
}

export const EMPTY_NOTE: ResearchNote = {
  conclusion: "",
  limitations: "",
  updatedAt: null,
};

export const MAX_NOTE_CHARS = 5000;

/** 按基金组合（排序后，与选择顺序无关）+ 区间分开存。 */
export function noteStorageKey(codes: string[], range: ComparisonRange): string {
  return `fa-workbench-note:${[...codes].sort().join(",")}:${range}`;
}

export function serializeNote(note: ResearchNote): string {
  return JSON.stringify(note);
}

/** 解析 localStorage 里的笔记；损坏数据回退空笔记，不抛错拖垮页面。 */
export function parseStoredNote(raw: string | null): ResearchNote {
  if (!raw) return EMPTY_NOTE;
  try {
    const value = JSON.parse(raw) as Partial<ResearchNote>;
    return {
      conclusion:
        typeof value.conclusion === "string"
          ? value.conclusion.slice(0, MAX_NOTE_CHARS)
          : "",
      limitations:
        typeof value.limitations === "string"
          ? value.limitations.slice(0, MAX_NOTE_CHARS)
          : "",
      updatedAt: typeof value.updatedAt === "string" ? value.updatedAt : null,
    };
  } catch {
    return EMPTY_NOTE;
  }
}

export interface ExportedNote {
  version: 1;
  funds: string[];
  range: ComparisonRange;
  conclusion: string;
  limitations: string;
  updated_at: string | null;
}

export function buildExport(
  codes: string[],
  range: ComparisonRange,
  note: ResearchNote
): ExportedNote {
  return {
    version: 1,
    funds: [...codes],
    range,
    conclusion: note.conclusion,
    limitations: note.limitations,
    updated_at: note.updatedAt,
  };
}

export type ImportResult =
  | { ok: true; codes: string[]; range: ComparisonRange; note: ResearchNote }
  | { ok: false; error: string };

/** 导入校验：结构、代码形状、只数、区间、长度全部核对，不合格整份拒绝。 */
export function parseImportedNote(text: string): ImportResult {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return { ok: false, error: "文件不是有效的 JSON。" };
  }
  if (!value || typeof value !== "object") {
    return { ok: false, error: "笔记文件结构不正确。" };
  }
  const record = value as Record<string, unknown>;
  if (record.version !== 1) {
    return { ok: false, error: "不支持的笔记文件版本。" };
  }
  if (!Array.isArray(record.funds)) {
    return { ok: false, error: "笔记文件缺少基金列表。" };
  }
  const codes: string[] = [];
  for (const item of record.funds) {
    const code = typeof item === "string" ? normalizeCode(item) : null;
    if (!code) return { ok: false, error: "基金代码不正确（需为 6 位数字）。" };
    if (codes.includes(code)) return { ok: false, error: `基金代码重复：${code}` };
    codes.push(code);
  }
  if (codes.length < MIN_FUNDS || codes.length > MAX_FUNDS) {
    return {
      ok: false,
      error: `基金只数需为 ${MIN_FUNDS}–${MAX_FUNDS} 只，文件中有 ${codes.length} 只。`,
    };
  }
  const range = RANGE_OPTIONS.find((o) => o.value === record.range)?.value;
  if (!range) return { ok: false, error: "笔记文件的区间不正确。" };
  if (
    typeof record.conclusion !== "string" ||
    typeof record.limitations !== "string"
  ) {
    return { ok: false, error: "笔记文件的结论/限制字段不正确。" };
  }
  if (
    record.conclusion.length > MAX_NOTE_CHARS ||
    record.limitations.length > MAX_NOTE_CHARS
  ) {
    return { ok: false, error: `单项笔记不能超过 ${MAX_NOTE_CHARS} 字。` };
  }
  return {
    ok: true,
    codes,
    range,
    note: {
      conclusion: record.conclusion,
      limitations: record.limitations,
      updatedAt:
        typeof record.updated_at === "string" &&
        record.updated_at.length <= 64 &&
        !Number.isNaN(Date.parse(record.updated_at))
          ? record.updated_at
          : null,
    },
  };
}
