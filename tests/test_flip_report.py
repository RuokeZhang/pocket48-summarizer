import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pocket48_summarizer import flip_report
from pocket48_summarizer.app import create_app
from pocket48_summarizer.errors import AppError
from pocket48_summarizer.flip_report import (
    Flip,
    FlipLoginService,
    FlipReportRepository,
    build_flip_report,
    build_member_flip_report,
    flip_periods,
    parse_flip,
)
from pocket48_summarizer.services import ApplicationServices

CHINA = ZoneInfo("Asia/Shanghai")


def ms(year, month, day, hour=20, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=CHINA).timestamp() * 1000)


def flip(question_id, member="杨晔", asked=None, answered=None, status=2, answer_type="text",
         answer="好呀", cost=100, member_id="407126", media=""):
    asked = asked or ms(2026, 1, 1)
    return Flip(question_id=question_id, member_id=member_id, member_name=member, member_avatar="",
                question=f"问题{question_id}", asked_ms=asked,
                answered_ms=(answered if answered is not None else asked + 60 * 60000) if status == 2 else 0,
                status=status, answer_type=answer_type, privacy=1, cost=cost,
                answer_text=answer if status == 2 and answer_type == "text" else "", media_url=media)


@pytest.fixture
def reports(settings, repository):
    return FlipReportRepository(repository.database, settings)


def test_parse_flip_reads_text_and_voice_answers():
    text = parse_flip({"questionId": 11, "qtime": ms(2026, 1, 2), "answerTime": ms(2026, 1, 3), "status": 2,
                       "answerType": 1, "answerContent": " 谢谢你 ", "content": "你好", "cost": 323, "type": 2,
                       "baseUserInfo": {"nickname": "SNH48-杨晔", "userId": 407126}})
    assert (text.member_name, text.answer_text, text.answer_type, text.cost) == ("杨晔", "谢谢你", "text", 323)
    voice = parse_flip({"questionId": 12, "qtime": 1, "status": 2, "answerType": 2,
                        "answerContent": json.dumps({"url": "/2026/0116/a.aac"}),
                        "baseUserInfo": {"nickname": "刘力菲"}})
    assert voice.media_url == "https://mp4.48.cn/2026/0116/a.aac"
    assert voice.member_name == "刘力菲"
    elsewhere = parse_flip({"questionId": 13, "qtime": 1, "status": 2, "answerType": 2,
                            "answerContent": json.dumps({"url": "https://evil.example/a.aac"})})
    assert elsewhere.media_url == ""
    refunded = parse_flip({"questionId": 14, "qtime": 1, "status": 3, "answerType": 1, "answerContent": "x"})
    assert (refunded.answer_text, refunded.answered_ms) == ("", 0)
    assert parse_flip({"content": "no id"}) is None


def test_periods_are_months_or_whole_years():
    assert flip_periods([flip("1", asked=ms(2025, 11, 5)), flip("2", asked=ms(2026, 2, 1))]) == \
        ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert flip_periods([flip("1", asked=ms(2020, 4, 14)), flip("2", asked=ms(2026, 1, 15))]) == \
        [str(year) for year in range(2020, 2027)]


