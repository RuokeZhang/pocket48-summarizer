import asyncio
import base64
import io
import json
from collections import Counter
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from PIL import Image

from pocket48_summarizer.annual_report import ReportMember
from pocket48_summarizer.annual_report_stats import AliasWindow, RoomMessage
from pocket48_summarizer.app import create_app
from pocket48_summarizer.db import Database
from pocket48_summarizer.member_report import (
    add_intimacy,
    add_mood_percentiles,
    add_mood_scores,
    add_percentiles,
    average_time_of_day,
    build_member_report,
    duration_seconds,
    fan_activity,
    fan_identities,
    fan_overlap,
    fan_points,
    friend_circles,
    interaction_rankings,
    live_aggregate,
    points_oshi,
    same_owner_accounts,
    member_danmaku_visits,
    month_windows,
    recent_months_start,
    scan_member_messages,
    own_room_messages,
    same_day_last_year,
    score_catchphrases,
    super_buddies,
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
    assert average_time_of_day([23 * 60, 60]) == "00:00"
    assert average_time_of_day([20 * 60, 23 * 60]) == "21:30"
    assert average_time_of_day([]) is None
    assert month_windows(date(2025, 11, 1), date(2026, 1, 5)) == [
        ("2025-11-01", "2025-11-30"), ("2025-12-01", "2025-12-31"), ("2026-01-01", "2026-01-31"),
    ]


def test_fan_identities_merge_a_renamed_fan_but_not_a_shared_nickname():
    lives = [["L1", ms(2026, 3, 1), "播", 3600, 1], ["L2", ms(2026, 9, 1), "播", 3600, 1]]
    room_fans = {"2026-01": {"9": ["发大财我本人", 3], "7": ["路人", 1]}, "2026-06": {"9": ["是财财呀", 5], "8": ["路人", 2]}}
    live_ranks = {"L2": [["9", "财财呀", 100]]}
    account_by_name, newest_name = fan_identities(lives, room_fans, {}, live_ranks)
    assert {name: account_by_name[name] for name in ("发大财我本人", "是财财呀", "财财呀")} == {
        "发大财我本人": "9", "是财财呀": "9", "财财呀": "9"}
    assert newest_name["9"] == "财财呀"
    # Two different accounts once used "路人", so it is not merged into either.
    assert "路人" not in account_by_name


def test_fan_identities_use_the_archives_nickname_history():
    lives = [["L1", ms(2026, 3, 1), "播", 3600, 1]]
    room_fans = {"2026-01": {"921059": ["獬廌_", 3]}}
    # 7885 only ever showed in danmaku; the archive says UID 921059 used it.
    history = {"921059": [["7885", ms(2026, 2, 13)], ["獬廌_", ms(2024, 6, 20)]], "5": [["别人", ms(2026, 1, 1)]]}
    account_by_name, newest_name = fan_identities(lives, room_fans, {}, {}, history)
    assert account_by_name["7885"] == "921059"
    assert "别人" not in account_by_name
    assert newest_name["921059"] == "7885"

    # A deleted account keeps her last real nickname rather than 找不到用户.
    _, deleted = fan_identities(lives, {"2026-01": {"7": ["是爬爬呀sppy", 3]}, "2026-06": {"7": ["找不到用户", 1]}}, {}, {})
    assert deleted["7"] == "是爬爬呀sppy"


def test_top_by_account_merges_emoji_variants_of_a_fans_nickname():
    from pocket48_summarizer.member_report import _top_by_account
    account_by_name = {"獬廌_": "921059", "💚獬廌_🐟": "921059", "静心💚Sonic🐟": "5"}
    newest_name = {"921059": "獬廌_", "5": "静心💚Sonic🐟"}
    # 獬廌_💚 only appeared in danmaku; without emoji it matches only UID 921059's nicknames.
    top = _top_by_account(Counter({"獬廌_": 8717, "獬廌_💚": 1450, "静心💚Sonic🐟": 2260}), account_by_name, newest_name)
    assert top[0] == {"name": "獬廌_", "count": 10167}
    assert [row["name"] for row in top] == ["獬廌_", "静心💚Sonic🐟"]


def test_own_room_messages_claims_an_unnamed_busiest_room():
    messages = [
        RoomMessage(ms(2026, 4, 18), "未知房间", "SNH48-张婷婷", "TEXT", "早"),
        RoomMessage(ms(2026, 4, 19), "未知房间", "SNH48-张婷婷", "TEXT", "晚安"),
        RoomMessage(ms(2026, 4, 20), "曹可甜", "SNH48-张婷婷", "TEXT", "来串门"),
    ]
    owners = [message.room_owner for message in own_room_messages("张婷婷", messages, {"张婷婷", "曹可甜"})]
    assert owners == ["张婷婷", "张婷婷", "曹可甜"]
    visiting = [RoomMessage(ms(2026, 4, 18), "曹可甜", "SNH48-张婷婷", "TEXT", "来串门")]
    assert own_room_messages("张婷婷", visiting, {"张婷婷", "曹可甜"}) == visiting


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
        emotion_summaries={"疲惫": "排练到深夜"},
        monthly_events={"2026-04": "生日公演", "2025-04": "去年的事"},
    )
    totals, last = report["totals"], report["last_year"]
    assert (totals["lives"], totals["radio_lives"], totals["live_minutes"]) == (2, 1, 150)
    assert (totals["danmaku"], totals["fans"], totals["room"], totals["replies"]) == (9, 2, 3, 1)
    assert (totals["room_fans"], totals["room_fan_messages"], totals["voice_minutes"]) == (2, 9, 2)
    # First activity on 2026-04-17 (a live), last on 2026-05-02.
    assert totals["presence_days"] == 16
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
    assert moods["sessions"] == 6 and moods["emotions"][0] == {"name": "开心", "count": 4, "share": 66.7, "summary": ""}
    assert [emotion["summary"] for emotion in moods["emotions"] if emotion["name"] == "疲惫"] == ["排练到深夜"]
    assert report["events"] == [{"month": "2026-04", "text": "生日公演"}]
    assert report["average_start"] == "21:30"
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
    # 武博涵 is left out of everyone's comparisons.
    add_percentiles([*reports, report("武博涵", "X", 9000)])
    assert reports[0]["percentiles"]["live_minutes"] == {"all": 66, "team": 100, "team_size": 2}
    # Per day, a newcomer with 100 minutes in 10 days is ahead of a member with 300 in 300.
    newcomer, veteran = report("新人", "X", 100), report("老人", "X", 300)
    newcomer["totals"]["presence_days"], veteran["totals"]["presence_days"] = 10, 300
    add_percentiles([newcomer, veteran])
    assert (newcomer["percentiles"]["live_minutes"]["all"], newcomer["percentiles"]["live_minutes_daily"]["all"]) == (0, 100)


