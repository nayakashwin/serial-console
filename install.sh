#!/usr/bin/env bash
# Install Serial Console into ~/.local (or a prefix given as the first argument).
set -euo pipefail
cd "$(dirname "$0")"

prefix="${1:-$HOME/.local}"

mkdir -p "$prefix/bin" "$prefix/share/applications"
install -m 0755 serial-console "$prefix/bin/serial-console"
sed "s|^Exec=.*|Exec=$prefix/bin/serial-console|" serial-console.desktop \
  > "$prefix/share/applications/serial-console.desktop"
chmod 0644 "$prefix/share/applications/serial-console.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$prefix/share/applications" || true
fi

echo "installed: $prefix/bin/serial-console"
echo "menu entry: $prefix/share/applications/serial-console.desktop"
