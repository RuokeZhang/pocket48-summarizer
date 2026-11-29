import json
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from pocket48_summarizer.annual_report import ReportMember
from pocket48_summarizer.annual_report_stats import AliasWindow, RoomMessage
from pocket48_summarizer.app import create_app
from pocket48_summarizer.member_report import (
    add_intimacy,
    add_mood_percentiles,
    add_mood_scores,
    add_percentiles,
    build_member_report,
    duration_seconds,
    live_aggregate,
    member_danmaku_visits,
    month_windows,
    same_day_last_year,
)
from pocket48_summarizer.services import ApplicationServices

CHINA = ZoneInfo("Asia/Shanghai")
YANG_YE = ReportMember("407126", "杨晔", "SNH48", "TEAM X", True)
CHEN_LIN = ReportMember("1001", "陈琳", "SNH48", "TEAM X", True)
YU_JIAWEI = ReportMember("1002", "禹佳蔚", "SNH48", "TEAM X", True)


def ms(year, month, day, hour=21, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=CHINA).timestamp() * 1000)


def test_helpers():
    assert duration_seconds("02:24:43") == 8683
    assert duration_seconds("") == 0
    assert same_day_last_year(date(2028, 2, 29)) == date(2027, 2, 28)
    assert month_windows(date(2025, 11, 1), date(2026, 1, 5)) == [
        ("2025-11-01", "2025-11-30"), ("2025-12-01", "2025-12-31"), ("2026-01-01", "2026-01-31"),
    ]


def test_live_aggregate_counts_speech_and_gifts():
    aggregate = live_aggregate([
        (1000, "粉丝A", "晚上好"),
        (2000, "粉丝A", "送给杨晔 2个高级马卡龙"),
        (3000, "粉丝B", "进入直播间"),
        (4000, "粉丝B", "好可爱"),
    ])
    assert aggregate["lines"] == 2
    assert aggregate["authors"] == Counter({"粉丝A": 1, "粉丝B": 1})
    assert aggregate["gift_senders"] == Counter({("粉丝A", "高级马卡龙"): 2})


def test_member_danmaku_visits_use_the_nickname_in_use_at_the_time():
    started = ms(2026, 3, 1)
    alias_index = {
        "otter king": [("1001", AliasWindow("otter king", started - 1000, started + 60_000))],
        "snh48-杨晔": [("407126", AliasWindow("snh48-杨晔", 0, float("inf")))],
    }
    lines = [
        (10_000, "Otter King", "杨晔！"),
        (120_000, "Otter King", "窗口外的同名粉丝"),
        (20_000, "SNH48-杨晔", "主播自己"),
        (30_000, "路人", "hi"),
    ]
    assert member_danmaku_visits(lines, started, alias_index, "407126") == Counter({("1001", "2026-03-01"): 1})