def test_score_catchphrases_keeps_phrases_she_says_more_than_others():
    texts = ["可恶 又下雨", "可恶", "好可恶啊", "可恶可恶", "真可恶", "今天也加油", "今天好累", "今天吃啥", "今天直播", "今天排练"]
    result = score_catchphrases(["可恶", "今天", "没出现过", "好可恶"], texts, ["可恶"], ["今天天气不错"] * 20 + ["晚安"] * 20)
    # 今天 is as common for everyone else, 没出现过 never appears, 好可恶 is too rare.
    assert result["items"] == [{"phrase": "可恶", "total": 5, "lift": 20.0, "last_year": 1}]


def test_interaction_rankings_count_visits_between_members():
    interactions = {
        "407126": {"room_to": {"1001": Counter({"2026-03-01": 2, "2025-03-01": 9})}, "room_from": {},
                   "danmaku_to": {"1001": Counter({"2026-03-02": 3}), "1002": Counter({"2026-03-02": 1})}, "danmaku_from": {}},
        "1001": {"room_to": {}, "room_from": {"407126": Counter({"2026-03-01": 2})},
                 "danmaku_to": {}, "danmaku_from": {"407126": Counter({"2026-03-02": 3})}},
        "1002": {"room_to": {}, "room_from": {}, "danmaku_to": {}, "danmaku_from": {"407126": Counter({"2026-03-02": 1})}},
    }
    boards = interaction_rankings(interactions, {"407126": YANG_YE, "1001": CHEN_LIN, "1002": YU_JIAWEI},
                                  date(2026, 1, 1), date(2026, 11, 28))
    by_title = {board["title"]: [(row["name"], row["count"], row["members"]) for row in board["rows"]] for board in boards}
    assert by_title["最爱串门"] == [("杨晔", 6, 2)]
    assert by_title["最受欢迎"] == [("陈琳", 5, 1), ("禹佳蔚", 1, 1)]
    assert by_title["最爱去别人直播间"] == [("杨晔", 4, 2)]
    assert by_title["房间最热闹"] == [("陈琳", 2, 1)]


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
    def report(member_id, name, mutual, team_name="TEAM X"):
        return {"member_pocket_id": member_id, "member_name": name, "group_name": "SNH48", "team_name": team_name,
                "mutual": mutual}
    # 陈琳 visits everyone, so 100 visits with 杨晔 are a small part of hers; 王睿琦 visits few people.
    reports = [
        report("407126", "杨晔", {"1001": 100, "1003": 20, "1004": 4}),
        report("1001", "陈琳", {"407126": 100, "1003": 30, "1004": 870}),
        report("1003", "王睿琦", {"407126": 20, "1001": 30}, team_name="TEAM HII"),
        report("1004", "杨冰怡", {"407126": 4, "1001": 870}),
    ]
    add_intimacy(reports)
    assert [(row["name"], row["count"], row["share"]) for row in reports[0]["intimacy"]] == [
        ("王睿琦", 20, 40.0), ("陈琳", 100, 10.0)]
    assert [row["name"] for row in reports[2]["intimacy"]] == ["杨晔", "陈琳"]
    # 杨晔's own team has 104 visits with her out of its members' 1874; TEAM HII has 20 out of 50.
    assert [(row["team_name"], row["count"], row["share"], row["own"]) for row in reports[0]["team_intimacy"]] == [
        ("TEAM HII", 20, 40.0, False), ("TEAM X", 104, 5.5, True)]
    assert all("mutual" not in report for report in reports)


