import { escapeCsvCell } from "@/services/fund";

export interface CompareCsvFund {
  code: string;
  name: string | null | undefined;
  loading: boolean;
  error: string | null;
  hasDetail: boolean;
}

/** 任一基金加载中/失败/缺详情时不导出，避免把空白列当真实缺失。 */
export function canExportCompareCsv(funds: CompareCsvFund[]): boolean {
  return (
    funds.length > 0 &&
    funds.every((f) => !f.loading && !f.error && f.hasDetail)
  );
}

/** 规模占位符 "-" 不是真实数据，页面与导出都按不可用处理。 */
export function normalizeSize(size: string | null | undefined): string | null {
  if (size == null) return null;
  const trimmed = size.trim();
  return trimmed === "" || trimmed === "-" ? null : size;
}

export function buildCompareCsv(
  funds: CompareCsvFund[],
  rows: { label: string; cells: string[] }[],
): string {
  const all = [
    ["基金代码", ...funds.map((f) => f.code)],
    ["基金名称", ...funds.map((f) => f.name?.trim() || "")],
    ...rows.map((row) => [row.label, ...row.cells]),
  ];
  return all.map((row) => row.map(escapeCsvCell).join(",")).join("\r\n");
}
