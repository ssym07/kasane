#!/bin/zsh
# Kasane.app をビルドして ~/Applications に入れ、「このアプリで開く」に登録する。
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
  mkdir -p "$HOME/Applications"
  rm -rf "$HOME/Applications/Kasane.app"
  cp -R "$APP" "$HOME/Applications/"
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$HOME/Applications/Kasane.app"
  echo "インストールしました: $HOME/Applications/Kasane.app"
fi