def test_member_report_page_and_api(settings, repository):
    full_size_avatar = io.BytesIO()
    Image.new("RGB", (240, 240), "#F49AB0").save(full_size_avatar, format="JPEG")
    members = [
        ("407126", "杨晔", "SNH48", "TEAM X",
         "data:image/jpeg;base64," + base64.b64encode(full_size_avatar.getvalue()).decode()),
        ("1005", "新人", "SNH48", "预备生", None),
        ("1008", "许佳琪", "SNH48", "TEAM SII", None),
        ("1009", "蒋舒婷", "SNH48", "TEAM HII", None),
        ("1010", "胡晓慧", "SNH48", "TEAM NII", None),
        ("1006", "王嘉瑜", "CKG48", "TEAM C", None),
        ("1007", "朱怡欣", "GNZ48", "TEAM Z", None),
    ]
    with repository.database.connect() as connection:
        for pocket_id, name, group_name, team_name, avatar in members:
            result = {"kind": "member", "member_name": name, "group_name": group_name, "team_name": team_name,
                      "member_avatar": avatar}
            connection.execute(
                "INSERT INTO member_reports VALUES (?, '2026', ?, ?, '2026-11-28')",
                (pocket_id, name, json.dumps(result, ensure_ascii=False)),
            )
    app = create_app(settings, ApplicationServices(repository=repository))
    with TestClient(app) as client:
        assert 'class="member-card"' not in client.get("/report").text
        picker = client.get("/report/member").text
        assert 'href="/report/member/407126"' in picker and "<select" not in picker
        assert 'src="/api/member-reports/407126/avatar"' in picker and 'src="/api/member-reports/1005/avatar"' not in picker
        # SNH48 first, its teams in the order S, N, H, X and trainees last; then GNZ48, then the other groups.
        expected_order = ("许佳琪", "胡晓慧", "蒋舒婷", "杨晔", "新人", "朱怡欣", "王嘉瑜")
        assert [picker.index(name) for name in expected_order] == sorted(picker.index(name) for name in expected_order)
        avatar = client.get("/api/member-reports/407126/avatar")
        assert avatar.headers["content-type"] == "image/jpeg"
        assert Image.open(io.BytesIO(avatar.content)).size == (112, 112)
        assert client.get("/api/member-reports/1005/avatar").status_code == 404
        assert "互动排行还没有生成" in client.get("/report/interactions").text
        rankings = {"year": 2026, "data_end": "2026-11-28", "members_scanned": 4, "members_total": 4, "boards": [
            {"title": "最爱串门", "note": "说明", "rows": [
                {"member_pocket_id": "407126", "name": "杨晔", "group_name": "SNH48", "team_name": "TEAM X",
                 "count": 1234, "members": 7}]}]}
        with repository.database.connect() as connection:
            connection.execute("INSERT INTO interaction_rankings VALUES (1, ?, '2026-11-28')",
                               (json.dumps(rankings, ensure_ascii=False),))
        page = client.get("/report/interactions").text
        assert "最爱串门" in page and "1,234 次" in page and 'href="/report/member/407126"' in page
        assert 'href="/report/interactions" class="is-active"' in page
        page = client.get("/report/member/407126")
        assert page.status_code == 200 and 'data-member-id="407126"' in page.text
        assert client.get("/api/member-reports/407126").json()["member_name"] == "杨晔"
        assert client.get("/api/member-reports/1").status_code == 404
        assert client.get("/report/member/1").status_code == 404


