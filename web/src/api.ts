export type Slide = { id: string; sldId: string; title: string; lines: string[]; shapes: Record<string, string> };
export type GNode = { id: string; slide: string; x: number; y: number };
export type GEdge = { source: string; target: string; branches: string[] };
export type Branch = { name: string; color: string; nodes: string[] };
export type Issue = { level: "warning" | "error"; message: string; node?: string; branch?: string };
export type Project = {
  root: string;
  manifest: { name: string; updated: string };
  slides: Slide[];
  nodes: GNode[];
  edges: GEdge[];
  branches: Branch[];
  issues: Issue[];
  result?: Record<string, unknown>;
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
  updateBranch: (name: string, patch: { new_name?: string; nodes?: string[] }) =>
    call<Project>("PATCH", `/branches/${enc(name)}`, patch),
  deleteBranch: (name: string) => call<Project>("DELETE", `/branches/${enc(name)}`),
  connect: (name: string, source: string, target: string) =>
    call<Project>("POST", `/branches/${enc(name)}/connect`, { source, target }),
  export: (branch: string | null) =>
    call<{ file: string; path: string; slides: number }>("POST", "/export", { branch }),
  open: (name: string) => call<{ ok: boolean }>("POST", "/open", { name }),
  sync: (file: File, allowDelete: boolean) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("allow_delete", String(allowDelete));
    return call<Project>("POST", "/sync", fd);
  },
  downloadUrl: (name: string) => `/api/exports/${enc(name)}`,
};
