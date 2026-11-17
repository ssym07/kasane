import type { GEdge, GNode, Project } from "./api";

/** 分岐も合流もない一本道の区間。id は "run:" + 先頭ノードID */
export type Run = { id: string; nodes: string[] };

/** この枚数以上続く一本道をまとめる */
export const MIN_RUN = 3;

const branchKey = (e: GEdge) => [...e.branches].sort().join("\n");

/**
 * 一本道の区間を探す。
 * 区間内の各ノードは前後に1本ずつしかエッジを持たず、区間内のエッジはすべて同じBranchの組が通る
 * (途中でBranchが始まる・終わるところでは区切る)。
 */
export function findRuns(p: Project): Run[] {
  const ins = new Map<string, GEdge[]>();
  const outs = new Map<string, GEdge[]>();
  for (const e of p.edges) {
    outs.set(e.source, [...(outs.get(e.source) ?? []), e]);
    ins.set(e.target, [...(ins.get(e.target) ?? []), e]);
  }
  const next = new Map<string, GEdge>();
  const hasPrev = new Set<string>();
  for (const e of p.edges) {
    if (outs.get(e.source)!.length === 1 && ins.get(e.target)!.length === 1) {
      next.set(e.source, e);
      hasPrev.add(e.target);
    }
  }
  const runs: Run[] = [];
  for (const n of p.nodes) {
    if (hasPrev.has(n.id) || !next.has(n.id)) continue;
    // n から始まる鎖のエッジを集め、通るBranchの組が変わるところで区切る
    const chain: GEdge[] = [];
    for (let e = next.get(n.id); e; e = next.get(e.target)) chain.push(e);
    let seg: GEdge[] = [];
    const flush = () => {
      if (seg.length + 1 >= MIN_RUN) {
        const nodes = [seg[0].source, ...seg.map((e) => e.target)];
        runs.push({ id: "run:" + nodes[0], nodes });
      }
      seg = [];
    };
    for (let i = 0; i < chain.length; i++) {
      if (seg.length && branchKey(chain[i]) !== branchKey(seg[0])) {
        flush();
        continue; // 区切りのエッジは区間の外に残す(前後の区間がノードを共有しないように)
      }
      seg.push(chain[i]);
    }
    flush();
  }
  return runs;
}

export type CollapsedView = {
  /** まとめたノード -> 区間ID */
  hidden: Map<string, string>;
  /** まとめて空いた分だけ左へ詰める量(表示上のみ。保存する座標には足し戻す) */
  shift: Map<string, number>;
};

/**
 * まとめたことで空になった列(x座標)を詰める。
 * 他の行に表示中のノードがある列は残すので、並行する経路と重ならない。
 */
export function collapseView(nodes: GNode[], runs: Run[]): CollapsedView {
  const hidden = new Map<string, string>();
  const heads = new Set<string>();
  for (const r of runs) {
    heads.add(r.nodes[0]);
    for (const id of r.nodes.slice(1)) hidden.set(id, r.id);
  }
  const col = (n: GNode) => Math.round(n.x);
  const columns = [...new Set(nodes.map(col))].sort((a, b) => a - b);
  const occupied = new Set(nodes.filter((n) => !hidden.has(n.id)).map(col));
  // 各列より左にある空き列の幅の合計
  const offset = new Map<number, number>();
  let acc = 0;
  columns.forEach((c, i) => {
    offset.set(c, acc);
    if (!occupied.has(c) && i > 0) acc += c - columns[i - 1];
  });
  const shift = new Map<string, number>();
  for (const n of nodes) if (offset.get(col(n))) shift.set(n.id, offset.get(col(n))!);
  // 区間の先頭ノード自身も hidden 扱いにする(区間カードが代わりに表示される)
  for (const id of heads) hidden.set(id, runs.find((r) => r.nodes[0] === id)!.id);
  return { hidden, shift };
}