def test_recent_months_start():
    assert recent_months_start(date(2026, 11, 30), 2) == date(2026, 10, 1)
    assert recent_months_start(date(2026, 1, 5), 2) == date(2025, 12, 1)
    assert recent_months_start(date(2026, 1, 5), 1) == date(2026, 1, 1)


def test_scan_member_messages_refreshes_only_recent_months(tmp_path, monkeypatch):
    from pocket48_summarizer.member_report import load_archive, store_archive

    database = Database(tmp_path / "archive.sqlite3")
    database.initialize()
    today = datetime.now(CHINA).date()
    since = recent_months_start(today, 2)
    old_row = [ms(2025, 3, 1), "杨晔", "SNH48-杨晔", "TEXT", "很久以前"]
    deleted_row = [ms(today.year, today.month, 1), "杨晔", "SNH48-杨晔", "TEXT", "存档后来删掉了"]
    kept_row = [ms(today.year, today.month, 1, 22), "杨晔", "SNH48-杨晔", "TEXT", "还在"]
    store_archive(database, "407126", "nicknames", [])
    store_archive(database, "407126", "messages",
                  {"rows": [old_row, deleted_row, kept_row], "truncated_months": ["2025-03"]})
    requested_windows = []
    still_there = SimpleNamespace(timestamp_ms=kept_row[0], room_info=SimpleNamespace(owner_name="杨晔"),
                                  nickname="SNH48-杨晔", msg_type="TEXT", content="还在")
    new = SimpleNamespace(timestamp_ms=ms(today.year, today.month, 1, 23), room_info=SimpleNamespace(owner_name="杨晔"),
                          nickname="SNH48-杨晔", msg_type="TEXT", content="新消息")

    class FakeMsg48:
        async def user_nicknames(self, uid):
            return []

        async def user_messages(self, uid, start_date, end_date):
            requested_windows.append(start_date)
            return ([still_there, new], False) if start_date[:7] == today.isoformat()[:7] else ([], False)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    asyncio.run(scan_member_messages(database, FakeMsg48(), YANG_YE, True, recent_months=2))
    stored = load_archive(database, "407126", "messages")
    # Only the last two months are asked for again. Nothing stored is lost, not even a message
    # the archive has since deleted, and a message downloaded twice is kept once.
    assert requested_windows[0] == since.isoformat()
    assert [row[4] for row in stored["rows"]] == ["很久以前", "存档后来删掉了", "还在", "新消息"]
    assert stored["truncated_months"] == ["2025-03"]


