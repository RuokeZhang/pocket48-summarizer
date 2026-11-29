"""Election analysis: do more active members rank higher in the annual election?

Built offline from the member archive (see member_report) and the bundled
election results, then stored in the main database, where the site serves it.

Run with:  python3 -m pocket48_summarizer.election_analysis
"""

from __future__ import annotations

import json
import random
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

from .annual_report import AnnualReportRepository
from .annual_report_stats import CHINA, china_today
from .config import Settings
from .db import Database
from .member_report import archive_database, load_archive

RESULTS_PATH = Path(__file__).with_name("election_results.json")
# Results are published down to rank 66; candidates below that share this rank.
UNRANKED = 67
SHUFFLES = 10_000
AFTER_DAYS = 70
MIN_MEMBERS = 8
MIN_MOOD_SESSIONS = 30
DAY_MS = 86_400_000
METRICS = [
    ("live_hours_per_week", "每周直播小时数"),
    ("lives_per_week", "每周直播场数"),
    ("messages_per_day", "每天房间消息数"),
    ("active_day_share", "有直播或房间消息的天数占比"),
    ("replies_per_day", "每天主动回复粉丝次数"),
    ("reply_share", "回复占文字消息的比例"),
    ("gift_replies_per_day", "每天礼物回复次数"),
    ("flips_per_day", "每天翻牌次数"),
    ("good_mood_share", "好心情会话占比"),
    ("fan_topic_share", "聊到粉丝互动的会话占比"),
]
RAMP_METRICS = ["live_hours_per_week", "messages_per_day", "replies_per_day", "gift_replies_per_day"]


def _day_start_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=CHINA).timestamp() * 1000)


