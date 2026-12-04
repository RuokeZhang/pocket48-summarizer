"""Member annual reports, built offline from a local archive.

`scan` downloads every in-group member's public data (historical nicknames,
their own archived room messages, their replay list and each replay's
danmaku) into a separate SQLite file, so `sync-from-ecs.sh` never wipes it.
`generate` then builds every member's report in one pass and stores the
results in the main database, where the site serves them.

Run with:  python3 -m pocket48_summarizer.member_report scan [--member ID ...]
           python3 -m pocket48_summarizer.member_report generate
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import itertools
import json
import math
import re
import zlib
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from difflib import SequenceMatcher

import httpx

from .annual_report import (
    GIFT_PRICE_SNAPSHOT_PATH,
    AnnualReportRepository,
    ReportMember,
    load_member_snapshot,
    shrink_avatar,
)
from .annual_report_stats import (
    MEMBER_ACCOUNT_RE,
    SCOPES,
    nickname_core,
    CHINA,
    DANMAKU_EVENT_RE,
    LIVE_GIFT_RE,
    AliasWindow,
    RoomMessage,
    build_alias_windows,
    china_time,
    china_today,
    extract_catchphrases,
    gift_name,
    normalize_nickname,
    parse_lrc_lines,
    room_gift,
    room_message_text,
    scope_start_ms,
)
from .clients.msg48 import SEARCH_LIMIT, Msg48Client
from .clients.oss_store import OSSStore
from .clients.pocket48 import Pocket48Client
from .config import Settings
from .db import Database
from .errors import AppError
from .parsing.lrc import parse_lrc_timestamp

ARCHIVE_DATABASE_NAME = "member-archive.sqlite3"
ARCHIVE_START = date(2025, 1, 1)
SCAN_DANMAKU_CONCURRENCY = 3
# Bump when the statistics change meaning.
MEMBER_REPORT_VERSION = 2
REPORT_YEAR = 2026
ROOM_KINDS = {
    "TEXT": "text", "REPLY": "text",
    "IMAGE": "image", "EXPRESSIMAGE": "image",
    "AUDIO": "audio", "AUDIO_REPLY": "audio",
    "VIDEO": "video",
    "GIFTREPLY": "gift_reply", "AUDIO_GIFT_REPLY": "gift_reply",
    "FLIPCARD": "flipcard", "FLIPCARD_AUDIO": "flipcard", "FLIPCARD_VIDEO": "flipcard",
    "LIVEPUSH": "live_push",
}
RADIO_LIVE_TYPE = 2
BACKGROUND_TEXTS_PER_MEMBER = 400
PARTNER_TOP_N = 10
PARTNER_MIN_INTERACTIONS = 3
CATCHPHRASE_MIN_COUNT = 5
CATCHPHRASE_MIN_LIFT = 2
CATCHPHRASE_TOP_N = 6
# Visits are counted on both sides, so a pair has the same count in each member's report.
MUTUAL_METRICS = ("room_to", "room_from", "danmaku_to", "danmaku_from")
INTIMACY_MIN_INTERACTIONS = 5
MOOD_MIN_SESSIONS = 5


def archive_database(settings: Settings) -> Database:
    database = Database(settings.data_dir / ARCHIVE_DATABASE_NAME)
    database.initialize()
    return database


def _now() -> str:
    return datetime.now(UTC).isoformat()


def store_archive(database: Database, member_pocket_id: str, kind: str, payload) -> None:
    blob = zlib.compress(json.dumps(payload, ensure_ascii=False).encode(), 6)
    with database.connect() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO member_archive (member_pocket_id, kind, payload_blob, fetched_at) "
            "VALUES (?, ?, ?, ?)",
            (member_pocket_id, kind, blob, _now()),
        )


def load_archive(database: Database, member_pocket_id: str, kind: str):
    with database.connect() as connection:
        row = connection.execute(
            "SELECT payload_blob FROM member_archive WHERE member_pocket_id = ? AND kind = ?",
            (member_pocket_id, kind),
        ).fetchone()
    return json.loads(zlib.decompress(row["payload_blob"])) if row else None


def duration_seconds(value: str) -> int:
    parts = value.split(":")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return 0
    hours, minutes, seconds = (int(part) for part in parts)
    return hours * 3600 + minutes * 60 + seconds


def month_windows(start: date, end: date) -> list[tuple[str, str]]:
    windows = []
    cursor = start
    while cursor <= end:
        following = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        last_day = date.fromordinal(following.toordinal() - 1)
        windows.append((cursor.isoformat(), last_day.isoformat()))
        cursor = following
    return windows


def live_aggregate(lines: list) -> dict:
    """Compact per-live numbers, so a member's lives never sit in memory whole."""
    authors: Counter = Counter()
    gift_senders: Counter = Counter()
    spoken = 0
    for _, author, text in lines:
        stripped = text.strip()
        gift = LIVE_GIFT_RE.match(stripped)
        if gift:
            gift_senders[(author, gift_name(gift.group(2)))] += int(gift.group(1))
        if DANMAKU_EVENT_RE.match(stripped):
            continue
        spoken += 1
        authors[author] += 1
    return {"lines": spoken, "authors": authors, "gift_senders": gift_senders}


def member_danmaku_visits(
    lines: list, started_at_ms: int, alias_index: dict[str, list[tuple[str, AliasWindow]]], owner_id: str
) -> Counter:
    """How many lines each other member sent in this live, keyed by
    (member id, China date), matched by the nicknames they used at the time."""
    visits: Counter = Counter()
    for offset_ms, author, text in lines:
        candidates = alias_index.get(normalize_nickname(author))
        if not candidates or DANMAKU_EVENT_RE.match(text.strip()):
            continue
        sent_ms = started_at_ms + offset_ms
        for member_id, window in candidates:
            if member_id != owner_id and window.start_ms <= sent_ms <= window.end_ms:
                visits[(member_id, china_time(sent_ms).date().isoformat())] += 1
                break
    return visits


def _months(start: date, end: date) -> list[str]:
    return [window[0][:7] for window in month_windows(start, end)]


def _longest_streak(days: set[str]) -> dict:
    longest = {"days": 0, "start": None, "end": None}
    run_start = previous = None
    for day in sorted(date.fromisoformat(value) for value in days):
        if previous is None or (day - previous).days != 1:
            run_start = day
        if (day - run_start).days + 1 > longest["days"]:
            longest = {"days": (day - run_start).days + 1, "start": run_start.isoformat(), "end": day.isoformat()}
        previous = day
    return longest


def _reply_name(message: RoomMessage) -> str:
    try:
        payload = json.loads(message.content)
    except ValueError:
        return ""
    info = payload.get("replyInfo") or payload.get("giftReplyInfo") if isinstance(payload, dict) else None
    name = info.get("replyName") if isinstance(info, dict) else ""
    return name.strip() if isinstance(name, str) else ""


def _voice_seconds(message: RoomMessage) -> float:
    try:
        return float(json.loads(message.content).get("dur") or 0) / 1000
    except (ValueError, AttributeError, TypeError):
        return 0.0


def _top(counter: Counter, size: int = 5) -> list[dict]:
    return [{"name": name, "count": round(count, 1)} for name, count in
            sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:size]]


def same_day_last_year(day: date) -> date:
    return day.replace(year=day.year - 1, day=28) if (day.month, day.day) == (2, 29) else day.replace(year=day.year - 1)


def average_time_of_day(minutes_of_day: list[int]) -> str | None:
    """The mean time on a 24-hour clock, as HH:MM. Times are averaged as points on a circle, so
    23:00 and 01:00 average to midnight instead of noon."""
    if not minutes_of_day:
        return None
    angles = [2 * math.pi * minutes / 1440 for minutes in minutes_of_day]
    mean_angle = math.atan2(sum(math.sin(angle) for angle in angles), sum(math.cos(angle) for angle in angles))
    mean_minutes = round(mean_angle % (2 * math.pi) * 1440 / (2 * math.pi)) % 1440
    return f"{mean_minutes // 60:02d}:{mean_minutes % 60:02d}"


DELETED_ACCOUNT_NAME = "找不到用户"


