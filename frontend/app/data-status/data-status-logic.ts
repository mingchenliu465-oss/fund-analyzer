import type { DataStatusModule } from "@/services/fund";

/** 数据状态页纯逻辑：状态文案与 null 的如实展示。 */

export function moduleStatusLabel(
  status: DataStatusModule["status"] | string,
  note?: string | null
): string {
  // 读取失败是状态未知，不能归类成暂无可用数据。
  if (note?.startsWith("状态读取失败")) return "读取失败（状态未知）";
  switch (status) {
    case "available":
      return "可用";
    case "stale":
      return "旧数据（非当前数据）";
    case "unavailable":
      return "暂无可用数据";
    default:
      return `未知状态（${status}）`;
  }
}

export function moduleStatusTone(
  status: DataStatusModule["status"] | string
): "ok" | "warn" | "bad" {
  if (status === "available") return "ok";
  if (status === "stale") return "warn";
  return "bad";
}

/** null/空一律「未登记/未知」，不编造。 */
export function orUnknown(value: string | number | null | undefined): string {
  if (value == null || value === "") return "未登记/未知";
  return String(value);
}

/** ISO 时刻按北京时间展示；null → 未登记/未知；解析失败回退原文。 */
export function formatStatusTime(iso: string | null | undefined): string {
  if (!iso) return "未登记/未知";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const text = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
  return `${text}（北京时间）`;
}

export function snapshotLabel(isSnapshot: boolean): string {
  // false 只表示后端未标为快照；持仓等模块无法区分实时抓取与快照恢复，
  // 不能断言「不是快照」。
  return isSnapshot ? "是（快照）" : "未标为快照";
}
