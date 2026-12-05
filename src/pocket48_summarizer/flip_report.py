"""Flip-card (翻牌) annual reports.

A fan logs in to Pocket48 on the site with an SMS code. The web process uses the
login once to download the fan's flips and then drops it: the token is never
stored. A worker transcribes the voice and video answers and asks a model for a
summary and quotes (both through the OpenAI API), then builds the poster data.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
import uuid
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field, SecretStr

from .annual_report import shrink_avatar
from .annual_report_stats import china_time
from .clients.llm import OpenAICompatibleClient
from .clients.msg48 import Msg48Client
from .clients.pocket48_auth import (
    Pocket48AuthClient,
    Pocket48DeviceIdentity,
    load_pa_generator,
)
from .clients.pocket48_voice import Pocket48VoiceCredentials
from .config import Settings
from .db import Database
from .errors import AppError, ExternalServiceError
from .security import POCKET_API_HOSTS, validate_https_url

FLIP_LIST_PATH = "/idolanswer/api/idolanswer/v1/user/question/list"
FLIP_PAGE_SIZE = 20
MAX_FLIP_PAGES = 250
MEDIA_BASE_URL = "https://mp4.48.cn"
MAX_MEDIA_BYTES = 25 * 1024 * 1024
LOGIN_ATTEMPT_MAX_AGE = timedelta(minutes=10)
SMS_COOLDOWN = timedelta(seconds=60)
MAX_CODE_TRIES = 5
TRANSCRIBE_CONCURRENCY = 4
FLIP_REPORT_VERSION = 1
MAX_SUMMARY_FLIPS = 220
MAX_TEXT_CHARS = 400
AREA_RE = re.compile(r"^[0-9]{1,4}$")
MOBILE_RE = re.compile(r"^[0-9]{5,15}$")
CODE_RE = re.compile(r"^[0-9]{4,8}$")
ANSWER_TYPES = {1: "text", 2: "audio", 3: "video"}
STATUS_ANSWERED = 2
STATUS_REFUNDED = 3


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Flips


@dataclass(frozen=True, slots=True)
class Flip:
    question_id: str
    member_id: str
    member_name: str
    member_avatar: str
    question: str
    asked_ms: int
    answered_ms: int
    status: int
    answer_type: str
    privacy: int
    cost: int
    answer_text: str
    media_url: str


def _media_url(answer_content: str) -> str:
    try:
        url = str(json.loads(answer_content).get("url") or "")
    except (ValueError, AttributeError):
        return ""
    if url.startswith("/"):
        url = MEDIA_BASE_URL + url
    return url if is_allowed_media_url(url) else ""


def is_allowed_media_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in {"http", "https"} and (host == "48.cn" or host.endswith(".48.cn"))


def parse_flip(item: dict[str, Any]) -> Flip | None:
    """One entry of the flip list, or None when it lacks the basics."""
    try:
        question_id = str(item["questionId"])
        asked_ms = int(item.get("qtime") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    member = item.get("baseUserInfo") or {}
    answer_type = ANSWER_TYPES.get(int(item.get("answerType") or 0), "unknown")
    status = int(item.get("status") or 0)
    answer_content = str(item.get("answerContent") or "")
    answered = status == STATUS_ANSWERED
    return Flip(
        question_id=question_id,
        member_id=str(member.get("userId") or ""),
        # Member nicknames carry the group, like "SNH48-杨晔"; the poster shows the name alone.
        member_name=re.sub(r"^[A-Za-z0-9]+-", "", str(member.get("nickname") or "").strip())[:40] or "成员",
        member_avatar=str(member.get("avatar") or ""),
        question=str(item.get("content") or "").strip()[:2000],
        asked_ms=asked_ms,
        answered_ms=int(item.get("answerTime") or 0) if answered else 0,
        status=status,
        answer_type=answer_type,
        privacy=int(item.get("type") or 0),
        cost=int(item.get("cost") or 0),
        answer_text=answer_content.strip()[:2000] if answered and answer_type == "text" else "",
        media_url=_media_url(answer_content) if answered and answer_type in {"audio", "video"} else "",
    )


async def fetch_flips(settings: Settings, credentials: Pocket48VoiceCredentials,
                      client: httpx.AsyncClient) -> list[Flip]:
    """Every flip of the logged-in account, newest first, one page at a time."""
    endpoint = settings.pocket_api_base_url.rstrip("/") + FLIP_LIST_PATH
    validate_https_url(endpoint, POCKET_API_HOSTS, code="invalid_pocket48_flip_api_url", label="口袋48翻牌接口")
    flips: list[Flip] = []
    seen: set[str] = set()
    for page in range(MAX_FLIP_PAGES):
        try:
            response = await client.post(
                endpoint,
                content=json.dumps({"status": 0, "beginLimit": page * FLIP_PAGE_SIZE, "limit": FLIP_PAGE_SIZE,
                                    "memberId": ""}, separators=(",", ":")).encode(),
                headers=credentials.request_headers(),
            )
        except httpx.RequestError as exc:
            raise ExternalServiceError("flip_fetch_failed", "连接口袋48失败，请稍后再试", True) from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise ExternalServiceError("flip_fetch_failed", "口袋48返回了无法识别的内容", True) from exc
        if response.status_code != 200 or not isinstance(body, dict) or body.get("status") != 200:
            raise ExternalServiceError("flip_fetch_failed", "读取翻牌记录失败，请稍后再试", True)
        content = body.get("content")
        items = content if isinstance(content, list) else (content or {}).get("data") or (content or {}).get("list") or []
        if not items:
            break
        for item in items:
            flip = parse_flip(item) if isinstance(item, dict) else None
            if flip and flip.question_id not in seen:
                seen.add(flip.question_id)
                flips.append(flip)
        if len(items) < FLIP_PAGE_SIZE:
            break
        await asyncio.sleep(0.3)
    return flips


# ---------------------------------------------------------------------------
# Storage


@dataclass(slots=True)
class FlipReportJob:
    id: str
    status: str
    progress_text: str
    input: dict | None
    result: dict | None
    error_code: str | None
    error_message: str | None
    created_at: str
    queue_position: int = 0


class FlipReportRepository:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self._secret: bytes | None = None

    def _hash(self, value: str) -> str:
        if self._secret is None:
            path = self.settings.annual_report_secret_path
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(secrets.token_hex(32), encoding="utf-8")
                path.chmod(0o600)
            self._secret = path.read_text(encoding="utf-8").strip().encode()
        return hmac.new(self._secret, value.encode(), hashlib.sha256).hexdigest()

    # -- SMS login attempts --

    def prepare_sms(self, *, requester: str, area: str, mobile: str, attempt_id: str | None) -> dict:
        """The attempt to send the next code from: the given one when it is still valid for
        this number, otherwise a new one. Applies the cooldown and the hourly limits."""
        now = _now()
        requester_hash = self._hash(f"flip-requester:{requester}")
        mobile_hash = self._hash(f"flip-mobile:{area}:{mobile}")
        hour_ago = (now - timedelta(hours=1)).isoformat()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM flip_login_attempts WHERE created_at < ?",
                               ((now - timedelta(days=1)).isoformat(),))
            row = None
            if attempt_id:
                row = connection.execute("SELECT * FROM flip_login_attempts WHERE id = ?", (attempt_id,)).fetchone()
                if row is None or row["mobile_hash"] != mobile_hash or \
                        datetime.fromisoformat(row["created_at"]) < now - LOGIN_ATTEMPT_MAX_AGE:
                    row = None
            if row is not None and row["last_sms_at"] and \
                    datetime.fromisoformat(row["last_sms_at"]) > now - SMS_COOLDOWN:
                raise AppError("flip_sms_cooldown", "验证码刚发过，请一分钟后再试", True)
            by_requester = connection.execute(
                "SELECT COALESCE(SUM(sms_count), 0) FROM flip_login_attempts WHERE requester_hash = ? AND created_at >= ?",
                (requester_hash, hour_ago)).fetchone()[0]
            by_mobile = connection.execute(
                "SELECT COALESCE(SUM(sms_count), 0) FROM flip_login_attempts WHERE mobile_hash = ? AND created_at >= ?",
                (mobile_hash, hour_ago)).fetchone()[0]
            if by_requester >= self.settings.flip_report_sms_hourly_limit or \
                    by_mobile >= self.settings.flip_report_sms_per_mobile_hourly_limit:
                raise AppError("flip_sms_rate_limited", "验证码发送太频繁了，请一小时后再试", True)
            if row is None:
                identity = Pocket48DeviceIdentity.create()
                attempt_id = uuid.uuid4().hex
                connection.execute(
                    "INSERT INTO flip_login_attempts (id, requester_hash, mobile_hash, identity_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (attempt_id, requester_hash, mobile_hash,
                     json.dumps({"app_info": identity.app_info, "user_agent": identity.user_agent}), now.isoformat()),
                )
                row = connection.execute("SELECT * FROM flip_login_attempts WHERE id = ?", (attempt_id,)).fetchone()
        return dict(row)

    def record_sms(self, attempt_id: str, challenge: dict | None) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_login_attempts SET sms_count = sms_count + 1, last_sms_at = ?, challenge_json = ? "
                "WHERE id = ?",
                (_now().isoformat(), json.dumps(challenge, ensure_ascii=False) if challenge else None, attempt_id),
            )

    def take_login_try(self, attempt_id: str, area: str, mobile: str) -> dict:
        """The attempt to log in with, counting one code try against it."""
        now = _now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM flip_login_attempts WHERE id = ?", (attempt_id,)).fetchone()
            if row is None or row["mobile_hash"] != self._hash(f"flip-mobile:{area}:{mobile}") or \
                    datetime.fromisoformat(row["created_at"]) < now - LOGIN_ATTEMPT_MAX_AGE or not row["sms_count"]:
                raise AppError("flip_login_expired", "验证码已过期，请重新获取", False)
            if row["code_tries"] >= MAX_CODE_TRIES:
                raise AppError("flip_login_locked", "验证码输错次数太多，请重新获取", False)
            connection.execute("UPDATE flip_login_attempts SET code_tries = code_tries + 1 WHERE id = ?", (attempt_id,))
        return dict(row)

    def finish_login(self, attempt_id: str) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM flip_login_attempts WHERE id = ?", (attempt_id,))

    # -- jobs --

    def _job(self, row) -> FlipReportJob:
        return FlipReportJob(
            id=row["id"], status=row["status"], progress_text=row["progress_text"],
            input=json.loads(row["input_json"]) if row["input_json"] else None,
            result=json.loads(row["result_json"]) if row["result_json"] else None,
            error_code=row["error_code"], error_message=row["error_message"], created_at=row["created_at"],
        )

    def requester_has_report(self, requester: str) -> bool:
        """Each network gets one flip report, all members or one member. The hash is cleared
        with the poster data, so this holds for the retention period."""
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM flip_report_jobs WHERE requester_hash = ? AND status IN ('queued', 'running', 'completed') "
                "LIMIT 1", (self._hash(f"flip-requester:{requester}"),)).fetchone() is not None

    def enqueue(self, *, requester: str, account_id: str, profile: dict, flips: list[Flip],
                member: dict | None = None, unlimited: bool = False) -> FlipReportJob:
        now = _now()
        scope = member["id"] if member else "all"
        cache_key = self._hash(f"flip-account:{FLIP_REPORT_VERSION}:{account_id}:{scope}") if account_id else ""
        requester_hash = self._hash(f"flip-requester:{requester}")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if cache_key:
                cached = connection.execute(
                    "SELECT * FROM flip_report_jobs WHERE cache_key = ? AND created_at >= ? "
                    "AND status IN ('queued', 'running', 'completed') ORDER BY created_at DESC LIMIT 1",
                    (cache_key, (now - timedelta(hours=self.settings.flip_report_cache_hours)).isoformat()),
                ).fetchone()
                if cached is not None:
                    return self._job(cached)
            if not unlimited and connection.execute(
                    "SELECT 1 FROM flip_report_jobs WHERE requester_hash = ? "
                    "AND status IN ('queued', 'running', 'completed') LIMIT 1", (requester_hash,)).fetchone():
                raise one_per_network()
            recent = connection.execute(
                "SELECT COUNT(*) FROM flip_report_jobs WHERE requester_hash = ? AND created_at >= ?",
                (requester_hash, (now - timedelta(hours=1)).isoformat())).fetchone()[0]
            if recent >= self.settings.flip_report_hourly_limit and not unlimited:
                raise AppError("report_rate_limited", "生成太频繁了，请一小时后再试", True)
            today = connection.execute(
                "SELECT COUNT(*) FROM flip_report_jobs WHERE created_at >= ?",
                ((now - timedelta(days=1)).isoformat(),)).fetchone()[0]
            if today >= self.settings.flip_report_daily_limit and not unlimited:
                raise AppError("report_queue_full", "今天的翻牌年报名额用完了，明天再来吧", True)
            waiting = connection.execute(
                "SELECT COUNT(*) FROM flip_report_jobs WHERE status IN ('queued', 'running')").fetchone()[0]
            if waiting >= self.settings.flip_report_queue_limit:
                raise AppError("report_queue_full", "现在排队的人太多了，请稍后再试", True)
            job_id = uuid.uuid4().hex
            payload = {"profile": profile, "member": member, "flips": [asdict(flip) for flip in flips]}
            connection.execute(
                "INSERT INTO flip_report_jobs (id, cache_key, requester_hash, status, progress_text, input_json, "
                "created_at) VALUES (?, ?, ?, 'queued', '排队中', ?, ?)",
                (job_id, cache_key, requester_hash, json.dumps(payload, ensure_ascii=False), now.isoformat()),
            )
            row = connection.execute("SELECT * FROM flip_report_jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(row)

    def get(self, job_id: str) -> FlipReportJob | None:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM flip_report_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            job = self._job(row)
            if job.status == "queued":
                job.queue_position = connection.execute(
                    "SELECT COUNT(*) FROM flip_report_jobs WHERE status IN ('queued', 'running') AND created_at < ?",
                    (row["created_at"],)).fetchone()[0]
        return job

    def claim_next(self, worker_id: str, lease_seconds: int) -> FlipReportJob | None:
        now = _now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM flip_report_jobs WHERE status = 'queued' ORDER BY created_at LIMIT 1").fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE flip_report_jobs SET status = 'running', worker_id = ?, lease_expires_at = ?, "
                "started_at = COALESCE(started_at, ?), progress_text = '准备中' WHERE id = ?",
                (worker_id, (now + timedelta(seconds=lease_seconds)).isoformat(), now.isoformat(), row["id"]),
            )
            row = connection.execute("SELECT * FROM flip_report_jobs WHERE id = ?", (row["id"],)).fetchone()
        return self._job(row)

    def heartbeat(self, job_id: str, worker_id: str, lease_seconds: int, progress: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_report_jobs SET lease_expires_at = ?, progress_text = ? WHERE id = ? AND worker_id = ?",
                ((_now() + timedelta(seconds=lease_seconds)).isoformat(), progress, job_id, worker_id),
            )

    def recover_expired(self) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_report_jobs SET status = 'queued', worker_id = NULL, lease_expires_at = NULL, "
                "progress_text = '排队中' WHERE status = 'running' AND lease_expires_at < ?",
                (_now().isoformat(),),
            )

    def complete(self, job_id: str, result: dict) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_report_jobs SET status = 'completed', result_json = ?, input_json = NULL, "
                "progress_text = '完成', finished_at = ?, lease_expires_at = NULL WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), _now().isoformat(), job_id),
            )

    def fail(self, job_id: str, code: str, message: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_report_jobs SET status = 'failed', error_code = ?, error_message = ?, input_json = NULL, "
                "cache_key = '', finished_at = ?, lease_expires_at = NULL WHERE id = ?",
                (code, message, _now().isoformat(), job_id),
            )

    def clear_expired(self) -> None:
        """Poster data is kept for the retention period; the row stays for counting."""
        cutoff = (_now() - timedelta(days=self.settings.annual_report_retention_days)).isoformat()
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE flip_report_jobs SET result_json = NULL, input_json = NULL, cache_key = '', "
                "requester_hash = '' WHERE created_at < ? AND (result_json IS NOT NULL OR input_json IS NOT NULL "
                "OR cache_key != '' OR requester_hash != '')",
                (cutoff,),
            )


# ---------------------------------------------------------------------------
# Login (web process)


class FlipLoginService:
    """Sends the SMS code and, on login, downloads the fan's flips and queues the report.
    The Pocket48 token lives only inside login() and is never stored."""

    def __init__(self, settings: Settings, repository: FlipReportRepository,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.repository = repository
        self.client = client

    def _validate(self, area: str, mobile: str) -> tuple[str, str]:
        area, mobile = area.strip().lstrip("+") or "86", mobile.strip().replace(" ", "")
        if not AREA_RE.fullmatch(area) or not MOBILE_RE.fullmatch(mobile):
            raise AppError("flip_invalid_mobile", "手机号格式不对", False)
        return area, mobile

    def _auth_client(self, identity_json: str) -> Pocket48AuthClient:
        identity_data = json.loads(identity_json)
        identity = Pocket48DeviceIdentity(app_info=identity_data["app_info"], user_agent=identity_data["user_agent"])
        generator = load_pa_generator(self.settings.pocket48_pa_signing_seed_path)
        return Pocket48AuthClient(self.settings, identity, pa_provider=generator.generate, client=self.client)

    async def send_sms(self, *, requester: str, area: str, mobile: str, attempt_id: str | None,
                       challenge_answer: str | None, unlimited: bool = False) -> dict:
        area, mobile = self._validate(area, mobile)
        # Refuse before the code is sent: logging in signs the fan out of the phone app.
        if not unlimited and await asyncio.to_thread(self.repository.requester_has_report, requester):
            raise one_per_network()
        answer = (challenge_answer or "").strip()[:200] or None
        attempt = await asyncio.to_thread(self.repository.prepare_sms, requester=requester, area=area,
                                          mobile=mobile, attempt_id=attempt_id)
        if answer and not attempt["challenge_json"]:
            answer = None
        auth = self._auth_client(attempt["identity_json"])
        try:
            result = await auth.send_sms(mobile=mobile, area=area, challenge_answer=answer)
        except AppError as exc:
            logging.getLogger(__name__).warning("Flip SMS failed: %s %s", exc.code, exc.message)
            raise
        finally:
            await auth.close()
        challenge = {"question": result.challenge.question, "options": list(result.challenge.options)} \
            if result.challenge else None
        await asyncio.to_thread(self.repository.record_sms, attempt["id"], challenge)
        return {"attempt_id": attempt["id"], "sent": result.sent, "challenge": challenge}

    async def login(self, *, requester: str, area: str, mobile: str, attempt_id: str, code: str,
                    member: dict | None = None, unlimited: bool = False) -> FlipReportJob:
        """member is {"id", "name"} for the one-member version, None for all members."""
        area, mobile = self._validate(area, mobile)
        code = code.strip()
        if not CODE_RE.fullmatch(code):
            raise AppError("flip_invalid_code", "验证码格式不对", False)
        attempt = await asyncio.to_thread(self.repository.take_login_try, attempt_id, area, mobile)
        auth = self._auth_client(attempt["identity_json"])
        http = self.client or httpx.AsyncClient(timeout=self.settings.request_timeout_seconds, follow_redirects=False)
        try:
            try:
                credentials, profile = await auth.login_with_profile(mobile=mobile, code=code, area=area)
                flips = await fetch_flips(self.settings, credentials, http)
            except AppError as exc:
                logging.getLogger(__name__).warning("Flip login failed: %s %s", exc.code, exc.message)
                raise
        finally:
            await auth.close()
            if self.client is None:
                await http.aclose()
        await asyncio.to_thread(self.repository.finish_login, attempt_id)
        if member:
            flips = [flip for flip in flips if flip.member_id == member["id"] or flip.member_name == member["name"]]
            if not flips:
                raise AppError("flip_member_none", f"你还没有翻过{member['name']}，换一位成员或者选“全部成员”试试", False)
        if len(flips) > self.settings.flip_report_max_flips and not unlimited:
            whose = f"写给{member['name']}的" if member else ""
            raise AppError("flip_too_many",
                           f"你{whose}翻牌有 {len(flips)} 条，超过了自助生成的上限 {self.settings.flip_report_max_flips} 条，"
                           "请联系管理员帮你生成", False)
        account_id = str(profile.get("userId") or "")
        public_profile = {
            "nickname": str(profile.get("nickname") or "").strip()[:40],
            "avatar": str(profile.get("avatar") or ""),
        }
        return await asyncio.to_thread(self.repository.enqueue, requester=requester, account_id=account_id,
                                       profile=public_profile, flips=flips, member=member, unlimited=unlimited)


# ---------------------------------------------------------------------------
# Report (worker process)


class MemberNote(BaseModel):
    member: str = Field(description="成员名，和输入里的成员名完全一致")
    note: str = Field(description="一句话，不超过40个字，说她在翻牌里和这位粉丝聊了什么、是什么样子")


class Quote(BaseModel):
    question_id: str = Field(description="这句话来自哪一条翻牌，填输入里的 id")
    quote: str = Field(description="她回答里的原话，一字不改，8到40个字")


class FlipSummary(BaseModel):
    overview: str = Field(description="两三句话，总结这位粉丝和成员们的翻牌，温暖、具体，不超过120个字")
    topics: list[str] = Field(description="粉丝最常问的3到5个话题，每个不超过8个字")
    members: list[MemberNote]
    quotes: list[Quote] = Field(description="3到5条最动人或最有趣的原话")
    favorite_question_id: str = Field(description="最值得纪念的一条翻牌的 id")
    favorite_reason: str = Field(description="为什么值得纪念，不超过30个字")


SUMMARY_PROMPT = """你在给一位偶像团体的粉丝写翻牌年报。翻牌是粉丝付费提问、成员用文字、语音或视频回答。
输入是这位粉丝全部已被回答的翻牌，每条有 id、成员、粉丝的提问和成员的回答（语音和视频已转成文字，可能有错字）。
按要求输出 JSON。quotes 必须是成员回答里一字不差的原文片段，不能改写、不能拼接；不要编造输入里没有的内容；称呼粉丝用“你”。"""


class Habit(BaseModel):
    title: str = Field(description="她回信的一个小习惯，不超过10个字，比如“先接住你的话”")
    detail: str = Field(description="具体说明，可以举她回答里的例子，不超过50个字")


class YearStory(BaseModel):
    year: int = Field(description="哪一年，和输入里 date 的年份一致")
    title: str = Field(description="这一年的小标题，不超过6个字，比如“初次见面”")
    summary: str = Field(description="这一年你们在翻牌里聊了什么，不超过70个字")
    question_id: str = Field(description="这一年最动人的一句原话来自哪一条翻牌，填输入里的 id")
    quote: str = Field(description="她回答里的原话，一字不改，8到40个字")


class MemberFlipSummary(BaseModel):
    wrote_title: str = Field(description="一句话概括你都写给她什么、这些年有什么变化，不超过22个字，"
                                         "比如“从聊她的舞台，到聊你自己的生活。”")
    wrote_detail: str = Field(description="具体说明你都写给她什么，不超过80个字")
    topics: list[str] = Field(description="你最常写给她的3到5个话题，每个不超过8个字")
    habits: list[Habit] = Field(description="她回信的3个小习惯")
    years: list[YearStory] = Field(description="每一年一段，按年份从早到晚")


MEMBER_SUMMARY_PROMPT = """你在给一位偶像团体的粉丝写和某一位成员的翻牌年报。翻牌是粉丝付费提问、成员用文字、语音或视频回答。
输入是这位粉丝写给她、已被回答的全部翻牌，每条有 id、日期、粉丝的提问和她的回答（语音和视频已转成文字，可能有错字）。
按要求输出 JSON。quote 必须是她回答里一字不差的原文片段，不能改写、不能拼接；不要编造输入里没有的内容；称呼粉丝用“你”，称呼成员用“她”。"""

def one_per_network() -> AppError:
    return AppError("flip_one_per_network",
                    "每个网络只能生成一份翻牌年报，你已经生成过了，可以在本页“我最近生成的翻牌年报”里找到它。", False)


def _normalize(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…\"'“”‘’]+", "", text)


def flip_periods(flips: list[Flip]) -> list[str]:
    """Months from the first flip to the last, or whole years when that is more than two years."""
    asked = sorted(china_time(flip.asked_ms) for flip in flips if flip.asked_ms)
    if not asked:
        return []
    first, last = asked[0], asked[-1]
    month_count = (last.year - first.year) * 12 + last.month - first.month + 1
    if month_count > 24:
        return [str(year) for year in range(first.year, last.year + 1)]
    return [f"{(first.year * 12 + first.month - 1 + offset) // 12}-{(first.month - 1 + offset) % 12 + 1:02d}"
            for offset in range(month_count)]


def build_flip_report(profile: dict, flips: list[Flip], transcripts: dict[str, str],
                      summary: dict | None, avatars: dict[str, str | None], fan_avatar: str | None) -> dict:
    """The poster data, over every flip the account has. Every number is counted here; the
    model only writes words."""
    year_flips = [flip for flip in flips if flip.asked_ms]
    answered = [flip for flip in year_flips if flip.status == STATUS_ANSWERED and flip.answered_ms]
    answer_of = {flip.question_id: (flip.answer_text or transcripts.get(flip.question_id, "")) for flip in year_flips}
    waits = sorted(((flip.answered_ms - flip.asked_ms) / 60000, flip) for flip in answered
                   if flip.answered_ms >= flip.asked_ms)

    def card(flip: Flip, extra: dict | None = None) -> dict:
        return {"id": flip.question_id, "member": flip.member_name, "question": flip.question,
                "answer": answer_of.get(flip.question_id, ""), "answer_type": flip.answer_type,
                "asked_at": china_time(flip.asked_ms).strftime("%Y-%m-%d %H:%M"),
                "wait_minutes": round((flip.answered_ms - flip.asked_ms) / 60000) if flip.answered_ms else None,
                "cost": flip.cost, **(extra or {})}

    periods = flip_periods(year_flips)
    by_year = bool(periods) and len(periods[0]) == 4
    months = []
    for period in periods:
        period_flips = [flip for flip in year_flips
                        if china_time(flip.asked_ms).strftime("%Y" if by_year else "%Y-%m") == period]
        months.append({"period": period, "asked": len(period_flips),
                       "answered": sum(1 for flip in period_flips if flip.status == STATUS_ANSWERED),
                       "cost": sum(flip.cost for flip in period_flips if flip.status != STATUS_REFUNDED)})
    hours = [0] * 24
    for flip in year_flips:
        hours[china_time(flip.asked_ms).hour] += 1

    notes = {note["member"]: note["note"] for note in (summary or {}).get("members", [])}
    by_member: dict[str, list[Flip]] = {}
    for flip in year_flips:
        by_member.setdefault(flip.member_name, []).append(flip)
    members = []
    for name, member_flips in by_member.items():
        member_answered = [flip for flip in member_flips if flip.status == STATUS_ANSWERED and flip.answered_ms]
        member_waits = [(flip.answered_ms - flip.asked_ms) / 60000 for flip in member_answered]
        members.append({
            "name": name, "avatar": avatars.get(member_flips[0].member_id),
            "asked": len(member_flips), "answered": len(member_answered),
            "cost": sum(flip.cost for flip in member_flips if flip.status != STATUS_REFUNDED),
            "median_wait_minutes": round(median(member_waits)) if member_waits else None,
            "note": notes.get(name, ""),
        })
    members.sort(key=lambda member: (-member["asked"], -member["cost"], member["name"]))

    by_id = {flip.question_id: flip for flip in answered}
    quotes = []
    for quote in (summary or {}).get("quotes", []):
        flip = by_id.get(str(quote.get("question_id")))
        text = str(quote.get("quote") or "").strip()
        # A quote must be her own words: drop anything the model did not copy from the answer.
        if flip and text and _normalize(text) and _normalize(text) in _normalize(answer_of.get(flip.question_id, "")):
            quotes.append(card(flip, {"quote": text}))
    favorite = by_id.get(str((summary or {}).get("favorite_question_id") or ""))
    longest = max(answered, key=lambda flip: len(answer_of.get(flip.question_id, "")), default=None)

    types = Counter(flip.answer_type for flip in answered)
    return {
        "kind": "flip",
        "version": FLIP_REPORT_VERSION,
        "first_asked": china_time(min(flip.asked_ms for flip in year_flips)).strftime("%Y.%m.%d") if year_flips else None,
        "last_asked": china_time(max(flip.asked_ms for flip in year_flips)).strftime("%Y.%m.%d") if year_flips else None,
        "by_year": by_year,
        "display_name": profile.get("nickname") or "你",
        "fan_avatar": fan_avatar,
        "totals": {
            "asked": len(year_flips),
            "answered": len(answered),
            "refunded": sum(1 for flip in year_flips if flip.status == STATUS_REFUNDED),
            "waiting": sum(1 for flip in year_flips if flip.status not in {STATUS_ANSWERED, STATUS_REFUNDED}),
            "cost": sum(flip.cost for flip in year_flips if flip.status != STATUS_REFUNDED),
            "members": len(by_member),
            "late_night": sum(hours[0:6]),
        },
        "answer_types": {kind: types.get(kind, 0) for kind in ("text", "audio", "video")},
        # One letter per flip in the order asked, for the poster's stamp grid.
        "stamps": "".join(
            "r" if flip.status == STATUS_REFUNDED else "w" if flip.status != STATUS_ANSWERED
            else {"text": "t", "audio": "a", "video": "v"}.get(flip.answer_type, "t")
            for flip in sorted(year_flips, key=lambda flip: flip.asked_ms)),
        "wait": {
            "median_minutes": round(median([minutes for minutes, _ in waits])) if waits else None,
            "fastest": card(waits[0][1]) if waits else None,
            "slowest": card(waits[-1][1]) if waits else None,
        },
        "monthly": months,
        "hours": hours,
        "members": members[:10],
        "overview": (summary or {}).get("overview", ""),
        "topics": [str(topic)[:12] for topic in (summary or {}).get("topics", [])][:5],
        "quotes": quotes[:5],
        "favorite": card(favorite, {"reason": (summary or {}).get("favorite_reason", "")}) if favorite else None,
        "longest": card(longest) if longest else None,
        "generated_at": _now().isoformat(),
    }


def _month_index(moment: datetime) -> int:
    return moment.year * 12 + moment.month - 1


def _month_label(index: int) -> str:
    return f"{index // 12}-{index % 12 + 1:02d}"


def build_member_flip_report(profile: dict, member: dict, flips: list[Flip], transcripts: dict[str, str],
                             durations: dict[str, float], summary: dict | None, member_avatar: str | None,
                             fan_avatar: str | None) -> dict:
    """The one-member poster: the fan's letters to her and how she answered, year by year."""
    asked_flips = sorted((flip for flip in flips if flip.asked_ms), key=lambda flip: flip.asked_ms)
    answered = [flip for flip in asked_flips if flip.status == STATUS_ANSWERED and flip.answered_ms]
    answer_of = {flip.question_id: (flip.answer_text or transcripts.get(flip.question_id, "")) for flip in answered}
    spoken = [flip for flip in answered if flip.answer_type in {"audio", "video"}]

    def late_at_night(flip: Flip) -> bool:
        hour = china_time(flip.answered_ms).hour
        return hour >= 23 or hour < 5

    years = []
    for year in sorted({china_time(flip.asked_ms).year for flip in asked_flips}):
        year_flips = [flip for flip in asked_flips if china_time(flip.asked_ms).year == year]
        year_answered = [flip for flip in answered if china_time(flip.asked_ms).year == year]
        year_spoken = [flip for flip in year_answered if flip.answer_type in {"audio", "video"}]
        seconds = [durations[flip.question_id] for flip in year_spoken if flip.question_id in durations]
        waits = [(flip.answered_ms - flip.asked_ms) / 3600000 for flip in year_answered
                 if flip.answered_ms >= flip.asked_ms]
        monthly = [0] * 12
        for flip in year_flips:
            monthly[china_time(flip.asked_ms).month - 1] += 1
        reply_hours = [0] * 24
        for flip in year_answered:
            reply_hours[china_time(flip.answered_ms).hour] += 1
        months = [china_time(flip.asked_ms).month for flip in year_flips]
        years.append({
            "year": year, "asked": len(year_flips), "answered": len(year_answered),
            "first_month": min(months), "last_month": max(months), "monthly": monthly,
            "spoken": len(year_spoken), "voice_seconds": round(sum(seconds)),
            "voice_average": round(sum(seconds) / len(seconds)) if seconds else None,
            "median_wait_hours": round(median(waits), 1) if waits else None,
            "within_day": round(100 * sum(1 for wait in waits if wait <= 24) / len(waits)) if waits else None,
            "late_night": round(100 * sum(1 for flip in year_answered if late_at_night(flip)) / len(year_answered))
            if year_answered else None,
            "reply_hours": reply_hours,
        })

    counts: dict[int, int] = Counter(_month_index(china_time(flip.asked_ms)) for flip in asked_flips)
    peak = streak = gap = None
    if counts:
        peak_index = max(counts, key=lambda index: (counts[index], index))
        peak = {"month": _month_label(peak_index), "count": counts[peak_index]}
        runs = {"streak": [], "gap": []}
        start = None
        for index in range(min(counts), max(counts) + 2):
            filled = counts.get(index, 0) > 0
            if start is None or filled != start[1]:
                if start is not None:
                    runs["streak" if start[1] else "gap"].append((start[0], index - 1))
                start = (index, filled)
        longest = max(runs["streak"], key=lambda run: (run[1] - run[0], run[0]))
        streak = {"start": _month_label(longest[0]), "end": _month_label(longest[1]), "months": longest[1] - longest[0] + 1}
        if runs["gap"]:
            widest = max(runs["gap"], key=lambda run: (run[1] - run[0], run[0]))
            gap = {"start": _month_label(widest[0]), "end": _month_label(widest[1]), "months": widest[1] - widest[0] + 1}

    by_id = {flip.question_id: flip for flip in answered}
    year_numbers = {row["year"] for row in years}
    stories = []
    for story in (summary or {}).get("years", []):
        year = int(story.get("year") or 0)
        if year not in year_numbers or any(item["year"] == year for item in stories):
            continue
        flip = by_id.get(str(story.get("question_id")))
        quote = str(story.get("quote") or "").strip()
        verified = flip is not None and _normalize(quote) and _normalize(quote) in _normalize(answer_of.get(flip.question_id, ""))
        stories.append({
            "year": year, "title": str(story.get("title") or "")[:8], "summary": str(story.get("summary") or "")[:100],
            "quote": quote if verified else "",
            "quote_date": china_time(flip.answered_ms).strftime("%Y.%m.%d") if verified else "",
        })
    stories.sort(key=lambda story: story["year"])
    waiting = [flip for flip in asked_flips if flip.status not in {STATUS_ANSWERED, STATUS_REFUNDED}]
    first = china_time(asked_flips[0].asked_ms) if asked_flips else None
    return {
        "kind": "flip_member",
        "version": FLIP_REPORT_VERSION,
        "display_name": profile.get("nickname") or "你",
        "fan_avatar": fan_avatar,
        "member_name": member["name"],
        "member_avatar": member_avatar,
        "first_asked": first.strftime("%Y.%m.%d") if first else None,
        "last_asked": china_time(asked_flips[-1].asked_ms).strftime("%Y.%m.%d") if asked_flips else None,
        "days": (_now().astimezone(first.tzinfo).date() - first.date()).days + 1 if first else 0,
        "totals": {
            "asked": len(asked_flips), "answered": len(answered),
            "refunded": sum(1 for flip in asked_flips if flip.status == STATUS_REFUNDED),
            "waiting": len(waiting),
            "cost": sum(flip.cost for flip in asked_flips if flip.status != STATUS_REFUNDED),
            "spoken": len(spoken),
            "voice_seconds": round(sum(durations.get(flip.question_id, 0) for flip in spoken)),
        },
        "years": years,
        "peak": peak, "streak": streak, "gap": gap,
        "wrote": {"title": (summary or {}).get("wrote_title", ""), "detail": (summary or {}).get("wrote_detail", "")},
        "topics": [str(topic)[:12] for topic in (summary or {}).get("topics", [])][:5],
        "habits": [{"title": str(habit.get("title") or "")[:12], "detail": str(habit.get("detail") or "")[:80]}
                   for habit in (summary or {}).get("habits", [])][:3],
        "stories": stories,
        "waiting_since": china_time(waiting[-1].asked_ms).strftime("%Y.%m.%d") if waiting else None,
        "generated_at": _now().isoformat(),
    }


