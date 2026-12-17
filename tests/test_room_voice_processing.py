from __future__ import annotations

import json
from pathlib import Path

import pytest

from pocket48_summarizer.errors import ExternalServiceError
from pocket48_summarizer.models import (
    FinalSummary,
    HighlightItem,
    TimelineItem,
    TopicItem,
)
from pocket48_summarizer.room_voice_processing import (
    RoomVoiceProcessingService,
)


class FakeFFmpeg:
    def __init__(self):
        self.inputs: list[Path] = []

    async def concat_audio_segments(self, input_paths, output_path):
        self.inputs = list(input_paths)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"combined-audio")
        return output_path


class FakeOSS:
    def __init__(self):
        self.uploaded: list[tuple[Path, str]] = []
        self.deleted: list[str] = []
        self.objects: dict[str, bytes] = {}

    def room_voice_object_key(self, session_id):
        return f"temporary/room-voice/{session_id}/audio.mp3"

    def room_voice_segment_object_key(self, session_id, file_name):
        return f"temporary/room-voice/{session_id}/{file_name}"

    async def upload(self, path, key):
        self.objects[key] = path.read_bytes()
        self.uploaded.append((path, key))

    async def signed_get_url(self, key):
        return f"https://oss.example/{key}?signature=secret"

    async def delete(self, key):
        self.deleted.append(key)


class FakeDashScope:
    def __init__(self, oss, failing_audio=()):
        self.oss = oss
        self.failing_audio = set(failing_audio)

    async def submit(self, url, *, vocabulary_id=None):
        assert vocabulary_id == "vocabulary-1"
        key = url.removeprefix("https://oss.example/").split("?")[0]
        return key, "PENDING"

    async def wait_for_result(self, task_id, on_status=None):
        audio = self.oss.objects[task_id]
        if audio in self.failing_audio:
            raise ExternalServiceError(
                "dashscope_result_missing", "识别失败", True
            )
        if on_status:
            await on_status("SUCCEEDED")
        text = (
            "大家好，今天聊聊最近的安排。"
            if audio == b"combined-audio"
            else f"{audio.decode()}的内容。"
        )
        return {
            "file_url": f"https://oss.example/{task_id}?signature=secret",
            "properties": {"original_duration_in_milliseconds": 300_000},
            "transcripts": [
                {
                    "sentences": [
                        {"begin_time": 1000, "end_time": 5000, "text": text}
                    ]
                }
            ],
        }


class ActiveVocabulary:
    vocabulary_id = "vocabulary-1"


class FakeVocabulary:
    async def ensure_current(self):
        return ActiveVocabulary()


class FakeSummarizer:
    def __init__(self):
        self.segments = []
        self.closed_chunk_segments = []
        self.closed_chunk_calls = 0

    async def summarize_closed_chunks(self, *, job_id, segments):
        self.closed_chunk_segments = segments
        self.closed_chunk_calls += 1

    async def summarize(self, **kwargs):
        self.segments = kwargs["segments"]
        if kwargs["on_progress"]:
            await kwargs["on_progress"](1, 1)
        return (
            FinalSummary(
                overview="成员分享了最近的安排。",
                timeline=[
                    TimelineItem(
                        start_ms=0,
                        end_ms=5000,
                        title="近况分享",
                        detail="介绍最近的安排。",
                        evidence_segment_ids=[1],
                    )
                ],
                topics=[
                    TopicItem(
                        name="近期安排",
                        detail="成员说明了近期计划。",
                        evidence_segment_ids=[1],
                    )
                ],
                highlights=[
                    HighlightItem(
                        start_ms=0,
                        end_ms=5000,
                        title="开场分享",
                        detail="直接进入近况话题。",
                        evidence_segment_ids=[1],
                    )
                ],
                verification_needed=[],
            ),
            "# 上麦录音\n",
        )


def write_session(settings, session_id, *, status="ended", segment_count=2):
    session_path = settings.room_voice_path / session_id
    session_path.mkdir(parents=True, mode=0o700, exist_ok=True)
    session_path.chmod(0o700)
    segments_path = session_path / "segments"
    segments_path.mkdir(mode=0o700, exist_ok=True)
    segments_path.chmod(0o700)
    total_bytes = 0
    for index in range(segment_count):
        segment = segments_path / f"segment-{index:06d}.mp3"
        segment.write_bytes(f"segment-{index}".encode())
        segment.chmod(0o600)
        total_bytes += segment.stat().st_size
    state_path = session_path / "session.json"
    state_path.write_text(
        json.dumps(
            {
                "session_id": session_id,
                "monitor_id": "wang-ruiqi",
                "member_name": "王睿琦",
                "member_id": "530390",
                "channel_id": "1230624",
                "server_id": "6227955",
                "status": status,
                "started_at": "2026-09-01T14:57:05+00:00",
                "ended_at": "2026-09-01T15:16:26+00:00",
                "segment_count": segment_count,
                "total_bytes": total_bytes,
            }
        ),
        encoding="utf-8",
    )
    state_path.chmod(0o600)