def test_scan_member_room_never_lowers_a_stored_count(tmp_path, monkeypatch):
    from pocket48_summarizer.member_report import load_archive, scan_member_room, store_archive

    database = Database(tmp_path / "archive.sqlite3")
    database.initialize()
    today = datetime.now(CHINA).date()
    month = today.isoformat()[:7]
    store_archive(database, "407126", "room_fans", {
        "fans_by_month": {"2025-01": {"9": ["老粉", 4]}, month: {"9": ["老粉", 5], "8": ["路人", 1]}},
        "gifts_by_month": {}, "truncated_days": []})
    fan = SimpleNamespace(timestamp_ms=ms(today.year, today.month, 1), user_id="9", nickname="老粉新名",
                          msg_type="TEXT", content="在吗")
    newcomer = SimpleNamespace(timestamp_ms=ms(today.year, today.month, 1), user_id="7", nickname="新粉",
                               msg_type="TEXT", content="第一次来")

    class FakeMsg48:
        async def room_messages(self, server_id, start, end, limit):
            rows = [fan, fan, newcomer] if start[:7] == month else []
            return (rows[:limit], len(rows))

    uploads = []

    class FakeOSS:
        async def upload(self, path, key):
            uploads.append(key)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    settings = SimpleNamespace(aliyun_oss_prefix="p48", data_dir=tmp_path)
    (tmp_path / "tmp").mkdir()
    asyncio.run(scan_member_room(settings, database, FakeMsg48(), FakeOSS(), YANG_YE, 1, set(),
                                 since=recent_months_start(today, 1)))
    fans = load_archive(database, "407126", "room_fans")["fans_by_month"]
    # 老粉 had 5 stored and 2 now: the higher count stays. 路人's deleted message still counts.
    assert fans[month] == {"9": ["老粉新名", 5], "8": ["路人", 1], "7": ["新粉", 1]}
    assert fans["2025-01"] == {"9": ["老粉", 4]}
    # The earlier raw month in OSS is not overwritten.
    assert uploads == [f"p48/member-archive/rooms/407126/{month}-{today.isoformat()}.json.gz"]
def partner(name, total):
    return {"name": name, "total": total, "room_to": total, "room_from": 0, "danmaku_to": 0, "danmaku_from": 0,
            "mention": 0}


def test_friend_circles_groups_members_who_interact_with_each_other():
    def member(pocket_id, name, partners):
        return {"member_pocket_id": pocket_id, "name": name, "group_name": "SNH48", "team_name": "TEAM X",
                "partners": partners}

    result = friend_circles([
        member("1", "甲", [partner("乙", 50), partner("丙", 40), partner("丁", 1)]),
        member("2", "乙", [partner("甲", 50), partner("丙", 45)]),
        member("3", "丙", [partner("甲", 40), partner("乙", 45)]),
        member("4", "丁", [partner("戊", 60), partner("己", 55), partner("甲", 1)]),
        member("5", "戊", [partner("丁", 60), partner("己", 50)]),
        member("6", "己", [partner("丁", 55), partner("戊", 50), partner("离团成员", 99)]),
        member("7", "庚", []),
    ])
    circles = [sorted(circle["members"]) for circle in result["circles"]]
    assert sorted(circles) == [["1", "2", "3"], ["4", "5", "6"]]

    # 辛 talks only to 甲, so she stands alone instead of joining 甲's circle.
    with_loner = friend_circles([
        member("1", "甲", [partner("乙", 50), partner("丙", 40), partner("辛", 30)]),
        member("2", "乙", [partner("甲", 50), partner("丙", 45)]),
        member("3", "丙", [partner("甲", 40), partner("乙", 45)]),
        member("8", "辛", [partner("甲", 30)]),
    ])
    assert sorted(sorted(circle["members"]) for circle in with_loner["circles"]) == [["1", "2", "3"], ["8"]]

    # 李 and 林 both talk a lot with 陈 but never with each other, so they don't share a circle.
    hub = friend_circles([
        member("1", "陈", [partner("李", 265), partner("林", 243)]),
        member("2", "李", [partner("陈", 265)]),
        member("3", "林", [partner("陈", 243), partner("恩", 52)]),
        member("4", "恩", [partner("林", 52)]),
    ])
    assert sorted(sorted(circle["members"]) for circle in hub["circles"]) == [["1", "2"], ["3", "4"]]

    # The site owner says 林舒晴 and 陈俞希 belong together, even though 李子忻 talks to 陈俞希 more.
    joined = friend_circles([
        member("1", "陈俞希", [partner("李子忻", 265), partner("林舒晴", 243)]),
        member("2", "李子忻", [partner("陈俞希", 265)]),
        member("3", "林舒晴", [partner("陈俞希", 243)]),
    ])
    assert sorted(sorted(circle["members"]) for circle in joined["circles"]) == [["1", "3"], ["2"]]
    assert "7" not in {row["member_pocket_id"] for row in result["members"]}
    assert {"source": "1", "target": "2", "weight": 50} in result["links"]
    first = next(row for row in result["members"] if row["member_pocket_id"] == "1")
    assert [row["member_pocket_id"] for row in first["partners"]] == ["2", "3", "4"]
    assert first["closest_teammate"] == 50

    # 左婧媛 counts as TEAM X on the map, so her tie with a TEAM X member counts as a teammate tie.
    trainee = friend_circles([
        {**member("1", "左婧媛", [partner("乙", 20)]), "team_name": "预备生"},
        member("2", "乙", [partner("左婧媛", 20)]),
    ])
    zuo = next(row for row in trainee["members"] if row["name"] == "左婧媛")
    assert zuo["team_name"] == "TEAM X" and zuo["closest_teammate"] == 20

    idft = friend_circles([
        {**member("1", "林舒晴", [partner("李佳恩", 52)]), "group_name": "IDFT", "team_name": "IDFT"},
        {**member("2", "李佳恩", [partner("林舒晴", 52)]), "team_name": "TEAM HII"},
    ])
    lin = next(row for row in idft["members"] if row["name"] == "林舒晴")
    assert (lin["group_name"], lin["team_name"], lin["closest_teammate"]) == ("SNH48", "TEAM HII", 52)


