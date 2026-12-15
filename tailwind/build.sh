#!/usr/bin/env bash
# Rebuilds static/tailwind.css with the standalone Tailwind CSS CLI v3.4.17 (no Node.js needed).
# Run from anywhere:  bash tailwind/build.sh
# Run it after adding or changing Tailwind classes in index.html or static/*.js, then commit static/tailwind.css.
# The CLI binary is downloaded once into tailwind/bin/ (ignored by git).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="v3.4.17"
case "$(uname -m)" in
  x86_64|amd64) ARCH="x64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  armv7l) ARCH="armv7" ;;
  *) echo "Unsupported CPU: $(uname -m)"; exit 1 ;;
esac
BIN="tailwind/bin/tailwindcss-$VERSION-linux-$ARCH"
if [ ! -x "$BIN" ]; then
  mkdir -p tailwind/bin
  echo "Downloading Tailwind CSS CLI $VERSION ($ARCH)..."
  curl -fsSL -o "$BIN" "https://github.com/tailwindlabs/tailwindcss/releases/download/$VERSION/tailwindcss-linux-$ARCH"
  chmod +x "$BIN"
fi
"$BIN" -c tailwind/tailwind.config.js -i tailwind/input.css -o static/tailwind.css --minify
echo "Built static/tailwind.css ($(wc -c < static/tailwind.css) bytes)."
