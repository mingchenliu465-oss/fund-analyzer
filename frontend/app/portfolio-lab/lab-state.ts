import { buildLabSearch, buildPayload, parseLabParams, type LabDraft } from "./lab-logic";

// 请求和分享路径来自同一份输入，保留原始百分数和所有默认参数。
export function labSubmission(draft: LabDraft) {
  const payload = buildPayload(draft);
  if (!payload) return null;
  const search = buildLabSearch(draft);
  return { payload, path: `/portfolio-lab${search}`, searchKey: new URLSearchParams(search).toString() };
}

type Submission = NonNullable<ReturnType<typeof labSubmission>>;
const idleCopy = { copyVersion: null as number | null, copyState: "", manualLink: "" };

export function labFromSearch(search: string) {
  const { draft, warnings, autoRun } = parseLabParams(search);
  return {
    search, pendingSearch: null as string | null, draft, warnings,
    submitted: autoRun ? labSubmission(draft) : null,
    ...idleCopy,
  };
}

type LabAction =
  | { type: "navigate"; search: string }
  | { type: "edit"; changes: Partial<LabDraft> }
  | { type: "run"; submitted: Submission }
  | { type: "runAddressFailed" }
  | { type: "copy"; version: number }
  | { type: "copied"; version: number; message: string; manualLink?: string };

type LabState = ReturnType<typeof labFromSearch>;

export function labReducer(state: LabState, action: LabAction): LabState {
  switch (action.type) {
    case "navigate":
      // Next 会将 replaceState 的参数编码后回传。仅确认本次写入，保留期间的编辑。
      if (action.search === state.pendingSearch) {
        return { ...state, search: action.search, pendingSearch: null };
      }
      return labFromSearch(action.search);
    case "edit":
      return { ...state, draft: { ...state.draft, ...action.changes }, warnings: [], submitted: null, ...idleCopy };
    case "run":
      return {
        ...state, submitted: action.submitted, warnings: [], ...idleCopy,
        pendingSearch: action.submitted.searchKey === state.search ? null : action.submitted.searchKey,
      };
    case "runAddressFailed":
      return { ...state, pendingSearch: null };
    case "copy":
      return { ...state, copyVersion: action.version, copyState: "", manualLink: "" };
    case "copied":
      return action.version === state.copyVersion
        ? { ...state, copyState: action.message, manualLink: action.manualLink ?? "" } : state;
  }
}

export async function copyLabLink(submitted: Submission, version: number, dispatch: (action: LabAction) => void) {
  dispatch({ type: "copy", version });
  // 只分享白名单参数重建的规范链接；剪贴板失败时把同一条链接给用户手动复制，
  // 不让用户复制可能夹带无关参数/fragment 的地址栏。
  let url = submitted.path;
  try {
    url = new URL(submitted.path, window.location.origin).href;
    await navigator.clipboard.writeText(url);
    dispatch({ type: "copied", version, message: "链接已复制" });
  } catch {
    dispatch({ type: "copied", version, message: "自动复制失败，请手动复制下方链接", manualLink: url });
  }
}
