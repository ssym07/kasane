import { useState } from "react";
import type { Branch } from "./api";

export type Action = "share" | "duplicate" | "blank" | "skip";
export type PlanRow = { node: string; action: Action };

const ACTIONS: { key: Action; label: string; title: string }[] = [
  { key: "share", label: "共有", title: "元と同じスライドを使う（どちらで直しても両方に反映）" },
  { key: "duplicate", label: "複製", title: "元のスライドを複製した別のスライドにする（元の内容から変えたいとき）" },
  { key: "blank", label: "空", title: "同じレイアウト・タイトルの空のスライドにする（一から作るとき）" },
  { key: "skip", label: "外す", title: "このBranchでは使わない" },
];

type Props = {
  branches: Branch[];
  initialBase: string | null;
  /** このノードまでを共有、以降を外した状態で開く(「ここから分岐」) */
  until?: string | null;
  label: (nodeId: string) => string;
  describe: (nodeId: string) => string;
  busy: boolean;
  disabledReason: string | null;
  onCreate: (name: string, rows: PlanRow[]) => void;
  onCancel: () => void;
};

function rowsFor(branches: Branch[], base: string | null, until?: string | null): PlanRow[] {
  const b = branches.find((x) => x.name === base);
  if (!b) return [];
  const cut = until ? b.nodes.indexOf(until) : -1;
  return b.nodes.map((node, i) => ({ node, action: cut >= 0 && i > cut ? "skip" : "share" }));
}

/** 元にするBranchのスライドごとに、共有・複製・空・外すを選んで新しいBranchを作る */
export function BranchPlanner({ branches, initialBase, until, label, describe, busy, disabledReason, onCreate, onCancel }: Props) {
  const [name, setName] = useState("");
  const [base, setBase] = useState<string | null>(initialBase);
  const [rows, setRows] = useState<PlanRow[]>(() => rowsFor(branches, initialBase, until));

  const set = (i: number, action: Action) => setRows((r) => r.map((x, j) => (j === i ? { ...x, action } : x)));
  const upTo = (i: number) => setRows((r) => r.map((x, j) => ({ ...x, action: j <= i ? "share" : "skip" })));
  const all = (action: Action) => setRows((r) => r.map((x) => ({ ...x, action })));
  const count = (a: Action) => rows.filter((r) => r.action === a).length;
  const total = rows.length - count("skip");
  const creates = count("duplicate") + count("blank");

  return (
    <form
      className="planner"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) onCreate(name.trim(), rows);
      }}
    >
      <label>
        名前
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="例: dev" autoFocus />
      </label>
      <label>
        元にするBranch
        <select
          value={base ?? ""}
          onChange={(e) => {
            const b = e.target.value || null;
            setBase(b);
            setRows(rowsFor(branches, b));
          }}
        >
          <option value="">なし（空のBranch）</option>
          {branches.map((b) => (
            <option key={b.name} value={b.name}>
              {b.name}（{b.nodes.length}枚）
            </option>
          ))}
        </select>
      </label>
      {rows.length > 0 && (
        <>
          <div className="planner-bulk">
            <span className="muted">スライドごとの扱い</span>
            <button type="button" onClick={() => all("share")}>
              全部共有
            </button>
            <button type="button" onClick={() => all("skip")}>
              全部外す
            </button>
          </div>
          <ol className="planner-rows">
            {rows.map((r, i) => (
              <li key={r.node} className={r.action}>
                <span className="pno">{i + 1}</span>
                <span className="ptitle" title={[label(r.node), describe(r.node)].filter(Boolean).join("\n")}>
                  {label(r.node)}
                </span>
                <button type="button" className="upto" onClick={() => upTo(i)} title="ここまでを共有し、以降を外す" aria-label="ここまで共有">
                  ↧
                </button>
                <span className="seg">
                  {ACTIONS.map((a) => (
                    <button
                      type="button"
                      key={a.key}
                      className={r.action === a.key ? "on " + a.key : ""}
                      title={a.title}
                      onClick={() => set(i, a.key)}
                    >
                      {a.label}
                    </button>
                  ))}
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
      <div className="muted">
        新しいBranchは {total}枚
        {rows.length > 0 && `（共有 ${count("share")} · 複製 ${count("duplicate")} · 空 ${count("blank")}）`}
        {creates > 0 && "。複製・空のスライドはBaseに追加されます"}
      </div>
      {creates > 0 && disabledReason && <div className="warn">{disabledReason}</div>}
      <div className="row">
        <button className="primary" type="submit" disabled={busy || !name.trim() || (creates > 0 && !!disabledReason)}>
          作成
        </button>
        <button type="button" onClick={onCancel}>
          やめる
        </button>
      </div>
    </form>
  );
}
