#!/bin/zsh
# Kasane.app をビルドして /Applications に入れ、「このアプリで開く」に登録する。
#   ./mac/build.sh                 全部入り(Python・pbranch・GUIを同梱)をビルドしてインストール
#   ./mac/build.sh --no-install    mac/build/Kasane.app を作るだけ
#   ./mac/build.sh --dev           同梱せず、インストール済みの pbranch コマンドを使う(開発用・速い)
#
# 全部入りは uv が管理する配布用 Python(python-build-standalone)をコピーして使うので、
# 他の Mac に Python や uv が無くても動く。今の Mac と同じ CPU(arm64 など)向けになる。
set -euo pipefail
setopt null_glob
cd "$(dirname "$0")"
REPO=$(cd .. && pwd)
PY_VERSION=3.13
INSTALL=1 DEV=0
for a in "$@"; do
  case $a in
    --no-install) INSTALL=0 ;;
    --dev) DEV=1 ;;
    *) echo "不明なオプション: $a" >&2; exit 2 ;;
  esac
done

APP=build/Kasane.app
RES=$APP/Contents/Resources
rm -rf build && mkdir -p "$APP/Contents/MacOS" "$RES"

echo "== アイコン"
swiftc -O make_icon.swift -o build/make_icon -framework AppKit
./build/make_icon build/icon_1024.png
ICONSET=build/AppIcon.iconset && mkdir -p $ICONSET
for s in 16 32 128 256 512; do
  sips -z $s $s build/icon_1024.png --out $ICONSET/icon_${s}x${s}.png >/dev/null
  sips -z $((s*2)) $((s*2)) build/icon_1024.png --out $ICONSET/icon_${s}x${s}@2x.png >/dev/null
done
iconutil -c icns $ICONSET -o "$RES/AppIcon.icns"

echo "== アプリ"
swiftc -O main.swift -o "$APP/Contents/MacOS/Kasane" -framework Cocoa -framework WebKit -framework UniformTypeIdentifiers
cp Info.plist "$APP/Contents/Info.plist"
VERSION=$(cd "$REPO" && uv version --short 2>/dev/null || echo 0.1.0)
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$APP/Contents/Info.plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$APP/Contents/Info.plist"

if (( DEV )); then
  # アプリはシェルのPATHを引き継がないので、pbranch コマンドの場所を書き込んでおく
  CLI=$(command -v pbranch || echo "$HOME/.local/bin/pbranch")
  /usr/libexec/PlistBuddy -c "Set :PBranchCLI $CLI" "$APP/Contents/Info.plist"
  echo "pbranch: $CLI (開発用)"
else
  echo "== GUI"
  (cd "$REPO/web" && pnpm install --frozen-lockfile --silent && { pnpm build >"$REPO/mac/build/web-build.log" 2>&1 || { cat "$REPO/mac/build/web-build.log"; exit 1; } })

  echo "== Python $PY_VERSION"
  uv python install $PY_VERSION --quiet
  PY_SRC=$(cd "$(dirname "$(realpath "$(uv python find --managed-python --no-project $PY_VERSION)")")/.." && pwd -P)
  [[ -f "$PY_SRC/lib/python$PY_VERSION/os.py" ]] || { echo "配布用 Python が見つかりません: $PY_SRC" >&2; exit 1; }
  cp -R "$PY_SRC" "$RES/python"
  PY=$RES/python/bin/python3
  rm -f "$RES"/python/lib/python$PY_VERSION/EXTERNALLY-MANAGED
  # 使わない標準ライブラリを外して小さくする
  for d in test idlelib tkinter turtledemo ensurepip lib2to3 pydoc_data; do
    rm -rf "$RES/python/lib/python$PY_VERSION/$d"
  done
  rm -rf "$RES"/python/lib/python$PY_VERSION/config-* "$RES"/python/lib/libtcl* "$RES"/python/lib/libtk* \
         "$RES"/python/lib/tcl* "$RES"/python/lib/tk* "$RES"/python/lib/itcl* "$RES"/python/include "$RES"/python/share

  echo "== pbranch と依存ライブラリ"
  (cd "$REPO" && uv export --no-dev --no-emit-project --frozen --format requirements-txt --quiet) > build/requirements.txt
  uv pip install --python "$PY" --break-system-packages --no-cache --quiet -r build/requirements.txt
  uv pip install --python "$PY" --break-system-packages --no-cache --no-deps --quiet "$REPO"
  SITE=$("$PY" -I -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
  cp -R "$REPO/web/dist" "$SITE/pbranch/web"
  # pip が作った起動スクリプトはビルド時のパスを指していて使えないので消す(アプリは python -m pbranch で起動)
  find "$RES/python/bin" \( -type f -o -type l \) ! -name 'python3' ! -name 'python3.[0-9]*' ! -name python -delete
  rm -f "$RES"/python/bin/*-config "$SITE"/*.dist-info/direct_url.json
  rm -rf "$SITE"/pip "$SITE"/pip-*.dist-info  # 実行時には使わない
  find "$RES/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
  "$PY" -I -m compileall -q -j 0 "$RES/python/lib" >/dev/null || true
  "$PY" -I -c 'import pbranch.server, pbranch.pdf, lxml.etree; print("同梱の確認: OK")'
  echo "サイズ: $(du -sh "$APP" | cut -f1)"
fi

codesign --force --deep -s - "$APP" >/dev/null 2>&1

if (( INSTALL )); then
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
