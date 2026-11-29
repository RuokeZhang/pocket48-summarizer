"""Label one member's room-message sessions with emotion and topic using an LLM.

Reads data/member-archive.sqlite3, writes data/research/<member>_<model>.jsonl,
then stores the labels in the archive as kind "moods", and a one-sentence summary
of each topic as kind "topic_summaries", for the member report.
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
from pocket48_summarizer.member_report import REPORT_YEAR, archive_database, store_archive

ARCHIVE_PATH = Path("data/member-archive.sqlite3")
OUTPUT_DIR = Path("data/research")
SHANGHAI = ZoneInfo("Asia/Shanghai")
SESSION_GAP_MS = 30 * 60 * 1000
MAX_SESSION_MESSAGES = 40
MAX_ATTEMPTS = 4
MIN_TOPIC_SESSIONS = 5
MAX_TOPIC_SESSIONS = 300
MAX_TOPIC_SUMMARY_CHARS = 60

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

TOPIC_SUMMARY_PROMPT = """下面是一位女子偶像团体成员今年在粉丝房间里聊到“{topic}”时的若干段消息的概括，一行一段，按时间排列。
用一句话总结她在这个话题下主要聊了什么：直接列出最常出现的具体内容，例如“点外卖、喝奶茶、煮麻辣烫，也担心长胖”。
不超过 40 个字，不写主语，不要用“反复”“经常”“频繁”这类词开头，结尾不加句号，不要编造没有出现的内容。
只输出 JSON：{{"summary": "..."}}"""


def load_member_rows(member_name: str) -> tuple[str, list[list]]:
    connection = sqlite3.connect(f"file:{ARCHIVE_PATH}?mode=ro", uri=True)
    for member_pocket_id, payload_blob in connection.execute(
        "SELECT member_pocket_id, payload_blob FROM member_archive WHERE kind = 'messages'"
    ):
        rows = json.loads(zlib.decompress(payload_blob))["rows"]
        if rows and Counter(row[1] for row in rows).most_common(1)[0][0] == member_name:
            return member_pocket_id, sorted((row for row in rows if row[1] == member_name), key=lambda row: row[0])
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


def validate_topic_summary(reply: dict) -> None:
    if not isinstance(reply["summary"], str) or not 0 < len(reply["summary"]) <= MAX_TOPIC_SUMMARY_CHARS:
        raise ValueError(f"bad topic summary {reply['summary']!r}")


def summarize_topics(client: httpx.Client, model: str, sampling: dict, labels: list[dict],
                     concurrency: int) -> tuple[dict[str, str], Counter]:
    """What the member talked about under each topic in REPORT_YEAR, from the session summaries."""
    summaries_by_topic = defaultdict(list)
    for label in sorted(labels, key=lambda label: label["id"]):
        if datetime.fromtimestamp(label["id"] / 1000, SHANGHAI).year == REPORT_YEAR:
            for topic in label["topics"]:
                summaries_by_topic[topic].append(label["summary"])
    topics = [topic for topic in TOPICS if topic != "其他" and len(summaries_by_topic[topic]) >= MIN_TOPIC_SESSIONS]

    def summarize(topic: str) -> tuple[dict | None, Counter]:
        session_summaries = summaries_by_topic[topic]
        sampled = session_summaries[:: max(1, len(session_summaries) // MAX_TOPIC_SESSIONS)]
        return chat_json(client, model, sampling, TOPIC_SUMMARY_PROMPT.format(topic=topic), "\n".join(sampled),
                         validate_topic_summary, f"topic {topic}")

    token_usage = Counter()
    topic_summaries = {}
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        for topic, (reply, usage) in zip(topics, executor.map(summarize, topics), strict=True):
            token_usage.update(usage)
            if reply:
                topic_summaries[topic] = reply["summary"]
    return topic_summaries, token_usage


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--member-name", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--limit", type=int, help="label only this many sessions, evenly spread over time")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=10, help="sessions per request")
    parser.add_argument("--temperature", type=float, help="omit for models that only accept their default")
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
        topic_summaries, token_usage = summarize_topics(client, arguments.model, sampling, labels, arguments.concurrency)
        store_archive(archive_database(Settings()), member_pocket_id, "topic_summaries", topic_summaries)
        print(f"stored {len(topic_summaries)} topic summaries. tokens: {dict(token_usage)}")


if __name__ == "__main__":
    main()
