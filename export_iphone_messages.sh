#!/bin/sh
# Mac and Linux launcher (same as export_iphone_messages.bat on Windows).
#   ./exports/Archive/        all messages ever exported (open exports/index.html)
#   ./exports/Messages_.../   one small folder per run; ones older than 30 days are removed
# Keep this file in the same folder as export_iphone_messages.py. First time only:
#   chmod +x export_iphone_messages.sh
# Extra options go after the name, for example:
#   ./export_iphone_messages.sh --since 2025-01-01 --keep-days 60
#   ./export_iphone_messages.sh --backup ~/iphone-backup/<device-id>     (Linux)
cd "$(dirname "$0")" || exit 1
python3 export_iphone_messages.py --output-root ./exports "$@"
