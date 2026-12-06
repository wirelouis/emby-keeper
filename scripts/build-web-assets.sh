#!/bin/sh
# Install exact, compatible browser versions; no postinstall scripts are needed.
set -eu
out="$1"
npm install --no-save --package-lock=false --ignore-scripts --no-audit --no-fund \
  @xterm/xterm@5.5.0 @xterm/addon-fit@0.10.0 @xterm/addon-search@0.15.0 \
  socket.io-client@4.7.5 codemirror@5.65.16
mkdir -p "$out/licenses"
cp node_modules/@xterm/xterm/lib/xterm.js "$out/xterm.js"
cp node_modules/@xterm/xterm/css/xterm.css "$out/xterm.css"
cp node_modules/@xterm/addon-fit/lib/addon-fit.js "$out/addon-fit.js"
cp node_modules/@xterm/addon-search/lib/addon-search.js "$out/addon-search.js"
cp node_modules/socket.io-client/dist/socket.io.min.js "$out/socket.io.min.js"
cp node_modules/codemirror/lib/codemirror.js "$out/codemirror.js"
cp node_modules/codemirror/lib/codemirror.css "$out/codemirror.css"
cp node_modules/codemirror/mode/toml/toml.js "$out/toml.js"
for item in @xterm/xterm @xterm/addon-fit @xterm/addon-search socket.io-client codemirror; do
  name="$(printf '%s' "$item" | tr '/' '-')"
  license="$(find "node_modules/$item" -maxdepth 1 -type f \( -iname "license" -o -iname "license.*" -o -iname "copying" \) -print -quit)"
  test -n "$license"
  cp "$license" "$out/licenses/$name.txt"
done