def fan_identities(lives: list[list], room_fans_by_month: dict[str, dict[str, list]],
                   room_gifts_by_month: dict[str, dict[str, list]],
                   live_ranks: dict[str, list[list]],
                   nickname_history: dict[str, list[list]] | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Danmaku only carry nicknames, so one fan who renamed shows up as several. The room
    archive, the live contribution boards and the archive's nickname history of each account
    (nickname_history: {account id: [[nickname, first used ms]]}, from scan-fan-nicknames) pair
    nicknames with account ids; a nickname seen with exactly one account is merged into it,
    under the account's newest nickname. Returns (account id by nickname, newest nickname by account id)."""
    live_started = {live[0]: live[1] for live in lives}
    sightings: list[tuple[int, str, str]] = []
    for by_month in (room_fans_by_month, room_gifts_by_month):
        for month, fans in (by_month or {}).items():
            month_ms = int(datetime.strptime(month, "%Y-%m").replace(tzinfo=CHINA).timestamp() * 1000)
            sightings.extend((month_ms, uid, entry[0]) for uid, entry in fans.items() if entry[0])
    for live_id, rows in (live_ranks or {}).items():
        sightings.extend((live_started.get(live_id, 0), user_id, user_name) for user_id, user_name, _ in rows if user_name)
    # Old nicknames from the history are trusted only when distinctive: a name of one or two
    # characters (狗, 小鱼) may well belong to someone outside these accounts too. 找不到用户 is
    # what the archive shows for a deleted account, not a nickname.
    for account_id in {account_id for _, account_id, _ in sightings}:
        sightings.extend((first_used_ms, account_id, nickname)
                         for nickname, first_used_ms in (nickname_history or {}).get(account_id, [])
                         if len(nickname_core(nickname)) > 2 and nickname != DELETED_ACCOUNT_NAME)
    accounts_by_name: dict[str, set[str]] = defaultdict(set)
    newest_name: dict[str, tuple[int, str]] = {}
    for seen_ms, account_id, nickname in sightings:
        accounts_by_name[nickname].add(account_id)
        # A deleted account shows as 找不到用户; name the fan by her last real nickname instead.
        replaceable = account_id not in newest_name or newest_name[account_id][1] == DELETED_ACCOUNT_NAME
        if nickname != DELETED_ACCOUNT_NAME and (replaceable or seen_ms >= newest_name[account_id][0]) \
                or account_id not in newest_name:
            newest_name[account_id] = (seen_ms, nickname)
    account_by_name = {name: next(iter(ids)) for name, ids in accounts_by_name.items() if len(ids) == 1}
    return account_by_name, {account_id: name for account_id, (_, name) in newest_name.items()}


def account_lookup(account_by_name: dict[str, str]):
    """The account a danmaku nickname belongs to, or None. A nickname seen with no account still
    joins one when, without emoji, it matches nicknames of exactly one account (獬廌_💚 only ever
    showed in danmaku; 獬廌_ and 💚獬廌_🐟 are UID 921059)."""
    accounts_by_core: dict[str, set[str]] = defaultdict(set)
    for name, account_id in account_by_name.items():
        if len(nickname_core(name)) >= 2:
            accounts_by_core[nickname_core(name)].add(account_id)

    def account_of(name: str) -> str | None:
        account_id = account_by_name.get(name)
        if account_id is None:
            candidates = accounts_by_core.get(nickname_core(name), set())
            account_id = next(iter(candidates)) if len(candidates) == 1 else None
        return account_id
    return account_of


def _top_by_account(counts: Counter, account_by_name: dict[str, str], newest_name: dict[str, str],
                    size: int = 5) -> list[dict]:
    """_top with a renamed fan's nicknames added together under her newest one."""
    account_of = account_lookup(account_by_name)
    merged: Counter = Counter()
    for name, count in counts.items():
        account_id = account_of(name)
        merged[newest_name[account_id] if account_id else name] += count
    return _top(merged, size)


def danmaku_accounts(lives: list[list], live_aggregates: dict[str, dict],
                     room_fans_by_month: dict[str, dict[str, list]],
                     room_gifts_by_month: dict[str, dict[str, list]], live_ranks: dict[str, list[list]],
                     nickname_history: dict[str, list[list]] | None) -> tuple[dict[str, str], dict[str, str]]:
    """Account id of every danmaku nickname in her lives that belongs to exactly one account,
    so the fan report can rank fans and find 同担搭子 by account instead of by nickname; and
    each account's newest nickname."""
    account_by_name, newest_name = fan_identities(lives, room_fans_by_month, room_gifts_by_month, live_ranks,
                                                  nickname_history)
    account_of = account_lookup(account_by_name)
    names = {name for aggregate in live_aggregates.values() for name in aggregate["authors"]}
    return {name: account_id for name in names if (account_id := account_of(name))}, newest_name


# A member is a fan's 推 when, in the report's years, the fan sent danmaku in at least
# OSHI_MIN_LIVES of her lives and OSHI_MIN_LINES lines in all, or OSHI_MIN_ROOM messages in her
# room, and she takes at least OSHI_MIN_SHARE of everything the fan said to members. Dropping
# by now and then doesn't count, and neither do accounts that post a little in every room
# (one posted in 139 members' rooms and would have been everyone's 搭子).
OSHI_MIN_LIVES = 5
OSHI_MIN_LINES = 30
OSHI_MIN_ROOM = 30
OSHI_MIN_SHARE = 0.05
SUPER_BUDDY_COUNT = 5
POINTS_OSHI_MIN = 1.0
OVERLAP_TOP_N = 5
SAME_OWNER_ALIKE_RENAMES = 2
SAME_OWNER_MANY_RENAMES = 10
ALIKE_NAME_RATIO = 0.8


def same_owner_accounts(nickname_history: dict[str, list[list]]) -> dict[str, set[str]]:
    """Accounts that look like one owner's: on at least two of the same days they renamed to
    nearly the same name (Eva【晴💙雨】 and Eva【曉💙雨】), or they renamed on ten or more of the
    same days. Either way the shared days must be at least half of each account's renames, so
    fans who rename all the time don't match by chance. Fan groups that rename together for an
    event (两周年快乐💜) pick different names and stay apart. Returns {account id: {look-alikes}}."""
    names_by_day: dict[str, dict[date, list[str]]] = {}
    for account_id, history in nickname_history.items():
        names_by_day[account_id] = defaultdict(list)
        for nickname, first_used_ms in history[1:]:
            names_by_day[account_id][china_time(first_used_ms).date()].append(nickname_core(nickname) or nickname)
    accounts_by_day: dict[date, list[str]] = defaultdict(list)
    for account_id, days in names_by_day.items():
        for day in days:
            accounts_by_day[day].append(account_id)
    shared_days: Counter = Counter()
    for accounts in accounts_by_day.values():
        shared_days.update(itertools.combinations(sorted(accounts), 2))
    look_alikes: dict[str, set[str]] = defaultdict(set)
    for (first_id, second_id), count in shared_days.items():
        first_days, second_days = names_by_day[first_id], names_by_day[second_id]
        if count < SAME_OWNER_ALIKE_RENAMES or 2 * count < max(len(first_days), len(second_days)):
            continue
        alike_days = sum(
            any(SequenceMatcher(None, first_name, second_name).ratio() >= ALIKE_NAME_RATIO
                for first_name in first_days[day] for second_name in second_days[day])
            for day in first_days.keys() & second_days.keys()
        )
        if count >= SAME_OWNER_MANY_RENAMES or alike_days >= SAME_OWNER_ALIKE_RENAMES:
            look_alikes[first_id].add(second_id)
            look_alikes[second_id].add(first_id)
    return look_alikes


def fan_activity(lives: list[list], live_aggregates: dict[str, dict], danmaku_account: dict[str, str],
                 room_fans_by_month: dict[str, dict[str, list]]) -> dict[str, dict[int, list[int]]]:
    """{account id: {year: [danmaku lines, lives with danmaku, room messages]}} for one member.
    Danmaku count only under nicknames tied to exactly one account; room messages are archived
    by account id. Member accounts are left out."""
    activity: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    started = {live[0]: live[1] for live in lives}
    for live_id, aggregate in live_aggregates.items():
        if live_id not in started:
            continue
        year = china_time(started[live_id]).year
        lines_by_account: Counter = Counter()
        for name, count in aggregate["authors"].items():
            account_id = danmaku_account.get(name)
            if account_id and not MEMBER_ACCOUNT_RE.match(name):
                lines_by_account[account_id] += count
        for account_id, count in lines_by_account.items():
            activity[account_id][year][0] += count
            activity[account_id][year][1] += 1
    for month, fans in room_fans_by_month.items():
        year = int(month[:4])
        for account_id, (name, count) in fans.items():
            if not MEMBER_ACCOUNT_RE.match(name or ""):
                activity[account_id][year][2] += count
    return activity


def activity_oshi(activity_by_member: dict[str, dict[str, dict[int, list[int]]]],
                  years: tuple[int, ...]) -> tuple[dict[str, dict[str, int]], Counter]:
    """Each fan's 推 by what she said: {account id: {member id: lines + room messages}} and her
    total over every member. A member is her 推 when she was active there (OSHI_MIN_*) and it
    is at least OSHI_MIN_SHARE of everything she said, so box accounts posting everywhere have none."""
    totals: Counter = Counter()
    active: dict[str, dict[str, int]] = defaultdict(dict)
    for member_id, accounts in activity_by_member.items():
        for account_id, by_year in accounts.items():
            lines, lives, room = (sum(by_year.get(year, [0, 0, 0])[index] for year in years) for index in range(3))
            totals[account_id] += lines + room
            if (lives >= OSHI_MIN_LIVES and lines >= OSHI_MIN_LINES) or room >= OSHI_MIN_ROOM:
                active[account_id][member_id] = lines + room
    score: dict[str, dict[str, int]] = defaultdict(dict)
    for account_id, by_member in active.items():
        for member_id, amount in by_member.items():
            if amount >= OSHI_MIN_SHARE * totals[account_id]:
                score[account_id][member_id] = amount
    return score, totals


def fan_points(lives: list[list], live_aggregates: dict[str, dict], danmaku_account: dict[str, str],
               room_gifts_by_month: dict[str, dict[str, list]], scores: dict[str, float]) -> dict[str, dict[int, float]]:
    """{account id: {year: election points she sent this member}}. Room gifts are archived by
    account id; live gifts come from the danmaku, which list them only since May 2026, under
    nicknames tied to exactly one account. Member accounts are left out."""
    points: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    started = {live[0]: live[1] for live in lives}
    for live_id, aggregate in live_aggregates.items():
        if live_id not in started:
            continue
        year = china_time(started[live_id]).year
        for (name, gift), count in aggregate["gift_senders"].items():
            account_id = danmaku_account.get(name)
            if account_id and gift in scores and not MEMBER_ACCOUNT_RE.match(name):
                points[account_id][year] += scores[gift] * count
    for month, senders in room_gifts_by_month.items():
        year = int(month[:4])
        for account_id, (name, gift_counts) in senders.items():
            if MEMBER_ACCOUNT_RE.match(name or ""):
                continue
            for gift, count in gift_counts.items():
                if gift in scores:
                    points[account_id][year] += scores[gift] * count
    return points


def points_oshi(points_by_member: dict[str, dict[str, dict[int, float]]], years: tuple[int, ...]) -> dict[str, set[str]]:
    """Each fan's 推 by election points: {account id: {member ids}}, the members she sent at
    least POINTS_OSHI_MIN points and at least OSHI_MIN_SHARE of all her points."""
    totals: Counter = Counter()
    given: dict[str, dict[str, float]] = defaultdict(dict)
    for member_id, accounts in points_by_member.items():
        for account_id, by_year in accounts.items():
            amount = sum(by_year.get(year, 0) for year in years)
            if amount:
                totals[account_id] += amount
                given[account_id][member_id] = amount
    return {account_id: oshi for account_id, by_member in given.items()
            if (oshi := {member_id for member_id, amount in by_member.items()
                         if amount >= POINTS_OSHI_MIN and amount >= OSHI_MIN_SHARE * totals[account_id]})}


def fan_overlap(oshi_by_account: dict[str, set[str]], member_names: dict[str, str],
                same_owner: dict[str, set[str]]) -> dict[str, dict]:
    """For each member: how many fans 推 her, how many of them 推 only her, and the members
    who share the most of her fans. One owner's look-alike accounts count as one fan.
    Returns {member id: {"fans", "only_her", "shared": [{"name", "fans"}]}}."""
    oshi_by_owner: dict[str, set[str]] = defaultdict(set)
    for account_id, oshi in oshi_by_account.items():
        oshi_by_owner[min([account_id, *same_owner.get(account_id, ())])] |= oshi
    fans_by_member: dict[str, set[str]] = defaultdict(set)
    for owner_id, oshi in oshi_by_owner.items():
        for member_id in oshi:
            fans_by_member[member_id].add(owner_id)
    overlap = {}
    for member_id, fans in fans_by_member.items():
        shared = Counter(other_id for fan in fans for other_id in oshi_by_owner[fan] if other_id != member_id)
        overlap[member_id] = {
            "fans": len(fans),
            "only_her": sum(1 for fan in fans if len(oshi_by_owner[fan]) == 1),
            "shared": [{"name": member_names[other_id], "fans": count}
                       for other_id, count in sorted(shared.items(), key=lambda item: (-item[1], member_names[item[0]]))
                       [:OVERLAP_TOP_N]],
        }
    return overlap


def super_buddies(activity_by_member: dict[str, dict[str, dict[int, list[int]]]], member_names: dict[str, str],
                  account_names: dict[str, str], years: tuple[int, ...],
                  same_owner: dict[str, set[str]] | None = None) -> dict[str, dict]:
    """Each fan's 推 in these years and her 超级搭子: the fans who share the most 推 with her
    (at least two), closest first; ties go to those more active with the shared members.
    Accounts that look like her own (same_owner) are not her 搭子. A fan with two or more 推 also
    gets "buddies_by_oshi": {member name: her closest 搭子 who share that member}.
    Returns {account id: {"oshi": [member names], "share": percent of her words that went to her
    first 推, "buddies": [{"name", "shared": [member names]}]}} for every fan with a 推."""
    score, totals = activity_oshi(activity_by_member, years)
    supporters: dict[str, set[str]] = defaultdict(set)
    for account_id, oshi in score.items():
        for member_id in oshi:
            supporters[member_id].add(account_id)
    results = {}
    for account_id, oshi in score.items():
        if account_names.get(account_id, DELETED_ACCOUNT_NAME) == DELETED_ACCOUNT_NAME:
            continue
        ranked_oshi = sorted(oshi, key=lambda member_id: -oshi[member_id])
        result = {
            "oshi": [member_names[member_id] for member_id in ranked_oshi],
            "share": math.floor(1000 * oshi[ranked_oshi[0]] / totals[account_id]) / 10,
            "buddies": [],
        }
        results[account_id] = result
        if len(oshi) < 2:
            continue
        shared_count: Counter = Counter()
        for member_id in oshi:
            shared_count.update(supporters[member_id])
        candidates = []
        for other_id, count in shared_count.items():
            if (count < 2 or other_id == account_id or other_id in (same_owner or {}).get(account_id, ())
                    or account_names.get(other_id, DELETED_ACCOUNT_NAME) == DELETED_ACCOUNT_NAME):
                continue
            shared = [member_id for member_id in ranked_oshi if member_id in score[other_id]]
            closeness = sum(min(oshi[member_id], score[other_id][member_id]) for member_id in shared)
            candidates.append((-count, -closeness, account_names[other_id], shared))
        ranked = [{"name": name, "shared": [member_names[member_id] for member_id in shared]}
                  for _, _, name, shared in sorted(candidates)]
        result["buddies"] = ranked[:SUPER_BUDDY_COUNT]
        result["buddies_by_oshi"] = {
            member_names[member_id]: [buddy for buddy in ranked if member_names[member_id] in buddy["shared"]][:SUPER_BUDDY_COUNT]
            for member_id in ranked_oshi
        }
    return results


def period_stats(
    member: ReportMember,
    start: date,
    end: date,
    lives: list[list],
    live_aggregates: dict[str, dict],
    messages: list[RoomMessage],
    room_fans_by_month: dict[str, dict[str, list]],
    room_gifts_by_month: dict[str, dict[str, list]],
    live_ranks: dict[str, list[list]],
    gift_table: dict,
    live_topics: dict[str, list[str]] | None = None,
    nickname_history: dict[str, list[list]] | None = None,
) -> dict:
    """Everything the poster shows, for one stretch of days (China time).
    Live 鸡腿 come from each live's contribution board (top 20 senders, by
    user id) and live election scores from the danmaku, which list gifts only
    since May 2026. Room gifts come from the room archive."""
    def in_period(timestamp_ms: int) -> bool:
        return start <= china_time(timestamp_ms).date() <= end

    monthly = {month: {"month": month, "lives": 0, "live_minutes": 0, "room": 0} for month in _months(start, end)}
    account_by_name, newest_name = fan_identities(lives, room_fans_by_month, room_gifts_by_month, live_ranks,
                                                  nickname_history)
    active_days: set[str] = set()
    start_hours = [0] * 24
    start_minutes: list[int] = []
    period_lives = [live for live in lives if in_period(live[1])]
    authors: Counter = Counter()
    gift_senders: Counter = Counter()
    chicken_by_fan: Counter = Counter()
    fan_names: dict[str, str] = {}
    gifts_listed_since = None
    danmaku_total = 0
    read_lives = []
    for live_id, started_ms, title, duration_s, live_type in period_lives:
        for user_id, user_name, money in live_ranks.get(live_id, []):
            chicken_by_fan[user_id] += money
            fan_names[user_id] = user_name
        moment = china_time(started_ms)
        monthly[moment.strftime("%Y-%m")]["lives"] += 1
        monthly[moment.strftime("%Y-%m")]["live_minutes"] += round(duration_s / 60)
        active_days.add(moment.date().isoformat())
        start_hours[moment.hour] += 1
        start_minutes.append(moment.hour * 60 + moment.minute)
        aggregate = live_aggregates.get(live_id)
        if aggregate is None:
            continue
        authors.update(aggregate["authors"])
        gift_senders.update(aggregate["gift_senders"])
        if aggregate["gift_senders"] and (gifts_listed_since is None or started_ms < gifts_listed_since):
            gifts_listed_since = started_ms
        danmaku_total += aggregate["lines"]
        read_lives.append((aggregate["lines"], live_id, started_ms, title, duration_s))

    def live_card(live_id: str, started_ms: int, title: str, duration_s: int, lines: int | None = None) -> dict:
        card = {"title": title or "未命名直播", "started_at": china_time(started_ms).strftime("%Y-%m-%d %H:%M"),
                "minutes": round(duration_s / 60), "topics": (live_topics or {}).get(live_id, [])}
        if lines is not None:
            card["lines"] = lines
        return card

    longest = max(period_lives, key=lambda live: (live[3], -live[1]), default=None)
    top_lives = [live_card(live_id, started_ms, title, duration_s, lines)
                 for lines, live_id, started_ms, title, duration_s
                 in sorted(read_lives, key=lambda item: (-item[0], item[2]))[:3]]

    live_chicken = sum(chicken_by_fan.values())
    prices = gift_table.get("prices") or {}
    scores = gift_table.get("scores") or {}
    score_counts: Counter = Counter()
    score_by_fan: Counter = Counter()
    for (author, name), count in gift_senders.items():
        if name in scores:
            score_counts[name] += count
            score_by_fan[author] += scores[name] * count
    live_score = sum(score_by_fan.values())

    kinds: Counter = Counter()
    room_hours = [0] * 24
    voice_seconds = 0.0
    replied: Counter = Counter()
    texts = []
    for message in messages:
        if message.room_owner != member.name or not in_period(message.timestamp_ms):
            continue
        moment = china_time(message.timestamp_ms)
        kind = ROOM_KINDS.get(message.msg_type, "other")
        kinds[kind] += 1
        monthly[moment.strftime("%Y-%m")]["room"] += 1
        room_hours[moment.hour] += 1
        active_days.add(moment.date().isoformat())
        if kind == "audio":
            voice_seconds += _voice_seconds(message)
        if message.msg_type in {"REPLY", "GIFTREPLY", "AUDIO_GIFT_REPLY"}:
            name = _reply_name(message)
            if name:
                replied[name] += 1
        text = room_message_text(message)
        if text:
            texts.append(text)

    # Room fans are stored per month, so the period is rounded to whole months.
    room_fans: dict[str, list] = {}
    for month in monthly:
        for uid, (nickname, count) in sorted((room_fans_by_month or {}).get(month, {}).items()):
            entry = room_fans.setdefault(uid, [nickname, 0])
            entry[0] = nickname or entry[0]
            entry[1] += count

    room_chicken = room_score = 0
    for month in monthly:
        for uid, (nickname, gift_counts) in sorted((room_gifts_by_month or {}).get(month, {}).items()):
            for name, count in gift_counts.items():
                if name in scores:
                    score_counts[name] += count
                    score_by_fan[nickname] += scores[name] * count
                    room_score += scores[name] * count
                elif name in prices:
                    chicken_by_fan[uid] += prices[name] * count
                    fan_names.setdefault(uid, nickname)
                    room_chicken += prices[name] * count
    gifts = {
        "chicken_total": live_chicken + room_chicken,
        "live_chicken": live_chicken,
        "room_chicken": room_chicken,
        "chicken_fans": [{"name": fan_names[user_id], "count": count} for user_id, count in
                         sorted(chicken_by_fan.items(), key=lambda item: (-item[1], item[0]))[:5]],
        "score_total": round(live_score + room_score, 1),
        "live_score": round(live_score, 1),
        "room_score": round(room_score, 1),
        "score_gifts": sorted(
            ({"name": name, "count": count, "score": round(scores[name] * count, 1)}
             for name, count in score_counts.items()),
            key=lambda gift: (-gift["score"], gift["name"])),
        "score_fans": _top_by_account(score_by_fan, account_by_name, newest_name),
        "gifts_listed_since": china_time(gifts_listed_since).date().isoformat() if gifts_listed_since else None,
    }

    return {
        "totals": {
            "lives": len(period_lives),
            "radio_lives": sum(1 for live in period_lives if live[4] == RADIO_LIVE_TYPE),
            "live_minutes": round(sum(live[3] for live in period_lives) / 60),
            "read_lives": len(read_lives),
            "danmaku": danmaku_total,
            "fans": len(authors),
            "room": sum(kinds.values()),
            "replies": sum(replied.values()),
            "voice_minutes": round(voice_seconds / 60),
            "room_fans": len(room_fans),
            "room_fan_messages": sum(entry[1] for entry in room_fans.values()),
            "active_days": len(active_days),
            "total_days": (end - start).days + 1,
            # From her first to her last day with a live or a room message, so a member who
            # joined or came back mid-year is compared on the days she was actually around.
            "presence_days": ((date.fromisoformat(max(active_days)) - date.fromisoformat(min(active_days))).days + 1
                              if active_days else 0),
        },
        "room_kinds": {kind: kinds[kind] for kind in [*dict.fromkeys(ROOM_KINDS.values()), "other"]},
        "monthly": list(monthly.values()),
        "start_hours": start_hours,
        "average_start": average_time_of_day(start_minutes),
        "room_hours": room_hours,
        "longest_live": live_card(longest[0], longest[1], longest[2], longest[3]) if longest else None,
        "top_lives": top_lives,
        "top_fans": _top_by_account(authors, account_by_name, newest_name),
        "room_top_fans": [{"name": nickname, "count": count} for _, (nickname, count) in
                          sorted(room_fans.items(), key=lambda item: (-item[1][1], item[0]))[:5]],
        "replied": _top(replied),
        "longest_streak": _longest_streak(active_days),
        "gifts": gifts,
        "texts": texts,
    }


def mood_stats(moods: list[list], start: date, end: date) -> dict:
    """moods: [[session_start_ms, emotion, valence, topics]], one row per stretch of
    room messages, labeled by a language model (scripts/label_room_emotions.py)."""
    monthly = {month: [0, 0, 0] for month in _months(start, end)}
    emotions: Counter = Counter()
    topics: Counter = Counter()
    for started_ms, emotion, valence, session_topics in moods:
        moment = china_time(started_ms)
        if not start <= moment.date() <= end:
            continue
        month_counts = monthly[moment.strftime("%Y-%m")]
        month_counts[0] += 1
        month_counts[1] += valence > 0
        month_counts[2] += valence
        emotions[emotion] += 1
        topics.update(session_topics)

    def mean(sessions: int, valence_total: int) -> float | None:
        """The average session rating (-2 to 2); add_mood_scores turns it into a score."""
        return valence_total / sessions if sessions >= MOOD_MIN_SESSIONS else None

    return {
        "sessions": sum(emotions.values()),
        "mean": mean(sum(emotions.values()), sum(valence_total for _, _, valence_total in monthly.values())),
        "monthly": [{"month": month, "sessions": sessions, "mean": mean(sessions, valence_total),
                     "good_share": round(100 * good / sessions) if sessions >= MOOD_MIN_SESSIONS else None}
                    for month, (sessions, good, valence_total) in monthly.items()],
        "emotions": [{"name": name, "count": count, "share": round(100 * count / sum(emotions.values()), 1)}
                     for name, count in sorted(emotions.items(), key=lambda item: (-item[1], item[0]))],
        # Each topic's share of all topic mentions, so the shares add up to 100 before rounding.
        "topics": [{"name": name, "share": round(100 * count / sum(topics.values()), 1)}
                   for name, count in sorted(topics.items(), key=lambda item: (-item[1], item[0]))],
    }


def score_catchphrases(candidates: list[str], texts: list[str], previous_texts: list[str],
                       background_texts: list[str]) -> dict:
    """Catchphrases proposed by a language model (scripts/label_room_emotions.py), which reads
    whole phrases where n-gram counting cuts sentences into fragments. Only the wording comes
    from the model: the counts are real, and a phrase stays only if she says it clearly more
    often than the other members do."""
    background = "\n".join(background_texts)
    items = []
    for phrase in dict.fromkeys(candidates):
        total = sum(phrase in text for text in texts)
        if total < CATCHPHRASE_MIN_COUNT:
            continue
        background_rate = max(background.count(phrase), 1) / max(len(background_texts), 1)
        lift = total / len(texts) / background_rate
        if lift >= CATCHPHRASE_MIN_LIFT and not any(phrase in kept["phrase"] or kept["phrase"] in phrase for kept in items):
            items.append({"phrase": phrase, "total": total, "lift": round(lift, 1),
                          "last_year": sum(phrase in text for text in previous_texts)})
    items.sort(key=lambda item: (-item["total"], item["phrase"]))
    return {"items": items[:CATCHPHRASE_TOP_N]}


INTERACTION_BOARDS = [
    ("最爱串门", "去其他成员的房间留言、去她们的直播间发弹幕，加在一起", ("room_to", "danmaku_to")),
    ("最受欢迎", "房间里收到其他成员的留言、直播间里收到她们的弹幕，加在一起", ("room_from", "danmaku_from")),
    ("最爱去别人直播间", "去其他成员的直播间发弹幕", ("danmaku_to",)),
    ("最爱去别人房间", "去其他成员的房间留言", ("room_to",)),
    ("直播间最热闹", "直播间里收到其他成员的弹幕", ("danmaku_from",)),
    ("房间最热闹", "房间里收到其他成员的留言", ("room_from",)),
]
INTERACTION_BOARD_SIZE = 10


def interaction_rankings(interactions: dict[str, dict[str, dict[str, Counter]]], members: dict[str, ReportMember],
                         start: date, end: date) -> list[dict]:
    """Leaderboards of who visits the other members the most and who is visited the most.
    interactions: {member id: {metric: {other member id: Counter(China date -> count)}}}."""
    boards = []
    for title, note, metrics in INTERACTION_BOARDS:
        rows = []
        for member_id, member in members.items():
            per_partner: Counter = Counter()
            for metric in metrics:
                for other_id, by_day in interactions[member_id][metric].items():
                    per_partner[other_id] += sum(count for day, count in by_day.items()
                                                 if start.isoformat() <= day <= end.isoformat())
            count = sum(per_partner.values())
            if count:
                rows.append({"member_pocket_id": member_id, "name": member.name, "group_name": member.group_name,
                             "team_name": member.team_name, "count": count,
                             "members": sum(1 for partner_count in per_partner.values() if partner_count)})
        rows.sort(key=lambda row: (-row["count"], row["name"]))
        boards.append({"title": title, "note": note, "rows": rows[:INTERACTION_BOARD_SIZE]})
    return boards


FRIEND_CIRCLE_MIN_TIE = 15
# A member left alone joins a circle where she has at least two ties of this many interactions.
FRIEND_CIRCLE_JOIN_TIE = 10
# A teammate she interacted with this many times or more counts as fully close in her team score.
FRIEND_CIRCLE_FULL_TEAM_TIE = 30
# Pairs the site owner knows belong in one circle; they are joined before any other merge.
FRIEND_CIRCLE_JOINED_PAIRS = [("林舒晴", "陈俞希")]
# Placed on the friend-circle map with the team they actually perform with, per the site owner.
FRIEND_CIRCLE_TEAM_OVERRIDES = {"左婧媛": ("SNH48", "TEAM X"), "林舒晴": ("SNH48", "TEAM HII")}


def friend_circles(members: list[dict]) -> dict:
    """Group members who interact with each other a lot into circles.
    members: [{"member_pocket_id", "name", "group_name", "team_name", "partners", "has_avatar"}], where partners are a
    member report's top partners and each partner's "total" counts both directions.
    Starting from the busiest pair, two circles merge when every member of the merged circle has a
    tie with more than half of the others, so a circle is a group that mostly knows each other, not
    a few people who only share one friend. Then anyone still alone joins the circle she interacts
    with most if she has ties with at least two of its members. Ties under FRIEND_CIRCLE_MIN_TIE
    interactions don't count."""
    names = Counter(member["name"] for member in members)
    id_by_name = {member["name"]: member["member_pocket_id"] for member in members if names[member["name"]] == 1}
    weights: dict[tuple[str, str], int] = {}
    partner_lists: dict[str, list[dict]] = {}
    for member in members:
        member_id = member["member_pocket_id"]
        partner_lists[member_id] = []
        for partner in member["partners"] or []:
            partner_id = id_by_name.get(partner["name"])
            if not partner_id or partner_id == member_id or not partner["total"]:
                continue
            partner_lists[member_id].append({
                "member_pocket_id": partner_id, "total": partner["total"],
                **{metric: partner[metric] for metric in ("room_to", "room_from", "danmaku_to", "danmaku_from", "mention")},
            })
            pair = tuple(sorted((member_id, partner_id)))
            weights[pair] = max(weights.get(pair, 0), partner["total"])

    neighbours: dict[str, dict[str, int]] = defaultdict(dict)
    for (first_id, second_id), weight in weights.items():
        neighbours[first_id][second_id] = weight
        neighbours[second_id][first_id] = weight
    strength = {member_id: sum(links.values()) for member_id, links in neighbours.items()}

    def knows_most(member_ids: list[str]) -> bool:
        return all(
            2 * sum(1 for other_id in member_ids if neighbours[member_id].get(other_id, 0) >= FRIEND_CIRCLE_MIN_TIE)
            > len(member_ids) - 1
            for member_id in member_ids)

    circle_members: dict[str, list[str]] = {member_id: [member_id] for member_id in neighbours}
    circle_of = {member_id: member_id for member_id in neighbours}
    for first_name, second_name in FRIEND_CIRCLE_JOINED_PAIRS:
        first_id, second_id = id_by_name.get(first_name), id_by_name.get(second_name)
        if first_id in circle_of and second_id in circle_of and circle_of[first_id] != circle_of[second_id]:
            merged = circle_members.pop(circle_of[second_id]) + circle_members[circle_of[first_id]]
            circle_members[circle_of[first_id]] = merged
            for member_id in merged:
                circle_of[member_id] = circle_of[first_id]
    for (first_id, second_id), weight in sorted(weights.items(), key=lambda item: (-item[1], item[0])):
        first_circle, second_circle = circle_of[first_id], circle_of[second_id]
        if weight < FRIEND_CIRCLE_MIN_TIE or first_circle == second_circle:
            continue
        merged = circle_members[first_circle] + circle_members[second_circle]
        if knows_most(merged):
            circle_members[first_circle] = merged
            del circle_members[second_circle]
            for member_id in merged:
                circle_of[member_id] = first_circle
    # Nobody with real friends is left alone: a member still on her own joins the circle she
    # interacts with most, as long as she has ties with at least two of its members.
    for member_id in sorted(neighbours, key=lambda member_id: -strength[member_id]):
        if len(circle_members[circle_of[member_id]]) > 1:
            continue
        ties_by_circle: dict[str, list[int]] = defaultdict(list)
        for other_id, weight in neighbours[member_id].items():
            if weight >= FRIEND_CIRCLE_JOIN_TIE and circle_of[other_id] != circle_of[member_id]:
                ties_by_circle[circle_of[other_id]].append(weight)
        candidates = [(sum(ties), circle) for circle, ties in ties_by_circle.items()
                      if len(ties) >= 2 and len(circle_members[circle]) > 1]
        if candidates:
            best_circle = max(candidates)[1]
            del circle_members[circle_of[member_id]]
            circle_members[best_circle].append(member_id)
            circle_of[member_id] = best_circle
    circles = sorted((sorted(member_ids, key=lambda member_id: -strength[member_id])
                      for member_ids in circle_members.values()), key=lambda member_ids: (-len(member_ids), member_ids[0]))
    circle_index = {member_id: index for index, member_ids in enumerate(circles) for member_id in member_ids}
    team_of = {member["member_pocket_id"]: FRIEND_CIRCLE_TEAM_OVERRIDES.get(
                   member["name"], (member["group_name"], member["team_name"])) for member in members}
    closest_teammate = {member_id: max((weight for other_id, weight in neighbours[member_id].items()
                                        if team_of[other_id] == team_of[member_id]), default=0)
                        for member_id in neighbours}

    # Team score: how close she is to her whole team, not to one friend. Each teammate counts
    # min(1, interactions / FRIEND_CIRCLE_FULL_TEAM_TIE), so one huge friendship can't carry it, and
    # the score is the average over all her teammates. Reports carry every partner's total in
    # partner_totals; older ones only have the top partners.
    pair_totals: dict[tuple[str, str], int] = dict(weights)
    for member in members:
        for other_id, total in (member.get("partner_totals") or {}).items():
            if other_id in team_of and other_id != member["member_pocket_id"]:
                pair = tuple(sorted((member["member_pocket_id"], other_id)))
                pair_totals[pair] = max(pair_totals.get(pair, 0), total)
    teammates = {member_id: [other_id for other_id in team_of if other_id != member_id and team_of[other_id] == team]
                 for member_id, team in team_of.items()}

    def team_tie(first_id: str, second_id: str) -> int:
        return pair_totals.get(tuple(sorted((first_id, second_id))), 0)

    team_score = {member_id: sum(min(1, team_tie(member_id, other_id) / FRIEND_CIRCLE_FULL_TEAM_TIE)
                                 for other_id in others) / len(others) if others else 0
                  for member_id, others in teammates.items()}
    return {
        "members": [
            {"member_pocket_id": member["member_pocket_id"], "name": member["name"],
             "group_name": team_of[member["member_pocket_id"]][0], "team_name": team_of[member["member_pocket_id"]][1],
             "has_avatar": member.get("has_avatar", False),
             "closest_teammate": closest_teammate[member["member_pocket_id"]],
             "team_score": round(team_score[member["member_pocket_id"]], 3),
             "teammates": len(teammates[member["member_pocket_id"]]),
             "teammates_known": sum(1 for other_id in teammates[member["member_pocket_id"]]
                                    if team_tie(member["member_pocket_id"], other_id) >= FRIEND_CIRCLE_MIN_TIE),
             "circle": circle_index[member["member_pocket_id"]], "strength": strength[member["member_pocket_id"]],
             "partners": partner_lists[member["member_pocket_id"]]}
            for member in members if member["member_pocket_id"] in circle_index
        ],
        "links": [{"source": first_id, "target": second_id, "weight": weight}
                  for (first_id, second_id), weight in sorted(weights.items())],
        "circles": [{"members": member_ids} for member_ids in circles],
    }


def build_member_report(
    *,
    member: ReportMember,
    data_end: date,
    lives: list[list],
    live_aggregates: dict[str, dict],
    messages: list[RoomMessage],
    room_fans_by_month: dict[str, dict[str, list]],
    room_gifts_by_month: dict[str, dict[str, list]],
    live_ranks: dict[str, list[list]],
    interactions: dict[str, dict[str, Counter]],
    partner_names: dict[str, ReportMember],
    background_texts: list[str],
    gift_table: dict,
    live_topics: dict[str, list[str]] | None = None,
    moods: list[list] | None = None,
    topic_summaries: dict[str, str] | None = None,
    emotion_summaries: dict[str, str] | None = None,
    monthly_events: dict[str, str] | None = None,
    catchphrase_candidates: list[str] | None = None,
    fan_nickname_history: dict[str, list[list]] | None = None,
) -> dict:
    """REPORT_YEAR so far, compared with the same days of the year before.
    lives: [live_id, started_ms, title, duration_s, live_type] from the archive.
    interactions: {metric: {other member id: Counter(China date -> count)}} where metric is
    room_to / room_from / danmaku_to / danmaku_from / mention."""
    current_start, current_end = date(REPORT_YEAR, 1, 1), min(date(REPORT_YEAR, 12, 31), data_end)
    previous_start, previous_end = date(REPORT_YEAR - 1, 1, 1), same_day_last_year(current_end)
    current = period_stats(member, current_start, current_end, lives, live_aggregates, messages,
                           room_fans_by_month, room_gifts_by_month, live_ranks, gift_table, live_topics,
                           fan_nickname_history)
    previous = period_stats(member, previous_start, previous_end, lives, live_aggregates, messages,
                            room_fans_by_month, room_gifts_by_month, live_ranks, gift_table,
                            nickname_history=fan_nickname_history)

    texts = current.pop("texts")
    previous_texts = previous.pop("texts")
    if catchphrase_candidates:
        phrases = score_catchphrases(catchphrase_candidates, texts, previous_texts, background_texts)
    else:
        phrases = extract_catchphrases({REPORT_YEAR: texts}, background_texts, member.name)
        for item in phrases["items"]:
            item["last_year"] = sum(1 for text in previous_texts if item["phrase"] in text)
    ha_runs = [len(run) for text in texts for run in re.findall(r"哈+", text)]

    def interaction_total(by_member: dict[str, Counter], other_id: str, start: date, end: date) -> int:
        return sum(count for day, count in by_member.get(other_id, Counter()).items()
                   if start.isoformat() <= day <= end.isoformat())

    partners = []
    partner_totals = {}
    for other_id in set().union(*(by_member.keys() for by_member in interactions.values())):
        other = partner_names.get(other_id)
        if other is None or other_id == member.pocket_id:
            continue
        row = {"member_pocket_id": other_id, "name": other.name, "group_name": other.group_name, "team_name": other.team_name}
        for metric, by_member in interactions.items():
            row[metric] = interaction_total(by_member, other_id, current_start, current_end)
        row["total"] = sum(row[metric] for metric in interactions)
        if row["total"]:
            partner_totals[other_id] = row["total"]
        row["last_year_total"] = sum(interaction_total(by_member, other_id, previous_start, previous_end)
                                     for by_member in interactions.values())
        if row["total"] >= PARTNER_MIN_INTERACTIONS:
            partners.append(row)
    partners.sort(key=lambda row: (-row["total"], row["name"]))

    current_moods = mood_stats(moods, current_start, current_end) if moods else None
    if current_moods:
        for topic in current_moods["topics"]:
            topic["summary"] = (topic_summaries or {}).get(topic["name"], "")
        for emotion in current_moods["emotions"]:
            emotion["summary"] = (emotion_summaries or {}).get(emotion["name"], "")

    return {
        "version": MEMBER_REPORT_VERSION,
        "kind": "member",
        "member_name": member.name,
        "group_name": member.group_name,
        "team_name": member.team_name,
        "year": REPORT_YEAR,
        "data_end": current_end.isoformat(),
        **current,
        "phrases": phrases,
        "ha": {"count": sum(text.count("哈") for text in texts), "longest": max(ha_runs, default=0)},
        "partners": partners[:PARTNER_TOP_N],
        # Every member she interacted with this year, by pocket ID, for the friend-circle team scores.
        "partner_totals": partner_totals,
        "mutual": {other_id: count for other_id in partner_names
                   if (count := sum(interaction_total(interactions[metric], other_id, current_start, current_end)
                                    for metric in MUTUAL_METRICS))},
        "moods": current_moods,
        "events": [{"month": month, "text": (monthly_events or {})[month]}
                   for month in _months(current_start, current_end) if month in (monthly_events or {})],
        "last_year": {
            "year": REPORT_YEAR - 1,
            "data_end": previous_end.isoformat(),
            "totals": previous["totals"],
            "room_kinds": previous["room_kinds"],
            "monthly": previous["monthly"],
            "longest_live": previous["longest_live"],
            "moods": mood_stats(moods, previous_start, previous_end) if moods else None,
            "top_lines": previous["top_lives"][0]["lines"] if previous["top_lives"] else 0,
            "gifts": {key: previous["gifts"][key] for key in
                      ("chicken_total", "live_chicken", "room_chicken", "room_score")},
        },
    }


def _per_presence_day(report: dict, key: str) -> float:
    presence_days = report["totals"].get("presence_days")
    return report["totals"][key] / presence_days if presence_days else 0.0


PERCENTILE_METRICS = {
    "live_minutes": lambda report: report["totals"]["live_minutes"],
    "longest_live": lambda report: (report["longest_live"] or {}).get("minutes", 0),
    "room": lambda report: report["totals"]["room"],
    "replies": lambda report: report["totals"]["replies"],
    "live_minutes_daily": lambda report: _per_presence_day(report, "live_minutes"),
    "room_daily": lambda report: _per_presence_day(report, "room"),
    "replies_daily": lambda report: _per_presence_day(report, "replies"),
}
# Some new members' rooms are missing from the archive; a zero there is not a real zero.
ROOM_PERCENTILE_METRICS = {"room", "replies", "room_daily", "replies_daily"}
# Listed as in the group but not active in it, so she is left out of everyone's comparisons.
PERCENTILE_EXCLUDED_NAMES = {"武博涵"}


def add_percentiles(reports: list[dict]) -> None:
    """"超过了X%的成员": the share of the other members (all of them, then the
    same team) whose value is strictly lower."""
    def beaten(value: float, others: list[float]) -> int | None:
        return int(100 * sum(other < value for other in others) / len(others)) if others else None

    def comparable(other: dict, metric: str) -> bool:
        return metric not in ROOM_PERCENTILE_METRICS or other["totals"]["room"] > 0

    for report in reports:
        everyone = [other for other in reports
                    if other is not report and other["member_name"] not in PERCENTILE_EXCLUDED_NAMES]
        team = [other for other in everyone
                if (other["group_name"], other["team_name"]) == (report["group_name"], report["team_name"])]
        report["percentiles"] = {
            metric: {
                "all": beaten(value(report), [value(other) for other in everyone if comparable(other, metric)]),
                "team": beaten(value(report), [value(other) for other in team if comparable(other, metric)]),
                "team_size": len(team) + 1,
            }
            for metric, value in PERCENTILE_METRICS.items()
        }


def add_mood_scores(reports: list[dict]) -> None:
    """Mood score: the share of every labeled member's months (this year and last) with a
    lower average session rating. The averages themselves sit close together, so a score
    read straight off them would barely differ from month to month. good_beats ranks each
    month's share of positive sessions the same way."""
    periods = [period for report in reports if report.get("moods")
               for period in (report["moods"], report["last_year"]["moods"])]
    month_means = [month["mean"] for period in periods for month in period["monthly"] if month["mean"] is not None]
    year_means = [period["mean"] for period in periods if period["mean"] is not None]
    good_shares = [month["good_share"] for period in periods for month in period["monthly"]
                   if month["good_share"] is not None]

    def score(value: float | None, population: list[float]) -> int | None:
        if value is None or len(population) < 2:
            return None
        return round(100 * sum(other < value for other in population) / (len(population) - 1))

    for period in periods:
        period["score"] = score(period.pop("mean"), year_means)
        for month in period["monthly"]:
            month["score"] = score(month.pop("mean"), month_means)
            month["good_beats"] = score(month["good_share"], good_shares)


def add_intimacy(reports: list[dict]) -> None:
    """Rank each member's partners by the share of the partner's visits (to and from every
    member) that involve her, so a member who visits everyone does not top every list."""
    by_id = {report["member_pocket_id"]: report for report in reports}
    totals = {member_id: sum(report["mutual"].values()) for member_id, report in by_id.items()}
    for report in reports:
        rows = [
            {"member_pocket_id": other_id, "name": by_id[other_id]["member_name"],
             "group_name": by_id[other_id]["group_name"], "team_name": by_id[other_id]["team_name"],
             "count": count, "share": round(100 * count / totals[other_id], 1)}
            for other_id, count in report["mutual"].items()
            if other_id in by_id and other_id != report["member_pocket_id"] and count >= INTIMACY_MIN_INTERACTIONS
        ]
        report["intimacy"] = sorted(rows, key=lambda row: (-row["share"], -row["count"], row["name"]))[:PARTNER_TOP_N]
        # The same share for a whole team: of its members' visits, how many involve her.
        team_counts: Counter = Counter()
        team_totals: Counter = Counter()
        for other_id, other in by_id.items():
            if other_id != report["member_pocket_id"]:
                team = (other["group_name"], other["team_name"])
                team_counts[team] += report["mutual"].get(other_id, 0)
                team_totals[team] += totals[other_id]
        team_rows = [
            {"group_name": group_name, "team_name": team_name, "count": count,
             "share": round(100 * count / team_totals[group_name, team_name], 1),
             "own": (group_name, team_name) == (report["group_name"], report["team_name"])}
            for (group_name, team_name), count in team_counts.items() if count >= INTIMACY_MIN_INTERACTIONS
        ]
        report["team_intimacy"] = sorted(
            team_rows, key=lambda row: (-row["share"], -row["count"], row["group_name"], row["team_name"]))
    for report in reports:
        del report["mutual"]


def add_mood_percentiles(reports: list[dict]) -> None:
    """"超过了X%的成员" for each topic's and each emotion's share, among the members whose
    rooms have mood labels."""
    labeled = [report for report in reports if report.get("moods")]

    def share(report: dict, kind: str, name: str) -> float:
        return next((item["share"] for item in report["moods"][kind] if item["name"] == name), 0.0)

    for report in labeled:
        others = [other for other in labeled if other is not report]
        report["moods"]["members_compared"] = len(labeled)
        for kind in ("topics", "emotions"):
            for item in report["moods"][kind]:
                item["beats"] = (
                    int(100 * sum(share(other, kind, item["name"]) < item["share"] for other in others) / len(others))
                    if others else None)


def recent_months_start(today: date, months: int) -> date:
    """The first day of the month `months - 1` months before today's month."""
    month_index = today.year * 12 + today.month - 1 - (months - 1)
    return date(month_index // 12, month_index % 12 + 1, 1)


async def scan_member_messages(
    database: Database, msg48: Msg48Client, member: ReportMember, refresh: bool,
    recent_months: int | None = None,
) -> None:
    """Historical nicknames and the member's own archived room messages. With recent_months,
    a refresh re-downloads only those last months and keeps the older rows already stored."""
    member_id = member.pocket_id
    if refresh or load_archive(database, member_id, "nicknames") is None:
        nicknames = await msg48.user_nicknames(member_id)
        store_archive(database, member_id, "nicknames",
                      [[item.nickname, item.first_used_ms] for item in nicknames])

    stored = load_archive(database, member_id, "messages")
    if refresh or stored is None:
        rows = []
        truncated_months = []
        today = datetime.now(CHINA).date()
        since = ARCHIVE_START
        if stored is not None:
            # Keep every stored row, including ones the archive has since deleted; new
            # downloads are only added. Re-downloaded rows are dropped as duplicates below.
            rows = list(stored["rows"])
            truncated_months = list(stored["truncated_months"])
            if recent_months:
                since = recent_months_start(today, recent_months)
        for start_date, end_date in month_windows(since, today):
            messages, truncated = await msg48.user_messages(member_id, start_date, end_date)
            if truncated and start_date[:7] not in truncated_months:
                truncated_months.append(start_date[:7])
            rows.extend(
                [message.timestamp_ms, message.room_info.owner_name, message.nickname,
                 message.msg_type, message.content]
                for message in messages
            )
            await asyncio.sleep(1)
        rows = [list(row) for row in dict.fromkeys(tuple(row) for row in rows)]
        rows.sort(key=lambda row: row[0])
        store_archive(database, member_id, "messages",
                      {"rows": rows, "truncated_months": truncated_months})


async def scan_member(
    database: Database,
    repository: AnnualReportRepository,
    pocket48: Pocket48Client,
    member: ReportMember,
    refresh: bool,
) -> None:
    member_id = member.pocket_id
    lives = load_archive(database, member_id, "lives")
    if refresh or lives is None:
        entries = await pocket48.list_member_replays(
            int(member_id), scope_start_ms("2025-2026")
        )
        lives = [[entry.live_id, entry.started_at_ms, entry.title,
                  duration_seconds(entry.duration), entry.live_type] for entry in entries]
        store_archive(database, member_id, "lives", lives)

    with database.connect() as connection:
        cached = {
            row["live_id"] for row in connection.execute(
                "SELECT live_id FROM annual_report_live_cache WHERE member_pocket_id = ?",
                (member_id,),
            )
        }
    missing = [(live_id, started_at_ms) for live_id, started_at_ms, *_ in lives if live_id not in cached]
    semaphore = asyncio.Semaphore(SCAN_DANMAKU_CONCURRENCY)
    failed_lives: list[tuple[str, int]] = []

    async def fetch(live_id: str, started_at_ms: int) -> None:
        async with semaphore:
            try:
                metadata = await pocket48.resolve_replay_danmaku(live_id)
                lines = None
                if metadata.danmaku_url:
                    text = await pocket48.fetch_danmaku(metadata.danmaku_url)
                    lines = parse_lrc_lines(text, parse_lrc_timestamp)
                await asyncio.to_thread(
                    repository.store_replay, member_id, live_id, started_at_ms, metadata.title, lines
                )
            except AppError as exc:
                if exc.code != "replay_not_ready":
                    failed_lives.append((live_id, started_at_ms))
            await asyncio.sleep(0.2)

    await asyncio.gather(*(fetch(live_id, started_at_ms) for live_id, started_at_ms in missing))
    first_failures = len(failed_lives)
    if failed_lives:
        # Failures are almost always brief throttling, so one calmer retry
        # saves a whole extra scan pass.
        await asyncio.sleep(30)
        retry, failed_lives[:] = list(failed_lives), []
        await asyncio.gather(*(fetch(live_id, started_at_ms) for live_id, started_at_ms in retry))
    print(f"  {member.name}: {len(lives)} lives, {len(missing) - len(failed_lives)} newly read, "
          f"{len(failed_lives)} failed ({first_failures} before retry)", flush=True)


async def fetch_room_window(
    msg48: Msg48Client, server_id: int, start: date, end: date,
    rows: list, truncated_days: list[str],
) -> None:
    """The archive returns at most 10,000 rows per query, so a busy window is
    halved until each piece fits. A one-row probe reads the (capped) total
    first, so nothing is downloaded only to be thrown away."""
    _, total = await msg48.room_messages(server_id, start.isoformat(), end.isoformat(), 1)
    await asyncio.sleep(0.5)
    if total == 0:
        return
    if total >= SEARCH_LIMIT and start < end:
        middle = date.fromordinal((start.toordinal() + end.toordinal()) // 2)
        await fetch_room_window(msg48, server_id, start, middle, rows, truncated_days)
        await fetch_room_window(msg48, server_id, date.fromordinal(middle.toordinal() + 1), end, rows, truncated_days)
        return
    messages, _ = await msg48.room_messages(server_id, start.isoformat(), end.isoformat(), SEARCH_LIMIT)
    if len(messages) >= SEARCH_LIMIT:
        truncated_days.append(start.isoformat())
    rows.extend(messages)
    await asyncio.sleep(1)


async def scan_member_room(
    settings: Settings, database: Database, msg48: Msg48Client, oss: OSSStore,
    member: ReportMember, server_id: int, member_ids: set[str], since: date | None = None,
) -> None:
    """Every fan text in the member's room. Raw rows go to private OSS one
    month at a time (the local disk is small); only per-fan counts stay here.
    With `since`, only months from then on are re-downloaded; earlier months are kept.
    A re-downloaded month never lowers a stored count, so messages the archive deleted
    later still count, and its raw rows go to a new OSS object beside the earlier one."""
    stored = load_archive(database, member.pocket_id, "room_fans")
    fans: dict[str, dict[str, list]] = stored["fans_by_month"] if stored else {}
    gifts: dict[str, dict[str, list]] = stored["gifts_by_month"] if stored else {}
    truncated_days: list[str] = list(stored["truncated_days"]) if stored else []
    prefix = settings.aliyun_oss_prefix.strip("/")
    downloaded_on = datetime.now(CHINA).date().isoformat()
    for start_date, end_date in month_windows(since if stored and since else ARCHIVE_START, datetime.now(CHINA).date()):
        month_fans: dict[str, list] = {}
        month_gifts: dict[str, list] = {}
        messages: list = []
        month_truncated: list[str] = []
        await fetch_room_window(msg48, server_id, date.fromisoformat(start_date),
                                date.fromisoformat(end_date), messages, month_truncated)
        truncated_days.extend(day for day in month_truncated if day not in truncated_days)
        if not messages:
            continue
        path = settings.data_dir / "tmp" / f"room-{member.pocket_id}-{start_date[:7]}.json.gz"
        path.write_bytes(gzip.compress(json.dumps(
            [[message.timestamp_ms, message.user_id, message.nickname, message.msg_type, message.content]
             for message in messages], ensure_ascii=False).encode()))
        try:
            object_name = f"{start_date[:7]}.json.gz" if not stored else f"{start_date[:7]}-{downloaded_on}.json.gz"
            await oss.upload(path, f"{prefix}/member-archive/rooms/{member.pocket_id}/{object_name}")
        finally:
            path.unlink(missing_ok=True)
        for message in messages:
            if message.user_id in member_ids:
                continue
            if message.msg_type == "GIFT_TEXT":
                gift = room_gift(RoomMessage(message.timestamp_ms, "", message.nickname, message.msg_type,
                                             message.content))
                if gift:
                    entry = month_gifts.setdefault(message.user_id, [message.nickname, {}])
                    entry[0] = message.nickname or entry[0]
                    entry[1][gift[0]] = entry[1].get(gift[0], 0) + gift[1]
                continue
            entry = month_fans.setdefault(message.user_id, [message.nickname, 0])
            entry[0] = message.nickname or entry[0]
            entry[1] += 1
        month = start_date[:7]
        for user_id, (nickname, count) in month_fans.items():
            entry = fans.setdefault(month, {}).setdefault(user_id, [nickname, 0])
            entry[0], entry[1] = nickname or entry[0], max(entry[1], count)
        for user_id, (nickname, gift_counts) in month_gifts.items():
            entry = gifts.setdefault(month, {}).setdefault(user_id, [nickname, {}])
            entry[0] = nickname or entry[0]
            for item_name, count in gift_counts.items():
                entry[1][item_name] = max(entry[1].get(item_name, 0), count)
    store_archive(database, member.pocket_id, "room_fans",
                  {"fans_by_month": fans, "gifts_by_month": gifts, "truncated_days": truncated_days})
    total = sum(entry[1] for month in fans.values() for entry in month.values())
    print(f"  {member.name}: {total} fan messages, {len(truncated_days)} truncated days", flush=True)


async def scan_rooms(settings: Settings, member_ids: list[str], refresh: bool, reverse: bool,
                     recent_months: int | None = None) -> None:
    database = archive_database(settings)
    repository = AnnualReportRepository(database, settings)
    msg48 = Msg48Client(settings)
    oss = OSSStore(settings)
    try:
        members = repository.list_members()
        all_member_ids = {member.pocket_id for member in members}
        rooms = await msg48.rooms()
        targets = [member for member in members if member.in_group]
        if member_ids:
            targets = [member for member in targets if member.pocket_id in member_ids]
        if reverse:
            targets.reverse()
        consecutive_failures = 0
        for index, member in enumerate(targets, start=1):
            if not refresh and load_archive(database, member.pocket_id, "room_fans") is not None:
                continue
            candidates = [room for room in rooms if room.get("ownerName") == member.name]
            room = next((room for room in candidates if room.get("groupName") == member.group_name),
                        candidates[0] if candidates else None)
            print(f"[{index}/{len(targets)}] {member.group_name} {member.name}", flush=True)
            if room is None:
                print("  no archived room", flush=True)
                continue
            try:
                since = recent_months_start(datetime.now(CHINA).date(), recent_months) if recent_months else None
                await scan_member_room(settings, database, msg48, oss, member, int(room["serverId"]), all_member_ids,
                                       since)
                consecutive_failures = 0
            except AppError as exc:
                consecutive_failures += 1
                print(f"  {member.name} failed: {exc.code}, will retry on the next run", flush=True)
                # Back off so a struggling archive is not hit again right away.
                await asyncio.sleep(min(900, 60 * consecutive_failures))
    finally:
        await msg48.close()


FAN_HISTORY_KEY = "fan:{}"


def main_fan_accounts(archive: Database, member_id: str, top: int) -> set[str]:
    """The accounts a member's fan rankings can come from: her top room posters, room gift
    senders and contribution-board senders."""
    room = load_archive(archive, member_id, "room_fans") or {}
    messages, gifts, boards = Counter(), Counter(), Counter()
    for fans in (room.get("fans_by_month") or {}).values():
        for account_id, (_, count) in fans.items():
            messages[account_id] += count
    for fans in (room.get("gifts_by_month") or {}).values():
        for account_id, (_, sent) in fans.items():
            gifts[account_id] += sum(sent.values())
    for rows in (load_archive(archive, member_id, "live_ranks") or {}).values():
        for account_id, _, money in rows:
            boards[account_id] += money
    return {account_id for counter in (messages, gifts, boards) for account_id, _ in counter.most_common(top)}


async def scan_fan_nicknames(settings: Settings, top: int) -> None:
    """Every nickname each member's main fans have used, from the archive. A fan who renamed
    to something entirely different and only ever showed that name in danmaku can then still
    be merged into her account."""
    database = archive_database(settings)
    repository = AnnualReportRepository(database, settings)
    msg48 = Msg48Client(settings)
    semaphore = asyncio.Semaphore(3)
    try:
        accounts = set()
        for member in repository.list_members():
            if member.in_group and load_archive(database, member.pocket_id, "lives") is not None:
                accounts |= main_fan_accounts(database, member.pocket_id, top)
        # Fans with two or more 推 can have 搭子, and their histories tell apart one owner's accounts.
        with Database(settings.database_path).connect() as connection:
            accounts |= {account_id for (account_id,) in connection.execute(
                "SELECT DISTINCT account_id FROM fan_super_buddies "
                "WHERE json_array_length(json_extract(result_json, '$.oshi')) >= 2")}
        pending = sorted(account_id for account_id in accounts
                         if load_archive(database, FAN_HISTORY_KEY.format(account_id), "fan_nicknames") is None)
        print(f"{len(accounts)} fan accounts, {len(pending)} still to look up", flush=True)
        done = failed = 0

        async def look_up(account_id: str) -> None:
            nonlocal done, failed
            async with semaphore:
                for attempt in range(3):
                    try:
                        nicknames = await msg48.user_nicknames(account_id)
                        store_archive(database, FAN_HISTORY_KEY.format(account_id), "fan_nicknames",
                                      [[item.nickname, item.first_used_ms] for item in nicknames])
                        done += 1
                        break
                    except AppError:
                        await asyncio.sleep(10 * (attempt + 1))
                else:
                    failed += 1
                await asyncio.sleep(0.3)
                if (done + failed) % 500 == 0:
                    print(f"  {done + failed}/{len(pending)} looked up, {failed} failed", flush=True)

        await asyncio.gather(*(look_up(account_id) for account_id in pending))
        print(f"done: {done} looked up, {failed} failed (rerun to retry)", flush=True)
    finally:
        await msg48.close()


async def scan_ranks(settings: Settings, member_ids: list[str], reverse: bool) -> None:
    """Each live's contribution board, the only public record of 鸡腿 before
    the replay danmaku started listing gifts in May 2026."""
    database = archive_database(settings)
    repository = AnnualReportRepository(database, settings)
    pocket48 = Pocket48Client(settings)
    semaphore = asyncio.Semaphore(2)
    try:
        targets = [member for member in repository.list_members() if member.in_group]
        if member_ids:
            targets = [member for member in targets if member.pocket_id in member_ids]
        if reverse:
            targets.reverse()
        for index, member in enumerate(targets, start=1):
            lives = load_archive(database, member.pocket_id, "lives")
            if lives is None:
                continue
            ranks = load_archive(database, member.pocket_id, "live_ranks") or {}
            missing = [live[0] for live in lives if live[0] not in ranks]
            failed = 0

            async def fetch(live_id: str) -> None:
                nonlocal failed
                async with semaphore:
                    try:
                        ranks[live_id] = [list(row) for row in await pocket48.live_rank(live_id)]
                    except AppError:
                        failed += 1
                    await asyncio.sleep(0.2)

            await asyncio.gather(*(fetch(live_id) for live_id in missing))
            store_archive(database, member.pocket_id, "live_ranks", ranks)
            print(f"[{index}/{len(targets)}] {member.name}: {len(missing) - failed} boards read, {failed} failed",
                  flush=True)
    finally:
        await pocket48.close()


async def scan(settings: Settings, member_ids: list[str], refresh: bool, reverse: bool,
               recent_months: int | None = None) -> None:
    database = archive_database(settings)
    repository = AnnualReportRepository(database, settings)
    pocket48 = Pocket48Client(settings)
    msg48 = Msg48Client(settings)
    try:
        try:
            members = [ReportMember.from_index(entry) for entry in await msg48.member_index()]
        except AppError:
            members = load_member_snapshot()
        repository.replace_member_index(members)
        targets = [member for member in members if member.in_group]
        if member_ids:
            targets = [member for member in targets if member.pocket_id in member_ids]
        if reverse:
            targets.reverse()
        consecutive_failures = 0
        for index, member in enumerate(targets, start=1):
            print(f"[{index}/{len(targets)}] {member.group_name} {member.name}", flush=True)
            # Lives and danmaku (Pocket48) and room messages (msg48) fail
            # independently, so a msg48 hiccup never skips the danmaku.
            failed = False
            for label, step in (("danmaku", scan_member(database, repository, pocket48, member, refresh)),
                                ("messages", scan_member_messages(database, msg48, member, refresh, recent_months))):
                try:
                    await step
                except AppError as exc:
                    failed = True
                    print(f"  {member.name} {label} failed: {exc.code}, will retry on the next run", flush=True)
            consecutive_failures = consecutive_failures + 1 if failed else 0
            if failed:
                await asyncio.sleep(min(900, 60 * consecutive_failures))
    finally:
        await pocket48.close()
        await msg48.close()


# Nicknames members use for each other that no member index or glossary lists, from the site owner.
EXTRA_MEMBER_ALIASES = {"禹佳蔚": ["🐟", "价位"], "王睿琦": ["王子"]}
# A guessed nickname used by more than this share of members (天天, 多多, 美美) is an everyday word.
COMMON_NICKNAME_SHARE = 1 / 3
# Index nicknames that mean someone else in members' messages, from the site owner: 杨晔's 王子 is 王睿琦.
WRONG_MEMBER_ALIASES = {"黄紫怡": ["王子"]}


def glossary_member_aliases(connection) -> dict[str, list[str]]:
    aliases: dict[str, list[str]] = defaultdict(list)
    for canonical_name, alias in connection.execute(
        "SELECT c.canonical_name, a.alias FROM glossary_aliases a JOIN member_catalog c ON c.member_id = a.member_id "
        "WHERE a.active = 1"
    ):
        aliases[canonical_name].append(alias)
    return aliases


def member_nicknames(member: ReportMember, glossary_aliases: dict[str, list[str]]) -> tuple[set[str], set[str]]:
    """A member's nicknames as (curated, guessed). Curated ones come from the glossary and
    EXTRA_MEMBER_ALIASES. Guessed ones are pinyin initials of three letters or more (yjw) and the
    member index's nicknames that share a character with her name (大渝 for 杨心渝); other index
    nicknames are often everyday words (姐姐, 王子, 社长) that matched far too many messages."""
    wrong = set(WRONG_MEMBER_ALIASES.get(member.name, []))
    curated = {*EXTRA_MEMBER_ALIASES.get(member.name, []), *glossary_aliases.get(member.name, [])} - wrong
    guessed = {alias for alias in re.split(r"[、,，/\s]+", member.aliases)
               if len(alias) >= 2 and set(alias) & set(member.name)}
    initials = "".join(re.findall(r"[A-Z]", member.pinyin)).lower()
    if len(initials) >= 3:
        guessed.add(initials)
    return curated, guessed - wrong - curated - {member.name}


def member_mention_names(member: ReportMember, glossary_aliases: dict[str, list[str]]) -> list[str]:
    curated, guessed = member_nicknames(member, glossary_aliases)
    return sorted(name for name in {member.name, *curated, *guessed} if name)


def mention_pattern(names) -> re.Pattern:
    """Any of the names, longest first; Latin ones (yjw, Javy) only as whole words, not inside a URL or word."""
    pieces = []
    for name in sorted(names, key=len, reverse=True):
        piece = re.escape(name)
        if re.fullmatch(r"[A-Za-z0-9]+", name):
            piece = rf"(?<![A-Za-z0-9]){piece}(?![A-Za-z0-9])"
        pieces.append(piece)
    return re.compile("|".join(pieces), re.IGNORECASE)


def _room_messages(rows: list[list]) -> list[RoomMessage]:
    return [RoomMessage(timestamp_ms, owner, nickname, msg_type, content)
            for timestamp_ms, owner, nickname, msg_type, content in rows]


def own_room_messages(member_name: str, messages: list[RoomMessage], member_names: set[str]) -> list[RoomMessage]:
    """msg48 names some members' rooms 未知房间 or a nickname instead of the member, so the room
    she posts in most counts as her own unless it carries another member's name."""
    if not messages:
        return messages
    busiest_room = Counter(message.room_owner for message in messages).most_common(1)[0][0]
    if busiest_room == member_name or busiest_room in member_names:
        return messages
    return [RoomMessage(message.timestamp_ms, member_name, message.nickname, message.msg_type, message.content)
            if message.room_owner == busiest_room else message for message in messages]


async def _gift_table(msg48: Msg48Client) -> dict:
    try:
        return await msg48.gift_price_table()
    except AppError:
        snapshot = json.loads(GIFT_PRICE_SNAPSHOT_PATH.read_text(encoding="utf-8"))
        return {"prices": snapshot["prices"], "scores": snapshot["scores"]}


def summarized_live_topics(database: Database) -> dict[str, list[str]]:
    """Topic names from replays this site already transcribed and summarized."""
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT live_id, summary_json FROM jobs WHERE status = 'completed' AND summary_json IS NOT NULL"
        ).fetchall()
    topics = {}
    for row in rows:
        try:
            names = [topic["name"] for topic in json.loads(row["summary_json"]).get("topics") or []]
        except (ValueError, KeyError, TypeError):
            continue
        topics[row["live_id"]] = [name for name in names if isinstance(name, str)][:3]
    return topics


async def generate(settings: Settings, member_ids: list[str]) -> None:
    archive = archive_database(settings)
    repository = AnnualReportRepository(archive, settings)
    members = [member for member in repository.list_members() if member.in_group]
    scanned = [member for member in members if load_archive(archive, member.pocket_id, "lives") is not None]
    by_id = {member.pocket_id: member for member in scanned}
    by_name: dict[str, list[str]] = defaultdict(list)
    for member in scanned:
        by_name[member.name].append(member.pocket_id)
    # Two members sharing a name would make room owners ambiguous, so skip them.
    owner_ids = {name: ids[0] for name, ids in by_name.items() if len(ids) == 1}
    # Mentions count nicknames too (禹佳蔚 is also 小鱼, 🐟, 价位); a nickname two members share counts for neither.
    with Database(settings.database_path).connect() as connection:
        glossary_aliases = glossary_member_aliases(connection)
    claimed_by: dict[str, set[str]] = defaultdict(set)
    alias_kind: dict[str, str] = {}
    for member in scanned:
        if member.name in owner_ids:
            curated, guessed = member_nicknames(member, glossary_aliases)
            for kind, aliases in (("name", {member.name}), ("curated", curated), ("guessed", guessed)):
                for alias in aliases:
                    claimed_by[alias.casefold()].add(member.pocket_id)
                    alias_kind[alias.casefold()] = kind
    mention_ids = {alias: next(iter(ids)) for alias, ids in claimed_by.items() if len(ids) == 1}
    # A nickname two members share (wrq: 王睿琦 and 温若其) is decided by context after both passes.
    shared_owners = {alias: ids for alias, ids in claimed_by.items() if len(ids) > 1}
    name_pattern = mention_pattern(claimed_by)
    # Mentions wait until both passes are done: a nickname mention only counts between two members
    # who also visit each other's room or live, since a nickname alone (天天, 冰冰, 🐟) is often just a word.
    pending_mentions: Counter = Counter()
    pending_shared: Counter = Counter()
    alias_speakers: dict[str, set[str]] = defaultdict(set)
    print(f"{len(scanned)}/{len(members)} in-group members scanned", flush=True)

    # Pass 1: room messages give nickname windows, room visits, mentions and
    # the other members' texts that catchphrases are compared against.
    interactions: dict[str, dict[str, dict[str, Counter]]] = defaultdict(
        lambda: {metric: defaultdict(Counter) for metric in
                 ("room_to", "room_from", "danmaku_to", "danmaku_from", "mention")})
    alias_index: dict[str, list[tuple[str, AliasWindow]]] = defaultdict(list)
    background: list[tuple[str, str]] = []
    for member in scanned:
        nicknames = load_archive(archive, member.pocket_id, "nicknames") or []
        messages = own_room_messages(
            member.name, _room_messages((load_archive(archive, member.pocket_id, "messages") or {"rows": []})["rows"]),
            set(by_name))
        for window in build_alias_windows([tuple(item) for item in nicknames], messages, []):
            alias_index[window.key].append((member.pocket_id, window))
        own_texts = []
        for message in messages:
            day = china_time(message.timestamp_ms).date().isoformat()
            host_id = owner_ids.get(message.room_owner)
            if host_id and host_id != member.pocket_id:
                interactions[member.pocket_id]["room_to"][host_id][day] += 1
                interactions[host_id]["room_from"][member.pocket_id][day] += 1
            text = room_message_text(message)
            if not text:
                continue
            if host_id == member.pocket_id:
                own_texts.append(text)
            # One mention per member per message, by her strongest form: full name over nickname.
            strongest: dict[str, str] = {}
            shared_keys = set()
            for alias in name_pattern.findall(text):
                key = alias.casefold()
                alias_speakers[key].add(member.pocket_id)
                if key in shared_owners:
                    shared_keys.add(key)
                    continue
                mentioned_id = mention_ids[key]
                if mentioned_id != member.pocket_id and strongest.get(mentioned_id) != "name":
                    strongest[mentioned_id] = key if alias_kind[key] != "name" else "name"
            for mentioned_id, key in strongest.items():
                pending_mentions[(member.pocket_id, mentioned_id, key, day)] += 1
            for key in shared_keys:
                if not shared_owners[key] & strongest.keys():
                    pending_shared[(member.pocket_id, key, day)] += 1
        stride = max(1, len(own_texts) // BACKGROUND_TEXTS_PER_MEMBER)
        background.extend((member.pocket_id, text) for text in own_texts[::stride])

    # Pass 2: every live's danmaku, one live at a time.
    aggregates: dict[str, dict[str, dict]] = {}
    for index, member in enumerate(scanned, start=1):
        member_aggregates = {}
        with archive.connect() as connection:
            cursor = connection.execute(
                "SELECT live_id, started_at_ms, lines_blob FROM annual_report_live_cache "
                "WHERE member_pocket_id = ? AND status = 'read'",
                (member.pocket_id,),
            )
            for row in cursor:
                lines = json.loads(zlib.decompress(row["lines_blob"]))
                member_aggregates[row["live_id"]] = live_aggregate(lines)
                for (visitor_id, day), count in member_danmaku_visits(
                    lines, row["started_at_ms"], alias_index, member.pocket_id
                ).items():
                    interactions[visitor_id]["danmaku_to"][member.pocket_id][day] += count
                    interactions[member.pocket_id]["danmaku_from"][visitor_id][day] += count
        aggregates[member.pocket_id] = member_aggregates
        if index % 20 == 0:
            print(f"  danmaku read for {index}/{len(scanned)}", flush=True)

    # Guessed nicknames that most members use anyway are everyday words, not names.
    common_words = {key for key, speakers in alias_speakers.items()
                    if alias_kind[key] == "guessed" and len(speakers) > len(scanned) * COMMON_NICKNAME_SHARE}

    def visit_each_other(first_id: str, second_id: str) -> bool:
        return any(interactions[first_id][metric].get(second_id) for metric in ("room_to", "room_from", "danmaku_to", "danmaku_from"))

    for (speaker_id, mentioned_id, key, day), count in pending_mentions.items():
        if key == "name" or (key not in common_words and visit_each_other(speaker_id, mentioned_id)):
            interactions[speaker_id]["mention"][mentioned_id][day] += count
    # A shared nickname counts only if the speaker visits exactly one of the members it could mean;
    # otherwise who she meant is unsure and it isn't counted.
    for (speaker_id, key, day), count in pending_shared.items():
        if key in common_words:
            continue
        visited = [owner for owner in shared_owners[key] if owner != speaker_id and visit_each_other(speaker_id, owner)]
        if len(visited) == 1:
            interactions[speaker_id]["mention"][visited[0]][day] += count

    # Pass 3: build every report (percentiles compare all members), then
    # store the requested ones.
    msg48 = Msg48Client(settings)
    main_database = Database(settings.database_path)
    main_database.initialize()
    try:
        gift_table = await _gift_table(msg48)
        live_topics = summarized_live_topics(main_database)
        with archive.connect() as connection:
            fan_nickname_history = {
                key.removeprefix(FAN_HISTORY_KEY.format("")): json.loads(zlib.decompress(blob))
                for key, blob in connection.execute(
                    "SELECT member_pocket_id, payload_blob FROM member_archive WHERE kind = 'fan_nicknames'")
            }
        reports = []
        fan_accounts: dict[str, dict[str, str]] = {}
        activity_by_member: dict[str, dict[str, dict[int, list[int]]]] = {}
        points_by_member: dict[str, dict[str, dict[int, float]]] = {}
        account_names: dict[str, str] = {}
        account_name_activity: dict[str, int] = {}
        for member in scanned:
            archived = load_archive(archive, member.pocket_id, "messages") or {"rows": [], "truncated_months": []}
            room_fans = load_archive(archive, member.pocket_id, "room_fans")
            lives = load_archive(archive, member.pocket_id, "lives") or []
            live_ranks = load_archive(archive, member.pocket_id, "live_ranks") or {}
            fan_accounts[member.pocket_id], newest_name = danmaku_accounts(
                lives, aggregates[member.pocket_id], (room_fans or {}).get("fans_by_month") or {},
                (room_fans or {}).get("gifts_by_month") or {}, live_ranks, fan_nickname_history)
            activity = fan_activity(lives, aggregates[member.pocket_id], fan_accounts[member.pocket_id],
                                    (room_fans or {}).get("fans_by_month") or {})
            activity_by_member[member.pocket_id] = activity
            points_by_member[member.pocket_id] = fan_points(
                lives, aggregates[member.pocket_id], fan_accounts[member.pocket_id],
                (room_fans or {}).get("gifts_by_month") or {}, gift_table.get("scores") or {})
            # A fan is named by her newest nickname as seen by the member she is most active with.
            for account_id, by_year in activity.items():
                total = sum(sum(counts) for counts in by_year.values())
                if account_id in newest_name and total > account_name_activity.get(account_id, -1):
                    account_names[account_id] = newest_name[account_id]
                    account_name_activity[account_id] = total
            result = build_member_report(
                member=member, data_end=china_today(),
                lives=lives,
                live_aggregates=aggregates[member.pocket_id],
                messages=own_room_messages(member.name, _room_messages(archived["rows"]), set(by_name)),
                room_fans_by_month=(room_fans or {}).get("fans_by_month") or {},
                room_gifts_by_month=(room_fans or {}).get("gifts_by_month") or {},
                live_ranks=live_ranks,
                interactions=interactions[member.pocket_id], partner_names=by_id,
                background_texts=[text for owner_id, text in background if owner_id != member.pocket_id],
                gift_table=gift_table, live_topics=live_topics,
                moods=load_archive(archive, member.pocket_id, "moods"),
                topic_summaries=load_archive(archive, member.pocket_id, "topic_summaries"),
                emotion_summaries=load_archive(archive, member.pocket_id, "emotion_summaries"),
                monthly_events=load_archive(archive, member.pocket_id, "monthly_events"),
                catchphrase_candidates=load_archive(archive, member.pocket_id, "catchphrase_candidates"),
                fan_nickname_history=fan_nickname_history,
            )
            result["member_pocket_id"] = member.pocket_id
            # One-sentence relationship stories with her partners, from scripts/member_pair_stories.py.
            result["pair_stories"] = load_archive(archive, member.pocket_id, "pair_stories") or {}
            # The 生活篇: a few small stories from her year off stage, from scripts/member_life_stories.py.
            result["life_stories"] = load_archive(archive, member.pocket_id, "life_stories") or []
            result["notes"] = {
                "truncated_months": archived["truncated_months"],
                "room_fans_scanned": room_fans is not None,
                "room_truncated_days": len((room_fans or {}).get("truncated_days") or []),
                "members_scanned": len(scanned),
                "members_total": len(members),
            }
            reports.append(result)
        member_names = {member.pocket_id: member.name for member in scanned}
        same_owner = same_owner_accounts(fan_nickname_history)
        with main_database.connect() as connection:
            connection.execute("DELETE FROM fan_super_buddies")
            for scope, years in SCOPES.items():
                connection.executemany(
                    "INSERT INTO fan_super_buddies (account_id, scope, result_json) VALUES (?, ?, ?)",
                    [(account_id, scope, json.dumps(result, ensure_ascii=False)) for account_id, result
                     in super_buddies(activity_by_member, member_names, account_names, years, same_owner).items()],
                )
        activity_overlap = fan_overlap({account_id: set(oshi) for account_id, oshi
                                        in activity_oshi(activity_by_member, (REPORT_YEAR,))[0].items()},
                                       member_names, same_owner)
        points_overlap = fan_overlap(points_oshi(points_by_member, (REPORT_YEAR,)), member_names, same_owner)
        for result in reports:
            result["fan_overlap"] = {"activity": activity_overlap.get(result["member_pocket_id"]),
                                     "points": points_overlap.get(result["member_pocket_id"])}
        add_percentiles(reports)
        add_mood_percentiles(reports)
        add_mood_scores(reports)
        add_intimacy(reports)
        if reports:
            rankings = {
                "generated_at": _now(), "year": REPORT_YEAR, "data_end": reports[0]["data_end"],
                "members_scanned": len(scanned), "members_total": len(members),
                "boards": interaction_rankings(interactions, by_id, date(REPORT_YEAR, 1, 1),
                                               date.fromisoformat(reports[0]["data_end"])),
            }
            with main_database.connect() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO interaction_rankings (id, result_json, generated_at) VALUES (1, ?, ?)",
                    (json.dumps(rankings, ensure_ascii=False), rankings["generated_at"]),
                )
        for result in reports:
            member = by_id[result["member_pocket_id"]]
            if member_ids and member.pocket_id not in member_ids:
                continue
            try:
                result["member_avatar"] = shrink_avatar(await msg48.fetch_avatar(member.avatar)) if member.avatar else None
            except (AppError, ValueError, OSError, httpx.HTTPError):
                # One slow image host must not stop the run or blank an avatar: keep the stored one.
                with main_database.connect() as connection:
                    stored = connection.execute(
                        "SELECT json_extract(result_json, '$.member_avatar') AS avatar FROM member_reports "
                        "WHERE member_pocket_id = ?", (member.pocket_id,)).fetchone()
                result["member_avatar"] = stored["avatar"] if stored else None
            result["generated_at"] = _now()
            with main_database.connect() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO member_fan_accounts (member_pocket_id, accounts_blob, generated_at) VALUES (?, ?, ?)",
                    (member.pocket_id, zlib.compress(json.dumps(fan_accounts[member.pocket_id], ensure_ascii=False).encode()),
                     result["generated_at"]),
                )
                connection.execute("DELETE FROM member_reports WHERE member_pocket_id = ?", (member.pocket_id,))
                connection.execute(
                    "INSERT INTO member_reports "
                    "(member_pocket_id, scope, member_name, result_json, generated_at) VALUES (?, ?, ?, ?, ?)",
                    (member.pocket_id, str(REPORT_YEAR), member.name,
                     json.dumps(result, ensure_ascii=False), result["generated_at"]),
                )
            print(f"  report stored: {member.name}", flush=True)
    finally:
        await msg48.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Member annual reports")
    commands = parser.add_subparsers(dest="command", required=True)
    scan_parser = commands.add_parser("scan", help="download every in-group member's public data")
    scan_parser.add_argument("--member", action="append", default=[], help="pocket ID; repeatable")
    scan_parser.add_argument("--refresh", action="store_true",
                             help="re-download nicknames, messages and live lists")
    scan_parser.add_argument("--recent-months", type=int,
                             help="with --refresh, re-download only this many latest months of room messages")
    scan_parser.add_argument("--reverse", action="store_true",
                             help="start from the last member, so a second process can meet the first halfway")
    rooms_parser = commands.add_parser("scan-rooms", help="download every fan message in each member's room")
    rooms_parser.add_argument("--member", action="append", default=[], help="pocket ID; repeatable")
    rooms_parser.add_argument("--refresh", action="store_true", help="re-download rooms already scanned")
    rooms_parser.add_argument("--reverse", action="store_true", help="start from the last member")
    rooms_parser.add_argument("--recent-months", type=int,
                              help="with --refresh, re-download only this many latest months of each room")
    ranks_parser = commands.add_parser("scan-ranks", help="download each live's contribution board")
    ranks_parser.add_argument("--member", action="append", default=[], help="pocket ID; repeatable")
    ranks_parser.add_argument("--reverse", action="store_true", help="start from the last member")
    fan_nicknames_parser = commands.add_parser("scan-fan-nicknames",
                                               help="download the nickname history of each member's main fans")
    fan_nicknames_parser.add_argument("--top", type=int, default=30,
                                      help="top room posters, room gift senders and board senders per member")
    generate_parser = commands.add_parser("generate", help="build every scanned member's report")
    generate_parser.add_argument("--member", action="append", default=[],
                                 help="only store these members' reports; all members are still read")
    args = parser.parse_args()
    settings = Settings()
    if args.command == "scan":
        asyncio.run(scan(settings, args.member, args.refresh, args.reverse, args.recent_months))
    elif args.command == "scan-ranks":
        asyncio.run(scan_ranks(settings, args.member, args.reverse))
    elif args.command == "scan-fan-nicknames":
        asyncio.run(scan_fan_nicknames(settings, args.top))
    elif args.command == "scan-rooms":
        asyncio.run(scan_rooms(settings, args.member, args.refresh, args.reverse, args.recent_months))
    else:
        asyncio.run(generate(settings, args.member))


if __name__ == "__main__":
    main()
