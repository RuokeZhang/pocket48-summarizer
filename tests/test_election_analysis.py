import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from pocket48_summarizer.app import create_app
from pocket48_summarizer.election_analysis import UNRANKED, analyze, spearman, window_metrics
from pocket48_summarizer.services import ApplicationServices

CHINA = ZoneInfo("Asia/Shanghai")


def ms(year, month, day, hour=21):
    return int(datetime(year, month, day, hour, tzinfo=CHINA).timestamp() * 1000)


def member(name, live_hours_each_week):
    """A member who posts one message every day of 2025 and 2026 and streams once a week."""
    days = [date(2025, 1, 1) + timedelta(days=offset) for offset in range(730)]
    messages = [(ms(day.year, day.month, day.day), "TEXT") for day in days]
    lives = [[f"{name}-{day}", ms(day.year, day.month, day.day), "播", live_hours_each_week * 3600, 1]
             for day in days[::7]]
    return {"name": name, "team": "SNH48 TEAM X", "messages": messages, "lives": lives, "moods": []}


def test_spearman_handles_perfect_order_and_ties():
    assert spearman([1, 2, 3, 4, 5, 6, 7, 8], [10, 20, 30, 40, 50, 60, 70, 80])["rho"] == 1.0
    assert spearman([1, 2, 3, 4, 5, 6, 7, 8], [8, 7, 6, 5, 4, 3, 2, 1])["rho"] == -1.0
    tied = spearman([1, 1, 1, 1, 2, 2, 2, 2], [5, 5, 5, 5, 5, 5, 5, 5])
    assert tied["rho"] == 0.0 and tied["p"] == 1.0 and tied["n"] == 8


def test_window_metrics_counts_only_the_window():
    yang_ye = {
        "messages": [(ms(2026, 6, 1), "TEXT"), (ms(2026, 6, 1), "REPLY"), (ms(2026, 6, 2), "GIFTREPLY"),
                     (ms(2026, 7, 1), "TEXT")],
        "lives": [["L1", ms(2026, 6, 3), "播", 7200, 1], ["L2", ms(2026, 7, 3), "播", 3600, 1]],
        "moods": [[ms(2026, 6, 1), "开心", 1, ["粉丝互动"]]] * 20 + [[ms(2026, 6, 2), "疲惫", -1, ["日常生活"]]] * 20,
    }
    metrics = window_metrics(yang_ye, date(2026, 6, 1), date(2026, 6, 7))
    assert metrics["messages_per_day"] == 3 / 7
    assert metrics["replies_per_day"] == 1 / 7 and metrics["reply_share"] == 0.5
    assert metrics["gift_replies_per_day"] == 1 / 7
    assert metrics["live_hours_per_week"] == 2.0 and metrics["lives_per_week"] == 1.0
    assert metrics["active_day_share"] == 3 / 7
    assert metrics["good_mood_share"] == 0.5 and metrics["fan_topic_share"] == 0.5
    assert "good_mood_share" not in window_metrics(yang_ye, date(2026, 7, 1), date(2026, 7, 7))


def test_analyze_links_activity_to_rank():
    names = [f"成员{index}" for index in range(1, 11)]
    # 成员1 streams the most and ranks first; 成员10 streams the least and is unranked.
    members = [member(name, live_hours_each_week=11 - index) for index, name in enumerate(names, start=1)]
    ranks = {name: [index, 1000.0 / index] for index, name in enumerate(names[:9], start=1)}
    elections = [
        {"year": 2025, "vote_start": "2025-05-31", "vote_end": "2025-08-02", "candidates": names, "ranks": ranks},
        {"year": 2026, "vote_start": "2026-05-30", "vote_end": "2026-08-08", "candidates": names[:9], "ranks": ranks},
    ]
    result = analyze(members, elections, date(2026, 11, 28))
    first, second = result["elections"]
    assert (first["candidates"], first["ranked"], first["cycle_start"]) == (10, 9, "2025-01-01")
    assert (second["candidates"], second["ranked"], second["cycle_start"]) == (9, 9, "2025-08-03")
    assert list(first["correlations"])[0] == "live_hours_per_week"
    assert first["correlations"]["live_hours_per_week"]["rho"] == 1.0
    assert first["correlations"]["live_hours_per_week"]["p"] < 0.05
    assert first["correlations"]["messages_per_day"]["rho"] == 0.0
    assert "good_mood_share" not in first["correlations"]
    assert first["ramp"]["messages_per_day"] == {
        "n": 10, "during_vs_before": 1.0, "up": 0, "after_vs_during": 1.0, "down": 0}
    assert result["change"]["members"] == 9
    assert result["members"][0]["name"] == "成员1" and result["members"][0]["ranks"] == {"2025": 1, "2026": 1}
    assert result["members"][-1]["ranks"] == {"2025": UNRANKED, "2026": None}


def test_election_page(settings, repository):
    app = create_app(settings, ApplicationServices(repository=repository))
    with TestClient(app) as client:
        assert "总选分析还没有生成" in client.get("/report/election").text
        names = [f"成员{index}" for index in range(1, 11)]
        members = [member(name, live_hours_each_week=11 - index) for index, name in enumerate(names, start=1)]
        elections = [{"year": 2026, "vote_start": "2026-05-30", "vote_end": "2026-08-08", "candidates": names,
                      "ranks": {name: [index, None] for index, name in enumerate(names[:9], start=1)}}]
        with repository.database.connect() as connection:
            connection.execute(
                "INSERT INTO election_analysis VALUES (1, ?, '2026-11-28T00:00:00+00:00')",
                (json.dumps(analyze(members, elections, date(2026, 11, 28)), ensure_ascii=False),),
            )
        page = client.get("/report/election").text
        assert "2026 年总选：积极度和排名" in page and "每周直播小时数" in page
        assert "成员10" in page and "66 名以外" in page
        assert 'href="/report/election" class="is-active"' in page
