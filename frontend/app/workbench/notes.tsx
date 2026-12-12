"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Download, Trash2, Upload } from "lucide-react";
import type { ComparisonRange } from "@/services/fund";
import { formatGeneratedAt, rangeLabel } from "./workbench-logic";
import {
  MAX_NOTE_CHARS,
  buildExport,
  noteStorageKey,
  parseImportedNote,
  parseStoredNoteResult,
  serializeNote,
  type ResearchNote,
} from "./notes-logic";

interface Props {
  codes: string[];
  range: ComparisonRange;
  onApplySelection: (codes: string[], range: ComparisonRange) => void;
}

const MAX_IMPORT_BYTES = 1024 * 1024;

/**
 * 研究笔记（本地版）：结论 + 限制，按基金组合+区间存 localStorage。
 * 父组件以 key={noteStorageKey} 挂载，切换组合即换一份笔记。
 * 不上云、不进分享链接。
 */
export function WorkbenchNotes({ codes, range, onApplySelection }: Props) {
  const storageKey = noteStorageKey(codes, range);
  // 订阅 storage 事件：其他标签页改了同一份笔记时本页跟随刷新。
  const subscribe = useCallback(
    (onChange: () => void) => {
      const handler = (event: StorageEvent) => {
        if (event.key === storageKey || event.key === null) onChange();
      };
      window.addEventListener("storage", handler);
      return () => window.removeEventListener("storage", handler);
    },
    [storageKey]
  );
  const storedRaw = useSyncExternalStore(
    subscribe,
    () => {
      try {
        return window.localStorage.getItem(storageKey);
      } catch {
        return null;
      }
    },
    () => null
  );
  const { note: stored, corrupt: storedCorrupt } = parseStoredNoteResult(storedRaw);
  const [draft, setDraft] = useState<ResearchNote | null>(null);
  const [saveState, setSaveState] = useState<
    | { kind: "idle" }
    | { kind: "saved"; at: string }
    | { kind: "failed" }
    | { kind: "message"; text: string }
  >({ kind: "idle" });
  const fileInput = useRef<HTMLInputElement | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const note = draft ?? stored;

  // 其他标签页删除/改动同一笔记时，保存状态不能继续声称已保存：
  // 记录本页最后一次自己写入的原始值，与存储不一致即外部改动。
  const [ownRaw, setOwnRaw] = useState<string | null>(null);
  const externalChange =
    !draft && ownRaw !== null && storedRaw !== ownRaw
      ? storedRaw
        ? "笔记已在其他标签页更新。"
        : "笔记已在其他标签页删除。"
      : null;

  // 编辑即时落盘（localStorage 同步写很便宜），不留防抖丢失窗口；
  // 保存后清空 draft，显示回到存储值，其他标签页的修改能跟随进来。
  const edit = (patch: Partial<ResearchNote>) => {
    const next: ResearchNote = {
      ...note,
      ...patch,
      updatedAt: new Date().toISOString(),
    };
    setDraft(next);
    try {
      const raw = serializeNote(next);
      window.localStorage.setItem(storageKey, raw);
      setOwnRaw(raw);
      setDraft(null);
      setSaveState({ kind: "saved", at: next.updatedAt ?? "" });
    } catch {
      setSaveState({ kind: "failed" });
    }
  };

  const remove = () => {
    try {
      window.localStorage.removeItem(storageKey);
      setOwnRaw(null);
    } catch {
      setSaveState({
        kind: "message",
        text: "删除失败：浏览器存储不可用，笔记可能仍保留在本机。",
      });
      return;
    }
    setDraft(null);
    setSaveState({ kind: "message", text: "本组合的笔记已删除。" });
  };

  const exportNote = () => {
    const payload = buildExport(codes, range, note);
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `workbench-note-${codes.join("-")}-${range}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const importNote = async (file: File) => {
    if (file.size > MAX_IMPORT_BYTES) {
      setSaveState({ kind: "message", text: "导入失败：文件超过 1 MB，不是笔记文件。" });
      return;
    }
    let text: string;
    try {
      text = await file.text();
    } catch {
      if (mounted.current) {
        setSaveState({ kind: "message", text: "导入失败：文件读取出错。" });
      }
      return;
    }
    const parsed = parseImportedNote(text);
    if (!parsed.ok) {
      if (mounted.current) {
        setSaveState({ kind: "message", text: `导入失败：${parsed.error}` });
      }
      return;
    }
    const targetKey = noteStorageKey(parsed.codes, parsed.range);
    // 目标组合已有非空笔记（包括保存失败留在内存的草稿、损坏
    // 记录）且与导入内容不同时，先确认再覆盖，不能静默丢失。
    let existing: ResearchNote | null = null;
    let existingCorrupt = false;
    try {
      const parsedExisting = parseStoredNoteResult(
        window.localStorage.getItem(targetKey)
      );
      existing = parsedExisting.note;
      existingCorrupt = parsedExisting.corrupt;
    } catch {
      existing = null;
    }
    if (targetKey === storageKey && draft && (draft.conclusion || draft.limitations)) {
      existing = draft;
    }
    if (
      (existingCorrupt ||
        (existing && (existing.conclusion || existing.limitations))) &&
      (existingCorrupt ||
        existing!.conclusion !== parsed.note.conclusion ||
        existing!.limitations !== parsed.note.limitations) &&
      !window.confirm(
        "目标基金组合已有笔记，导入会覆盖它。确定继续吗？"
      )
    ) {
      if (mounted.current) {
        setSaveState({ kind: "message", text: "已取消导入，原笔记保留。" });
      }
      return;
    }
    try {
      window.localStorage.setItem(targetKey, serializeNote(parsed.note));
    } catch {
      if (mounted.current) setSaveState({ kind: "failed" });
      return;
    }
    if (!mounted.current) return;
    const sameSelection =
      noteStorageKey(parsed.codes, parsed.range) === storageKey;
    if (sameSelection) {
      setOwnRaw(serializeNote(parsed.note));
      setDraft(null);
      setSaveState({ kind: "message", text: "笔记已导入到当前组合。" });
    } else {
      setSaveState({
        kind: "message",
        text: "笔记已导入，正在切换到它对应的基金组合与区间。",
      });
      onApplySelection(parsed.codes, parsed.range);
    }
  };

  return (
    <section
      aria-label="研究笔记"
      className="mt-5 rounded-2xl border border-border bg-background p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold tracking-tight">研究笔记（本地）</h2>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={exportNote}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
          >
            <Download className="h-3.5 w-3.5" /> 导出 JSON
          </button>
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
          >
            <Upload className="h-3.5 w-3.5" /> 导入 JSON
          </button>
          <input
            ref={fileInput}
            type="file"
            accept="application/json,.json"
            aria-label="选择要导入的笔记 JSON 文件"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void importNote(file);
            }}
          />
          <button
            type="button"
            onClick={remove}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground"
          >
            <Trash2 className="h-3.5 w-3.5" /> 删除本组合笔记
          </button>
        </div>
      </div>
      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
        笔记按「{codes.join("、")} · {rangeLabel(range)}」单独保存，只存在这台设备的浏览器里，
        不上云、不进分享链接；换组合或区间会切换到对应的笔记。清空浏览器数据会丢失，重要笔记请导出备份。
      </p>

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <label className="block">
          <span className="text-sm font-medium">结论</span>
          <textarea
            value={note.conclusion}
            maxLength={MAX_NOTE_CHARS}
            rows={5}
            placeholder="这次比较得出了什么结论？依据是哪个共同区间、哪些指标？"
            onChange={(e) => edit({ conclusion: e.target.value })}
            className="mt-2 w-full rounded-xl border border-border bg-transparent px-3 py-2.5 text-sm leading-relaxed outline-none placeholder:text-muted-foreground focus:border-foreground/40"
          />
        </label>
        <label className="block">
          <span className="text-sm font-medium">限制</span>
          <textarea
            value={note.limitations}
            maxLength={MAX_NOTE_CHARS}
            rows={5}
            placeholder="这个结论有什么限制？共同区间被谁截短、样本多少、数据新旧如何？"
            onChange={(e) => edit({ limitations: e.target.value })}
            className="mt-2 w-full rounded-xl border border-border bg-transparent px-3 py-2.5 text-sm leading-relaxed outline-none placeholder:text-muted-foreground focus:border-foreground/40"
          />
        </label>
      </div>

      {storedCorrupt && !draft ? (
        <p role="alert" className="mt-3 text-xs text-negative">
          本机保存的笔记已损坏，无法读取；编辑会覆盖损坏记录，导入前也会先确认。
        </p>
      ) : null}
      <p role="status" className="mt-3 text-xs text-muted-foreground">
        {externalChange
          ? externalChange
          : saveState.kind === "saved"
          ? `已保存到本机${saveState.at ? `（北京时间 ${formatGeneratedAt(saveState.at)}）` : ""}。`
          : saveState.kind === "failed"
            ? "保存失败：浏览器存储不可用（可能是隐私模式或空间已满），请导出 JSON 备份。"
            : saveState.kind === "message"
              ? saveState.text
              : note.updatedAt
                ? `上次保存：北京时间 ${formatGeneratedAt(note.updatedAt)}。编辑后自动保存。`
                : "编辑后自动保存到本机。"}
      </p>
    </section>
  );
}
