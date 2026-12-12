import { describe, expect, it } from "vitest";
import {
  EMPTY_NOTE,
  MAX_NOTE_CHARS,
  buildExport,
  noteStorageKey,
  parseImportedNote,
  parseStoredNote,
  serializeNote,
} from "./notes-logic";

describe("noteStorageKey", () => {
  it("与选择顺序无关，按组合+区间区分", () => {
    expect(noteStorageKey(["161725", "110022"], "3Y")).toBe(
      noteStorageKey(["110022", "161725"], "3Y")
    );
    expect(noteStorageKey(["110022", "161725"], "1Y")).not.toBe(
      noteStorageKey(["110022", "161725"], "3Y")
    );
  });
});

describe("parseStoredNote", () => {
  it("往返一致", () => {
    const note = {
      conclusion: "共同区间内 A 波动更小",
      limitations: "共同区间被 B 截短",
      updatedAt: "2026-12-12T20:00:00.000Z",
    };
    expect(parseStoredNote(serializeNote(note))).toEqual(note);
  });

  it("损坏/缺失回退空笔记不抛错", () => {
    expect(parseStoredNote(null)).toEqual(EMPTY_NOTE);
    expect(parseStoredNote("{oops")).toEqual(EMPTY_NOTE);
    expect(parseStoredNote('{"conclusion":123}')).toEqual(EMPTY_NOTE);
  });

  it("超长截断", () => {
    const raw = JSON.stringify({ conclusion: "x".repeat(MAX_NOTE_CHARS + 10) });
    expect(parseStoredNote(raw).conclusion).toHaveLength(MAX_NOTE_CHARS);
  });
});

describe("导出/导入", () => {
  it("导出再导入往返一致", () => {
    const exported = buildExport(["110022", "161725"], "3Y", {
      conclusion: "结论",
      limitations: "限制",
      updatedAt: "2026-12-12T20:00:00.000Z",
    });
    const parsed = parseImportedNote(JSON.stringify(exported));
    expect(parsed).toEqual({
      ok: true,
      codes: ["110022", "161725"],
      range: "3Y",
      note: {
        conclusion: "结论",
        limitations: "限制",
        updatedAt: "2026-12-12T20:00:00.000Z",
      },
    });
  });

  it("拒绝坏 JSON、错版本、非法代码、重复、只数越界、坏区间、超长", () => {
    const base = {
      version: 1,
      funds: ["110022", "161725"],
      range: "3Y",
      conclusion: "",
      limitations: "",
      updated_at: null,
    };
    const bad = (patch: Record<string, unknown>) =>
      parseImportedNote(JSON.stringify({ ...base, ...patch })).ok;
    expect(parseImportedNote("not json").ok).toBe(false);
    expect(bad({ version: 2 })).toBe(false);
    expect(bad({ funds: ["110022", "ABC"] })).toBe(false);
    expect(bad({ funds: ["110022", "110022"] })).toBe(false);
    expect(bad({ funds: ["110022"] })).toBe(false);
    expect(bad({ funds: ["110022", "161725", "000001", "510300", "159915"] })).toBe(false);
    expect(bad({ range: "99Y" })).toBe(false);
    expect(bad({ conclusion: "x".repeat(MAX_NOTE_CHARS + 1) })).toBe(false);
    expect(bad({ conclusion: 42 })).toBe(false);
  });
});

describe("parseStoredNoteResult 损坏区分", () => {
  it("截断 JSON 标 corrupt，不吞成无笔记", async () => {
    const { parseStoredNoteResult } = await import("./notes-logic");
    expect(parseStoredNoteResult('{"conclusion":"原结论"').corrupt).toBe(true);
    expect(parseStoredNoteResult(null).corrupt).toBe(false);
  });
  it("导入上万代码先限长拒绝", async () => {
    const { parseImportedNote } = await import("./notes-logic");
    const funds = Array.from({ length: 20000 }, (_, i) =>
      String(100000 + i)
    );
    const result = parseImportedNote(
      JSON.stringify({ version: 1, funds, range: "3Y", conclusion: "", limitations: "" })
    );
    expect(result.ok).toBe(false);
  });
});