def test_report_counts_everything_and_keeps_only_real_quotes():
    flips = [
        flip("1", asked=ms(2026, 1, 1, 2), answer="今天也要好好吃饭哦，晚安", cost=300),
        flip("2", member="熊心瑶", member_id="9", asked=ms(2026, 2, 1), answer_type="audio", cost=100,
             answered=ms(2026, 2, 3)),
        flip("3", asked=ms(2026, 2, 5), status=3, cost=500),
        flip("4", asked=ms(2026, 3, 1), status=1, cost=50),
    ]
    summary = {
        "overview": "你们聊了很多。", "topics": ["生活"], "favorite_question_id": "1", "favorite_reason": "温柔",
        "members": [{"member": "杨晔", "note": "叮嘱你吃饭"}],
        "quotes": [{"question_id": "1", "quote": "今天也要好好吃饭哦"},
                   {"question_id": "2", "quote": "我会一直在"},
                   {"question_id": "1", "quote": "这句她没说过"}],
    }
    report = build_flip_report({"nickname": "成早"}, flips, {"2": "我会一直在，放心吧"}, summary,
                               {"407126": "data:image/jpeg;base64,AA", "9": None}, None)
    assert report["totals"] == {"asked": 4, "answered": 2, "refunded": 1, "waiting": 1, "cost": 450,
                                "members": 2, "late_night": 1}
    assert report["stamps"] == "tarw"
    assert [quote["quote"] for quote in report["quotes"]] == ["今天也要好好吃饭哦", "我会一直在"]
    assert report["members"][0]["name"] == "杨晔" and report["members"][0]["note"] == "叮嘱你吃饭"
    assert report["members"][0]["avatar"] == "data:image/jpeg;base64,AA"
    assert report["wait"]["fastest"]["id"] == "1" and report["wait"]["slowest"]["id"] == "2"
    assert report["favorite"]["reason"] == "温柔"
    assert [period["period"] for period in report["monthly"]] == ["2026-01", "2026-02", "2026-03"]
    assert report["display_name"] == "成早" and report["first_asked"] == "2026.01.01"


def test_sms_has_a_cooldown_and_a_per_number_limit(settings, reports):
    attempt = reports.prepare_sms(requester="1.1.1.1", area="86", mobile="13800000000", attempt_id=None)
    reports.record_sms(attempt["id"], None)
    with pytest.raises(AppError) as error:
        reports.prepare_sms(requester="1.1.1.1", area="86", mobile="13800000000", attempt_id=attempt["id"])
    assert error.value.code == "flip_sms_cooldown"
    for requester in ("2.2.2.2", "3.3.3.3"):
        other = reports.prepare_sms(requester=requester, area="86", mobile="13800000000", attempt_id=None)
        reports.record_sms(other["id"], None)
    with pytest.raises(AppError) as error:
        reports.prepare_sms(requester="4.4.4.4", area="86", mobile="13800000000", attempt_id=None)
    assert error.value.code == "flip_sms_rate_limited"
    with reports.database.connect() as connection:
        stored = json.dumps([dict(row) for row in connection.execute("SELECT * FROM flip_login_attempts")])
    assert "13800000000" not in stored


def test_login_try_checks_the_number_and_counts_tries(settings, reports):
    attempt = reports.prepare_sms(requester="1.1.1.1", area="86", mobile="13800000000", attempt_id=None)
    with pytest.raises(AppError) as error:
        reports.take_login_try(attempt["id"], "86", "13800000000")
    assert error.value.code == "flip_login_expired"
    reports.record_sms(attempt["id"], None)
    with pytest.raises(AppError):
        reports.take_login_try(attempt["id"], "86", "13900000000")
    for _ in range(flip_report.MAX_CODE_TRIES):
        reports.take_login_try(attempt["id"], "86", "13800000000")
    with pytest.raises(AppError) as error:
        reports.take_login_try(attempt["id"], "86", "13800000000")
    assert error.value.code == "flip_login_locked"


def test_each_network_gets_one_report_and_admins_skip_the_limit(settings, reports):
    first = reports.enqueue(requester="1.1.1.1", account_id="367554", profile={}, flips=[flip("1")])
    assert reports.enqueue(requester="9.9.9.9", account_id="367554", profile={}, flips=[flip("1")]).id == first.id
    assert reports.requester_has_report("1.1.1.1") and not reports.requester_has_report("9.9.9.9")
    yangye = {"id": "407126", "name": "杨晔"}
    for account_id, member in (("367554", yangye), ("42", None)):
        with pytest.raises(AppError) as error:
            reports.enqueue(requester="1.1.1.1", account_id=account_id, profile={}, flips=[flip("1")], member=member)
        assert error.value.code == "flip_one_per_network"
    admin_job = reports.enqueue(requester="1.1.1.1", account_id="367554", profile={}, flips=[flip("1")],
                                member=yangye, unlimited=True)
    assert admin_job.id != first.id and admin_job.input["member"] == yangye
    reports.complete(first.id, {"kind": "flip"})
    assert reports.get(first.id).input is None


