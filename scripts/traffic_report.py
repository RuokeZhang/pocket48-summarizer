#!/usr/bin/env python3
"""Who is visiting the deployed site, read from the web service's access log on ECS.

Usage:
  python3 scripts/traffic_report.py            # last hour
  python3 scripts/traffic_report.py --since 24h
  python3 scripts/traffic_report.py --since 10m --top 30
"""

import argparse
import os
import re
import subprocess
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/p48-ecs.pem"), "-o", "ConnectTimeout=15", "root@47.76.255.186"]
ACCESS_LINE = re.compile(r'^(\d+)\.\d+ .*INFO: +(\S+):\d+ - "\S+ (\S+) [^"]*" (\d{3})')
LOCAL_TIME = ZoneInfo("America/Los_Angeles")
REMOTE_COMMAND = """
journalctl -u 'pocket48-web@*' --since '-{since}' --no-pager -o short-unix | grep 'INFO: '
echo '== bandwidth'
interface=$(ip route | awk '/default/{{print $5}}')
before=$(cat /sys/class/net/$interface/statistics/tx_bytes); sleep 5
after=$(cat /sys/class/net/$interface/statistics/tx_bytes)
echo $(( (after - before) * 8 / 5 / 1000 ))
"""


def page_group(path: str) -> str:
    path = path.split("?", 1)[0]
    path = re.sub(r"/[0-9a-f]{32}", "/{hash}", path)
    return re.sub(r"/\d+(?=/|$)", "/{id}", path)


def print_counts(title: str, counts: Counter, top: int) -> None:
    print(f"\n{title}")
    for key, count in counts.most_common(top):
        print(f"  {count:>7}  {key}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize visitors of p48.ruokezhang.com")
    parser.add_argument("--since", default="1h", help="how far back, e.g. 10m, 1h, 24h, 7d")
    parser.add_argument("--top", type=int, default=15, help="rows per table")
    args = parser.parse_args()
    since = re.sub(r"(\d+)([mhd])$", lambda match: match[1] + {"m": "min", "h": "h", "d": "d"}[match[2]], args.since)

    output = subprocess.run(SSH + [REMOTE_COMMAND.format(since=since)], capture_output=True, text=True, check=True).stdout
    log_text, bandwidth_text = output.rsplit("== bandwidth", 1)

    requests_by_ip = Counter()
    page_views_by_ip = Counter()
    pages = Counter()
    statuses = Counter()
    requests_by_bucket = Counter()
    bucket_minutes = {"min": 1, "h": 10, "d": 60}[re.sub(r"\d+", "", since)]
    for line in log_text.splitlines():
        match = ACCESS_LINE.match(line)
        if not match:
            continue
        timestamp, ip, path, status = match.groups()
        requests_by_ip[ip] += 1
        if not re.search(r"^/(static|api)/|favicon", path):
            page_views_by_ip[ip] += 1
        pages[page_group(path)] += 1
        statuses[status] += 1
        moment = datetime.fromtimestamp(int(timestamp), LOCAL_TIME)
        requests_by_bucket[moment.replace(minute=moment.minute // bucket_minutes * bucket_minutes)
                           .strftime("%m-%d %H:%M")] += 1

    total_requests = sum(requests_by_ip.values())
    print(f"Last {args.since}: {total_requests} requests, {len(requests_by_ip)} unique IPs, "
          f"{len(page_views_by_ip)} IPs opened a page")
    print(f"Outbound right now: {bandwidth_text.strip()} kbit/s")
    print_counts("Top IPs (requests, including avatars and static files)", requests_by_ip, args.top)
    print_counts("Top pages", pages, args.top)
    print_counts("Status codes", statuses, args.top)
    print(f"\nRequests per {bucket_minutes} min (Seattle time)")
    for bucket in sorted(requests_by_bucket)[-48:]:
        print(f"  {bucket}  {requests_by_bucket[bucket]:>6}  {'#' * min(60, requests_by_bucket[bucket] * 60 // max(requests_by_bucket.values()))}")


if __name__ == "__main__":
    main()
