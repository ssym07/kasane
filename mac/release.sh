#!/bin/zsh
# 配布用の DMG を作り、GitHub Releases に公開する。
#   ./mac/release.sh            DMG を作って v<バージョン> の Release を作る(バージョンは pyproject.toml)
#   ./mac/release.sh --dmg-only DMG を作るだけ(mac/build/Kasane-<バージョン>.dmg)
#
# 公開前に: 変更をコミットして push しておく(Release のタグは今の main のコミットに付く)。
set -euo pipefail
cd "$(dirname "$0")"
REPO=$(cd .. && pwd)
DMG_ONLY=0
[[ "${1:-}" == "--dmg-only" ]] && DMG_ONLY=1

VERSION=$(cd "$REPO" && uv version --short)
TAG=v$VERSION

if (( ! DMG_ONLY )); then
  [[ -z "$(cd "$REPO" && git status --porcelain --untracked-files=no)" ]] || { echo "コミットしていない変更があります" >&2; exit 1; }
  if gh release view "$TAG" >/dev/null 2>&1; then
    echo "$TAG の Release は既にあります。pyproject.toml のバージョンを上げてください(uv version --bump patch など)" >&2
    exit 1
  fi
fi

./build.sh --no-install
APP=build/Kasane.app
DMG=build/Kasane-$VERSION.dmg

echo "== DMG"
STAGE=build/dmg
rm -rf $STAGE && mkdir -p $STAGE
cp -R $APP $STAGE/
ln -s /Applications $STAGE/Applications
cat > "$STAGE/はじめにお読みください.txt" <<EOF
Kasane $VERSION

■ インストール
Kasane を「Applications」フォルダにドラッグしてください。

■ 初めて開くとき
このアプリは Apple の公証を受けていないため、初回は macOS に止められます。
1. Kasane をダブルクリック(「開けません」と出たら「完了」で閉じる)
2. システム設定 → プライバシーとセキュリティ → 下の方の「このまま開く」を押す
3. もう一度開いて「開く」を選ぶ
2回目からは普通に開けます。

■ 使い方
PPTX ファイルを右クリック →「このアプリで開く」→ Kasane、
または PPTX を Kasane のアイコンにドラッグ&ドロップしてください。
PPTX の隣に「<ファイル名>.pbranch」フォルダができ、作業内容はそこに自動で保存されます。
元の PPTX は書き換えません。

動作環境: macOS 13 以降、Apple シリコン(M1 以降)の Mac
EOF
rm -f $DMG
hdiutil create -quiet -volname "Kasane $VERSION" -srcfolder $STAGE -fs HFS+ -format UDZO -ov $DMG
codesign --force -s - $DMG
hdiutil verify -quiet $DMG
echo "DMG: mac/$DMG ($(du -h $DMG | cut -f1))"
(( DMG_ONLY )) && exit 0

echo "== Release $TAG"
gh release create "$TAG" "$DMG" --target "$(cd "$REPO" && git rev-parse HEAD)" --title "Kasane $VERSION" --notes "$(cat <<EOF
Kasane $VERSION（macOS 13 以降・Apple シリコン）

### インストール
1. 下の **Kasane-$VERSION.dmg** をダウンロードして開く
2. Kasane を Applications にドラッグ
3. 初回は macOS に止められるので、システム設定 → プライバシーとセキュリティ →「このまま開く」

### 使い方
PPTX を右クリック →「このアプリで開く」→ Kasane、またはアイコンにドラッグ&ドロップ。
EOF
)"
echo "公開しました: $(gh release view "$TAG" --json url -q .url)"