async def test_sms_is_refused_once_the_network_has_a_report(settings, reports, login_service):
    reports.enqueue(requester="1.1.1.1", account_id="367554", profile={}, flips=[flip("1")])
    with pytest.raises(AppError) as error:
        await login_service.send_sms(requester="1.1.1.1", area="86", mobile="13800000000",
                                     attempt_id=None, challenge_answer=None)
    assert error.value.code == "flip_one_per_network"


async def test_member_version_keeps_only_her_flips(settings, reports, login_service, monkeypatch):
    async def fake_fetch(settings, credentials, client):
        return [flip("1"), flip("2", member="熊心瑶", member_id="9"), flip("3", member="杨晔", member_id="")]

    monkeypatch.setattr(flip_report, "fetch_flips", fake_fetch)
    job = await login_service.login(requester="1.1.1.1", area="86", mobile="13800000000",
                                    attempt_id=ready_attempt(reports), code="123456",
                                    member={"id": "407126", "name": "杨晔"})
    assert [item["question_id"] for item in job.input["flips"]] == ["1", "3"]
    with pytest.raises(AppError) as error:
        await login_service.login(requester="2.2.2.2", area="86", mobile="13800000000",
                                  attempt_id=ready_attempt(reports), code="123456",
                                  member={"id": "5", "name": "张润"})
    assert error.value.code == "flip_member_none"


def test_member_report_counts_years_replies_and_checks_quotes():
    flips = [
        flip("1", asked=ms(2024, 12, 1), answered=ms(2024, 12, 1, 23, 30), answer_type="audio"),
        flip("2", asked=ms(2025, 1, 5), answered=ms(2025, 1, 7), answer="我们顶峰相见"),
        flip("3", asked=ms(2025, 3, 5), answered=ms(2025, 3, 5, 21)),
        flip("4", asked=ms(2025, 4, 1), status=1),
    ]
    summary = {"wrote_title": "从舞台到生活", "wrote_detail": "细节", "topics": ["舞台"],
               "habits": [{"title": "先接住你的话", "detail": "例子"}],
               "years": [{"year": 2024, "title": "初次见面", "summary": "开始", "question_id": "1", "quote": "永远不会忘记你们"},
                         {"year": 2025, "title": "各自努力", "summary": "加油", "question_id": "2", "quote": "我们顶峰相见"},
                         {"year": 2030, "title": "不存在", "summary": "", "question_id": "2", "quote": "我们顶峰相见"}]}
    report = build_member_flip_report({"nickname": "成早"}, {"id": "407126", "name": "杨晔"}, flips,
                                      {"1": "我会一直记得你们的"}, {"1": 53.0}, summary, None, None)
    assert report["kind"] == "flip_member" and report["member_name"] == "杨晔"
    assert report["totals"]["asked"] == 4 and report["totals"]["waiting"] == 1
    assert report["totals"]["spoken"] == 1 and report["totals"]["voice_seconds"] == 53
    first_year, second_year = report["years"]
    assert (first_year["year"], first_year["late_night"], first_year["voice_average"]) == (2024, 100, 53)
    assert (second_year["asked"], second_year["first_month"], second_year["last_month"]) == (3, 1, 4)
    assert second_year["within_day"] == 50
    assert report["gap"] == {"start": "2025-02", "end": "2025-02", "months": 1}
    assert report["streak"] == {"start": "2025-03", "end": "2025-04", "months": 2}
    assert [story["year"] for story in report["stories"]] == [2024, 2025]
    assert report["stories"][0]["quote"] == "" and report["stories"][1]["quote"] == "我们顶峰相见"


class FakeAuth:
    async def login_with_profile(self, *, mobile, code, area):
        return SecretStr("secret-token-value"), {"userId": 367554, "nickname": "成早", "avatar": ""}

    async def close(self):
        pass


@pytest.fixture
def login_service(settings, reports, monkeypatch):
    service = FlipLoginService(settings, reports)
    monkeypatch.setattr(service, "_auth_client", lambda identity_json: FakeAuth())
    return service


def ready_attempt(reports):
    attempt = reports.prepare_sms(requester="1.1.1.1", area="86", mobile="13800000000", attempt_id=None)
    reports.record_sms(attempt["id"], None)
    return attempt["id"]


