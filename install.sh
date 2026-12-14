#!/usr/bin/env bash
# Installs Nova Market for the current user.
# Run it again after an update. It replaces what it installed before.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

# 1. The fetcher
install -D -m 755 "$here/novamarket.py" "$HOME/.local/bin/novamarket"

# 2. The timer that runs it every five minutes
install -D -m 644 "$here/systemd/novamarket.service" "$HOME/.config/systemd/user/novamarket.service"
install -D -m 644 "$here/systemd/novamarket.timer" "$HOME/.config/systemd/user/novamarket.timer"
systemctl --user daemon-reload
systemctl --user enable --now novamarket.timer

# 3. The widget
widget="$HOME/.local/share/plasma/plasmoids/com.scott.novamarket"
mkdir -p "$(dirname "$widget")"
rm -rf "$widget"
cp -r "$here/plasmoid" "$widget"

echo "Nova Market is installed."
echo "  Config:    ~/.config/novamarket/config.txt"
echo "  New here:  right-click the desktop, Enter Edit Mode, Add Widgets, Nova Market."
echo "  Updating:  restart the desktop to load the new widget:"
echo "             systemctl --user restart plasma-plasmashell.service"
