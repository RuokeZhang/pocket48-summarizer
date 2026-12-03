#!/bin/bash
#
# Refresh the member annual reports and put them on the site:
#   1. re-download the last two months of every member's room messages,
#      room fan messages, new lives and their contribution boards, and the
#      nickname history of fans not looked up yet;
#   2. label the new room-message sessions (moods, topics, monthly
#      highlights) with the OpenAI API;
#   3. rebuild every member report, the interaction rankings and the
#      election analysis;
#   4. push those three tables to production and keep only the newest
#      pre-push database snapshot on the server.
#
# Run by launchd every day (see scripts/com.ruoke.pocket48-refresh.plist);
# it does nothing until two days have passed since the last successful run.
#
# Usage:
#   scripts/refresh-member-reports.sh           # only if two days have passed
#   scripts/refresh-member-reports.sh --now     # regardless

set -euo pipefail

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT_DIR"
PYTHON="$ROOT_DIR/.venv/bin/python3"
LOG_DIR="$ROOT_DIR/data/tmp"
STAMP="$LOG_DIR/refresh-last-success"
LOCK_DIR="$LOG_DIR/refresh.lock"
MIN_HOURS_BETWEEN_RUNS=44
SSH_KEY="$HOME/.ssh/p48-ecs.pem"
ECS_HOST="root@47.76.255.186"
mkdir -p "$LOG_DIR"
# launchd does not always set USER, which the keychain lookups need.
USER="${USER:-$(id -un)}"

if [[ "${1:-}" != "--now" && -f "$STAMP" ]]; then
  hours_since=$(( ($(date +%s) - $(stat -f %m "$STAMP")) / 3600 ))
  if (( hours_since < MIN_HOURS_BETWEEN_RUNS )); then
    exit 0
  fi
fi

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "Another refresh is running ($LOCK_DIR exists)." >&2
  exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

log="$LOG_DIR/refresh-$(date +%Y%m%d-%H%M).log"
exec > >(tee -a "$log") 2>&1

notify_failure() {
  /usr/bin/osascript -e "display notification \"成员年报定时更新失败，日志：$log\" with title \"口袋48\"" || true
}
trap notify_failure ERR

keychain_get() {
  /usr/bin/security find-generic-password -a "$USER" -s "$1" -w
}

# Room scans upload raw months to private OSS; labeling uses the OpenAI API.
export ALIYUN_ACCESS_KEY_ID ALIYUN_ACCESS_KEY_SECRET ALIYUN_OSS_ENDPOINT ALIYUN_OSS_BUCKET OPENAI_API_KEY
ALIYUN_ACCESS_KEY_ID="$(keychain_get com.ruoke.secrets.aliyun-oss-access-key-id)"
ALIYUN_ACCESS_KEY_SECRET="$(keychain_get com.ruoke.secrets.aliyun-oss-access-key-secret)"
ALIYUN_OSS_ENDPOINT="$(keychain_get com.ruoke.aliyun-oss.endpoint)"
ALIYUN_OSS_BUCKET="$(keychain_get com.ruoke.aliyun-oss.bucket)"
OPENAI_API_KEY="$(keychain_get com.ruoke.secrets.openai-api-key)"
unset OPENAI_BASE_URL HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export PYTHONUNBUFFERED=1

echo "== $(date '+%F %T')  1/4  Download new data =="
"$PYTHON" -m pocket48_summarizer.member_report scan --refresh --recent-months 2 &
scan_pid=$!
"$PYTHON" -m pocket48_summarizer.member_report scan-rooms --refresh --recent-months 2
wait "$scan_pid"
"$PYTHON" -m pocket48_summarizer.member_report scan-ranks
"$PYTHON" -m pocket48_summarizer.member_report scan-fan-nicknames

echo "== $(date '+%F %T')  2/4  Label new room messages =="
# Only sessions not labeled yet are sent, so a run costs little. A member
# whose room cannot be read is skipped instead of stopping the run.
"$PYTHON" -c "
import sqlite3
connection = sqlite3.connect('file:data/member-archive.sqlite3?mode=ro', uri=True)
for (name,) in connection.execute('SELECT name FROM annual_report_member_index WHERE in_group = 1 ORDER BY name'):
    print(name)
" | xargs -P 3 -I {} sh -c '"$0" scripts/label_room_emotions.py --member-name "$1" --model gpt-6-luna --concurrency 12 2>&1 | grep -E "^stored|^done" | sed "s/^/  $1: /" || true' "$PYTHON" {}

echo "== $(date '+%F %T')  3/4  Rebuild reports and analyses =="
"$PYTHON" -m pocket48_summarizer.member_report generate
"$PYTHON" -m pocket48_summarizer.election_analysis

echo "== $(date '+%F %T')  4/4  Publish =="
scripts/sync-to-ecs.sh --reports-only
# Each push leaves a ~1 GB snapshot on the server; keep only the newest.
ssh -i "$SSH_KEY" "$ECS_HOST" \
  'ls -t /tmp/pocket48-ecs-pre-push-*.sqlite3 2>/dev/null | tail -n +2 | xargs -r rm -f'
rm -f /tmp/pocket48-push-*.sql

touch "$STAMP"
echo "== $(date '+%F %T')  Done =="
