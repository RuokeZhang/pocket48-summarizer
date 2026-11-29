#!/usr/bin/env python3
"""Who is visiting the deployed site, read from the web service's access log on ECS.

The log is counted on the server, because the site's saturated uplink makes downloading
the raw log take minutes. IP locations come from the offline ip2region database at
data/ip2region_v4.xdb, so visitor IPs never leave this machine.

Usage:
  python3 scripts/traffic_report.py            # last hour
  python3 scripts/traffic_report.py --since 24h
  python3 scripts/traffic_report.py --since 10m --top 30
"""

import argparse
import ipaddress
import json
import os
import re
import struct
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SSH = ["ssh", "-C", "-i", os.path.expanduser("~/.ssh/p48-ecs.pem"), "-o", "ConnectTimeout=15", "root@47.76.255.186"]
LOCAL_TIME = ZoneInfo("America/Los_Angeles")
LOCATION_DATABASE = Path(__file__).resolve().parent.parent / "data" / "ip2region_v4.xdb"
REMOTE_PROGRAM = r'''
import json, re, sqlite3, subprocess, sys, time
from collections import Counter, defaultdict

since, bucket_seconds = sys.argv[1], int(sys.argv[2])
log = subprocess.run(["journalctl", "-u", "pocket48-web@*", "--since", "-" + since, "--no-pager", "-o", "short-unix"],
                     capture_output=True, text=True).stdout
database = sqlite3.connect("file:/var/lib/pocket48-summarizer/pocket48.sqlite3?mode=ro", uri=True)
job_members = dict(database.execute("select id, member_name from annual_report_jobs"))
member_names = dict(database.execute("select member_pocket_id, member_name from member_reports"))

access_line = re.compile(r'^(\d+)\.\d+ .*INFO: +(\S+):\d+ - "\S+ (\S+) [^"]*" (\d{3})')
requests_by_ip, page_views_by_ip, pages, statuses, buckets = Counter(), Counter(), Counter(), Counter(), Counter()
member_report_visitors, fan_report_visitors = defaultdict(set), defaultdict(set)
for line in log.splitlines():
    match = access_line.match(line)
    if not match:
        continue
    timestamp, ip, path, status = match.groups()
    path = path.split("?", 1)[0]
    requests_by_ip[ip] += 1
    if not re.search(r"^/(static|api)/|favicon", path):
        page_views_by_ip[ip] += 1
    member_page = re.match(r"^/report/member/(\d+)$", path)
    if member_page:
        member_report_visitors[member_names.get(member_page[1], member_page[1])].add(ip)
    fan_report = re.match(r"^/api/reports/([0-9a-f]{32})$", path)
    if fan_report:
        fan_report_visitors[job_members.get(fan_report[1], fan_report[1])].add(ip)
    pages[re.sub(r"/\d+(?=/|$)", "/{id}", re.sub(r"/[0-9a-f]{32}", "/{hash}", path))] += 1
    statuses[status] += 1
    buckets[int(timestamp) // bucket_seconds * bucket_seconds] += 1

interface = subprocess.run("ip route | awk '/default/{print $5}'", shell=True, capture_output=True, text=True).stdout.split()[0]
counter_path = f"/sys/class/net/{interface}/statistics/tx_bytes"
before = int(open(counter_path).read())
time.sleep(5)
outbound_kbits = (int(open(counter_path).read()) - before) * 8 // 5 // 1000

print(json.dumps({
    "requests_by_ip": requests_by_ip, "page_view_ips": list(page_views_by_ip), "pages": pages,
    "statuses": statuses, "buckets": buckets, "outbound_kbits": outbound_kbits,
    "member_report_visitors": {name: len(ips) for name, ips in member_report_visitors.items()},
    "fan_report_visitors": {name: len(ips) for name, ips in fan_report_visitors.items()},
}, ensure_ascii=False))
'''