class FlipReportWorker:
    def __init__(self, settings: Settings, repository: FlipReportRepository, msg48: Msg48Client) -> None:
        self.settings = settings
        self.repository = repository
        self.msg48 = msg48
        self.worker_id = f"flip-{uuid.uuid4()}"
        self.logger = logging.getLogger(__name__)
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._progress = ""

    async def start(self) -> None:
        if self._task is None:
            await asyncio.to_thread(self.repository.recover_expired)
            self._task = asyncio.create_task(self._run(), name="pocket48-flip-report-worker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def notify(self) -> None:
        self._wake.set()

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.repository.recover_expired)
                await asyncio.to_thread(self.repository.clear_expired)
                job = None
                if not self.settings.worker_maintenance_path.exists():
                    job = await asyncio.to_thread(self.repository.claim_next, self.worker_id,
                                                  self.settings.worker_lease_seconds)
                if job is not None:
                    await self._process(job)
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("Flip report loop iteration failed")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.settings.worker_poll_seconds * 5)
            except TimeoutError:
                pass

    async def _heartbeat(self, job_id: str) -> None:
        while True:
            await asyncio.to_thread(self.repository.heartbeat, job_id, self.worker_id,
                                    self.settings.worker_lease_seconds, self._progress)
            await asyncio.sleep(max(5, self.settings.worker_lease_seconds // 4))

    async def _process(self, job: FlipReportJob) -> None:
        self._progress = "准备中"
        heartbeat = asyncio.create_task(self._heartbeat(job.id))
        try:
            result = await self._generate(job)
            await asyncio.to_thread(self.repository.complete, job.id, result)
        except AppError as exc:
            await asyncio.to_thread(self.repository.fail, job.id, exc.code, exc.message)
        except Exception:
            self.logger.exception("Flip report %s failed", job.id)
            await asyncio.to_thread(self.repository.fail, job.id, "report_failed", "生成失败，请稍后再试")
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _generate(self, job: FlipReportJob) -> dict:
        payload = job.input or {}
        flips = [Flip(**flip) for flip in payload.get("flips", [])]
        profile = payload.get("profile") or {}
        member = payload.get("member")
        year_answered = [flip for flip in flips if flip.status == STATUS_ANSWERED and flip.asked_ms]
        to_transcribe = [flip for flip in year_answered if flip.media_url][: self.settings.flip_report_max_transcriptions]
        async with httpx.AsyncClient(timeout=180, follow_redirects=False) as http:
            transcripts, durations = await self._transcribe_all(http, to_transcribe)
            self._progress = "正在写总结"
            summary = await self._summarize(year_answered, transcripts, member) if year_answered else None
        self._progress = "正在画海报"
        if member:
            member_avatar = await self._avatar(flips[0].member_avatar) if flips else None
            fan_avatar = await self._avatar(str(profile.get("avatar") or ""))
            return build_member_flip_report(profile, member, flips, transcripts, durations, summary,
                                            member_avatar, fan_avatar)
        avatars: dict[str, str | None] = {}
        for flip in flips:
            if flip.member_id and flip.member_id not in avatars:
                avatars[flip.member_id] = await self._avatar(flip.member_avatar)
        fan_avatar = await self._avatar(str(profile.get("avatar") or ""))
        return build_flip_report(profile, flips, transcripts, summary, avatars, fan_avatar)

    async def _avatar(self, url: str) -> str | None:
        if not url:
            return None
        try:
            return shrink_avatar(await self.msg48.fetch_avatar(url))
        except (AppError, ValueError, OSError, httpx.HTTPError):
            return None

    async def _transcribe_all(self, http: httpx.AsyncClient,
                              flips: list[Flip]) -> tuple[dict[str, str], dict[str, float]]:
        transcripts: dict[str, str] = {}
        durations: dict[str, float] = {}
        done = 0
        semaphore = asyncio.Semaphore(TRANSCRIBE_CONCURRENCY)

        async def one(flip: Flip) -> None:
            nonlocal done
            async with semaphore:
                try:
                    transcripts[flip.question_id], durations[flip.question_id] = await transcribe_media(
                        self.settings, http, flip.media_url)
                except (ExternalServiceError, httpx.HTTPError, ValueError) as exc:
                    self.logger.info("Transcription skipped for one answer: %s", getattr(exc, "code", type(exc).__name__))
                done += 1
                self._progress = f"正在听她的回答 {done}/{len(flips)}"

        await asyncio.gather(*(one(flip) for flip in flips))
        return transcripts, durations

    async def _summarize(self, flips: list[Flip], transcripts: dict[str, str], member: dict | None = None) -> dict | None:
        rows = []
        for flip in sorted(flips, key=lambda flip: flip.asked_ms)[-MAX_SUMMARY_FLIPS:]:
            answer = flip.answer_text or transcripts.get(flip.question_id, "")
            if answer:
                rows.append({"id": flip.question_id, "member": flip.member_name,
                             "date": china_time(flip.asked_ms).strftime("%Y-%m-%d"),
                             "question": flip.question[:MAX_TEXT_CHARS], "answer": answer[:MAX_TEXT_CHARS]})
        if not rows:
            return None
        llm = OpenAICompatibleClient(openai_settings(self.settings))
        try:
            return await llm.chat_json(system_prompt=MEMBER_SUMMARY_PROMPT if member else SUMMARY_PROMPT,
                                       user_prompt=json.dumps(rows, ensure_ascii=False),
                                       response_model=MemberFlipSummary if member else FlipSummary)
        except (ExternalServiceError, AppError) as exc:
            self.logger.warning("Flip summary failed: %s", getattr(exc, "code", type(exc).__name__))
            return None
        finally:
            await llm.close()


def openai_settings(settings: Settings) -> Settings:
    """The site's model settings pointed at the OpenAI API for flip reports."""
    if settings.openai_api_key is None:
        raise AppError("flip_unavailable", "翻牌年报暂未开放", True)
    return settings.model_copy(update={
        "llm_base_url": settings.openai_base_url,
        "llm_api_key": settings.openai_api_key,
        "llm_model": settings.flip_report_llm_model,
        "llm_token_limit_field": "max_completion_tokens",
        "llm_response_format": "json_schema",
        "llm_extra_headers_json": "{}",
    })


async def to_mp3(settings: Settings, media: bytes) -> bytes:
    """Voice answers are raw AAC, which the transcription API does not take; video answers
    only need their sound. Both become small mono MP3s."""
    ffmpeg = settings.ffmpeg_executable()
    if not ffmpeg:
        raise ExternalServiceError("flip_ffmpeg_missing", "服务器缺少 ffmpeg", False)
    process = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-vn", "-ac", "1", "-ar", "16000",
        "-b:a", "48k", "-f", "mp3", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    audio, _ = await process.communicate(media)
    if process.returncode != 0 or not audio:
        raise ExternalServiceError("flip_media_unreadable", "无法读取回答的声音", False)
    return audio


async def transcribe_media(settings: Settings, http: httpx.AsyncClient, media_url: str) -> tuple[str, float]:
    """Download one answer (voice or short video) and transcribe it with the OpenAI API.
    Returns the text and the answer's length in seconds."""
    if not is_allowed_media_url(media_url) or settings.openai_api_key is None:
        raise ExternalServiceError("flip_media_not_allowed", "回答媒体地址不在允许范围内", False)
    content = bytearray()
    async with http.stream("GET", media_url) as response:
        if response.status_code != 200:
            raise ExternalServiceError("flip_media_download_failed", "下载回答失败", True)
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > MAX_MEDIA_BYTES:
                raise ExternalServiceError("flip_media_too_large", "回答文件太大", False)
    audio = await to_mp3(settings, bytes(content))
    for attempt in range(3):
        response = await http.post(
            settings.openai_base_url.rstrip("/") + "/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.openai_api_key.get_secret_value()}"},
            data={"model": settings.flip_report_transcribe_model, "language": "zh", "response_format": "json"},
            files={"file": ("answer.mp3", io.BytesIO(audio), "audio/mpeg")},
        )
        if response.status_code == 200:
            # The MP3 is a constant 48 kbit/s, so its size gives the length.
            return str(response.json().get("text") or "").strip(), len(audio) * 8 / 48000
        if response.status_code not in {429, 500, 502, 503, 504}:
            break
        await asyncio.sleep(5 * (attempt + 1))
    raise ExternalServiceError("flip_transcribe_failed", "语音转文字失败", True)
