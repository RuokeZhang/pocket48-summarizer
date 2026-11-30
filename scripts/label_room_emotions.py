"""Label one member's room-message sessions with emotion and topic using an LLM.

Reads data/member-archive.sqlite3, writes data/research/<member>_<model>.jsonl,
then stores the labels in the archive as kind "moods", and a one-sentence summary
of each topic, each emotion and each month as kinds "topic_summaries",
"emotion_summaries" and "monthly_events", for the member report.
Needs OPENAI_API_KEY in the environment; set OPENAI_BASE_URL to use another
OpenAI-compatible endpoint. Safe to rerun: sessions already in the output file
are skipped.
"""

import argparse
import json
import os
import sqlite3
import threading
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from pocket48_summarizer.config import Settings
from pocket48_summarizer.db import Database
from pocket48_summarizer.member_report import REPORT_YEAR, archive_database, load_archive, store_archive

ARCHIVE_PATH = Path("data/member-archive.sqlite3")
MAIN_DATABASE_PATH = Path("data/pocket48.sqlite3")
OUTPUT_DIR = Path("data/research")
SHANGHAI = ZoneInfo("Asia/Shanghai")
SESSION_GAP_MS = 30 * 60 * 1000
MAX_SESSION_MESSAGES = 40
MAX_ATTEMPTS = 4
MIN_TOPIC_SESSIONS = 5
MAX_TOPIC_SESSIONS = 300
MAX_TOPIC_SUMMARY_CHARS = 60
MAX_MONTH_LIVES = 12
MAX_MONTHLY_EVENTS_CHARS = 100
MIN_EVENT_LINE_CHARS = 5
MAX_CATCHPHRASE_LINES = 800
MIN_CATCHPHRASE_LINES = 30

EMOTIONS = ["开心", "兴奋", "调皮", "平静", "感动", "疲惫", "低落", "焦虑", "烦躁"]
TOPICS = [
    "日常生活", "饮食", "公演舞台", "排练工作", "直播", "粉丝互动", "总选打投",
    "队友成员", "游戏娱乐", "身体健康", "外出旅行", "学习", "其他",
]
MEDIA_MARKERS = {
    "IMAGE": "[图片]", "EXPRESSIMAGE": "[表情图]", "VIDEO": "[视频]", "LIVEPUSH": "[开直播]",
    "AUDIO": "[语音]", "AUDIO_REPLY": "[语音]", "AUDIO_GIFT_REPLY": "[语音]",
}

SYSTEM_PROMPT = f"""你在分析一位女子偶像团体成员在粉丝房间里发的消息。输入是若干个“会话”，每个会话是她在一段连续时间内发的消息，按时间排列。
括号里的“回复粉丝「…」”是她引用的粉丝消息，不是她自己说的；[图片]、[语音] 等是无法看到内容的媒体消息。

对每个会话，判断她本人在这段时间的状态，输出：
- emotion：从 {EMOTIONS} 里选最贴切的一个。纯粹的日常闲聊、看不出明显情绪时选“平静”。
- valence：整数，-2（明显负面）到 2（明显正面），0 为中性。
- topics：从 {TOPICS} 里选 1 到 3 个。
- summary：不超过 20 个字，概括她在说什么。

只输出 JSON：{{"sessions": [{{"id": <输入里的 id>, "emotion": "...", "valence": 0, "topics": ["..."], "summary": "..."}}]}}，每个输入会话恰好对应一项。"""

