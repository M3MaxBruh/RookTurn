#!/bin/zsh
# Builds the Mac app in dist/. Needs Apple's command line tools: xcode-select --install
# With --number it only says which build number the app would get.
set -e
cd "${0:A:h}"
about() { /usr/bin/plutil -extract "$1" raw src/app.json }
NAME="$(about name)"; ID="$(about id)"; APP="dist/$NAME.app"
# The build number rises with every commit. An app that finds a board with another number still running swaps it for its own, so it must not stay the same.
# A download without Git's history gets one from the version instead: 0.3.0 is 300.
V=(${(s:.:)"$(about version)"}); BUILD=$(( V[1] * 10000 + V[2] * 100 + V[3] ))
if [[ -e .git && "$(git rev-parse --is-shallow-repository 2>/dev/null)" == false ]]; then BUILD="$(git rev-list --count HEAD)"; fi
[[ $1 == --number ]] && { echo $BUILD; exit 0 }
/usr/bin/xcrun --find swiftc >/dev/null 2>&1 || { echo "Apple's command line tools are missing. Type xcode-select --install, then run this again."; exit 1 }
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" dist/.build
sed -e "s|{{name}}|$NAME|g" -e "s|{{id}}|$ID|g" -e "s|{{version}}|$(about version)|g" -e "s|{{build}}|$BUILD|g" src/Info.plist > "$APP/Contents/Info.plist"
cp src/{app.json,server.py,board_mcp.py,accounts.py,approvals.py,catalog.py,connections.py,grok_agent.py,hidden.py,keeper.py,local_agent.py,local_server.py,openrouter.py,permission_hook.py,screen.py,shell.py,terminals.py,updates.py,usage.py,vault.py,codex_notify.py,index.html,AGENTS.template.md,start.sh} "$APP/Contents/Resources/"
/usr/bin/plutil -replace build -integer $BUILD -r "$APP/Contents/Resources/app.json"
[[ -f src/icon.icns ]] && cp src/icon.icns "$APP/Contents/Resources/"
# Relative names and a private work folder, and no symbol table, so nothing about this Mac ends up in the program.
TMPDIR="$PWD/dist/.build" /usr/bin/xcrun swiftc -O -swift-version 5 -parse-as-library -file-prefix-map "$PWD=." -Xlinker -S -Xlinker -x -o "$APP/Contents/MacOS/$NAME" src/Dashboard.swift src/Updates.swift
# The hardened runtime keeps other programs' code out of the window, which is the only one that may answer approvals.
/usr/bin/codesign --force --sign - --identifier "$ID" --options runtime --entitlements src/app.entitlements "$APP"
/usr/bin/codesign --verify --strict "$APP" && /usr/bin/codesign -d --verbose=2 "$APP" 2>&1 | grep -q 'flags=.*runtime' || { echo "The app was not signed as it should be."; exit 1 }
rm -rf dist/.build
echo "Built $APP, version $(about version), build $BUILD. Open it from there, or drag it to Applications."