def window_metrics(member: dict, start: date, end: date) -> dict:
    """Per-day and per-week rates for one member between two China dates, inclusive.
    member: {"messages": [(timestamp_ms, msg_type)] sent in her own room,
    "lives": archive rows, "moods": [[session_start_ms, emotion, valence, topics]]}."""
    start_ms, end_ms = _day_start_ms(start), _day_start_ms(end + timedelta(days=1))
    days = (end - start).days + 1
    kinds: Counter = Counter()
    active_days = set()
    for timestamp_ms, message_type in member["messages"]:
        if start_ms <= timestamp_ms < end_ms:
            kinds[message_type] += 1
            active_days.add((timestamp_ms - start_ms) // DAY_MS)
    lives = [live for live in member["lives"] if start_ms <= live[1] < end_ms]
    active_days.update((live[1] - start_ms) // DAY_MS for live in lives)
    replies = kinds["REPLY"] + kinds["AUDIO_REPLY"]
    text_messages = kinds["TEXT"] + replies
    metrics = {
        "live_hours_per_week": sum(live[3] for live in lives) / 3600 / days * 7,
        "lives_per_week": len(lives) / days * 7,
        "messages_per_day": sum(kinds.values()) / days,
        "active_day_share": len(active_days) / days,
        "replies_per_day": replies / days,
        "reply_share": replies / text_messages if text_messages else 0.0,
        "gift_replies_per_day": (kinds["GIFTREPLY"] + kinds["AUDIO_GIFT_REPLY"]) / days,
        "flips_per_day": (kinds["FLIPCARD"] + kinds["FLIPCARD_AUDIO"] + kinds["FLIPCARD_VIDEO"]) / days,
    }
    moods = [mood for mood in member["moods"] if start_ms <= mood[0] < end_ms]
    if len(moods) >= MIN_MOOD_SESSIONS:
        metrics["good_mood_share"] = sum(mood[2] > 0 for mood in moods) / len(moods)
        metrics["fan_topic_share"] = sum("粉丝互动" in mood[3] for mood in moods) / len(moods)
    return metrics


def _average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        tie_end = position
        while tie_end + 1 < len(order) and values[order[tie_end + 1]] == values[order[position]]:
            tie_end += 1
        for index in order[position:tie_end + 1]:
            ranks[index] = (position + tie_end) / 2 + 1
        position = tie_end + 1
    return ranks


def _pearson(first: list[float], second: list[float]) -> float:
    mean_first, mean_second = sum(first) / len(first), sum(second) / len(second)
    spread = (sum((value - mean_first) ** 2 for value in first)
              * sum((value - mean_second) ** 2 for value in second)) ** 0.5
    if not spread:
        return 0.0
    return sum((a - mean_first) * (b - mean_second) for a, b in zip(first, second, strict=True)) / spread


def spearman(first: list[float], second: list[float]) -> dict:
    """Rank correlation with a two-sided permutation p-value."""
    first_ranks, second_ranks = _average_ranks(first), _average_ranks(second)
    rho = _pearson(first_ranks, second_ranks)
    generator = random.Random(0)
    shuffled = second_ranks[:]
    as_extreme = 0
    for _ in range(SHUFFLES):
        generator.shuffle(shuffled)
        if abs(_pearson(first_ranks, shuffled)) >= abs(rho) - 1e-12:
            as_extreme += 1
    return {"rho": round(rho, 2), "p": round(as_extreme / SHUFFLES, 3), "n": len(first)}


def _correlations(goodness: dict[str, float], metrics_by_member: dict[str, dict]) -> dict:
    """goodness: member name -> a number that is higher for a better result.
    The strongest correlations come first."""
    correlations = {}
    for key, label in METRICS:
        names = [name for name in goodness if key in metrics_by_member[name]]
        if len(names) >= MIN_MEMBERS:
            correlations[key] = {"label": label, **spearman([goodness[name] for name in names],
                                                            [metrics_by_member[name][key] for name in names])}
    return dict(sorted(correlations.items(), key=lambda item: (-abs(item[1]["rho"]), item[1]["p"])))


def analyze(members: list[dict], elections: list[dict], data_end: date) -> dict:
    """members: [{"name", "team", "messages", "lives", "moods"}], see window_metrics."""
    elections = sorted(elections, key=lambda election: election["year"])
    by_name = {member["name"]: member for member in members}
    analyzed = []
    season_metrics: list[dict[str, dict]] = []
    ranks: list[dict[str, int]] = []
    cycle_metrics: dict[str, dict] = {}
    for index, election in enumerate(elections):
        vote_start, vote_end = date.fromisoformat(election["vote_start"]), date.fromisoformat(election["vote_end"])
        year_start = date(election["year"], 1, 1)
        cycle_start = (date.fromisoformat(elections[index - 1]["vote_end"]) + timedelta(days=1)
                       if index else year_start)
        candidates = [name for name in election["candidates"] if name in by_name]
        election_ranks = {name: (election["ranks"].get(name) or [UNRANKED])[0] for name in candidates}
        cycle_metrics = {name: window_metrics(by_name[name], cycle_start, vote_end) for name in candidates}
        after_end = vote_end + timedelta(days=AFTER_DAYS)
        before = {name: window_metrics(by_name[name], year_start, vote_start - timedelta(days=1)) for name in candidates}
        during = {name: window_metrics(by_name[name], vote_start, vote_end) for name in candidates}
        after = ({name: window_metrics(by_name[name], vote_end + timedelta(days=1), after_end) for name in candidates}
                 if after_end <= data_end else {})
        ramp = {}
        for key in RAMP_METRICS:
            compared = [name for name in candidates if before[name][key] and during[name][key]]
            during_vs_before = [during[name][key] / before[name][key] for name in compared]
            after_vs_during = [after[name][key] / during[name][key] for name in compared if after]
            if during_vs_before:
                ramp[key] = {
                    "n": len(during_vs_before),
                    "during_vs_before": round(median(during_vs_before), 2),
                    "up": sum(ratio > 1 for ratio in during_vs_before),
                    "after_vs_during": round(median(after_vs_during), 2) if after_vs_during else None,
                    "down": sum(ratio < 1 for ratio in after_vs_during),
                }
        analyzed.append({
            "year": election["year"],
            "vote_start": election["vote_start"],
            "vote_end": election["vote_end"],
            "cycle_start": cycle_start.isoformat(),
            "candidates": len(candidates),
            "ranked": sum(rank < UNRANKED for rank in election_ranks.values()),
            "correlations": _correlations({name: -rank for name, rank in election_ranks.items()}, cycle_metrics),
            "ramp": ramp,
        })
        ranks.append(election_ranks)
        season_metrics.append({name: window_metrics(by_name[name], year_start, vote_end) for name in candidates})

    change = None
    if len(elections) >= 2:
        both = [name for name in ranks[-1] if name in ranks[-2]]
        changes = {}
        for name in both:
            earlier, later = season_metrics[-2][name], season_metrics[-1][name]
            changes[name] = {key: (later[key] - earlier[key]) / (later[key] + earlier[key])
                             for key in later if key in earlier and later[key] + earlier[key]}
        change = {
            "from": elections[-2]["year"],
            "to": elections[-1]["year"],
            "members": len(both),
            "correlations": _correlations({name: ranks[-2][name] - ranks[-1][name] for name in both}, changes),
        }

    rows = []
    for member in members:
        row = {"name": member["name"], "team": member["team"],
               "ranks": {str(election["year"]): election_ranks.get(member["name"])
                         for election, election_ranks in zip(elections, ranks, strict=True)}}
        for key in ("live_hours_per_week", "messages_per_day", "replies_per_day", "good_mood_share"):
            value = cycle_metrics.get(member["name"], {}).get(key)
            row[key] = None if value is None else round(value, 2)
        if any(row["ranks"].values()):
            rows.append(row)
    rows.sort(key=lambda row: (row["ranks"][str(elections[-1]["year"])] or 999, row["name"]))
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "data_end": data_end.isoformat(),
        "members_scanned": len(members),
        "unranked": UNRANKED,
        "metrics": [{"key": key, "label": label} for key, label in METRICS],
        "elections": analyzed,
        "change": change,
        "members": rows,
    }


def load_members(archive: Database, settings: Settings) -> list[dict]:
    members = []
    for member in AnnualReportRepository(archive, settings).list_members():
        lives = load_archive(archive, member.pocket_id, "lives")
        messages = load_archive(archive, member.pocket_id, "messages")
        if lives is None or messages is None:
            continue
        members.append({
            "name": member.name,
            "team": f"{member.group_name} {member.team_name}".strip(),
            "messages": [(row[0], row[3]) for row in messages["rows"] if row[1] == member.name],
            "lives": lives,
            "moods": load_archive(archive, member.pocket_id, "moods") or [],
        })
    return members


def main() -> None:
    settings = Settings()
    members = load_members(archive_database(settings), settings)
    elections = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))["elections"]
    result = analyze(members, elections, china_today())
    main_database = Database(settings.database_path)
    main_database.initialize()
    with main_database.connect() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO election_analysis (id, result_json, generated_at) VALUES (1, ?, ?)",
            (json.dumps(result, ensure_ascii=False), result["generated_at"]),
        )
    for election in result["elections"]:
        print(f"{election['year']}: {election['candidates']} candidates scanned, {election['ranked']} ranked", flush=True)
        for key, label in METRICS:
            if key in election["correlations"]:
                print(f"  {label}: {election['correlations'][key]}", flush=True)


if __name__ == "__main__":
    main()