SUMMARY_RULES = """不超过 40 个字，不写主语，不要用“反复”“经常”“频繁”这类词开头，结尾不加句号，不要编造没有出现的内容。
只输出 JSON：{{"summary": "..."}}"""
# One prompt per archive kind; {name} is the topic or the emotion.
SUMMARY_PROMPTS = {
    "topic_summaries": """下面是一位女子偶像团体成员今年在粉丝房间里聊到“{name}”时的若干段消息的概括，一行一段，按时间排列。
用一句话总结她在这个话题下主要聊了什么：直接列出最常出现的具体内容，例如“点外卖、喝奶茶、煮麻辣烫，也担心长胖”。
""" + SUMMARY_RULES,
    "emotion_summaries": """下面是一位女子偶像团体成员今年在粉丝房间里状态是“{name}”时的若干段消息的概括，一行一段，按时间排列。
用一句话总结这一年她主要因为哪些事处在这种状态：直接列出最常出现的具体事情，例如“排练到深夜、赶早班机、连续直播后嗓子哑”。
""" + SUMMARY_RULES,
    "monthly_events": """下面是一位女子偶像团体成员 {name} 这个月的记录：先是她在粉丝房间里的发言，按时间排列，可能是逐段概括，也可能是抽样的原话；以“【直播】”开头的行是她这个月直播的内容概述。
挑出这个月最值得记住的两三件具体的事，例如某场公演或生日会、总选、出差旅行、生病、学新舞、拿到的成绩，写成一句话。
不超过 60 个字，不写主语，不写吃饭睡觉这类日常琐事，结尾不加句号，不要编造没有出现的内容。
只输出 JSON：{{"summary": "..."}}""",
}


def load_member_rows(member_name: str) -> tuple[str, list[list]]:
    # msg48 names some rooms 未知房间 or a nickname, so the member is also found by the pocket ID
    # of her report, and the room she posts in most counts as hers unless another member owns it.
    reports = sqlite3.connect(f"file:{MAIN_DATABASE_PATH}?mode=ro", uri=True)
    member_names = {name for (name,) in reports.execute("SELECT member_name FROM member_reports")}
    report_ids = {pocket_id for (pocket_id,) in reports.execute(
        "SELECT member_pocket_id FROM member_reports WHERE member_name = ?", (member_name,))}
    connection = sqlite3.connect(f"file:{ARCHIVE_PATH}?mode=ro", uri=True)
    for member_pocket_id, payload_blob in connection.execute(
        "SELECT member_pocket_id, payload_blob FROM member_archive WHERE kind = 'messages'"
    ):
        rows = json.loads(zlib.decompress(payload_blob))["rows"]
        if not rows:
            continue
        busiest_room = Counter(row[1] for row in rows).most_common(1)[0][0]
        if busiest_room == member_name or (member_pocket_id in report_ids and busiest_room not in member_names):
            own_rooms = {member_name, busiest_room}
            return member_pocket_id, sorted((row for row in rows if row[1] in own_rooms), key=lambda row: row[0])
    raise SystemExit(f"no archive found for {member_name}")


def render_message(message_type: str, content: str) -> str | None:
    if message_type == "TEXT":
        return content
    if message_type in ("REPLY", "GIFTREPLY"):
        payload = json.loads(content)
        info = payload.get("replyInfo") or payload["giftReplyInfo"]
        return f"(回复粉丝「{info['replyText']}」){info['text']}"
    if message_type == "FLIPCARD":
        info = json.loads(content)["filpCardInfo"]
        return f"(翻牌回答粉丝提问「{info['question']}」){info['answer']}"
    return MEDIA_MARKERS.get(message_type)


def build_sessions(rows: list[list]) -> list[dict]:
    sessions = []
    previous_timestamp_ms = None
    for timestamp_ms, _, _, message_type, content in rows:
        line = render_message(message_type, content)
        if line is None:
            continue
        starts_new_session = (
            previous_timestamp_ms is None
            or timestamp_ms - previous_timestamp_ms > SESSION_GAP_MS
            or len(sessions[-1]["lines"]) >= MAX_SESSION_MESSAGES
        )
        if starts_new_session:
            sessions.append({"id": timestamp_ms, "lines": [], "has_text": False})
        sessions[-1]["lines"].append(line)
        sessions[-1]["has_text"] = sessions[-1]["has_text"] or message_type not in MEDIA_MARKERS
        previous_timestamp_ms = timestamp_ms
    return [session for session in sessions if session["has_text"]]


def validate_labels(labels: list, expected_ids: list[int]) -> None:
    if [label["id"] for label in labels] != expected_ids:
        raise ValueError("session ids do not match the request")
    for label in labels:
        if label["emotion"] not in EMOTIONS:
            raise ValueError(f"unknown emotion {label['emotion']}")
        if label["valence"] not in (-2, -1, 0, 1, 2):
            raise ValueError(f"bad valence {label['valence']}")
        if not label["topics"] or not set(label["topics"]) <= set(TOPICS):
            raise ValueError(f"bad topics {label['topics']}")


