#!/usr/bin/env bash
# Installs JitaWatch for the current user.
# Run it again after an update. It replaces what it installed before.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

# 1. The fetcher
install -D -m 755 "$here/jitawatch.py" "$HOME/.local/bin/jitawatch"

# 2. The timer that runs it every five minutes
install -D -m 644 "$here/systemd/jitawatch.service" "$HOME/.config/systemd/user/jitawatch.service"
install -D -m 644 "$here/systemd/jitawatch.timer" "$HOME/.config/systemd/user/jitawatch.timer"
systemctl --user daemon-reload
systemctl --user enable --now jitawatch.timer

# 3. The widget
widget="$HOME/.local/share/plasma/plasmoids/com.scott.jitawatch"
mkdir -p "$(dirname "$widget")"
rm -rf "$widget"
cp -r "$here/plasmoid" "$widget"

echo "JitaWatch is installed."
echo "  Config:    ~/.config/jitawatch/config.txt"
echo "  New here:  right-click the desktop, Enter Edit Mode, Add Widgets, JitaWatch."
echo "  Updating:  restart the desktop to load the new widget:"
echo "             systemctl --user restart plasma-plasmashell.service"
