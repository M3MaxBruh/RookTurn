#!/bin/zsh
# Builds the Mac app in dist/. Needs Apple's command line tools: xcode-select --install
set -e
cd "${0:A:h}"
about() { /usr/bin/plutil -extract "$1" raw src/app.json }
NAME="$(about name)"; ID="$(about id)"; APP="dist/$NAME.app"
/usr/bin/xcrun --find swiftc >/dev/null 2>&1 || { echo "Apple's command line tools are missing. Type xcode-select --install, then run this again."; exit 1 }
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" dist/.build
sed -e "s|{{name}}|$NAME|g" -e "s|{{id}}|$ID|g" -e "s|{{version}}|$(about version)|g" -e "s|{{build}}|$(about build)|g" src/Info.plist > "$APP/Contents/Info.plist"
cp src/{app.json,server.py,board_mcp.py,accounts.py,approvals.py,catalog.py,connections.py,hidden.py,keeper.py,local_agent.py,local_server.py,permission_hook.py,screen.py,shell.py,terminals.py,codex_notify.py,index.html,AGENTS.template.md,start.sh} "$APP/Contents/Resources/"
[[ -f src/icon.icns ]] && cp src/icon.icns "$APP/Contents/Resources/"
# Relative names and a private work folder, and no symbol table, so nothing about this Mac ends up in the program.
TMPDIR="$PWD/dist/.build" /usr/bin/xcrun swiftc -O -swift-version 5 -parse-as-library -file-prefix-map "$PWD=." -Xlinker -S -Xlinker -x -o "$APP/Contents/MacOS/$NAME" src/Dashboard.swift
# The hardened runtime keeps other programs' code out of the window, which is the only one that may answer approvals.
/usr/bin/codesign --force --sign - --identifier "$ID" --options runtime --entitlements src/app.entitlements "$APP"
/usr/bin/codesign --verify --strict "$APP" && /usr/bin/codesign -d --verbose=2 "$APP" 2>&1 | grep -q 'flags=.*runtime' || { echo "The app was not signed as it should be."; exit 1 }
rm -rf dist/.build
echo "Built $APP. Open it from there, or drag it to Applications."
