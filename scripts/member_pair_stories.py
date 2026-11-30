"""One sentence on how two members relate, for the friend-circle panel's closest-members list.

For each member and each partner in her report's top partners, collects this year's public traces
of the two of them: messages one left in the other's room, danmaku one sent in the other's lives,
times one named the other in her own room, and fan messages in either room that name the other.
A model then sums the relationship up in one sentence. Pairs with fewer than MIN_DIRECT_LINES
direct lines get no sentence. Stories are stored in the archive as kind "pair_stories" on both
members: {other member's pocket ID: sentence}.

Needs OPENAI_API_KEY, and the ALIYUN_* settings to read the raw room archives from OSS.

Usage:
  python3 scripts/member_pair_stories.py --model gpt-6-luna                     # every pair still missing a story
  python3 scripts/member_pair_stories.py --member-name 杨晔 --model gpt-6-luna --refresh
"""

import argparse
import gzip
import json
import os
import random
import sys
import time
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx
import oss2

sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_room_emotions import chat_json  # noqa: E402

from pocket48_summarizer.annual_report import AnnualReportRepository  # noqa: E402
from pocket48_summarizer.annual_report_stats import (  # noqa: E402
    CHINA, DANMAKU_EVENT_RE, build_alias_windows, china_time, normalize_nickname, room_message_text,
)
from pocket48_summarizer.clients.oss_store import OSSStore  # noqa: E402
from pocket48_summarizer.config import Settings  # noqa: E402
from pocket48_summarizer.db import Database  # noqa: E402
from pocket48_summarizer.member_report import (  # noqa: E402
    COMMON_NICKNAME_SHARE, REPORT_YEAR, _room_messages, archive_database, glossary_member_aliases, load_archive,
    member_nicknames,
    mention_pattern, own_room_messages, store_archive,
)

MIN_DIRECT_LINES = 20
MAX_DIRECT_LINES = 80
MAX_FAN_LINES = 30
MAX_STORY_CHARS = 45
YEAR_START_MS = int(datetime(REPORT_YEAR, 1, 1, tzinfo=CHINA).timestamp() * 1000)
ROOM_CACHE = Path("data/tmp/pair-story-rooms")
# Facts the site owner has confirmed; every prompt carries them so the model doesn't guess these again.
KNOWN_FACTS = [
    "「杨耀耀」不是杨晔，不要把杨耀耀写成杨晔；「林耀耀」也不要当成成员的称呼。",
    "杨晔说的「王子」「小王子」是王睿琦，不是黄紫怡。",
    "「wrq」可能是王睿琦也可能是温若其，蒋舒婷说的 wrq 一般是温若其；拿不准时不要写。",
    "「ljy」可能是刘婧阳、李佳毅、林佳怡、林家谊中的任何一位，拿不准时不要写。",
]
# Sentences the site owner corrected by hand; they replace whatever the model writes for the pair.
STORY_OVERRIDES = {
    ("杨晔", "林佳怡"): "杨晔喊林佳怡ljy，自称让她掉小珍珠的英雄",
}

SYSTEM_PROMPT = f"""你在帮粉丝网站写女子偶像团体两位成员之间关系的一句话介绍。
输入有三部分：两人今年的公开互动原话（去对方房间留言、在对方直播间发弹幕、在自己房间提到对方），粉丝在她们房间里提到对方的留言，以及公开的基本信息和互动次数。
请读懂原话的内容，写出这对关系里最有辨识度的东西：她们怎么称呼对方、一起做过什么具体的事、反复出现的梗或话题、谁照顾谁、相处的语气。
不要写互动的渠道和频率，例如“常去房间留言”“常在直播间发弹幕”“互动频繁”“常互相打趣”，这些读者已经从次数里知道了；
也不要写“两人关系很好”这种空话。昵称、梗要保留原话里的写法，必要时说明指的是谁。
只写材料里看得出来的事，不猜测私下关系，不编造；每个细节都必须是两人之间的事，只和其中一人有关的话不要写；原话里的名字或昵称，只有确定指的是这两人之一时才能写成她们，拿不准指谁的就不要写；粉丝的说法只能作为旁证，写成“粉丝常……”。
不超过 {MAX_STORY_CHARS - 5} 个字，结尾不加句号。只输出 JSON：{{"story": "..."}}"""


def names_in(text: str, names: list[str]) -> bool:
    return bool(mention_pattern(names).search(text))