@pytest.mark.asyncio
async def test_discovers_and_processes_completed_room_voice_session(
    settings, repository
):
    session_id = "f01b316a-d5dc-44ac-b882-9bee0d30ac2f"
    write_session(settings, session_id)
    ffmpeg = FakeFFmpeg()
    oss = FakeOSS()
    dashscope = FakeDashScope(oss)
    summarizer = FakeSummarizer()
    service = RoomVoiceProcessingService(
        settings=settings,
        repository=repository,
        ffmpeg=ffmpeg,
        oss=oss,
        dashscope=dashscope,
        summarizer=summarizer,
        vocabulary=FakeVocabulary(),
    )

    assert service.discover_sessions() == 1
    assert service.discover_sessions() == 0
    claimed = repository.claim_next_room_voice_processing("worker-1", 120)
    assert claimed and claimed.session_id == session_id

    await service.run(session_id)

    completed = repository.get_room_voice_processing(session_id)
    assert completed and completed.status == "completed"
    assert completed.progress_percent == 100
    transcript = repository.get_all_room_voice_transcript(session_id)
    assert [(item.sequence, item.start_ms, item.text) for item in transcript] == [
        (1, 1000, "segment-0的内容。"),
        (2, 301_000, "segment-1的内容。"),
    ]
    assert completed.summary_json
    assert ffmpeg.inputs == []
    assert len(oss.uploaded) == 2
    assert len(oss.deleted) == 2
    assert completed.oss_object_key is None
    saved = repository.get_room_voice_segment_asr(session_id)
    assert "signature=secret" not in "".join(saved.values())
    assert summarizer.segments[0].sequence == 1


@pytest.mark.asyncio
async def test_transcribes_closed_segments_while_recording(
    settings, repository
):
    session_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    write_session(settings, session_id, status="recording", segment_count=3)
    oss = FakeOSS()
    summarizer = FakeSummarizer()
    service = RoomVoiceProcessingService(
        settings=settings,
        repository=repository,
        ffmpeg=FakeFFmpeg(),
        oss=oss,
        dashscope=FakeDashScope(oss),
        summarizer=summarizer,
        vocabulary=FakeVocabulary(),
    )

    await service.process_live_sessions()
    await service.process_live_sessions()

    assert sorted(repository.get_room_voice_segment_asr(session_id)) == [
        "segment-000000.mp3",
        "segment-000001.mp3",
    ]
    assert len(oss.uploaded) == 2
    assert summarizer.closed_chunk_calls == 1
    assert [item.start_ms for item in summarizer.closed_chunk_segments] == [
        1000,
        301_000,
    ]

    write_session(settings, session_id, segment_count=3)
    service.discover_sessions()
    repository.claim_next_room_voice_processing("worker-1", 120)
    await service.run(session_id)

    assert len(oss.uploaded) == 3
    assert [item.start_ms for item in summarizer.segments] == [
        1000,
        301_000,
        601_000,
    ]
    completed = repository.get_room_voice_processing(session_id)
    assert completed and completed.status == "completed"


@pytest.mark.asyncio
async def test_falls_back_to_whole_recording_when_a_segment_fails(
    settings, repository
):
    session_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    write_session(settings, session_id)
    ffmpeg = FakeFFmpeg()
    oss = FakeOSS()
    summarizer = FakeSummarizer()
    service = RoomVoiceProcessingService(
        settings=settings,
        repository=repository,
        ffmpeg=ffmpeg,
        oss=oss,
        dashscope=FakeDashScope(oss, failing_audio={b"segment-1"}),
        summarizer=summarizer,
        vocabulary=FakeVocabulary(),
    )
    service.discover_sessions()
    repository.claim_next_room_voice_processing("worker-1", 120)

    await service.run(session_id)

    completed = repository.get_room_voice_processing(session_id)
    assert completed and completed.status == "completed"
    assert len(ffmpeg.inputs) == 2
    assert [item.text for item in summarizer.segments] == [
        "大家好，今天聊聊最近的安排。"
    ]
    assert completed.audio_path is None
    assert "signature=secret" not in (completed.asr_raw_json or "")


def test_room_voice_processing_failure_can_be_retried(
    settings, repository
):
    session_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    write_session(settings, session_id)
    service = RoomVoiceProcessingService(
        settings=settings,
        repository=repository,
        ffmpeg=FakeFFmpeg(),
        oss=FakeOSS(),
        dashscope=FakeDashScope(FakeOSS()),
        summarizer=FakeSummarizer(),
    )
    service.discover_sessions()
    claimed = repository.claim_next_room_voice_processing("worker-1", 120)
    assert claimed
    repository.mark_room_voice_processing_failed(
        session_id,
        "temporary_failure",
        "临时失败",
        True,
    )

    retried = repository.retry_room_voice_processing(session_id)

    assert retried.status == "queued"
    assert retried.retry_count == 1
    assert retried.error_message is None