def test_friend_circles_team_score_rewards_ties_with_the_whole_team():
    def member(pocket_id, name, partners, partner_totals=None):
        return {"member_pocket_id": pocket_id, "name": name, "group_name": "SNH48", "team_name": "TEAM X",
                "partners": partners, "partner_totals": partner_totals or {}}

    result = friend_circles([
        # 甲 knows all three teammates well; 乙 has one huge friend; 丙 and 丁 know only 甲.
        member("1", "甲", [partner("乙", 40), partner("丙", 30)], {"2": 40, "3": 30, "4": 15}),
        member("2", "乙", [partner("甲", 40), partner("戊", 900)]),
        member("3", "丙", [partner("甲", 30)]),
        member("4", "丁", [partner("甲", 15)]),
        {**member("5", "戊", [partner("乙", 900)]), "team_name": "TEAM HII"},
    ])
    scores = {row["name"]: (row["team_score"], row["teammates_known"]) for row in result["members"]}
    assert scores["甲"] == (round((1 + 1 + 0.5) / 3, 3), 3)
    assert scores["乙"] == (round(1 / 3, 3), 1)
    assert scores["丁"] == (round(0.5 / 3, 3), 1)


def test_friend_circles_page_and_api(settings, repository):
    with repository.database.connect() as connection:
        for pocket_id, name, partners in (("1", "甲", [partner("乙", 20)]), ("2", "乙", [partner("甲", 20)])):
            result = {"kind": "member", "member_name": name, "group_name": "SNH48", "team_name": "TEAM X",
                      "partners": partners, "pair_stories": {"2": "常一起练舞"} if pocket_id == "1" else {}}
            connection.execute("INSERT INTO member_reports VALUES (?, '2026', ?, ?, '2026-11-30')",
                               (pocket_id, name, json.dumps(result, ensure_ascii=False)))
    app = create_app(settings, ApplicationServices(repository=repository))
    with TestClient(app) as client:
        page = client.get("/report/circles").text
        assert 'href="/report/circles" class="is-active"' in page and "friend-circles.js" in page
        data = client.get("/api/friend-circles").json()
        assert client.get("/api/friend-circles/stories/1").json() == {"2": "常一起练舞"}
        assert client.get("/api/friend-circles/stories/999").json() == {}
    assert [circle["members"] for circle in data["circles"]] in ([["1", "2"]], [["2", "1"]])


