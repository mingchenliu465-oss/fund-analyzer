import { Badge } from "@/components/ui/badge";
import type {
  DataProvenanceItem,
  FundDetail,
  FundStatisticsAudit,
} from "@/services/fund";

// ── 数据新鲜度五态（与后端 fund_service.nav_data_status 一一对应）──
// 前端只翻译后端状态，不按自然日差自行推断，避免周末/节假日误判。
export type NavStatus = "fresh" | "stale" | "inactive" | "unavailable" | "unknown";

export interface FreshnessMeta {
  key: NavStatus;
  label: string;
  description: string;
  variant: "positive" | "warning" | "negative" | "outline";
}

const FRESHNESS_META: Record<NavStatus, FreshnessMeta> = {
  fresh: {
    key: "fresh",
    label: "更新正常",
    description: "净值观测日处于允许的更新范围内（场外基金 T-1 属正常）。",
    variant: "positive",
  },
  stale: {
    key: "stale",
    label: "更新滞后",
    description: "已有净值数据，但观测日明显早于最近交易日；以下指标基于截至该日的历史数据。",
    variant: "warning",
  },
  inactive: {
    key: "inactive",
    label: "长期未更新",
    description: "长期未取得新净值，当前展示的是历史数据，不代表基金仍在正常运作。",
    variant: "negative",
  },
  unavailable: {
    key: "unavailable",
    label: "暂无可用数据",
    description: "没有可靠的净值观测值，相关指标无法计算。",
    variant: "outline",
  },
  unknown: {
    key: "unknown",
    label: "新鲜度未知",
    description: "已有观测值，但暂时无法确认是否为最新（例如交易日历不可用）。",
    variant: "outline",
  },
};

/** 未识别/缺失状态一律降级为 unknown，绝不冒充 fresh。 */
export function freshnessMeta(status: string | null | undefined): FreshnessMeta {
  if (status && Object.hasOwn(FRESHNESS_META, status)) {
    return FRESHNESS_META[status as NavStatus];
  }
  return FRESHNESS_META.unknown;
}

export function formatSnapshotAt(snapshotAt: string | null | undefined): string | null {
  if (!snapshotAt) return null;
  const parsed = new Date(snapshotAt);
  if (Number.isNaN(parsed.getTime())) {
    return snapshotAt.slice(0, 16).replace("T", " ");
  }
  // 统一按北京时间展示，避免 UTC 时间戳被截断后误标日期。
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(parsed);
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
}

export function DataFreshnessBadge({
  status,
  navDate,
  snapshotAt,
  compact = false,
}: {
  status: string | null | undefined;
  navDate?: string | null;
  snapshotAt?: string | null;
  /** 窄列（如排行榜数据状态列）：徽标不换行，净值日期下沉为第二行小字，避免挤压相邻列。 */
  compact?: boolean;
}) {
  const meta = freshnessMeta(status);
  const snapshot = formatSnapshotAt(snapshotAt);
  return (
    <span
      className={
        compact
          ? "flex flex-col items-start gap-1"
          : "inline-flex flex-wrap items-center gap-x-2 gap-y-1"
      }
    >
      <Badge variant={meta.variant} title={meta.description} className="whitespace-nowrap">
        {meta.label}
      </Badge>
      {navDate ? (
        <span className="whitespace-nowrap text-xs tabular-nums text-muted-foreground">
          {compact ? (
            <>
              <span className="hidden sm:inline">净值日期 </span>
              {navDate}
            </>
          ) : (
            <>净值日期 {navDate}</>
          )}
        </span>
      ) : null}
      {snapshot ? (
        <span className="text-xs text-muted-foreground">
          上次成功数据 · 生成于 {snapshot}
        </span>
      ) : null}
    </span>
  );
}

/**
 * 单个模块的来源披露文案：来源 / 抓取时间 / 数据截至 / 备注。
 * 抓取时间（上游成功返回时刻）与数据截至（净值观测日/报告期）是两个
 * 时点，必须分开写；任一缺失就写未知，不用另一个或当前时间补齐。
 */
export function provenanceRowText(item: DataProvenanceItem): string {
  const fetched = formatSnapshotAt(item.fetchedAt);
  const parts = [
    `来源：${item.source ?? "未知"}`,
    `抓取时间：${fetched ?? "未知"}`,
  ];
  // 净值/持仓/行业有数据截至语义，缺失必须明说未知（旧版有
  // provenance 时整行移除报告期，缺失时用户什么都看不到）；
  // 名录/基本信息无此语义，不硬凑一行未知。
  if (item.asOf) parts.push(`数据截至：${item.asOf}`);
  else if (["nav", "holdings", "sectors"].includes(item.module))
    parts.push("数据截至：未知");
  if (item.note) parts.push(item.note);
  return parts.join("；");
}

