export type Slide = {
  id: string;
  sldId: string;
  title: string;
  lines: string[];
  shapes: Record<string, string>;
  description: string;
};
export type GNode = { id: string; slide: string; x: number; y: number };
export type GEdge = { source: string; target: string; branches: string[] };
export type Branch = { name: string; color: string; nodes: string[] };
export type Issue = { level: "warning" | "error"; message: string; node?: string; branch?: string };
export type Stale = { slide: string; shape: string | null; reason: string; shape_name: string };
export type Layer = {
  id: string;
  name: string;
  color: string;
  changed_slides: string[];
  counts: { replaced: number; added: number; removed: number };
  stale: Stale[];
};
export type Project = {
  root: string;
  manifest: { name: string; updated: string };
  slides: Slide[];
  nodes: GNode[];
  edges: GEdge[];
  branches: Branch[];
  issues: Issue[];
  editing: boolean;
  layers: Layer[];
  result?: Record<string, unknown>;
};

export type SyncReport = {
  new_slides: string[];
  duplicated_slides: { id: string; from: string }[];
  deleted_slides: string[];
  new_shapes: number;
  duplicated_shapes: number;
};
export type EditStatus = {
  active: boolean;
  file?: string;
  started?: string;
  syncs?: number;
  last_sync?: string | null;
  last_report?: SyncReport | null;
  error?: string | null;
  needs_confirm?: boolean;
  layer?: string | null;
  layer_name?: string | null;
  branch?: string | null;
  project_updated?: string;
};

export type Revision = {
  id: string;
  parent: string | null;
  created: string;
  message: string;
  auto?: boolean;
  stats: { slides: number; branches: number; layers: number };
};
export type HistoryInfo = { revisions: Revision[]; dirty: boolean; size: number };
export type HistoryDiff = {
  empty: boolean;
  slides: { added: string[]; removed: string[]; changed: string[] };
  descriptions: { slide: string; before: string; after: string }[];
  branches: {
    added: { name: string; count: number }[];
    removed: { name: string; count: number }[];
    changed: { name: string; before: string[]; after: string[]; added: string[]; removed: string[] }[];
  };
  moved_nodes: number;
  layers: { added: string[]; removed: string[]; changed: { name: string; renamed_from: string | null; slides: string[] }[] };
};

export type PreviewStatus = {
  available: boolean;
  running: boolean;
  images: Record<string, string>;
  /** Quick Look で描けなかったスライドID(中身が変わるまで作り直さない) */
  failed?: string[];
  error: string | null;
};

export type ScriptRow = {
  node: string | null;
  slide: string;
  order: number;
  title: string;
  text: string;
  source: string | null;
  fallback: boolean;
  branch_specific: boolean;
};

export class ApiError extends Error {}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch("/api" + path, init);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* 本文がJSONでない */
    }
    throw new ApiError(msg);
  }
  return res.json();
}

const enc = encodeURIComponent;

export const api = {
  project: () => call<Project>("GET", "/project"),
  addNode: (slide: string, x: number, y: number, appendTo?: string) =>
    call<Project>("POST", "/nodes", { slide, x, y, append_to: appendTo ?? null }),
  moveNodes: (positions: Record<string, { x: number; y: number }>) =>
    call<Project>("PUT", "/nodes/positions", { positions }),
  layout: () => call<Project>("POST", "/layout"),
  removeNode: (id: string) => call<Project>("DELETE", `/nodes/${enc(id)}`),
  createBranch: (name: string, base?: string, until?: string) =>
    call<Project>("POST", "/branches", { name, base: base ?? null, until: until ?? null }),
  createBranchPlanned: (name: string, plan: { node: string; action: string }[]) =>
    call<Project>("POST", "/branches/planned", { name, plan }),
  updateBranch: (name: string, patch: { new_name?: string; nodes?: string[] }) =>
    call<Project>("PATCH", `/branches/${enc(name)}`, patch),
  deleteBranch: (name: string) => call<Project>("DELETE", `/branches/${enc(name)}`),
  merge: (name: string, target: string, follow: string | null) =>
    call<Project>("POST", `/branches/${enc(name)}/merge`, { target, follow }),
  connect: (name: string, source: string, target: string) =>
    call<Project>("POST", `/branches/${enc(name)}/connect`, { source, target }),
  export: (branch: string | null, layer: string | null) =>
    call<{ file: string; path: string; slides: number }>("POST", "/export", { branch, layer }),
  createLayer: (name: string) => call<Project>("POST", "/layers", { name }),
  renameLayer: (key: string, newName: string) => call<Project>("PATCH", `/layers/${enc(key)}`, { new_name: newName }),
  deleteLayer: (key: string) => call<Project>("DELETE", `/layers/${enc(key)}`),
  resolve: (key: string, slide: string, shape: string, action: "accept" | "revert") =>
    call<Project>("POST", `/layers/${enc(key)}/resolve`, { slide, shape, action }),
  open: (name: string) => call<{ ok: boolean }>("POST", "/open", { name }),
  sync: (file: File, allowDelete: boolean) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("allow_delete", String(allowDelete));
    return call<Project>("POST", "/sync", fd);
  },
  duplicate: (slide: string, branch: string | null, after: string | null) =>
    call<Project>("POST", `/slides/${enc(slide)}/duplicate`, { branch, after }),
  editStatus: () => call<EditStatus>("GET", "/edit"),
  editStart: (layer: string | null, branch: string | null) => call<EditStatus>("POST", "/edit/start", { layer, branch }),
  setDescription: (slide: string, text: string) => call<Project>("PUT", `/slides/${enc(slide)}/description`, { text }),
  layouts: () => call<{ part: string; name: string; type: string }[]>("GET", "/layouts"),
  addBlank: (layout: string | null, title: string, branch: string | null, after: string | null) =>
    call<Project>("POST", "/slides", { layout, title, branch, after }),
  editStop: () => call<Project>("POST", "/edit/stop"),
  editConfirmDelete: () => call<EditStatus>("POST", "/edit/confirm-delete"),
  history: () => call<HistoryInfo>("GET", "/history"),
  commit: (message: string) => call<Revision>("POST", "/history/commit", { message }),
  historyDiff: (a: string, b: string) => call<HistoryDiff>("GET", `/history/diff?a=${enc(a)}&b=${enc(b)}`),
  restore: (rev: string) => call<Project>("POST", "/history/restore", { rev }),
  previews: (layer: string | null) => call<PreviewStatus>("GET", "/previews" + (layer ? `?layer=${enc(layer)}` : "")),
  previewUrl: (key: string) => `/api/previews/img/${key}.png`,
  scripts: (branch: string | null, layer: string | null) => {
    const q = new URLSearchParams();
    if (branch) q.set("branch", branch);
    if (layer) q.set("layer", layer);
    return call<ScriptRow[]>("GET", "/scripts?" + q.toString());
  },
  setScript: (slide: string, text: string, branch: string | null, layer: string | null) =>
    call<Project>("PUT", "/scripts", { slide, text, branch, layer }),
  importNotes: () => call<Project>("POST", "/scripts/import-notes", { overwrite: false }),
  scriptsPdf: (branch: string | null, layer: string | null) =>
    call<{ file: string; slides: number }>("POST", "/export/scripts-pdf", { branch, layer }),
  downloadUrl: (name: string) => `/api/exports/${enc(name)}`,
};