def test_fan_activity_counts_danmaku_by_account_and_room_by_uid():
    lives = [["a", ms(2025, 12, 31), "", 0, 0], ["b", ms(2026, 1, 2), "", 0, 0]]
    aggregates = {
        "a": live_aggregate([(1, "小红", "晚上好"), (2, "路人", "你好")]),
        "b": live_aggregate([(1, "小红💚", "来了"), (2, "小红", "好看"), (3, "SNH48-杨晔", "谢谢")]),
    }
    danmaku_account = {"小红": "11", "小红💚": "11", "SNH48-杨晔": "407126"}
    room = {"2026-01": {"11": ["小红", 4], "22": ["小蓝", 9], "407126": ["SNH48-杨晔", 3]}}
    activity = fan_activity(lives, aggregates, danmaku_account, room)
    assert activity["11"] == {2025: [1, 1, 0], 2026: [2, 1, 4]}
    assert activity["22"] == {2026: [0, 0, 9]}
    assert "407126" not in activity


def test_super_buddies_share_two_or_more_oshi_by_account():
    oshi = {2026: [40, 6, 0]}
    room_only = {2026: [0, 0, 30]}
    drive_by = {2026: [29, 6, 0]}
    activity_by_member = {
        "m1": {"me": oshi, "a": oshi, "b": oshi, "c": oshi, "gone": oshi},
        "m2": {"me": room_only, "a": oshi, "b": oshi, "c": drive_by, "gone": oshi},
        "m3": {"me": oshi, "a": oshi, "c": oshi},
    }
    names = {"m1": "杨晔", "m2": "王睿琦", "m3": "杨冰怡"}
    account_names = {"me": "花果山大当家RUOKE", "a": "RRran", "b": "蓝风LF", "c": "金闪闪", "gone": "找不到用户"}
    results = super_buddies(activity_by_member, names, account_names, (2026,))
    assert results["me"]["oshi"] == ["杨晔", "杨冰怡", "王睿琦"]
    assert results["me"]["buddies"] == [
        {"name": "RRran", "shared": ["杨晔", "杨冰怡", "王睿琦"]},
        {"name": "金闪闪", "shared": ["杨晔", "杨冰怡"]},
        {"name": "蓝风LF", "shared": ["杨晔", "王睿琦"]},
    ]
    assert results["me"]["buddies_by_oshi"]["王睿琦"] == [
        {"name": "RRran", "shared": ["杨晔", "杨冰怡", "王睿琦"]},
        {"name": "蓝风LF", "shared": ["杨晔", "王睿琦"]},
    ]
    assert "gone" not in results
    assert results["me"]["share"] == 36.3
    assert super_buddies(activity_by_member, names, account_names, (2025,)) == {}


def test_accounts_spread_over_every_room_have_no_oshi():
    oshi = {2026: [40, 6, 0]}
    activity_by_member = {f"m{index}": {"box": {2026: [0, 0, 30]}} for index in range(25)}
    activity_by_member["m0"].update({"me": oshi, "fan": oshi})
    activity_by_member["m1"].update({"me": oshi, "fan": oshi})
    names = {f"m{index}": f"成员{index}" for index in range(25)}
    account_names = {"me": "我", "fan": "她", "box": "箱推"}
    results = super_buddies(activity_by_member, names, account_names, (2026,))
    assert "box" not in results
    assert results["me"]["buddies"] == [{"name": "她", "shared": ["成员0", "成员1"]}]


def test_a_fan_with_one_oshi_gets_her_share_and_no_buddies():
    activity_by_member = {"m1": {"me": {2026: [980, 40, 0]}}, "m2": {"me": {2026: [20, 2, 0]}}}
    results = super_buddies(activity_by_member, {"m1": "杨晔", "m2": "禹佳蔚"}, {"me": "我"}, (2026,))
    assert results == {"me": {"oshi": ["杨晔"], "share": 98.0, "buddies": []}}


