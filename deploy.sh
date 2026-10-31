#!/bin/bash
set -euo pipefail

cd /root/ForumStatistic
archive_path=${1:?Usage: bash deploy.sh ARCHIVE_PATH COMMIT_SHA}
revision=${2:?Usage: bash deploy.sh ARCHIVE_PATH COMMIT_SHA}
exec python3 scripts/deploy.py --archive "$archive_path" --revision "$revision"
