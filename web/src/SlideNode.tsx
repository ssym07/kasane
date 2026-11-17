import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

export type Step = { branch: string; color: string; index: number | string };
/** 選択中のレイヤーでこのスライドに差分があるとき */
export type LayerMark = { name: string; color: string; stale: boolean } | null;

function LayerChip({ mark }: { mark: LayerMark }) {
  if (!mark) return null;
  return (
    <span
      className={"layer-chip" + (mark.stale ? " stale" : "")}
      style={{ color: mark.color, borderColor: mark.color }}
      title={mark.stale ? `${mark.name}: 見直しが必要な図形があります` : `${mark.name} の差分があります`}
    >
      {mark.stale ? "⚠ " : ""}
      {mark.name}
    </span>
  );
}
export type SlideNodeData = {
  order: number | null; // Base内の並び(1始まり)。削除済みなら null
  title: string;
  lines: string[];
  description: string;
  steps: Step[];
  inActive: boolean;
  activeColor: string | null;
  layer: LayerMark;
  /** 展開中の一本道の先頭なら、まとめ直す操作(枚数つき) */
  collapse?: { count: number; onCollapse: () => void };
};
export type SlideFlowNode = Node<SlideNodeData, "slide">;

export function SlideNode({ data, selected }: NodeProps<SlideFlowNode>) {
  const missing = data.order === null;
  const cls = ["slide-node", selected && "selected", data.inActive ? "in-active" : "dim", missing && "missing"]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={cls} style={data.inActive && data.activeColor ? { borderColor: data.activeColor } : undefined}>
      <Handle type="target" position={Position.Left} />
      <div className="slide-node-head">
        <span className="slide-no">{missing ? "削除済み" : `#${data.order}`}</span>
        <LayerChip mark={data.layer} />
        {data.collapse && (
          <button
            className="collapse-btn nodrag"
            title={`ここから続く一本道（${data.collapse.count}枚）を1枚にまとめる`}
            onClick={(e) => {
              e.stopPropagation();
              data.collapse!.onCollapse();
            }}
          >
            ⇤ {data.collapse.count}枚をまとめる
          </button>
        )}
        <span className="steps">
          {data.steps.map((s) => (
            <span key={s.branch} className="step" style={{ background: s.color }} title={`${s.branch} の ${s.index}枚目`}>
              {s.index}
            </span>
          ))}
        </span>
      </div>
      <div className="slide-title">{data.title || "（無題）"}</div>
      {data.description && (
        <div className="slide-desc" title={data.description}>
          {data.description}
        </div>
      )}
      {data.lines.slice(0, data.description ? 1 : 2).map((l, i) => (
        <div key={i} className="slide-line">
          {l}
        </div>
      ))}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

export type RunNodeData = {
  fromOrder: number | null;
  toOrder: number | null;
  count: number;
  first: string;
  last: string;
  steps: Step[];
  inActive: boolean;
  activeColor: string | null;
  layer: LayerMark;
};
export type RunFlowNode = Node<RunNodeData, "run">;

/** まとめた一本道。クリックで展開する */
export function RunNode({ data, selected }: NodeProps<RunFlowNode>) {
  const cls = ["slide-node", "run-node", selected && "selected", data.inActive ? "in-active" : "dim"].filter(Boolean).join(" ");
  const range = data.fromOrder && data.toOrder ? `#${data.fromOrder}〜#${data.toOrder}` : "";
  return (
    <div
      className={cls}
      style={data.inActive && data.activeColor ? { borderColor: data.activeColor } : undefined}
      title="クリックで展開"
    >
      <Handle type="target" position={Position.Left} />
      <div className="slide-node-head">
        <span className="slide-no">
          {range} · {data.count}枚
        </span>
        <LayerChip mark={data.layer} />
        <span className="steps">
          {data.steps.map((s) => (
            <span key={s.branch} className="step" style={{ background: s.color }} title={`${s.branch} の ${s.index}枚目`}>
              {s.index}
            </span>
          ))}
        </span>
      </div>
      <div className="slide-title">{data.first || "（無題）"}</div>
      <div className="slide-line">⋮ {data.count - 2}枚</div>
      <div className="slide-title">{data.last || "（無題）"}</div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
