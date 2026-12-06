#!/bin/sh
# SPDX-License-Identifier: MIT  (see LICENSE)
# Installs or updates "export_iphone_messages" on a Mac or Linux PC. Paste into Terminal:
#
#     curl -fsSL https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.sh | sh
#
# Downloads the script into a folder (default: ~/iPhone Messages Export), and can add a daily
# export with cron. Running it again updates the script. It never changes or deletes your exports.
set -e

RAW="${EXPORT_IPHONE_RAW:-https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main}"
FILES="export_iphone_messages.py export_iphone_messages.sh conversation_categories.example.csv"

ask() {   # ask "question" default(y/n) -> returns 0 for yes. Reads the keyboard even when piped.
    if [ -r /dev/tty ] && [ -z "$EXPORT_IPHONE_YES" ]; then
        printf '%s ' "$1" >/dev/tty
        read -r answer </dev/tty || answer=""
    else
        answer="${EXPORT_IPHONE_YES:-$2}"
    fi
    [ -z "$answer" ] && answer="$2"
    case "$answer" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

echo "iPhone Messages export: installer"

# ---- Python 3.9+
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo "Python 3.9 or newer is needed."
    echo "  Mac:   install it from https://www.python.org/downloads/ (or: brew install python)"
    echo "  Linux: install python3 with your package manager (for example: sudo apt install python3)"
    echo "Then run this installer again."
    exit 1
fi
echo "Found $(python3 --version)"

# ---- folder
DIR="${EXPORT_IPHONE_DIR:-$HOME/iPhone Messages Export}"
if [ -r /dev/tty ] && [ -z "$EXPORT_IPHONE_DIR" ]; then
    printf 'Install folder (press Enter for %s): ' "$DIR" >/dev/tty
    read -r custom </dev/tty || custom=""
    [ -n "$custom" ] && DIR="$custom"
fi
mkdir -p "$DIR"
updating=""
[ -f "$DIR/export_iphone_messages.py" ] && updating=1
for f in $FILES; do
    curl -fsSL "$RAW/$f" -o "$DIR/$f.download"
    mv "$DIR/$f.download" "$DIR/$f"
done
chmod +x "$DIR/export_iphone_messages.sh"
if [ -n "$updating" ]; then echo "Updated the script in $DIR. Your exports were not touched."
else echo "Installed into $DIR"; fi

# ---- daily schedule (cron)
if command -v crontab >/dev/null 2>&1; then
    if crontab -l 2>/dev/null | grep -q "export_iphone_messages.sh"; then
        echo "A daily export is already scheduled with cron; left as is."
    elif ask "Run the export automatically every day at 9 PM? [y/N]" n; then
        ( crontab -l 2>/dev/null; echo "0 21 * * * \"$DIR/export_iphone_messages.sh\" >/dev/null 2>&1" ) | crontab -
        echo "Scheduled every day at 9 PM (edit with: crontab -e)."
        [ "$(uname)" = "Darwin" ] && echo "On a Mac, also give 'cron' Full Disk Access (System Settings > Privacy & Security)."
    fi
fi

# ---- next steps
cat <<EOF

Done. Next:
  1. Back up the iPhone to this computer with encryption OFF
     (Mac: Finder; Linux: idevicebackup2, see the README). To keep an encrypted
     backup too, see: https://github.com/leducjjr/export-iphone-messages#encrypted-backups
  2. Run the export:  "$DIR/export_iphone_messages.sh"
  3. Open:            "$DIR/exports/index.html"
To update later, run the same install command again.
EOF
