"""The member report's 生活篇: one small story from each month of a member's year off stage.

Material for each member is her own words: a sample of each month's messages in her room and in
other members' rooms, plus her relationship stories with her closest members and the site owner's
confirmed facts. Months with too few messages get no story. Stories are stored in the archive as
kind "life_stories": [{"month", "title", "text"}].

Needs OPENAI_API_KEY.

Usage:
  python3 scripts/member_life_stories.py --model gpt-6.2-sol                 # members still without stories
  python3 scripts/member_life_stories.py --model gpt-6.2-sol --member-name 杨晔 --refresh
"""

import argparse
import json
import os
import random
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_room_emotions import chat_json  # noqa: E402
from member_pair_stories import KNOWN_FACTS, YEAR_START_MS  # noqa: E402

from pocket48_summarizer.annual_report import AnnualReportRepository  # noqa: E402
from pocket48_summarizer.annual_report_stats import china_time, room_message_text  # noqa: E402
from pocket48_summarizer.config import Settings  # noqa: E402
from pocket48_summarizer.db import Database  # noqa: E402
from pocket48_summarizer.member_report import (  # noqa: E402
    REPORT_YEAR, _room_messages, archive_database, load_archive, own_room_messages, store_archive,
)

LINES_PER_MONTH = 60
VISITS_PER_MONTH = 15
MIN_LINES_PER_MONTH = 10
MAX_TITLE_CHARS = 12
MAX_TEXT_CHARS = 80

SYSTEM_PROMPT = f"""你在帮粉丝网站给一位女子偶像团体成员写年报里的“生活篇”。
输入按月份分组，是她{REPORT_YEAR}年自己发的原话：在自己粉丝房间里说的话，和去其他成员房间的留言；另外有她和最亲近的成员之间的关系描述，以及站长确认过的事实。
给每个有材料的月份写一件最有画面感的生活小事：优先写和队友之间有意思的事，其次是吃喝玩乐、出行、生病养伤、学东西、宠物、家人这类生活里的事；不写演出、直播、拉票、打投这类工作，除非里面有好玩的生活细节。
每件事写一个短标题（不超过 {MAX_TITLE_CHARS} 个字）和一两句话的正文（不超过 {MAX_TEXT_CHARS} 个字），要具体，写出她的原话、昵称或细节，不要写成“分享日常”“和粉丝聊天”这种空话。
只写材料里看得出来的事，不编造，不猜测私下关系；队友的名字和昵称拿不准指谁就不要写；必须遵守站长确认过的事实。
按月份先后排列，每个月最多一件。只输出 JSON：{{"stories": [{{"month": "{REPORT_YEAR}-03", "title": "...", "text": "..."}}]}}"""


def check_stories(reply: dict) -> None:
    stories = reply["stories"]
    if not isinstance(stories, list) or not 1 <= len(stories) <= 12:
        raise ValueError("expected one to twelve stories")
    if len({story.get("month") for story in stories}) != len(stories):
        raise ValueError("more than one story in a month")
    for story in stories:
        if not (isinstance(story.get("month"), str) and story["month"].startswith(f"{REPORT_YEAR}-")
                and isinstance(story.get("title"), str) and 0 < len(story["title"]) <= MAX_TITLE_CHARS
                and isinstance(story.get("text"), str) and 0 < len(story["text"]) <= MAX_TEXT_CHARS):
            raise ValueError("story fields missing or too long")


def sample(lines: list, limit: int) -> list:
    if len(lines) <= limit:
        return lines
    return sorted(random.Random(0).sample(lines, limit))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--member-name", help="only this member; all members when omitted")
    parser.add_argument("--model", required=True)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--refresh", action="store_true", help="rewrite members that already have stories")
    arguments = parser.parse_args()

    settings = Settings()
    archive = archive_database(settings)
    members = [member for member in AnnualReportRepository(archive, settings).list_members()
               if member.in_group and load_archive(archive, member.pocket_id, "lives") is not None]
    member_names = {member.name for member in members}
    with Database(settings.database_path).connect() as connection:
        reports = {
            member_id: (json.loads(partners or "[]"), json.loads(stories or "{}"))
            for member_id, partners, stories in connection.execute(
                "SELECT member_pocket_id, json_extract(result_json, '$.partners'), "
                "json_extract(result_json, '$.pair_stories') FROM member_reports WHERE scope = '2026'")
        }
    targets = [member for member in members
               if (not arguments.member_name or member.name == arguments.member_name)
               and (arguments.refresh or load_archive(archive, member.pocket_id, "life_stories") is None)]
    print(f"{len(targets)} members to write", flush=True)

    prompts = []
    for member in targets:
        rows = (load_archive(archive, member.pocket_id, "messages") or {"rows": []})["rows"]
        messages = own_room_messages(member.name, _room_messages(rows), member_names)
        own_by_month: dict[str, list] = {}
        visits_by_month: dict[str, list] = {}
        for message in messages:
            text = room_message_text(message)
            if message.timestamp_ms < YEAR_START_MS or not text:
                continue
            moment = china_time(message.timestamp_ms)
            if message.room_owner == member.name:
                own_by_month.setdefault(moment.strftime("%Y-%m"), []).append((message.timestamp_ms, f"{moment.date()} {text}"))
            else:
                visits_by_month.setdefault(moment.strftime("%Y-%m"), []).append(
                    (message.timestamp_ms, f"{moment.date()} 去{message.room_owner}的房间：{text}"))
        record = []
        for month in sorted(set(own_by_month) | set(visits_by_month)):
            lines = sample(own_by_month.get(month, []), LINES_PER_MONTH) + sample(visits_by_month.get(month, []), VISITS_PER_MONTH)
            if len(lines) >= MIN_LINES_PER_MONTH:
                record.append(f"【{month}】")
                record.extend(line for _, line in sorted(lines))
        if not record:
            print(f"{member.name}: no month with enough messages, skipped", flush=True)
            continue
        partners, pair_stories = reports.get(member.pocket_id, ([], {}))
        friendships = [f"{partner['name']}：{pair_stories[partner['member_pocket_id']]}"
                       for partner in partners if pair_stories.get(partner.get("member_pocket_id"))]
        content = "\n".join([
            "【站长确认过的事实，必须遵守】", *KNOWN_FACTS,
            f"【她是谁】{member.name}，{member.group_name} {member.team_name}",
            "【她和最亲近的成员】", *(friendships or ["（暂无）"]),
            "【她的原话，按月份】", *record,
        ])
        prompts.append((member, content))
    print(f"{len(prompts)} members have enough material", flush=True)

    client = httpx.Client(
        base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        timeout=180,
    )
    token_usage = Counter()

    def write(prompt):
        member, content = prompt
        reply, usage = chat_json(client, arguments.model, {}, SYSTEM_PROMPT, content, check_stories, member.name)
        token_usage.update(usage)
        return member, reply and sorted(reply["stories"], key=lambda story: story["month"])

    written = 0
    with ThreadPoolExecutor(max_workers=arguments.concurrency) as executor:
        for member, stories in executor.map(write, prompts):
            if not stories:
                print(f"{member.name}: no stories", flush=True)
                continue
            store_archive(archive, member.pocket_id, "life_stories", stories)
            written += 1
            if arguments.member_name or written % 25 == 0:
                print(f"{written}/{len(prompts)} {member.name}:", flush=True)
                for story in stories:
                    print(f"   {story['month']} {story['title']}：{story['text']}", flush=True)
    print(f"stored {written} members. tokens: {dict(token_usage)}", flush=True)


if __name__ == "__main__":
    main()
