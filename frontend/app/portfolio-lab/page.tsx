"use client";

import { Suspense, useEffect, useReducer, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Download, Link2, Play, RefreshCw, Search, X } from "lucide-react";
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import {
  apiErrorMessage, profitToneClass, searchFunds, simulatePortfolioLab,
  type PortfolioLabResult,
} from "@/services/fund";
import { formatGeneratedAt, RANGE_OPTIONS } from "../workbench/workbench-logic";
import {
  buildLabCsv, buildLabReport, DISCLAIMER, equalWeights,
  labFilename, labMetrics, labSummary, labTables, MAX_FUNDS, money,
  REBALANCE, validAmount, validateWeights, type LabDraft, type LabTable,
} from "./lab-logic";
import { copyLabLink, labFromSearch, labReducer, labSubmission } from "./lab-state";
import { Scenarios } from "./scenarios";

const panel = "rounded-2xl border border-border bg-background p-4 sm:p-5";
const hint = "text-xs leading-relaxed text-muted-foreground";
const button = "inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-border px-3 text-sm hover:bg-muted disabled:opacity-40";
const field = "min-h-11 w-full min-w-0 rounded-xl border border-border bg-background px-3 text-sm focus:outline-accent";

function FundSearch({ items, onAdd }: {
  items: LabDraft["items"];
  onAdd: (code: string, name: string) => void;
}) {
  const full = items.length >= MAX_FUNDS;
  const [query, setQuery] = useState("");
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const suppressFocusOpen = useRef(false);
  useEffect(() => {
    const timer = setTimeout(() => setTerm(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  const active = open && !!term && term === query.trim() && !full;
  const search = useQuery({
    queryKey: ["workbench-search", term],
    queryFn: () => searchFunds(term),
    enabled: active,
    retry: false,
  });

  return (
    <div className="relative" onBlur={(e) => {
      if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false);
    }} onKeyDown={(e) => {
      if (e.key !== "Escape" || !open || e.nativeEvent.isComposing) return;
      e.preventDefault();
      setOpen(false);
      if (document.activeElement !== inputRef.current) {
        suppressFocusOpen.current = true;
        inputRef.current?.focus();
      }
    }}>
      <Search size={17} className="absolute left-3 top-3.5 text-muted-foreground" />
      <input ref={inputRef} className={`${field} pl-10`} type="search" aria-label="搜索基金名称或代码添加"
        placeholder={full ? "已选满 6 只，移除后可再添加" : "搜索基金名称或代码添加"}
        value={query} disabled={full}
        onFocus={() => {
          if (suppressFocusOpen.current) { suppressFocusOpen.current = false; return; }
          setOpen(true);
        }}
        onClick={() => { suppressFocusOpen.current = false; setOpen(true); }}
        onChange={(e) => { setQuery(e.target.value); setOpen(true); }} />
      {active && (
        <div className="absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded-xl border border-border bg-background p-2 text-sm shadow-lg">
          {search.isPaused ? <p role="status">当前离线，搜索已暂停。</p>
            : search.isFetching ? <p role="status">正在搜索…</p>
            : search.isError ? <p role="alert">{apiErrorMessage(search.error, "基金搜索失败，请稍后重试。")}</p>
            : !search.data?.length ? <p role="status">没有匹配的基金。</p>
            : search.data.slice(0, 8).map(({ code, name }) => {
              const selected = items.some((item) => item.code === code);
              return (
                <button key={code} disabled={selected || !/^\d{6}$/.test(code)}
                  className="flex min-h-11 w-full items-center justify-between gap-2 rounded-lg px-2 text-left hover:bg-muted disabled:opacity-50"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => { onAdd(code, name); setQuery(""); setTerm(""); setOpen(false); }}>
                  {name}<span className="shrink-0 text-xs text-muted-foreground">{code}{selected && " · 已选"}</span>
                </button>
              );
            })}
        </div>
      )}
    </div>
  );
}

// 本地情景不存基金名，载入后只补查未在本页见过的代码。
function FundName({ code, name, lookup }: { code: string; name?: string; lookup: boolean }) {
  const search = useQuery({
    queryKey: ["workbench-search", code],
    queryFn: () => searchFunds(code),
    enabled: !name && lookup,
    retry: false,
  });
  return name || search.data?.find((f) => f.code === code)?.name ||
    (search.isFetching ? "正在查询名称…" : "名称未提供");
}

function LabInner() {
  const search = useSearchParams().toString();
  const [lab, dispatch] = useReducer(labReducer, search, labFromSearch);
  if (lab.search !== search) dispatch({ type: "navigate", search });
  const { draft, warnings, submitted, copyState, manualLink } = lab;
  const copyVersion = useRef(0);
  const [names, setNames] = useState<Record<string, string>>({});
  const simulation = useQuery({
    queryKey: ["portfolio-lab", submitted?.payload ?? null],
    queryFn: () => simulatePortfolioLab(submitted!.payload),
    enabled: !!submitted,
    staleTime: 0,
    retry: false,
    refetchOnReconnect: false,
  });
  const loading = !!submitted && (simulation.isPending || simulation.isFetching || simulation.isPaused);
  const result = submitted && !loading && simulation.isSuccess ? simulation.data : null;
  const canExport = result?.status === "ok";
  const { items } = draft;
  const { total, difference, error } = validateWeights(items);
  const submission = labSubmission(draft);

  function edit(changes: Partial<LabDraft>, added?: { code: string; name: string }) {
    // 改动后停止观察上次请求，迟到的响应不能覆盖新情景。
    if (result || added) {
      const next = { ...names };
      for (const fund of result?.funds ?? []) if (fund.name) next[fund.code] = fund.name;
      if (added) next[added.code] = added.name;
      setNames(next);
    }
    dispatch({ type: "edit", changes });
  }

  function run() {
    if (!submission || loading) return;
    dispatch({ type: "run", submitted: submission });
    try {
      window.history.replaceState(null, "", submission.path);
    } catch {
      // 地址写入失败不阻断模拟；清掉待导航状态，分享链接仍可通过复制按钮取得。
      dispatch({ type: "runAddressFailed" });
    }
    if (submitted) void simulation.refetch();
  }

  function copyLink() {
    if (submitted && result) void copyLabLink(submitted, ++copyVersion.current, dispatch);
  }

  function download(format: "md" | "csv") {
    if (!result || !canExport) return;
    const now = new Date();
    const blob = format === "md"
      ? new Blob([buildLabReport(result, now)], { type: "text/markdown;charset=utf-8" })
      : new Blob(["\uFEFF", buildLabCsv(result)], { type: "text/csv;charset=utf-8" });
    const anchor = document.createElement("a");
    anchor.href = URL.createObjectURL(blob);
    anchor.download = labFilename(format, now);
    anchor.click();
    URL.revokeObjectURL(anchor.href);
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-5 px-4 py-6 sm:px-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">组合实验室</h1>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{DISCLAIMER}</p>
      </header>

      {warnings.length > 0 && (
        <p role="alert" className="rounded-xl border border-warning/60 p-3 text-sm">
          分享参数有误，未自动运行。{warnings.join("。")}。请核对输入。
        </p>
      )}

      <section aria-label="编辑模拟情景" className={`${panel} grid gap-5 md:grid-cols-[minmax(0,1.55fr)_minmax(260px,1fr)]`}>
        <div className="flex min-w-0 flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold">基金与权重 <span className={`${hint} font-normal`}>已选 {items.length} 只 · 限 2–6 只</span></h2>
            <button className={button} disabled={items.length < 2}
              onClick={() => edit({ items: equalWeights(items) })}>等权填充</button>
          </div>
          <FundSearch items={items} onAdd={(code, name) =>
            edit({ items: [...items, { code, percent: "" }] }, { code, name })} />
          {!items.length && (
            <div className="grid flex-1 place-content-center rounded-xl border border-dashed border-border px-3 py-8 text-center">
              <p className="text-sm font-medium">从添加两只基金开始</p>
              <p className={`${hint} mt-1`}>逐只输入假设权重，或点击「等权填充」。</p>
            </div>
          )}
          <ul className="divide-y divide-border">
            {items.map(({ code, percent }) => (
              <li key={code} className="flex items-center gap-1 py-2">
                <div className="min-w-0 flex-1 pr-1">
                  <p className="text-sm font-medium">
                    <FundName code={code} name={result?.funds.find((f) => f.code === code)?.name || names[code]}
                      lookup={!submitted} />
                  </p>
                  <p className={`${hint} tabular-nums`}>{code}</p>
                </div>
                <label className="flex min-h-11 w-28 items-center gap-1 rounded-xl border border-border px-2 text-sm focus-within:border-accent">
                  <input aria-label={`${code} 假设权重（%）`} inputMode="decimal" placeholder="权重"
                    className="min-w-0 flex-1 text-right tabular-nums outline-none" value={percent}
                    onChange={(e) => edit({ items: items.map((i) => i.code === code ? { code, percent: e.target.value } : i) })} />
                  %
                </label>
                <button aria-label={`移除 ${code}`} className="grid size-11 shrink-0 place-items-center rounded-xl text-muted-foreground hover:bg-muted"
                  onClick={() => edit({ items: items.filter((i) => i.code !== code) })}>
                  <X size={18} />
                </button>
              </li>
            ))}
          </ul>
          <div aria-live="polite" className="mt-auto border-t border-border pt-3">
            <div className="flex flex-wrap justify-between gap-1 text-sm font-medium tabular-nums">
              <span>权重合计 {total}%</span>
              {difference !== 0 && <span>{difference < 0 ? "还差" : "超出"} {Math.abs(difference)} 个百分点</span>}
            </div>
            {error && items.length > 0 && <p className="mt-1 text-sm">{error}</p>}
            <p className={`${hint} mt-1`}>允许偏差 ±0.1 个百分点。后端不会自动归一，差额作为不计息余额。</p>
          </div>
        </div>

        <div className="flex min-w-0 flex-col gap-4 rounded-xl bg-muted/60 p-4 text-sm">
          <label>模拟区间
            <select className={`${field} mt-1.5`} value={draft.range}
              onChange={(e) => edit({ range: e.target.value as LabDraft["range"] })}>
              {RANGE_OPTIONS.map(({ value, label }) => (
                <option key={value} value={value}>{value === "ALL" ? label : `近${label}`}</option>
              ))}
            </select>
          </label>
          <label>再平衡
            <select className={`${field} mt-1.5`} value={draft.rebalance}
              onChange={(e) => edit({ rebalance: e.target.value as LabDraft["rebalance"] })}>
              {Object.entries(REBALANCE).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label>假设金额（元）
            <input className={`${field} mt-1.5 tabular-nums aria-invalid:border-warning`} inputMode="decimal"
              aria-invalid={!validAmount(draft.amount)}
              value={draft.amount} onChange={(e) => edit({ amount: e.target.value })} />
            <span className={hint}>{!validAmount(draft.amount) && "金额无效。"}请输入 0.01 至 10 亿元的金额。</span>
          </label>
          <button disabled={!submission || loading} onClick={run}
            className="mt-auto inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-foreground font-medium text-background disabled:opacity-40">
            <Play size={16} /> {loading ? "正在模拟…" : "运行模拟"}
          </button>
        </div>
      </section>

      <Scenarios draft={draft} valid={!!submission} onLoad={edit} />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">模拟结果</h2>
        <div className="flex flex-wrap gap-2">
          <button className={button} disabled={!result} onClick={copyLink}>
            <Link2 size={16} /> {copyState || "复制分享链接"}
          </button>
          <button className={button} disabled={!canExport} onClick={() => download("md")}>
            <Download size={16} /> 导出 Markdown
          </button>
          <button className={button} disabled={!canExport} onClick={() => download("csv")}>
            <Download size={16} /> 导出 CSV
          </button>
        </div>
      </div>

      {manualLink && (
        <label className="block text-sm">手动复制分享链接
          <input readOnly value={manualLink} onFocus={(e) => e.currentTarget.select()}
            className={`${field} mt-1.5`} aria-label="手动复制分享链接" />
        </label>
      )}
      {!submitted && <p className={hint}>运行后可查看共同区间、组合价值曲线和贡献分解。分享链接包含基金代码、权重、区间、再平衡方式与假设金额。</p>}
      {loading && (
        <div role="status" className={panel}>
          <p className="text-sm">{simulation.isPaused ? "当前离线，请求已暂停。" : "正在读取共同观测数据并计算组合价值…"}</p>
          <div className="mt-3 h-28 animate-pulse rounded-xl bg-muted" />
        </div>
      )}
      {submitted && !loading && simulation.isError && (
        <div role="alert" className={`${panel} space-y-3 text-sm`}>
          <p className="font-medium">模拟失败</p>
          <p>{apiErrorMessage(simulation.error, "组合模拟接口暂时不可用，请稍后重试。")}</p>
          <button className={button} onClick={run}><RefreshCw size={16} /> 重试</button>
        </div>
      )}
      {result && <Results result={result} />}
    </div>
  );
}

function Results({ result: r }: { result: PortfolioLabResult }) {
  return (
    <>
      {r.status === "not_comparable" && (
        <div role="alert" className="rounded-2xl border border-warning/60 bg-muted/40 p-4">
          <h3 className="font-semibold">当前情景不可比</h3>
          <p className="mt-1 text-sm">{r.reason}</p>
        </div>
      )}
      <section className={panel} aria-label="区间与观测">
        <dl className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {labSummary(r).map(([title, detail]) => (
            <div key={title}>
              <dt className={hint}>{title}</dt>
              <dd className="mt-1 text-sm font-medium tabular-nums">{detail}</dd>
            </div>
          ))}
        </dl>
        {r.status === "ok" && r.rebalance_dates.length > 0 && (
          <details className="mt-3 border-t border-border">
            <summary className="min-h-11 cursor-pointer py-3 text-sm">再平衡日期（{r.rebalance_dates.length} 次）</summary>
            <p className={`${hint} flex flex-wrap gap-x-3 gap-y-1 tabular-nums`}>
              {r.rebalance_dates.map((d) => <span key={d}>{d}</span>)}
            </p>
          </details>
        )}
        <p className={`${hint} mt-2`}>数据生成时间 {formatGeneratedAt(r.generated_at)}</p>
      </section>

      {r.status === "ok" && r.metrics && (
        <>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {labMetrics(r.metrics).map(({ label, value, text, note }) => (
              <div key={label} className="rounded-2xl border border-border p-4">
                <dt className={hint}>{label}</dt>
                <dd className={`my-1 break-words text-xl font-semibold tabular-nums ${profitToneClass(value)}`}>{text}</dd>
                <dd className={hint}>{note}</dd>
              </div>
            ))}
          </dl>
          <section className={panel}>
            <h3 className="font-semibold">组合价值曲线</h3>
            <p className={`${hint} mt-1`}>共同观测日的组合假设价值（元）</p>
            <div className="mt-3 h-72 w-full sm:h-88">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={r.series} margin={{ top: 10, right: 10, bottom: 6, left: 0 }}>
                  <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="date" axisLine={false} tickLine={false} minTickGap={32}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }} dy={6} />
                  <YAxis domain={["auto", "auto"]} width="auto" axisLine={false} tickLine={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }} />
                  <Tooltip contentStyle={{ background: "var(--background)", borderRadius: 12, border: "1px solid var(--border)" }}
                    formatter={(v) => [`${money(Number(v))} 元`, "假设价值"]} />
                  <Line dataKey="value" type="linear" dot={false} isAnimationActive={false}
                    stroke="var(--accent)" strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>
        </>
      )}
      {labTables(r).map((table) => <ResultTable key={table.title} table={table} />)}
      <section className={panel}>
        <h3 className="font-semibold">口径说明</h3>
        <ul className={`${hint} mt-3 list-disc space-y-1 pl-5`}>
          {r.definitions.map((line, i) => <li key={i} className="whitespace-pre-wrap">{line}</li>)}
        </ul>
      </section>
    </>
  );
}

function ResultTable({ table }: { table: LabTable }) {
  return (
    <section className={panel}>
      <h3 className="font-semibold">{table.title}</h3>
      {table.rows.length ? (
        <div className="mt-3 overflow-x-auto">
          <table aria-label={table.title} className="w-full whitespace-nowrap text-left text-sm tabular-nums">
            <thead className={hint}>
              <tr className="border-b border-border">
                {table.headers.map((h) => <th key={h} scope="col" className="py-2 pr-5 font-medium">{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((row, i) => (
                <tr key={i} className="border-b border-border/60 last:border-none">
                  {row.map((cell, j) => (
                    <td key={j} className="py-3 pr-5">
                      {typeof cell === "object" ? <span className={profitToneClass(cell.value)}>{cell.text}</span> : cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className={`${hint} mt-2`}>{table.empty}</p>}
      {table.note && <p className={`${hint} mt-2`}>{table.note}</p>}
    </section>
  );
}

export default function PortfolioLabPage() {
  return (
    <Suspense fallback={<p role="status" className="py-10 text-center text-sm">正在打开组合实验室…</p>}>
      <LabInner />
    </Suspense>
  );
}