async def test_login_queues_the_report_without_storing_the_token(settings, reports, login_service, monkeypatch):
    async def fake_fetch(settings, credentials, client):
        assert credentials.get_secret_value() == "secret-token-value"
        return [flip("1"), flip("2")]

    monkeypatch.setattr(flip_report, "fetch_flips", fake_fetch)
    attempt_id = ready_attempt(reports)
    job = await login_service.login(requester="1.1.1.1", area="86", mobile="13800000000",
                                    attempt_id=attempt_id, code="123456")
    assert job.status == "queued"
    assert job.input["profile"] == {"nickname": "成早", "avatar": ""}
    with reports.database.connect() as connection:
        rows = [dict(row) for table in ("flip_report_jobs", "flip_login_attempts")
                for row in connection.execute(f"SELECT * FROM {table}")]
    dump = json.dumps(rows, ensure_ascii=False)
    assert "secret-token-value" not in dump and "13800000000" not in dump and "367554" not in dump
    assert not [row for row in rows if row.get("id") == attempt_id]


async def test_more_flips_than_the_cap_need_an_admin(settings, reports, login_service, monkeypatch):
    async def fake_fetch(settings, credentials, client):
        return [flip(str(index)) for index in range(settings.flip_report_max_flips + 1)]

    monkeypatch.setattr(flip_report, "fetch_flips", fake_fetch)
    with pytest.raises(AppError) as error:
        await login_service.login(requester="1.1.1.1", area="86", mobile="13800000000",
                                  attempt_id=ready_attempt(reports), code="123456")
    assert error.value.code == "flip_too_many"
    assert "联系管理员" in error.value.message
    job = await login_service.login(requester="1.1.1.1", area="86", mobile="13800000000",
                                    attempt_id=ready_attempt(reports), code="123456", unlimited=True)
    assert len(job.input["flips"]) == settings.flip_report_max_flips + 1


def test_flip_page_shows_the_form_only_when_open(settings, repository):
    closed_settings = settings.model_copy(update={"dashscope_api_key": None})
    with TestClient(create_app(closed_settings, ApplicationServices(repository=repository))) as client:
        page = client.get("/report/flips")
        assert "翻牌版" in page.text and "暂未开放" in page.text and 'id="flip-form"' not in page.text
        assert client.post("/api/flip-reports/sms", json={"mobile": "13800000000"}).status_code >= 400
    open_settings = settings
    with TestClient(create_app(open_settings, ApplicationServices(repository=repository))) as client:
        page = client.get("/report/flips")
        assert 'id="flip-form"' in page.text and "挤下线" in page.text and "200 条" in page.text
        shared = client.get("/report/flips?job=" + "a" * 32)
        assert 'data-job-id="' + "a" * 32 in shared.text and 'id="flip-form"' not in shared.text
        assert client.get("/api/flip-reports/" + "a" * 32).status_code == 404


class FakeDashScope:
    def __init__(self, settings):
        pass

    async def submit_files(self, urls):
        assert len(urls) == 1
        return urls[0]

    async def file_results(self, task_id, on_progress=None):
        if task_id.endswith("b.aac"):
            raise AppError("dashscope_task_failed", "读不出来", False)
        return [{"file_url": task_id, "properties": {"original_duration_in_milliseconds": 53000},
                 "transcripts": [{"text": "我会一直记得你们的"}]}]

    async def close(self):
        pass


async def test_each_answer_is_transcribed_once_and_failures_are_skipped(settings, monkeypatch):
    monkeypatch.setattr(flip_report, "DashScopeClient", FakeDashScope)
    worker = flip_report.FlipReportWorker(settings, None, None)
    flips = [flip("1", answer_type="audio", media="https://mp4.48.cn/a.aac"),
             flip("2", answer_type="audio", media="https://mp4.48.cn/a.aac"),
             flip("3", answer_type="video", media="https://mp4.48.cn/b.aac")]
    transcripts, durations = await worker._transcribe_all(flips)
    assert transcripts == {"1": "我会一直记得你们的", "2": "我会一直记得你们的"}
    assert durations == {"1": 53.0, "2": 53.0}
    assert worker._progress == "正在听她的回答 2/2"
