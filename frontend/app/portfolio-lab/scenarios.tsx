"use client";

import { useState, useSyncExternalStore } from "react";
import { Bookmark, Trash2 } from "lucide-react";
import { rangeLabel } from "../workbench/workbench-logic";
import {
  parseScenarios, serializeScenariosPreserving, REBALANCE, type LabDraft, type LabScenario,
} from "./lab-logic";

const KEY = "fund-analyzer:portfolio-lab:v1";

function subscribe(notify: () => void) {
  window.addEventListener("storage", notify);
  window.addEventListener(KEY, notify);
  return () => {
    window.removeEventListener("storage", notify);
    window.removeEventListener(KEY, notify);
  };
}

function read() {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return undefined;
  }
}

export function Scenarios({ draft, valid, onLoad }: {
  draft: LabDraft;
  valid: boolean;
  onLoad: (draft: LabDraft) => void;
}) {
  const raw = useSyncExternalStore(subscribe, read, () => null);
  const { scenarios, corrupt } = parseScenarios(raw ?? null);
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const duplicate = scenarios.some((s) => s.name === name.trim());

  // 提交时重读最新记录再按名称增删，避免多标签页用旧快照整体覆盖、
  // 静默删掉另一标签页刚保存的情景；有 Web Locks 时再串行化读改写。
  async function write(
    mutate: (fresh: LabScenario[]) => LabScenario[] | null, success: string, conflict: string,
    clearNameIfUnchanged?: string,
  ) {
    const apply = () => {
      const latest = read();
      if (latest === undefined) throw new Error("storage unavailable");
      const next = mutate(parseScenarios(latest).scenarios);
      if (!next) {
        setMessage(conflict);
        return;
      }
      window.localStorage.setItem(KEY, serializeScenariosPreserving(next, latest));
      window.dispatchEvent(new Event(KEY));
      setMessage(success);
      // 异步锁等待期间用户可能已输入新名称，只清掉提交时那一份。
      if (clearNameIfUnchanged !== undefined) {
        setName((prev) => prev === clearNameIfUnchanged ? "" : prev);
      }
    };
    try {
      if (navigator.locks) await navigator.locks.request(KEY, async () => apply());
      else apply();
    } catch {
      setMessage("写入失败，请检查浏览器存储权限与剩余空间。");
    }
  }

  return (
    <details className="rounded-2xl border border-border px-4 text-sm sm:px-5">
      <summary className="min-h-12 cursor-pointer py-3.5 font-medium">
        本地情景（{scenarios.length}） · 保存与载入
      </summary>
      <p className="text-xs leading-relaxed text-muted-foreground">
        仅在此浏览器保存名称和模拟参数，不保存结果或真实持仓。载入后可编辑并重新运行。
      </p>
      {raw === undefined && <p role="alert">浏览器存储不可用。</p>}
      {corrupt && <p role="alert">已跳过损坏的本地情景。下次写入时只保留有效情景。</p>}
      <form className="my-3 flex gap-2" onSubmit={(e) => {
        e.preventDefault();
        if (valid && name.trim() && !duplicate && raw !== undefined) {
          const scenarioName = name.trim();
          void write(
            (fresh) => fresh.some((s) => s.name === scenarioName) ? null : [...fresh, { ...draft, name: scenarioName }],
            "情景已保存。", "名称已存在（可能刚在其他标签页保存），请换一个名称。", name,
          );
        }
      }}>
        <input
          aria-label="情景名称" placeholder="情景名称" value={name} maxLength={100}
          onChange={(e) => { setName(e.target.value); setMessage(""); }}
          className="min-h-11 min-w-0 flex-1 rounded-xl border border-border bg-background px-3 sm:max-w-sm"
        />
        <button disabled={!valid || !name.trim() || duplicate || raw === undefined}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-border px-3 hover:bg-muted disabled:opacity-40">
          <Bookmark size={16} /> 保存情景
        </button>
      </form>
      <p role="status" className="mb-3 text-xs text-muted-foreground">
        {duplicate ? "名称已存在，请换一个名称。" : message || (!valid && "请先填写有效的模拟参数。")}
      </p>
      <ul>
        {scenarios.map((s) => (
          <li key={s.name} className="flex items-center gap-2 border-t border-border py-2">
            <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <p className="font-medium">{s.name}</p>
              <p className="text-xs text-muted-foreground">
                {s.items.length} 只 · {rangeLabel(s.range)} · {REBALANCE[s.rebalance]} · {s.amount} 元
              </p>
            </div>
            <button className="min-h-11 rounded-lg border border-border px-3 hover:bg-muted"
              onClick={() => {
                onLoad({ items: s.items, range: s.range, amount: s.amount, rebalance: s.rebalance });
                setMessage(`已载入「${s.name}」，请核对后运行。`);
                setName("");
              }}>载入</button>
            <button aria-label={`删除情景 ${s.name}`} className="grid size-11 place-items-center rounded-lg hover:bg-muted"
              onClick={() => {
                if (window.confirm(`删除本地情景「${s.name}」？`)) {
                  void write(
                    (fresh) => fresh.some((row) => row.name === s.name)
                      ? fresh.filter((row) => row.name !== s.name) : null,
                    "情景已删除。", "该情景已不存在（可能刚在其他标签页删除）。",
                  );
                }
              }}>
              <Trash2 size={16} />
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}