def chat_json(client: httpx.Client, model: str, sampling: dict, system_prompt: str, user_content: str,
              validate, description: str) -> tuple[dict | None, Counter]:
    """One JSON-object chat completion, retried until `validate` accepts the reply."""
    token_usage = Counter()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.post(
                "/chat/completions",
                json={
                    "model": model,
                    **sampling,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content},
                    ],
                },
            )
            if response.status_code == 429 or response.status_code >= 500:
                raise httpx.HTTPStatusError("retryable", request=response.request, response=response)
            response.raise_for_status()
            body = response.json()
            token_usage["prompt_tokens"] += body["usage"]["prompt_tokens"]
            token_usage["completion_tokens"] += body["usage"]["completion_tokens"]
            reply = json.loads(body["choices"][0]["message"]["content"])
            validate(reply)
            return reply, token_usage
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            print(f"{description} attempt {attempt} failed: {type(error).__name__} {error}", flush=True)
            time.sleep(60 if isinstance(error, httpx.HTTPStatusError) else 2)
    return None, token_usage


def label_batch(client: httpx.Client, model: str, sampling: dict, batch: list[dict]) -> tuple[list[dict], Counter]:
    request_sessions = [
        {
            "id": session["id"],
            "time": datetime.fromtimestamp(session["id"] / 1000, SHANGHAI).strftime("%Y-%m-%d %H:%M"),
            "lines": session["lines"],
        }
        for session in batch
    ]
    reply, token_usage = chat_json(
        client, model, sampling, SYSTEM_PROMPT, json.dumps(request_sessions, ensure_ascii=False),
        lambda reply: validate_labels(reply["sessions"], [session["id"] for session in batch]),
        f"batch {batch[0]['id']}",
    )
    return (reply["sessions"] if reply else []), token_usage


def validate_summary(reply: dict, max_chars: int = MAX_TOPIC_SUMMARY_CHARS) -> None:
    if not isinstance(reply["summary"], str) or not 0 < len(reply["summary"]) <= max_chars:
        raise ValueError(f"bad summary {reply['summary']!r}")


def live_overviews_by_month(member_pocket_id: str) -> dict[str, list[str]]:
    """Overviews of this member's REPORT_YEAR lives that the site has transcribed and summarized."""
    settings = Settings()
    with Database(settings.database_path).connect() as connection:
        rows = connection.execute(
            "SELECT replay_started_at, title, summary_json FROM jobs "
            "WHERE member_id = ? AND status = 'completed' AND summary_json IS NOT NULL ORDER BY replay_started_at",
            (member_pocket_id,),
        ).fetchall()
    overviews = defaultdict(list)
    for row in rows:
        started = datetime.fromisoformat(row["replay_started_at"]).astimezone(SHANGHAI)
        overview = json.loads(row["summary_json"]).get("overview")
        if started.year == REPORT_YEAR and overview:
            overviews[started.strftime("%Y-%m")].append(f"【直播】{row['title'] or ''}：{overview}")
    return overviews


def session_summaries_by_name(labels: list[dict]) -> dict[str, dict[str, list[str]]]:
    """REPORT_YEAR's session summaries, grouped by topic, by emotion and by month, keyed by archive kind."""
    groups = {"topic_summaries": defaultdict(list), "emotion_summaries": defaultdict(list),
              "monthly_events": defaultdict(list)}
    for label in sorted(labels, key=lambda label: label["id"]):
        started = datetime.fromtimestamp(label["id"] / 1000, SHANGHAI)
        if started.year != REPORT_YEAR:
            continue
        groups["monthly_events"][started.strftime("%Y-%m")].append(label["summary"])
        groups["emotion_summaries"][label["emotion"]].append(label["summary"])
        for topic in label["topics"]:
            if topic != "其他":
                groups["topic_summaries"][topic].append(label["summary"])
    return groups