def ip_location(database: bytes, ip: str) -> str:
    """Look up one IPv4 address in an ip2region xdb file: a 256-byte header, a 256x256 vector
    index of (first, last) segment pointers, then 14-byte segments (start, end, length, pointer)."""
    if not database or ":" in ip:
        return ""
    ip_number = int(ipaddress.IPv4Address(ip))
    vector_offset = 256 + ((ip_number >> 24) * 256 + ((ip_number >> 16) & 0xFF)) * 8
    first_segment, last_segment = struct.unpack_from("<II", database, vector_offset)
    low, high = 0, (last_segment - first_segment) // 14
    while low <= high:
        middle = (low + high) // 2
        start_ip, end_ip, data_length, data_pointer = struct.unpack_from("<IIHI", database, first_segment + middle * 14)
        if ip_number < start_ip:
            high = middle - 1
        elif ip_number > end_ip:
            low = middle + 1
        else:
            readable = []
            for part in database[data_pointer:data_pointer + data_length].decode().split("|"):
                if part not in ("0", "") and part not in readable and not re.fullmatch(r"[A-Z]{2}", part):
                    readable.append(part)
            return " ".join(readable)
    return ""


def region(location: str) -> str:
    parts = location.split(" ")
    if len(parts) > 1 and re.search(r"(省|市|自治区|特别行政区)$", parts[1]):
        return f"{parts[0]} {parts[1]}"
    return parts[0] or "unknown"


def print_counts(title: str, counts: Counter, top: int, label=lambda key: key) -> None:
    print(f"\n{title}")
    for key, count in counts.most_common(top):
        print(f"  {count:>7}  {label(key)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize visitors of p48.ruokezhang.com")
    parser.add_argument("--since", default="1h", help="how far back, e.g. 10m, 1h, 24h, 7d")
    parser.add_argument("--top", type=int, default=15, help="rows per table")
    args = parser.parse_args()
    amount, unit = re.fullmatch(r"(\d+)([mhd])", args.since).groups()
    since = amount + {"m": "min", "h": "h", "d": "d"}[unit]
    bucket_minutes = {"m": 1, "h": 10, "d": 60}[unit]

    output = subprocess.run(SSH + ["python3", "-", since, str(bucket_minutes * 60)], input=REMOTE_PROGRAM,
                            capture_output=True, text=True, check=True).stdout
    summary = json.loads(output)
    location_database = LOCATION_DATABASE.read_bytes() if LOCATION_DATABASE.exists() else b""
    requests_by_ip = Counter(summary["requests_by_ip"])

    print(f"Last {args.since}: {sum(requests_by_ip.values())} requests, {len(requests_by_ip)} unique IPs, "
          f"{len(summary['page_view_ips'])} IPs opened a page")
    print(f"Outbound right now: {summary['outbound_kbits']} kbit/s")
    if not location_database:
        print(f"(No IP locations: {LOCATION_DATABASE} is missing)")
    print_counts("Top IPs (requests, including avatars and static files)", requests_by_ip, args.top,
                 lambda ip: f"{ip:<16} {ip_location(location_database, ip)}")
    if location_database:
        visitors_by_region = Counter(region(ip_location(location_database, ip)) for ip in summary["page_view_ips"])
        print_counts("Visitors by region (IPs that opened a page)", visitors_by_region, args.top)
    print_counts("Member reports viewed most (visitors)", Counter(summary["member_report_visitors"]), args.top)
    print_counts("Fan reports opened, by member (visitors)", Counter(summary["fan_report_visitors"]), args.top)
    print_counts("Top pages (requests)", Counter(summary["pages"]), args.top)
    print_counts("Status codes", Counter(summary["statuses"]), args.top)
    print(f"\nRequests per {bucket_minutes} min (Seattle time)")
    buckets = {int(start): count for start, count in summary["buckets"].items()}
    for start in sorted(buckets)[-48:]:
        label = datetime.fromtimestamp(start, LOCAL_TIME).strftime("%m-%d %H:%M")
        print(f"  {label}  {buckets[start]:>6}  {'#' * min(60, buckets[start] * 60 // max(buckets.values()))}")


if __name__ == "__main__":
    main()
