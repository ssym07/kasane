# CLAUDE.md

## 言語

- ユーザーへの返答は、途中経過の説明・最終報告・質問を含めて**すべて日本語**で書く。長い作業の最後のまとめも日本語。
- コードの識別子は英語でよい。コメント・docstring・ドキュメント（README.md, FINDINGS.md）は既存に合わせて日本語。
- コミットメッセージも日本語。

## プロジェクト

- 仕様と方針は `README.md`、PPTXの検証結果は `FINDINGS.md` を先に読む。MVP 1 で決めたことは README の「MVP 1 での決定事項」にある。
- Python コアは `src/pbranch/`、GUI は `web/`（React + @xyflow/react v13）。
- テスト: `uv run pytest`。GUI のビルド: `cd web && pnpm build`。
- `pbranch-spike/` はスパイク時の検証用ディレクトリ。中の PPTX は自由に操作してよい（git の対象外）。