CATCHPHRASE_PROMPT = """下面是一位女子偶像团体成员今年在粉丝房间里发的消息（抽样），一行一条。
找出她的口头禅：她反复使用、带有个人特色的短语或词，比如独特的语气词、自创的说法、对人的称呼、常挂在嘴边的感叹。
必须是消息里原样出现过的连续文字，2 到 8 个字；不要“哈哈”“谢谢”“晚安”“早安”这类人人都说的话，不要她自己的名字。
给出 8 到 15 个，按常用程度从高到低排列。只输出 JSON：{"phrases": ["...", "..."]}"""


def validate_catchphrases(reply: dict) -> None:
    phrases = reply["phrases"]
    if not isinstance(phrases, list) or len(phrases) < 3:
        raise ValueError(f"bad catchphrases {phrases!r}")
    if any(not isinstance(phrase, str) or not 2 <= len(phrase) <= 8 for phrase in phrases):
        raise ValueError(f"bad catchphrase in {phrases!r}")


def catchphrase_candidates(client: httpx.Client, model: str, sampling: dict,
                           member_rows: list[list]) -> tuple[list[str], Counter]:
    """Phrases a model reads as her catchphrases; the member report counts and filters them."""
    lines = [content for timestamp_ms, _, _, message_type, content in member_rows
             if message_type == "TEXT" and len(content) >= 2
             and datetime.fromtimestamp(timestamp_ms / 1000, SHANGHAI).year == REPORT_YEAR]
    if len(lines) < MIN_CATCHPHRASE_LINES:
        return [], Counter()
    sampled = lines[:: max(1, len(lines) // MAX_CATCHPHRASE_LINES)]
    reply, token_usage = chat_json(client, model, sampling, CATCHPHRASE_PROMPT, "\n".join(sampled),
                                   validate_catchphrases, "catchphrases")
    return (reply["phrases"] if reply else []), token_usage


def room_lines_by_month(member_rows: list[list]) -> dict[str, list[str]]:
    """REPORT_YEAR's own text messages by month, for members whose sessions were never labeled."""
    lines_by_month = defaultdict(list)
    for timestamp_ms, _, _, message_type, content in member_rows:
        started = datetime.fromtimestamp(timestamp_ms / 1000, SHANGHAI)
        line = render_message(message_type, content)
        if (started.year == REPORT_YEAR and line and message_type not in MEDIA_MARKERS
                and len(line) >= MIN_EVENT_LINE_CHARS):
            lines_by_month[started.strftime("%Y-%m")].append(line)
    return lines_by_month


def summarize_groups(client: httpx.Client, model: str, sampling: dict, prompt: str,
                     summaries_by_name: dict[str, list[str]], concurrency: int,
                     extra_lines_by_name: dict[str, list[str]] | None = None,
                     max_chars: int = MAX_TOPIC_SUMMARY_CHARS) -> tuple[dict[str, str], Counter]:
    """One sentence per topic, emotion or month, written from that group's session summaries.
    extra_lines_by_name are always sent in full, after the sampled summaries."""
    names = [name for name, session_summaries in summaries_by_name.items()
             if len(session_summaries) >= MIN_TOPIC_SESSIONS]

    def summarize(name: str) -> tuple[dict | None, Counter]:
        session_summaries = summaries_by_name[name]
        sampled = session_summaries[:: max(1, len(session_summaries) // MAX_TOPIC_SESSIONS)]
        lines = sampled + (extra_lines_by_name or {}).get(name, [])
        return chat_json(client, model, sampling, prompt.format(name=name), "\n".join(lines),
                         lambda reply: validate_summary(reply, max_chars), f"summary {name}")

    token_usage = Counter()
    summaries = {}
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        for name, (reply, usage) in zip(names, executor.map(summarize, names), strict=True):
            token_usage.update(usage)
            if reply:
                summaries[name] = reply["summary"]
    return summaries, token_usage


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--member-name", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--limit", type=int, help="label only this many sessions, evenly spread over time")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=10, help="sessions per request")
    parser.add_argument("--temperature", type=float, help="omit for models that only accept their default")
    parser.add_argument("--skip-moods", action="store_true",
                        help="skip mood labeling; write only what needs no labels (monthly events, catchphrases)")
    arguments = parser.parse_args()

    member_pocket_id, member_rows = load_member_rows(arguments.member_name)
    sessions = build_sessions(member_rows)
    print(f"{len(sessions)} sessions")
    if arguments.limit:
        sessions = sessions[:: max(1, len(sessions) // arguments.limit)][: arguments.limit]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"{arguments.member_name}_{arguments.model.split('/')[-1]}.jsonl"
    labeled_ids = set()
    if output_path.exists():
        labeled_ids = {json.loads(line)["id"] for line in output_path.read_text(encoding="utf-8").splitlines()}
    pending_sessions = [session for session in sessions if session["id"] not in labeled_ids]
    batches = [
        pending_sessions[start : start + arguments.batch_size]
        for start in range(0, len(pending_sessions), arguments.batch_size)
    ]
    print(f"{len(pending_sessions)} to label in {len(batches)} requests -> {output_path}")

    client = httpx.Client(
        base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        timeout=180,
    )
    sampling = {} if arguments.temperature is None else {"temperature": arguments.temperature}
    live_overviews = {month: lines[:MAX_MONTH_LIVES]
                      for month, lines in live_overviews_by_month(member_pocket_id).items()}
    archive = archive_database(Settings())
    if load_archive(archive, member_pocket_id, "catchphrase_candidates") is None:
        candidates, token_usage = catchphrase_candidates(client, arguments.model, sampling, member_rows)
        store_archive(archive, member_pocket_id, "catchphrase_candidates", candidates)
        print(f"stored {len(candidates)} catchphrase_candidates. tokens: {dict(token_usage)}")
    if arguments.skip_moods:
        if load_archive(archive, member_pocket_id, "monthly_events") is None:
            summaries, token_usage = summarize_groups(
                client, arguments.model, sampling, SUMMARY_PROMPTS["monthly_events"], room_lines_by_month(member_rows),
                arguments.concurrency, live_overviews, MAX_MONTHLY_EVENTS_CHARS)
            store_archive(archive, member_pocket_id, "monthly_events", summaries)
            print(f"stored {len(summaries)} monthly_events from room messages. tokens: {dict(token_usage)}")
        return
    write_lock = threading.Lock()
    total_token_usage = Counter()
    failed_batches = 0

    def run_batch(batch: list[dict]) -> None:
        nonlocal failed_batches
        labels, token_usage = label_batch(client, arguments.model, sampling, batch)
        message_counts = {session["id"]: len(session["lines"]) for session in batch}
        with write_lock:
            total_token_usage.update(token_usage)
            if not labels:
                failed_batches += 1
                return
            with output_path.open("a", encoding="utf-8") as output_file:
                for label in labels:
                    label["message_count"] = message_counts[label["id"]]
                    output_file.write(json.dumps(label, ensure_ascii=False) + "\n")

    with ThreadPoolExecutor(max_workers=arguments.concurrency) as executor:
        list(executor.map(run_batch, batches))
    print(f"done. failed requests: {failed_batches}. tokens: {dict(total_token_usage)}")
    if not arguments.limit:
        labels = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
        store_archive(
            archive_database(Settings()), member_pocket_id, "moods",
            sorted([label["id"], label["emotion"], label["valence"], label["topics"]] for label in labels),
        )
        print(f"stored {len(labels)} of {len(sessions)} sessions as moods for {member_pocket_id}")
        # Summaries are rewritten only when the labels changed or a kind is still missing.
        for archive_kind, summaries_by_name in session_summaries_by_name(labels).items():
            if not pending_sessions and load_archive(archive_database(Settings()), member_pocket_id, archive_kind) is not None:
                continue
            monthly = archive_kind == "monthly_events"
            summaries, token_usage = summarize_groups(
                client, arguments.model, sampling, SUMMARY_PROMPTS[archive_kind], summaries_by_name, arguments.concurrency,
                live_overviews if monthly else None,
                MAX_MONTHLY_EVENTS_CHARS if monthly else MAX_TOPIC_SUMMARY_CHARS)
            store_archive(archive_database(Settings()), member_pocket_id, archive_kind, summaries)
            print(f"stored {len(summaries)} {archive_kind}. tokens: {dict(token_usage)}")


if __name__ == "__main__":
    main()
