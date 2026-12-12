"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiErrorMessage, searchFunds } from "@/services/fund";

/**
 * Shared debounced fund search. Results are cached across pages so repeated
 * searches do not keep hitting the backend on slower machines.
 *
 * 失败（含后端诚实 503：名录不可用）必须与「无匹配」区分：searchError
 * 有值时 suggestions 恒为空，调用方须渲染报错+重试，不得把故障装成
 * 搜不到。真实无匹配是成功返回空数组，searchError 为 null。
 */
export function useFundSearch(query: string, limit = 6) {
  const [debouncedQuery, setDebouncedQuery] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  const normalizedQuery = debouncedQuery.toLowerCase();
  const { data = [], isFetching, isError, error, refetch } = useQuery({
    queryKey: ["fundSearch", normalizedQuery],
    queryFn: () => searchFunds(debouncedQuery),
    enabled: normalizedQuery.length > 0,
    staleTime: 10 * 60 * 1000,
    gcTime: 30 * 60 * 1000,
    retry: 0,
  });

  const isCurrentQuery = query.trim().toLowerCase() === normalizedQuery;
  const searchFailed = isCurrentQuery && normalizedQuery.length > 0 && isError;

  return {
    suggestions:
      normalizedQuery && isCurrentQuery && !isError ? data.slice(0, limit) : [],
    isSearching: query.trim().length > 0 && (!isCurrentQuery || isFetching),
    /** 当前查询的搜索失败文案（后端原话优先）；无失败/无匹配时为 null。 */
    searchError: searchFailed
      ? apiErrorMessage(error, "基金搜索暂时不可用，请稍后重试")
      : null,
    isRetryingSearch: searchFailed && isFetching,
    retrySearch: () => {
      void refetch();
    },
  };
}
