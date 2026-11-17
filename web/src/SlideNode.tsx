import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

export type Step = { branch: string; color: string; index: number };
export type SlideNodeData = {
  order: number | null; // Base内の並び(1始まり)。削除済みなら null
  title: string;
  lines: string[];
  steps: Step[];
  inActive: boolean;
  activeColor: string | null;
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
        <span className="steps">
          {data.steps.map((s) => (
            <span key={s.branch} className="step" style={{ background: s.color }} title={`${s.branch} の ${s.index}枚目`}>
              {s.index}
            </span>
          ))}
        </span>
      </div>
      <div className="slide-title">{data.title || "（無題）"}</div>
      {data.lines.slice(0, 2).map((l, i) => (
        <div key={i} className="slide-line">
          {l}
        </div>
      ))}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