def check_story(reply: dict) -> None:
    if not isinstance(reply["story"], str) or not 0 < len(reply["story"]) <= MAX_STORY_CHARS:
        raise ValueError("story missing or too long")


def year_rows(rows: list[list]) -> list[list]:
    return [row for row in rows if row[0] >= YEAR_START_MS]


def fan_room_rows(oss: OSSStore, member_id: str) -> list[list]:
    """Fan messages in a member's room this year, from the raw monthly archives on OSS."""
    rows = []
    prefix = oss.settings.aliyun_oss_prefix.strip("/")
    for month in range(1, 13):
        name = f"{REPORT_YEAR}-{month:02d}.json.gz"
        local = ROOM_CACHE / member_id / name
        missing = local.with_suffix(".missing")
        if missing.exists():
            continue
        if not local.exists():
            local.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(1, 6):
                try:
                    local.write_bytes(oss.bucket.get_object(f"{prefix}/member-archive/rooms/{member_id}/{name}").read())
                    break
                except oss2.exceptions.NoSuchKey:
                    missing.touch()
                    break
                except oss2.exceptions.RequestError:
                    # OSS drops connections now and then; wait and try again.
                    if attempt == 5:
                        raise
                    time.sleep(10 * attempt)
            if missing.exists():
                continue
        rows.extend(json.loads(gzip.decompress(local.read_bytes())))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--member-name", help="only this member's pairs; all members when omitted")
    parser.add_argument("--model", required=True)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--refresh", action="store_true", help="rewrite pairs that already have a story")
    parser.add_argument("--prune-only", action="store_true",
                        help="only drop stored stories of pairs that no longer have enough direct lines")
    arguments = parser.parse_args()

    settings = Settings()
    archive = archive_database(settings)
    members = [member for member in AnnualReportRepository(archive, settings).list_members() if member.in_group]
    by_id = {member.pocket_id: member for member in members}
    by_name = {member.name: member for member in members}
    member_names = set(by_name)
    with Database(settings.database_path).connect() as connection:
        glossary_aliases = glossary_member_aliases(connection)
        partner_rows: dict[str, dict[str, dict]] = {
            member_id: {row["name"]: row for row in json.loads(partners or "[]")}
            for member_id, partners in connection.execute(
                "SELECT member_pocket_id, json_extract(result_json, '$.partners') FROM member_reports WHERE scope = '2026'")
        }

    # Pairs: every member with each of her top partners, once per pair.
    pairs = set()
    for member_id, rows in partner_rows.items():
        if member_id not in by_id or (arguments.member_name and by_id[member_id].name != arguments.member_name):
            continue
        for name in rows:
            if name in by_name:
                pairs.add(tuple(sorted((member_id, by_name[name].pocket_id))))
    stored = {member.pocket_id: load_archive(archive, member.pocket_id, "pair_stories") or {} for member in members}
    if not arguments.refresh:
        pairs = {pair for pair in pairs if pair[1] not in stored[pair[0]]}
    partners_of: dict[str, set[str]] = {}
    for first_id, second_id in pairs:
        partners_of.setdefault(first_id, set()).add(second_id)
        partners_of.setdefault(second_id, set()).add(first_id)
    print(f"{len(pairs)} pairs to write", flush=True)

    own_message_cache = {}

    def own_messages(member):
        if member.pocket_id not in own_message_cache:
            rows = (load_archive(archive, member.pocket_id, "messages") or {"rows": []})["rows"]
            own_message_cache[member.pocket_id] = own_room_messages(
                member.name, _room_messages(year_rows(rows)), member_names)
        return own_message_cache[member.pocket_id]

    # Same rule as the reports: a guessed nickname most members use anyway (天天, 美美) is an everyday word.
    guessed_by_member = {member.pocket_id: member_nicknames(member, glossary_aliases)[1] for member in members}
    own_texts = {member.pocket_id: "\n".join(text for text in (room_message_text(message) for message in own_messages(member)) if text)
                 for member in members}
    everyday_words = set()
    for member_id, guessed in guessed_by_member.items():
        for alias in guessed:
            pattern = mention_pattern([alias])
            users = sum(1 for other_id, text in own_texts.items() if other_id != member_id and pattern.search(text))
            if users > len(members) * COMMON_NICKNAME_SHARE:
                everyday_words.add(alias)
    print(f"everyday words left out: {sorted(everyday_words)}", flush=True)

    # A nickname two members share (wrq is both 王睿琦 and 温若其, ljy is four people) means neither.
    claims: dict[str, set[str]] = {}
    for member in members:
        curated, guessed = member_nicknames(member, glossary_aliases)
        for alias in {member.name, *curated, *guessed}:
            claims.setdefault(alias.casefold(), set()).add(member.pocket_id)
    shared_nicknames = {alias for alias, owners in claims.items() if len(owners) > 1}
    # Who visits whom (rooms or lives), from the reports' top partners: the context for shared nicknames.
    visits = set()
    for member_id, rows in partner_rows.items():
        for name, row in rows.items():
            if name in by_name and any(row[metric] for metric in ("room_to", "room_from", "danmaku_to", "danmaku_from")):
                visits.add(frozenset((member_id, by_name[name].pocket_id)))

    def story_names(member, context_id=None):
        """Her name and nicknames. A shared nickname counts only in the context of a member
        (the speaker, or the host of the room) who visits exactly one of its owners, and only
        if that owner is her; anywhere else it is too unsure to use."""
        curated, guessed = member_nicknames(member, glossary_aliases)
        nicknames = set()
        for alias in {*curated, *(guessed - everyday_words)}:
            owners = claims[alias.casefold()]
            if len(owners) == 1:
                nicknames.add(alias)
            elif context_id:
                visited = [owner for owner in owners if owner != context_id and frozenset((owner, context_id)) in visits]
                if visited == [member.pocket_id]:
                    nicknames.add(alias)
        return sorted({member.name, *nicknames})

    alias_index: dict[str, list] = {}
    for member_id in partners_of:
        member = by_id[member_id]
        nicknames = [tuple(item) for item in load_archive(archive, member_id, "nicknames") or []]
        for window in build_alias_windows(nicknames, own_messages(member), []):
            alias_index.setdefault(window.key, []).append((member_id, window))

    def danmaku_by_visitor(host):
        """This year's danmaku in the host's lives from the members she is paired with, read once per host."""
        found: dict[str, list] = {}
        with archive.connect() as connection:
            for row in connection.execute(
                "SELECT started_at_ms, lines_blob FROM annual_report_live_cache "
                "WHERE member_pocket_id = ? AND status = 'read' AND started_at_ms >= ?",
                (host.pocket_id, YEAR_START_MS),
            ):
                for offset_ms, author, text in json.loads(zlib.decompress(row["lines_blob"])):
                    sent_ms = row["started_at_ms"] + offset_ms
                    if DANMAKU_EVENT_RE.match(text.strip()):
                        continue
                    for visitor_id, window in alias_index.get(normalize_nickname(author), []):
                        if visitor_id in partners_of[host.pocket_id] and window.start_ms <= sent_ms <= window.end_ms:
                            found.setdefault(visitor_id, []).append(
                                (sent_ms, f"{by_id[visitor_id].name}在{host.name}的直播间发弹幕：{text.strip()}"))
                            break
        return found

    oss = OSSStore(settings)

    def fans_by_named(host):
        """Fan messages in the host's room this year that name each member she is paired with."""
        found: dict[str, list] = {}
        names = {other_id: story_names(by_id[other_id], host.pocket_id) for other_id in partners_of[host.pocket_id]}
        for timestamp_ms, user_id, nickname, msg_type, content in fan_room_rows(oss, host.pocket_id):
            if user_id in by_id or msg_type != "TEXT":
                continue
            for other_id, other_names in names.items():
                if names_in(content, other_names):
                    found.setdefault(other_id, []).append((timestamp_ms, f"粉丝在{host.name}的房间说：{content.strip()}"))
        return found

    def sample(lines, limit):
        if len(lines) <= limit:
            return lines
        return sorted(random.Random(0).sample(lines, limit))

    # Build every prompt first (reading each host's lives and room archive once), then ask the model.
    prompts = []
    host_danmaku = {}
    host_fans = {}
    for index, member_id in enumerate(sorted(partners_of), start=1):
        host = by_id[member_id]
        host_danmaku[member_id] = danmaku_by_visitor(host)
        host_fans[member_id] = fans_by_named(host)
        if index % 20 == 0:
            print(f"  read {index}/{len(partners_of)} members", flush=True)
    for first_id, second_id in sorted(pairs):
        first, second = by_id[first_id], by_id[second_id]
        direct = []
        for speaker, other in ((first, second), (second, first)):
            other_names = story_names(other, speaker.pocket_id)
            for message in own_messages(speaker):
                text = room_message_text(message)
                if not text:
                    continue
                if message.room_owner == other.name:
                    direct.append((message.timestamp_ms, f"{speaker.name}去{other.name}的房间留言：{text}"))
                elif message.room_owner == speaker.name and names_in(text, other_names):
                    direct.append((message.timestamp_ms, f"{speaker.name}在自己房间提到{other.name}：{text}"))
            direct.extend(host_danmaku[other.pocket_id].get(speaker.pocket_id, []))
        if len(direct) < MIN_DIRECT_LINES:
            continue
        fans = host_fans[first_id].get(second_id, []) + host_fans[second_id].get(first_id, [])
        counts = partner_rows.get(first_id, {}).get(second.name)
        if counts is None:
            reverse = partner_rows[second_id][first.name]
            counts = {"total": reverse["total"], "room_to": reverse["room_from"], "room_from": reverse["room_to"],
                      "danmaku_to": reverse["danmaku_from"], "danmaku_from": reverse["danmaku_to"]}
        facts = (f"{first.name}：{first.group_name} {first.team_name}，也被叫作 {'、'.join(story_names(first))}；"
                 f"{second.name}：{second.group_name} {second.team_name}，也被叫作 {'、'.join(story_names(second))}。"
                 f"今年互动 {counts['total']} 次：{first.name}去{second.name}房间 {counts['room_to']} 次、"
                 f"{second.name}来{first.name}房间 {counts['room_from']} 次、{first.name}在{second.name}直播间发弹幕 "
                 f"{counts['danmaku_to']} 条、{second.name}在{first.name}直播间发弹幕 {counts['danmaku_from']} 条。")
        content = "\n".join([
            "【站长确认过的事实，必须遵守】", *KNOWN_FACTS,
            "【基本信息】", facts,
            "【两人的互动原话】", *(f"{china_time(ms).date()} {line}" for ms, line in sample(sorted(direct), MAX_DIRECT_LINES)),
            "【粉丝的留言】", *(f"{china_time(ms).date()} {line}" for ms, line in sample(sorted(fans), MAX_FAN_LINES)),
        ])
        prompts.append((first, second, content))
    print(f"{len(prompts)} pairs have at least {MIN_DIRECT_LINES} direct lines", flush=True)
    # A pair that fell under the line threshold keeps no story from an earlier run.
    kept = {(first.pocket_id, second.pocket_id) for first, second, _ in prompts}
    dropped = 0
    for first_id, second_id in pairs:
        if (first_id, second_id) not in kept and second_id in stored[first_id]:
            del stored[first_id][second_id]
            stored[second_id].pop(first_id, None)
            dropped += 1
    print(f"dropped {dropped} stories of pairs under the threshold", flush=True)
    if arguments.prune_only:
        for member_id in partners_of:
            store_archive(archive, member_id, "pair_stories", stored[member_id])
        return

    client = httpx.Client(
        base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        timeout=180,
    )
    token_usage = Counter()

    def write_story(prompt):
        first, second, content = prompt
        reply, usage = chat_json(client, arguments.model, {}, SYSTEM_PROMPT, content, check_story,
                                 f"{first.name}-{second.name}")
        token_usage.update(usage)
        return first, second, reply and reply["story"].strip().rstrip("。")

    written = 0
    with ThreadPoolExecutor(max_workers=arguments.concurrency) as executor:
        for first, second, story in executor.map(write_story, prompts):
            if not story:
                print(f"{first.name}-{second.name}: no story", flush=True)
                continue
            stored[first.pocket_id][second.pocket_id] = story
            stored[second.pocket_id][first.pocket_id] = story
            written += 1
            if arguments.member_name or written % 50 == 0:
                print(f"{written}/{len(prompts)} {first.name}-{second.name}: {story}", flush=True)
    for (first_name, second_name), story in STORY_OVERRIDES.items():
        first_id, second_id = by_name[first_name].pocket_id, by_name[second_name].pocket_id
        if first_id in partners_of and second_id in partners_of:
            stored[first_id][second_id] = story
            stored[second_id][first_id] = story
    for member_id in partners_of:
        store_archive(archive, member_id, "pair_stories", stored[member_id])
    print(f"stored {written} stories. tokens: {dict(token_usage)}", flush=True)


if __name__ == "__main__":
    main()