def test_build_member_report_compares_with_the_same_days_last_year():
    lives = [
        ["L0", ms(2025, 6, 1, 22), "去年", 3600, 1],
        ["L9", ms(2025, 12, 1, 22), "去年同期之后", 9000, 1],
        ["L1", ms(2026, 4, 17, 23), "我来啦", 7200, 1],
        ["L2", ms(2026, 5, 2, 20), "电台", 1800, 2],
    ]
    aggregates = {
        "L0": {"lines": 5, "authors": Counter({"汉堡": 5}), "gift_senders": Counter()},
        "L1": {"lines": 9, "authors": Counter({"汉堡": 6, "蓝风": 3}),
               "gift_senders": Counter({("蓝风", "迷迭音浪"): 2})},
    }
    messages = [
        RoomMessage(ms(2026, 4, 18, 1), "杨晔", "SNH48-杨晔", "TEXT", "可恶 哈哈哈"),
        RoomMessage(ms(2026, 4, 19, 1), "杨晔", "SNH48-杨晔", "REPLY",
                    json.dumps({"replyInfo": {"replyName": "蓝风", "text": "可恶"}})),
        RoomMessage(ms(2026, 4, 20, 1), "杨晔", "SNH48-杨晔", "AUDIO", json.dumps({"dur": 120000})),
        RoomMessage(ms(2026, 4, 21, 1), "陈琳", "SNH48-杨晔", "TEXT", "在别人房间的不算"),
        RoomMessage(ms(2025, 4, 21, 1), "杨晔", "SNH48-杨晔", "TEXT", "可恶"),
    ]
    room_fans = {"2026-04": {"9": ["小饼", 7], "8": ["汉堡", 2]}, "2025-04": {"9": ["旧名", 1]}}
    room_gifts = {"2026-04": {"9": ["小饼", {"夜蝶": 1, "迷迭音浪": 1}]}}
    live_ranks = {"L1": [["9", "小饼", 500], ["7", "蓝风", 300]], "L0": [["7", "蓝风", 100]]}
    interactions = {
        "room_to": {"1001": Counter({"2026-03-01": 2})},
        "room_from": {"1001": Counter({"2025-03-01": 5, "2026-03-02": 1}), "1002": Counter({"2026-03-01": 1})},
        "danmaku_to": {}, "danmaku_from": {"1002": Counter({"2026-03-03": 4})}, "mention": {},
    }
    report = build_member_report(
        member=YANG_YE, data_end=date(2026, 11, 28), lives=lives,
        live_aggregates=aggregates, messages=messages, room_fans_by_month=room_fans,
        room_gifts_by_month=room_gifts, live_ranks=live_ranks, interactions=interactions,
        partner_names={"1001": CHEN_LIN, "1002": YU_JIAWEI},
        background_texts=["今天好累"] * 50, gift_table={"prices": {"夜蝶": 1500}, "scores": {"迷迭音浪": 9.0}},
        live_topics={"L1": ["真心话", "公演"]},
        moods=[[ms(2026, 4, 18, 1), "开心", 1, ["日常生活"]]] * 4 + [[ms(2026, 4, 19, 1), "疲惫", -1, ["排练工作"]]]
        + [[ms(2026, 5, 1, 1), "平静", 0, ["饮食"]], [ms(2025, 4, 21, 1), "开心", 2, ["饮食"]]],
        topic_summaries={"日常生活": "睡觉犯困、点外卖"},
    )
    totals, last = report["totals"], report["last_year"]
    assert (totals["lives"], totals["radio_lives"], totals["live_minutes"]) == (2, 1, 150)
    assert (totals["danmaku"], totals["fans"], totals["room"], totals["replies"]) == (9, 2, 3, 1)
    assert (totals["room_fans"], totals["room_fan_messages"], totals["voice_minutes"]) == (2, 9, 2)
    assert (last["totals"]["lives"], last["totals"]["room"], last["totals"]["room_fans"]) == (1, 1, 1)
    assert report["longest_live"]["title"] == "我来啦" and report["longest_live"]["topics"] == ["真心话", "公演"]
    assert last["longest_live"]["minutes"] == 60
    assert report["top_lives"][0]["lines"] == 9
    assert report["room_top_fans"][0] == {"name": "小饼", "count": 7}
    gifts = report["gifts"]
    assert (gifts["live_chicken"], gifts["room_chicken"], gifts["chicken_total"]) == (800, 1500, 2300)
    assert gifts["chicken_fans"][0] == {"name": "小饼", "count": 2000}
    assert (gifts["live_score"], gifts["room_score"]) == (18.0, 9.0)
    assert last["gifts"]["chicken_total"] == 100
    assert report["phrases"]["items"] == [] or "last_year" in report["phrases"]["items"][0]
    assert [(row["name"], row["total"], row["last_year_total"]) for row in report["partners"]] == [
        ("禹佳蔚", 5, 0), ("陈琳", 3, 5)]
    moods = report["moods"]
    assert moods["sessions"] == 6 and moods["emotions"][0] == {"name": "开心", "count": 4, "share": 66.7}
    assert moods["monthly"][3] == {"month": "2026-04", "sessions": 5, "mean": 0.6, "good_share": 80}
    assert moods["monthly"][4] == {"month": "2026-05", "sessions": 1, "mean": None, "good_share": None}
    assert (moods["mean"], last["moods"]["mean"]) == (0.5, None)
    assert last["moods"]["sessions"] == 1
    assert moods["topics"][0] == {"name": "日常生活", "share": 66.7, "summary": "睡觉犯困、点外卖"}
    assert moods["topics"][1]["summary"] == ""
    assert [topic["share"] for topic in moods["topics"]] == [66.7, 16.7, 16.7]


def test_add_percentiles_against_everyone_and_the_team():
    def report(name, team, minutes):
        return {"member_name": name, "group_name": "SNH48", "team_name": team,
                "totals": {"live_minutes": minutes, "room": minutes, "replies": 0},
                "longest_live": {"minutes": minutes}}
    reports = [report("A", "X", 300), report("B", "X", 100), report("C", "NII", 200), report("D", "NII", 400)]
    add_percentiles(reports)
    assert reports[0]["percentiles"]["live_minutes"] == {"all": 66, "team": 100, "team_size": 2}
    assert reports[1]["percentiles"]["room"]["all"] == 0
    assert reports[1]["percentiles"]["replies"]["all"] == 0
    # A member whose room is missing from the archive is left out of the room comparisons.
    missing_room = report("E", "X", 500)
    missing_room["totals"]["room"] = 0
    add_percentiles([*reports, missing_room])
    assert reports[0]["percentiles"]["room"]["all"] == 66
    assert reports[0]["percentiles"]["live_minutes"]["all"] == 50


