#!/bin/zsh
# Kasane.app をビルドして /Applications に入れ、「このアプリで開く」に登録する。
#   ./mac/build.sh            ビルドしてインストール
#   ./mac/build.sh --no-install   mac/build/Kasane.app を作るだけ
set -euo pipefail
cd "$(dirname "$0")"
APP=build/Kasane.app
rm -rf build && mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "== アイコン"
swiftc -O make_icon.swift -o build/make_icon -framework AppKit
./build/make_icon build/icon_1024.png
ICONSET=build/AppIcon.iconset && mkdir -p $ICONSET
for s in 16 32 128 256 512; do
  sips -z $s $s build/icon_1024.png --out $ICONSET/icon_${s}x${s}.png >/dev/null
  sips -z $((s*2)) $((s*2)) build/icon_1024.png --out $ICONSET/icon_${s}x${s}@2x.png >/dev/null
done
iconutil -c icns $ICONSET -o "$APP/Contents/Resources/AppIcon.icns"

echo "== アプリ"
swiftc -O main.swift -o "$APP/Contents/MacOS/Kasane" -framework Cocoa -framework WebKit -framework UniformTypeIdentifiers
cp Info.plist "$APP/Contents/Info.plist"
# アプリはシェルのPATHを引き継がないので、pbranch コマンドの場所を書き込んでおく
CLI=$(command -v pbranch || echo "$HOME/.local/bin/pbranch")
/usr/libexec/PlistBuddy -c "Set :PBranchCLI $CLI" "$APP/Contents/Info.plist"
codesign --force --deep -s - "$APP" >/dev/null 2>&1
echo "pbranch: $CLI"

if [[ "${1:-}" != "--no-install" ]]; then
  echo "== インストール"
  LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
  # Finder の「アプリケーション」(/Applications) に入れる。書き込めなければユーザーの ~/Applications
  DEST=/Applications
  [[ -w "$DEST" ]] || { DEST="$HOME/Applications"; mkdir -p "$DEST"; }
  # 以前 ~/Applications に入れたものは消す(2つあると「このアプリで開く」に重複して出る)
  if [[ "$DEST" == /Applications && -d "$HOME/Applications/Kasane.app" ]]; then
    $LSREGISTER -u "$HOME/Applications/Kasane.app" 2>/dev/null || true
    rm -rf "$HOME/Applications/Kasane.app"
  fi
  rm -rf "$DEST/Kasane.app"
  cp -R "$APP" "$DEST/"
  $LSREGISTER -f "$DEST/Kasane.app"
  echo "インストールしました: $DEST/Kasane.app"
fi
