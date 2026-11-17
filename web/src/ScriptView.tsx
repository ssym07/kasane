import { useEffect, useRef, useState } from "react";
import { api, type Layer, type Project, type ScriptRow } from "./api";

type Props = {
  project: Project;
  branch: string | null;
  layer: Layer | null;
  selected: string | null;
  onSelect: (node: string | null) => void;
  busy: boolean;
  run: (fn: () => Promise<Project | void>) => Promise<boolean>;
  setError: (msg: string) => void;
  onExported: (file: string, slides: number, label: string) => void;
};

function sourceLabel(row: ScriptRow, project: Project): string {
  if (!row.source) return "原稿なし";
  const names = new Map(project.layers.map((l) => [l.id, l.name]));
  const parts = row.source.split("|").map((p) =>
    p.startsWith("B:") ? `「${p.slice(2)}」専用` : p.startsWith("L:") ? names.get(p.slice(2)) ?? "レイヤー" : "共通",
  );
  return parts.join("・") + (row.fallback ? "（未翻訳）" : "");
}

/** 原稿の画面: Branchの経路順に、スライドごとの原稿を書く */
export function ScriptView({ project, branch, layer, selected, onSelect, busy, run, setError, onExported }: Props) {
  const [rows, setRows] = useState<ScriptRow[] | null>(null);
  const label = (branch ?? "Base全体") + (layer ? ` × ${layer.name}` : "");

  useEffect(() => {
    api
      .scripts(branch, layer?.id ?? null)
      .then(setRows)
      .catch((e) => setError(String(e)));
  }, [project.manifest.updated, branch, layer?.id]);

  const save = (row: ScriptRow, text: string, branchOnly: boolean) =>
    run(() => api.setScript(row.slide, text, branchOnly ? branch : null, layer?.id ?? null));

  const exportPdf = async () => {
    try {
      const r = await api.scriptsPdf(branch, layer?.id ?? null);
      onExported(r.file, r.slides, `${label} の原稿PDF`);
    } catch (e) {
      setError(String(e));
    }
  };

  const written = rows?.filter((r) => r.text.trim() && !r.fallback).length ?? 0;
  return (
    <div className="script-view">
      <div className="script-head">
        <strong>「{label}」の原稿</strong>
        <span className="muted">
          {rows ? `${rows.length}枚中 ${written}枚に原稿あり` : "読み込み中…"}
          {layer && rows && rows.some((r) => r.fallback) && ` · 未翻訳 ${rows.filter((r) => r.fallback).length}枚`}
        </span>
        <span className="spacer" />
        <button
          disabled={busy}
          title="Base資料のノート欄の内容を、共通の原稿として取り込みます（共通の原稿が空のスライドだけ）"
          onClick={() =>
            run(async () => {
              const p = await api.importNotes();
              return p;
            })
          }
        >
          ノートから取り込む
        </button>
        <button className="primary" disabled={busy || !rows?.length} onClick={exportPdf}>
          原稿PDFを書き出し
        </button>
      </div>
      <p className="muted script-hint">
        PPTXを書き出すと、ここで書いた原稿がノート欄に入ります。「PowerPointで編集」でノートを直して保存すると、ここに反映されます。
        {layer ? `「${layer.name}」を選んでいるので、${layer.name}の原稿を書きます。` : ""}
      </p>
      <ol className="script-rows">
        {rows?.map((r, i) => (
          <ScriptItem
            key={(r.node ?? r.slide) + "|" + r.source + "|" + r.text}
            index={i + 1}
            row={r}
            branch={branch}
            layer={layer}
            selected={!!r.node && r.node === selected}
            sourceLabel={sourceLabel(r, project)}
            onFocus={() => onSelect(r.node)}
            onSave={save}
          />
        ))}
      </ol>
    </div>
  );
}

function ScriptItem({
  index,
  row,
  branch,
  layer,
  selected,
  sourceLabel,
  onFocus,
  onSave,
}: {
  index: number;
  row: ScriptRow;
  branch: string | null;
  layer: Layer | null;
  selected: boolean;
  sourceLabel: string;
  onFocus: () => void;
  onSave: (row: ScriptRow, text: string, branchOnly: boolean) => void;
}) {
  // 未翻訳(他の言語の原稿を借りている)なら、空欄から書き始めて下に元の原稿を見せる
  const [text, setText] = useState(row.fallback ? "" : row.text);
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) {
      el.style.height = "auto";
      el.style.height = Math.max(64, el.scrollHeight + 2) + "px";
    }
  }, [text]);
  const initial = row.fallback ? "" : row.text;
  return (
    <li className={"script-item" + (selected ? " sel" : "")}>
      <div className="script-meta">
        <span className="pno">{index}</span>
        <span className="script-title">
          #{row.order} {row.title || "（無題）"}
        </span>
        <span className={"src" + (row.fallback ? " fallback" : "") + (row.branch_specific ? " branch" : "")}>{sourceLabel}</span>
        {branch && (
          <label className="branch-only" title={`チェックすると、この原稿は「${branch}」を発表するときだけ使います`}>
            <input
              type="checkbox"
              checked={row.branch_specific}
              onChange={(e) => onSave(row, e.target.checked ? text || row.text : "", true)}
            />
            「{branch}」だけの原稿
          </label>
        )}
      </div>
      <textarea
        ref={ref}
        value={text}
        placeholder={row.fallback ? `${layer?.name ?? ""}の原稿（未翻訳）` : "このスライドで話すこと"}
        onFocus={onFocus}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => {
          if (text.trim() !== initial.trim()) onSave(row, text, row.branch_specific);
        }}
      />
      {row.fallback && row.text && <div className="borrowed">元の原稿: {row.text}</div>}
    </li>
  );
}
