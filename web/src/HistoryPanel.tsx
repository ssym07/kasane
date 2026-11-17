import { useEffect, useState } from "react";
import { api, type HistoryDiff, type HistoryInfo, type Project } from "./api";

type Props = {
  project: Project;
  editing: boolean;
  busy: boolean;
  run: (fn: () => Promise<Project | void>) => Promise<boolean>;
  setError: (msg: string) => void;
};

/** 履歴(MVP 3): 今の状態を記録し、過去の版と比べたり戻したりする */
export function HistoryPanel({ project, editing, busy, run, setError }: Props) {
  const [info, setInfo] = useState<HistoryInfo | null>(null);
  const [open, setOpen] = useState(false);
  const [cmp, setCmp] = useState<{ rev: string; diff: HistoryDiff } | null>(null);

  const reload = () => api.history().then(setInfo).catch((e) => setError(String(e)));
  // 開いている間は、プロジェクトが変わるたびに「未記録の変更」を確かめ直す
  useEffect(() => {
    if (open) reload();
  }, [open, project.manifest.updated]);

  const commit = () => {
    const msg = window.prompt("この状態につけるメッセージ（例: 英語レイヤーの1回目）", "");
    if (msg === null) return;
    run(async () => {
      await api.commit(msg);
      await reload();
    });
  };

  const compare = async (rev: string) => {
    if (cmp?.rev === rev) return setCmp(null);
    try {
      setCmp({ rev, diff: await api.historyDiff(rev, "current") });
    } catch (e) {
      setError(String(e));
    }
  };

  const restore = (rev: string, message: string) => {
    if (!window.confirm(`「${rev} ${message}」の状態に戻しますか？\n今の状態も履歴に残るので、あとから戻し直せます。`)) return;
    run(async () => {
      const p = await api.restore(rev);
      setCmp(null);
      await reload();
      return p;
    });
  };

  return (
    <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <h2>
          履歴{info && `（${info.revisions.length}）`}
          {info?.dirty && <span className="dirty">未記録の変更あり</span>}
        </h2>
      </summary>
      <div className="row">
        <button onClick={commit} disabled={busy}>
          この状態を記録
        </button>
        {info && <span className="muted small-inline">容量 {(info.size / 1e6).toFixed(1)}MB</span>}
      </div>
      <ol className="history">
        {info?.revisions.map((r) => (
          <li key={r.id} className={r.auto ? "auto" : ""}>
            <div className="hrow">
              <span className="rid">{r.id}</span>
              <span className="hmsg" title={r.message}>
                {r.message}
              </span>
            </div>
            <div className="hrow">
              <span className="muted">
                {new Date(r.created).toLocaleString()} · スライド{r.stats.slides} · Branch{r.stats.branches} · レイヤー{r.stats.layers}
              </span>
            </div>
            <div className="row">
              <button onClick={() => compare(r.id)}>{cmp?.rev === r.id ? "比較を閉じる" : "今と比較"}</button>
              <button
                disabled={busy || editing}
                title={editing ? "PowerPointで編集中は戻せません" : "この版の状態に戻す（今の状態も履歴に残ります）"}
                onClick={() => restore(r.id, r.message)}
              >
                この版に戻す
              </button>
            </div>
            {cmp?.rev === r.id && <DiffView diff={cmp.diff} />}
          </li>
        ))}
      </ol>
    </details>
  );
}

function DiffView({ diff }: { diff: HistoryDiff }) {
  if (diff.empty) return <div className="diff muted">今の状態と同じです</div>;
  const s = diff.slides;
  const b = diff.branches;
  const l = diff.layers;
  return (
    <div className="diff">
      <div className="muted">この版 → 今</div>
      {s.added.map((x) => <div key={"sa" + x} className="add">＋ スライド {x}</div>)}
      {s.removed.map((x) => <div key={"sr" + x} className="del">− スライド {x}</div>)}
      {s.changed.map((x) => <div key={"sc" + x} className="chg">± スライドの内容 {x}</div>)}
      {diff.descriptions.map((x) => (
        <div key={"d" + x.slide} className="chg">
          ± 説明 {x.slide}: 「{x.before || "なし"}」→「{x.after || "なし"}」
        </div>
      ))}
      {b.added.map((x) => <div key={"ba" + x.name} className="add">＋ Branch {x.name}（{x.count}枚）</div>)}
      {b.removed.map((x) => <div key={"br" + x.name} className="del">− Branch {x.name}（{x.count}枚）</div>)}
      {b.changed.map((x) => (
        <div key={"bc" + x.name} className="chg">
          ± Branch {x.name}: {x.before.length}枚 → {x.after.length}枚
          {x.added.map((y) => <div key={"+" + y} className="add sub">＋ {y}</div>)}
          {x.removed.map((y) => <div key={"-" + y} className="del sub">− {y}</div>)}
          {!x.added.length && !x.removed.length && <div className="sub muted">順番の変更</div>}
        </div>
      ))}
      {l.added.map((x) => <div key={"la" + x} className="add">＋ レイヤー {x}</div>)}
      {l.removed.map((x) => <div key={"lr" + x} className="del">− レイヤー {x}</div>)}
      {l.changed.map((x) => (
        <div key={"lc" + x.name} className="chg">
          ± レイヤー {x.name}
          {x.renamed_from && `（旧名 ${x.renamed_from}）`}
          {x.slides.length > 0 && `: ${x.slides.join("、")}`}
        </div>
      ))}
      {diff.moved_nodes > 0 && <div className="muted">配置の変更: {diff.moved_nodes}枚</div>}
    </div>
  );
}
