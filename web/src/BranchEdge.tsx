import { BaseEdge, getBezierPath, type Edge, type EdgeProps } from "@xyflow/react";

export type BranchEdgeData = { color: string; slot: number; slots: number; active: boolean; branch: string };
export type BranchFlowEdge = Edge<BranchEdgeData, "branch">;

const GAP = 7;

/** 同じ区間を複数のBranchが通るとき、線を少しずつずらして並べる */
export function BranchEdge(props: EdgeProps<BranchFlowEdge>) {
  const { sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data } = props;
  const off = data ? (data.slot - (data.slots - 1) / 2) * GAP : 0;
  const [path] = getBezierPath({
    sourceX,
    sourceY: sourceY + off,
    targetX,
    targetY: targetY + off,
    sourcePosition,
    targetPosition,
  });
  return (
    <BaseEdge
      path={path}
      markerEnd={props.markerEnd}
      style={{
        stroke: data?.color,
        strokeWidth: data?.active ? 3.5 : 2,
        opacity: data?.active ? 1 : 0.35,
      }}
    />
  );
}