def test_accounts_that_rename_on_the_same_days_are_not_each_others_buddies():
    day = 86_400_000
    history = {
        "471058": [["固执一生", 0], ["Z晴❣️雨Q", 300 * day], ["Eva【曉💙雨】", 1000 * day]],
        "135485": [["不忘天真", 0], ["Z晴💞雨Q", 300 * day], ["Eva【晴💙雨】", 1000 * day]],
        "often": [["名字0", 0], *[[f"名字{index}", index * day] for index in range(1, 11)], ["名字300", 300 * day]],
        "once": [["旧名", 0], ["新名", 1000 * day]],
        "cat": [["猫", 0], ["流浪的猫🐱（两周年快乐💜）", 500 * day], ["流浪的猫（三周年快乐💜）", 865 * day]],
        "cadre": [["干部", 0], ["老干部本部（两周年快乐💜）", 500 * day], ["老干部本部（三周年快乐💜）", 865 * day]],
        "snow": [["雪", 0], *[[f"晶莹剔透{index}", (2000 + index) * day] for index in range(10)]],
        "flower": [["花", 0], *[[f"崇山峻岭{index}", (2000 + index) * day] for index in range(10)]],
    }
    history["often"].append(["名字1000", 1000 * day])
    assert same_owner_accounts(history) == {"471058": {"135485"}, "135485": {"471058"},
                                            "snow": {"flower"}, "flower": {"snow"}}

    oshi = {2026: [40, 6, 0]}
    activity_by_member = {"m1": {"471058": oshi, "135485": oshi, "fan": oshi},
                          "m2": {"471058": oshi, "135485": oshi, "fan": oshi}}
    account_names = {"471058": "Eva【曉💙雨】", "135485": "Eva【晴💙雨】", "fan": "RRran"}
    results = super_buddies(activity_by_member, {"m1": "杨晔", "m2": "王睿琦"}, account_names, (2026,),
                            same_owner_accounts(history))
    assert results["471058"]["buddies"] == [{"name": "RRran", "shared": ["杨晔", "王睿琦"]}]
    assert results["fan"]["buddies"] == [{"name": "Eva【晴💙雨】", "shared": ["杨晔", "王睿琦"]},
                                         {"name": "Eva【曉💙雨】", "shared": ["杨晔", "王睿琦"]}]


def test_fan_points_add_live_and_room_election_gifts_by_account():
    lives = [["L1", 1_780_000_000_000, "", 0, 0]]
    aggregates = {"L1": {"gift_senders": Counter({("金闪闪", "1分"): 3, ("金闪闪", "鸡腿"): 5, ("SNH48-杨晔", "1分"): 1,
                                                   ("路人", "1分"): 2})}}
    room_gifts = {"2026-03": {"171376949": ["金闪闪", {"星光": 4, "鸡腿": 1}], "407126": ["SNH48-杨晔", {"1分": 9}]}}
    points = fan_points(lives, aggregates, {"金闪闪": "171376949", "SNH48-杨晔": "407126"}, room_gifts,
                        {"1分": 1.0, "星光": 0.1})
    assert points == {"171376949": {2026: 3.4}}


def test_points_oshi_needs_a_point_and_a_share_of_her_points():
    points_by_member = {
        "m1": {"a": {2026: 95.0}, "b": {2026: 0.5}, "c": {2026: 10.0}},
        "m2": {"a": {2026: 4.0}, "c": {2026: 10.0}},
        "m3": {"a": {2025: 50.0}},
    }
    assert points_oshi(points_by_member, (2026,)) == {"a": {"m1"}, "c": {"m1", "m2"}}


def test_fan_overlap_counts_one_owner_once():
    oshi = {"a": {"m1", "m2"}, "b": {"m1"}, "c": {"m1", "m2", "m3"}, "c2": {"m1", "m2", "m3"}, "d": {"m2"}}
    names = {"m1": "杨晔", "m2": "闫娜", "m3": "林佳怡"}
    overlap = fan_overlap(oshi, names, {"c": {"c2"}, "c2": {"c"}})
    assert overlap["m1"] == {"fans": 3, "only_her": 1,
                             "shared": [{"name": "闫娜", "fans": 2}, {"name": "林佳怡", "fans": 1}]}
    assert overlap["m2"]["fans"] == 3 and overlap["m2"]["only_her"] == 1