// 统计诊断窗口天数与后端 models/market.py PERIOD_DAYS 一致。
// statisticsAudit 按页面所选 period 请求（默认日K=近60天），
// 与上方全历史指标样本不是一回事，文案必须标明窗口。
const PERIOD_WINDOW_DAYS = new Map<string, number>([
  ["日K", 60],
  ["周K", 180],
  ["月K", 730],
  ["年K", 1825],
  ["5D", 7],
  ["10D", 14],
  ["20D", 30],
  ["1M", 30],
  ["3M", 90],
  ["6M", 180],
  ["1Y", 365],
  ["3Y", 1095],
]);

export function sampleLimitText(
  statisticsAudit?: Pick<
    FundStatisticsAudit,
    "period" | "observations" | "dataStart" | "dataEnd"
  > | null,
): string {
  if (!statisticsAudit) {
    return "历史统计受样本长度与数据缺失影响；样本不足的指标会显示为数据不足，不代表未来表现。";
  }
  const { period, observations, dataStart, dataEnd } = statisticsAudit;
  const days = PERIOD_WINDOW_DAYS.get(period ?? "");
  const windowLabel = days === undefined ? "窗口未知" : `${period}，近${days}天`;
  const range = dataStart && dataEnd ? `（${dataStart} 至 ${dataEnd}）` : "";
  return `所选周期窗口内的统计诊断样本（${windowLabel}）：净值观测 ${observations} 条${range}。这不是上方全历史指标（如最大回撤、波动率）的计算样本。历史统计受样本长度与数据缺失影响，不代表未来表现。`;
}

/**
 * 基金详情页「数据说明」：按模块细分来源/抓取时间/数据截至，
 * 外加新鲜度、口径与样本限制。只展示接口真实提供的字段；
 * 缺失就写未知，不用抓取时间冒充观测日期。
 */
export function FundDataNotes({
  fund,
  statisticsAudit,
  exchangeTraded,
}: {
  fund: FundDetail;
  statisticsAudit?: FundStatisticsAudit | null;
  exchangeTraded?: boolean;
}) {
  const meta = freshnessMeta(fund.navStatus);
  const snapshot = formatSnapshotAt(fund.snapshotAt);
  const provenance = fund.dataProvenance ?? [];
  const rows: { label: string; value: React.ReactNode }[] = [
    // 后端提供按模块披露时逐模块展示；旧接口无此字段才退回笼统来源。
    ...(provenance.length > 0
      ? provenance.map((item) => ({
          label: item.label,
          value: provenanceRowText(item),
        }))
      : [
          {
            label: "数据来源",
            value: "东方财富等公开接口，经 AKShare 获取；接口可能延迟或暂时不可用。",
          },
        ]),
    {
      label: "净值日期",
      value: fund.navDate ?? "未知（数据源未提供观测日期）",
    },
    {
      label: "新鲜度",
      value: (
        <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
          <Badge variant={meta.variant}>{meta.label}</Badge>
          <span className="text-muted-foreground">{meta.description}</span>
        </span>
      ),
    },
    {
      label: "数据快照",
      value: snapshot
        ? `本条为上次成功数据，生成于 ${snapshot}；快照时间不是净值日期。`
        : "未标注快照（非快照恢复数据）。",
    },
    {
      label: "收益与风险口径",
      value: exchangeTraded
        ? "收益、回撤与波动率按分红再投资的总收益指数计算；场内交易价格与基金净值是两个口径，差额为折溢价。"
        : "收益、回撤与波动率按分红再投资的总收益指数计算，避免把分红误算成亏损；单位净值见页面上方。",
    },
    ...(provenance.length > 0
      ? []
      : [
          {
            label: "持仓报告期",
            value: fund.holdingsAsOf
              ? `${fund.holdingsAsOf}（定期披露的前十大持仓，不代表当前持仓）`
              : "报告期未知",
          },
          {
            label: "行业报告期",
            value: fund.sectorsAsOf
              ? `${fund.sectorsAsOf}（定期披露，不代表当前配置）`
              : "报告期未知",
          },
        ]),
    {
      label: "样本限制",
      value: sampleLimitText(statisticsAudit),
    },
  ];

  return (
    <details className="group mt-8 border border-border">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-sm [&::-webkit-details-marker]:hidden">
        <span className="font-semibold">数据说明</span>
        <Badge variant={meta.variant}>{meta.label}</Badge>
        <span className="text-xs text-muted-foreground">
          净值日期 {fund.navDate ?? "未知"}
          {snapshot ? ` · 上次成功数据生成于 ${snapshot}` : ""}
        </span>
        <span className="ml-auto text-xs text-muted-foreground group-open:hidden">
          展开来源与口径
        </span>
        <span className="ml-auto hidden text-xs text-muted-foreground group-open:inline">
          收起
        </span>
      </summary>
      <dl className="border-t border-border">
        {rows.map((row) => (
          <div
            key={row.label}
            className="grid grid-cols-[8.5rem_1fr] gap-x-4 border-b border-border/60 px-4 py-2.5 text-sm last:border-0 sm:grid-cols-[11rem_1fr]"
          >
            <dt className="text-muted-foreground">{row.label}</dt>
            <dd className="leading-relaxed">{row.value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