def test_add_mood_percentiles_compares_members_with_mood_labels():
    def report(stage_share, tired_share):
        return {"moods": {
            "topics": [{"name": "公演舞台", "share": stage_share}, {"name": "饮食", "share": 100 - stage_share}],
            "emotions": [{"name": "疲惫", "count": 1, "share": tired_share}],
        }}
    reports = [report(30.0, 5.0), report(10.0, 15.0), report(20.0, 10.0), {"moods": None}]
    add_mood_percentiles(reports)
    assert [reports[index]["moods"]["topics"][0]["beats"] for index in range(3)] == [100, 0, 50]
    assert [reports[index]["moods"]["emotions"][0]["beats"] for index in range(3)] == [0, 100, 50]
    assert reports[0]["moods"]["members_compared"] == 3
    assert reports[3]["moods"] is None


def test_add_mood_scores_rank_months_against_every_members_months():
    def period(year_mean, month_means):
        return {"mean": year_mean, "monthly": [
            {"month": f"2026-{index:02d}", "mean": mean, "good_share": None if mean is None else round(100 - 100 * mean)}
            for index, mean in enumerate(month_means, start=1)]}
    reports = [
        {"moods": period(0.3, [0.1, 0.5, None]), "last_year": {"moods": period(0.2, [0.2])}},
        {"moods": period(0.1, [0.3, 0.4, 0.0]), "last_year": {"moods": period(None, [])}},
        {"moods": None},
    ]
    add_mood_scores(reports)
    assert [month["score"] for month in reports[0]["moods"]["monthly"]] == [20, 100, None]
    assert [month["score"] for month in reports[1]["moods"]["monthly"]] == [60, 80, 0]
    assert [month["good_beats"] for month in reports[1]["moods"]["monthly"]] == [40, 20, 100]
    assert reports[0]["moods"]["monthly"][2]["good_beats"] is None
    assert reports[0]["last_year"]["moods"]["monthly"][0]["score"] == 40
    assert (reports[0]["moods"]["score"], reports[0]["last_year"]["moods"]["score"]) == (100, 50)
    assert (reports[1]["moods"]["score"], reports[1]["last_year"]["moods"]["score"]) == (0, None)
    assert "mean" not in reports[0]["moods"] and "mean" not in reports[0]["moods"]["monthly"][0]


def test_add_intimacy_ranks_by_the_partners_share_not_the_count():
    def report(member_id, name, mutual):
        return {"member_pocket_id": member_id, "member_name": name, "group_name": "SNH48", "team_name": "TEAM X",
                "mutual": mutual}
    # 陈琳 visits everyone, so 100 visits with 杨晔 are a small part of hers; 王睿琦 visits few people.
    reports = [
        report("407126", "杨晔", {"1001": 100, "1003": 20, "1004": 4}),
        report("1001", "陈琳", {"407126": 100, "1003": 30, "1004": 870}),
        report("1003", "王睿琦", {"407126": 20, "1001": 30}),
        report("1004", "杨冰怡", {"407126": 4, "1001": 870}),
    ]
    add_intimacy(reports)
    assert [(row["name"], row["count"], row["share"]) for row in reports[0]["intimacy"]] == [
        ("王睿琦", 20, 40.0), ("陈琳", 100, 10.0)]
    assert [row["name"] for row in reports[2]["intimacy"]] == ["杨晔", "陈琳"]
    assert all("mutual" not in report for report in reports)


def test_member_report_page_and_api(settings, repository):
    result = {"kind": "member", "member_name": "杨晔", "group_name": "SNH48", "team_name": "TEAM X"}
    with repository.database.connect() as connection:
        connection.execute(
            "INSERT INTO member_reports VALUES ('407126', '2026', '杨晔', ?, '2026-11-28')",
            (json.dumps(result, ensure_ascii=False),),
        )
    app = create_app(settings, ApplicationServices(repository=repository))
    with TestClient(app) as client:
        assert 'id="member-report-select"' not in client.get("/report").text
        assert 'id="member-report-select"' in client.get("/report/member").text
        page = client.get("/report/member/407126")
        assert page.status_code == 200 and 'data-member-id="407126"' in page.text
        assert client.get("/api/member-reports/407126").json()["member_name"] == "杨晔"
        assert client.get("/api/member-reports/1").status_code == 404
        assert client.get("/report/member/1").status_code == 404
