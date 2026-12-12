"use client";

/**
 * 基金搜索失败态（后端 503/超时等）：明确报错并提供重试。
 * 与「无匹配」严格区分——故障时绝不渲染空建议列表冒充搜不到。
 */
export function FundSearchError({
  message,
  onRetry,
  isRetrying = false,
  className = "",
}: {
  message: string;
  onRetry: () => void;
  isRetrying?: boolean;
  className?: string;
}) {
  return (
    <div
      role="alert"
      className={`absolute z-20 mt-2 w-full border border-border bg-background p-3 shadow-lg ${className}`}
    >
      <p className="text-sm font-medium">基金搜索暂时不可用</p>
      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
        {message}（这不是「没有匹配的基金」，请稍后重试。）
      </p>
      <button
        type="button"
        onClick={onRetry}
        disabled={isRetrying}
        className="mt-2 text-sm font-medium text-accent hover:underline disabled:cursor-not-allowed disabled:opacity-50"
      >
        {isRetrying ? "重试中…" : "重试搜索"}
      </button>
    </div>
  );
}
