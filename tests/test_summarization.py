import re

import pytest

from pocket48_summarizer.errors import ExternalServiceError
from pocket48_summarizer.models import (
    ChunkSummary,
    DanmakuPeak,
    FinalSummary,
    SummaryCandidate,
    TimelineItem,
    TranscriptSegment,
)
from pocket48_summarizer.summarization.chunking import (
    build_transcript_chunks,
)
from pocket48_summarizer.summarization.prompts import (
    MAX_TIMELINE_EVENT_DURATION_MS,
    PROMPT_VERSION,
    chunk_prompt,
    final_prompt,
)
from pocket48_summarizer.summarization.service import SummarizationService


class FakeLLM:
    def __init__(self, invalid_final=False):
        self.calls = 0
        self.invalid_final = invalid_final

    async def chat_json(self, **_):
        self.calls += 1
        if self.calls == 1:
            return {
                "start_ms": 0,
                "end_ms": 5000,
                "summary": "主播问候观众并介绍主题。",
                "topics": ["近况"],
                "timeline_candidates": [
                    {
                        "start_ms": 0,
                        "end_ms": 5000,
                        "title": "开场",
                        "detail": "主播向观众问好。",
                        "evidence_segment_ids": [1],
                    }
                ],
                "highlight_candidates": [],
                "verification_needed": [],
                "evidence_segment_ids": [1],
            }
        return {
            "overview": "主播分享了近期情况。",
            "timeline": [
                {
                    "start_ms": 0,
                    "end_ms": 5000,
                    "title": "开场",
                    "detail": "主播向观众问好。",
                    "evidence_segment_ids": [999 if self.invalid_final else 1],
                }
            ],
            "topics": [
                {
                    "name": "近况",
                    "detail": "讨论近期安排。",
                    "evidence_segment_ids": [1],
                }
            ],
            "highlights": [
                {
                    "start_ms": 0,
                    "end_ms": 5000,
                    "title": "问候",
                    "detail": "开场互动。",
                    "evidence_segment_ids": [1],
                    "danmaku_evidence": "弹幕活跃",
                }
            ],
            "danmaku_peak_summaries": [
                {
                    "start_ms": 0,
                    "end_ms": 30_000,
                    "summary": (
                        "主播正在向观众问好，弹幕样本显示观众积极回应。"
                    ),
                    "evidence_segment_ids": [1],
                }
            ],
            "verification_needed": [],
        }


class RepairingFinalLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.prompts = []

    async def chat_json(self, **kwargs):
        self.prompts.append(kwargs)
        self.calls += 1
        if self.calls == 1:
            return await self._chunk()
        if self.calls == 2:
            return {"overview": "字段不完整"}
        return await self._final()

    async def _chunk(self):
        return {
            "start_ms": 0,
            "end_ms": 5000,
            "summary": "主播问候观众。",
            "topics": [],
            "timeline_candidates": [
                {
                    "start_ms": 0,
                    "end_ms": 5000,
                    "title": "开场",
                    "detail": "主播向观众问好。",
                    "evidence_segment_ids": [1],
                }
            ],
            "highlight_candidates": [],
            "verification_needed": [],
            "evidence_segment_ids": [1],
        }

    async def _final(self):
        return {
            "overview": "主播向观众问好。",
            "timeline": [],
            "topics": [],
            "highlights": [],
            "danmaku_peak_summaries": [],
            "verification_needed": [],
        }


class RewritingChunkWindowLLM:
    def __init__(self):
        self.calls = 0

    async def chat_json(self, **_):
        self.calls += 1
        return {
            "start_ms": 250,
            "end_ms": 4750,
            "summary": "主播问候观众。",
            "topics": [],
            "timeline_candidates": [
                {
                    "start_ms": 0,
                    "end_ms": 5000,
                    "title": "开场",
                    "detail": "主播向观众问好。",
                    "evidence_segment_ids": [1],
                }
            ],
            "highlight_candidates": [],
            "verification_needed": [],
            "evidence_segment_ids": [1],
        }


def test_old_final_summary_defaults_peak_summaries():
    summary = FinalSummary.model_validate(
        {
            "overview": "旧总结",
            "timeline": [],
            "topics": [],
            "highlights": [],
        }
    )

    assert summary.danmaku_peak_summaries == []


def test_final_prompt_reuses_window_transcript_and_keeps_danmaku_untrusted():
    prompt = final_prompt(
        [
            ChunkSummary(
                start_ms=0,
                end_ms=5000,
                summary="主播向观众问好。",
                timeline_candidates=[
                    SummaryCandidate(
                        start_ms=0,
                        end_ms=5000,
                        title="开场",
                        detail="主播向观众问好。",
                        evidence_segment_ids=[1],
                    )
                ],
                evidence_segment_ids=[1],
            )
        ],
        [
            DanmakuPeak(
                rank=1,
                start_ms=0,
                end_ms=30_000,
                message_count=12,
                score=4,
                samples=[{"text": "晚上好"}],
            )
        ],
    )

    assert '"transcript_context":' in prompt
    assert "主播向观众问好。" in prompt
    assert "弹幕只能证明观众在某个时段活跃" in prompt
    assert "观众反应而不是事实" in prompt


def test_transcript_chunks_respect_duration_limit_with_overlap():
    segments = [
        TranscriptSegment(
            sequence=index,
            start_ms=(index - 1) * 60_000,
            end_ms=index * 60_000,
            text=f"第 {index} 分钟",
        )
        for index in range(1, 9)
    ]

    chunks = build_transcript_chunks(
        segments,
        max_chars=100_000,
        max_duration_ms=180_000,
        overlap_segments=1,
    )

    assert chunks[0].segment_ids == (1, 2, 3)
    assert chunks[1].segment_ids[0] == 3
    assert chunks[-1].end_ms == 480_000
    assert all(
        chunk.end_ms - chunk.start_ms <= 180_000
        for chunk in chunks
    )


def test_timeline_prompts_and_validation_reject_coarse_or_unlinked_events():
    chunk = build_transcript_chunks(
        [
            TranscriptSegment(
                sequence=1,
                start_ms=0,
                end_ms=360_000,
                text="持续讨论一个主题。",
            )
        ],
        max_chars=100_000,
        max_duration_ms=360_000,
        overlap_segments=0,
    )[0]

    assert "最长 5 分钟" in chunk_prompt(chunk)
    assert "固定分段元数据" in chunk_prompt(chunk)
    assert "不得用十几分钟的宽泛区间" in final_prompt([], [])

    with pytest.raises(ExternalServiceError, match="最多 5 分钟"):
        SummarizationService._validate_timeline_granularity(
            SummaryCandidate(
                start_ms=0,
                end_ms=MAX_TIMELINE_EVENT_DURATION_MS + 1,
                title="过宽事件",
                detail="时间范围过宽。",
                evidence_segment_ids=[1],
            ),
            {1: (0, 360_000)},
            "分段时间线",
        )

    with pytest.raises(ExternalServiceError, match="不重叠"):
        SummarizationService._validate_timeline_granularity(
            TimelineItem(
                start_ms=0,
                end_ms=60_000,
                title="错误时间",
                detail="证据在另一个时间段。",
                evidence_segment_ids=[1],
            ),
            {1: (120_000, 180_000)},
            "时间线",
        )


@pytest.mark.asyncio
async def test_chunk_window_is_normalized_instead_of_failing(
    settings, repository
):
    llm = RewritingChunkWindowLLM()
    service = SummarizationService(settings, repository, llm)

    summary = await service._request_chunk(
        "测试提示词",
        {1},
        {1: (0, 5000)},
        expected_start_ms=0,
        expected_end_ms=5000,
    )

    assert summary.start_ms == 0
    assert summary.end_ms == 5000
    assert llm.calls == 1


@pytest.mark.asyncio
async def test_summarizes_with_evidence(settings, repository):
    job, _ = repository.create_or_get_job(
        "https://h5.48.cn/2019appshare/memberLiveShare/index.html?id=123456",
        "123456",
    )
    service = SummarizationService(settings, repository, FakeLLM())
    summary, markdown = await service.summarize(
        job_id=job.id,
        live_id=job.live_id,
        title="测试直播",
        member_name="成员",
        segments=[
            TranscriptSegment(
                sequence=1,
                start_ms=0,
                end_ms=5000,
                text="大家好，今天聊聊最近的安排。",
            )
        ],
        peaks=[
            DanmakuPeak(
                rank=1,
                start_ms=0,
                end_ms=30_000,
                message_count=12,
                score=4,
                samples=[],
            )
        ],
    )
    assert summary.timeline[0].evidence_segment_ids == [1]
    assert "观众积极回应" in summary.danmaku_peak_summaries[0].summary
    assert "# 测试直播" in markdown
    assert repository.get_summary_chunks(job.id, PROMPT_VERSION)


@pytest.mark.asyncio
async def test_rejects_invented_evidence(settings, repository):
    job, _ = repository.create_or_get_job(
        "https://h5.48.cn/2019appshare/memberLiveShare/index.html?id=123457",
        "123457",
    )
    service = SummarizationService(
        settings, repository, FakeLLM(invalid_final=True)
    )
    with pytest.raises(ExternalServiceError, match="不存在"):
        await service.summarize(
            job_id=job.id,
            live_id=job.live_id,
            title="测试直播",
            member_name="成员",
            segments=[
                TranscriptSegment(
                    sequence=1,
                    start_ms=0,
                    end_ms=5000,
                    text="大家好。",
                )
            ],
            peaks=[],
        )


@pytest.mark.asyncio
async def test_final_summary_retries_with_schema_feedback(
    settings, repository
):
    job, _ = repository.create_or_get_job(
        "https://h5.48.cn/2019appshare/memberLiveShare/index.html?id=123458",
        "123458",
    )
    llm = RepairingFinalLLM()
    service = SummarizationService(settings, repository, llm)

    summary, _ = await service.summarize(
        job_id=job.id,
        live_id=job.live_id,
        title="测试直播",
        member_name="成员",
        segments=[
            TranscriptSegment(
                sequence=1,
                start_ms=0,
                end_ms=5000,
                text="大家好。",
            )
        ],
        peaks=[],
    )

    assert summary.overview == "主播向观众问好。"
    assert llm.prompts[0]["response_model"] is ChunkSummary
    assert llm.prompts[1]["response_model"] is FinalSummary
    assert "previous_response_validation_error" in llm.prompts[2][
        "user_prompt"
    ]


def test_timeline_keeps_all_model_items_and_fills_late_chunks():
    chunks = [
        ChunkSummary(
            start_ms=index * 1_200_000,
            end_ms=(index + 1) * 1_200_000,
            summary=f"第 {index + 1} 段",
            timeline_candidates=[
                SummaryCandidate(
                    start_ms=index * 1_200_000 + 300_000,
                    end_ms=index * 1_200_000 + 360_000,
                    title=f"分段事件 {index + 1}",
                    detail=f"第 {index + 1} 段的代表事件。",
                    evidence_segment_ids=[index + 1],
                )
            ],
            evidence_segment_ids=[index + 1],
        )
        for index in range(4)
    ]
    early_items = [
        TimelineItem(
            start_ms=index * 20_000,
            end_ms=index * 20_000 + 10_000,
            title=f"前段事件 {index + 1}",
            detail="模型保留的前段事件。",
            evidence_segment_ids=[1],
        )
        for index in range(20)
    ]

    timeline = SummarizationService._balanced_timeline(
        early_items,
        chunks,
    )

    assert len(timeline) == 23
    assert {item.title for item in early_items}.issubset(
        {item.title for item in timeline}
    )
    assert timeline[-1].start_ms == 3_900_000
    assert {
        evidence_id
        for item in timeline
        for evidence_id in item.evidence_segment_ids
    } >= {1, 2, 3, 4}


class MiscalculatedTimestampLLM:
    """模型引用了正确的字幕，但把 HH:MM:SS 换算成毫秒时算错了。"""

    def __init__(self):
        self.calls = 0

    async def chat_json(self, **_):
        self.calls += 1
        return {
            "start_ms": 120_000,
            "end_ms": 180_000,
            "summary": "主播讲解了新歌。",
            "topics": [],
            "timeline_candidates": [
                {
                    "start_ms": 120,
                    "end_ms": 180,
                    "title": "讲解新歌",
                    "detail": "主播介绍新歌创作过程。",
                    "evidence_segment_ids": [7],
                }
            ],
            "highlight_candidates": [
                {
                    "start_ms": 0,
                    "end_ms": 999_999,
                    "title": "新歌片段",
                    "detail": "主播清唱了一段。",
                    "evidence_segment_ids": [7],
                }
            ],
            "verification_needed": [],
            "evidence_segment_ids": [7],
        }


def test_chunk_prompt_gives_millisecond_attributes_to_avoid_conversion():
    chunk = build_transcript_chunks(
        [
            TranscriptSegment(
                sequence=7,
                start_ms=120_000,
                end_ms=180_000,
                text="这首新歌写了很久。",
            )
        ],
        max_chars=100_000,
        max_duration_ms=360_000,
        overlap_segments=0,
    )[0]
    prompt = chunk_prompt(chunk)

    assert 'start_ms="120000"' in prompt
    assert 'end_ms="180000"' in prompt
    assert 'start="00:02:00"' in prompt
    assert "必须直接复制自 evidence_segment_ids" in prompt
    assert "禁止自行从" in prompt


def test_final_prompt_requires_copying_candidate_windows():
    assert "必须直接复制自 trusted_chunk_summaries" in final_prompt([], [])


@pytest.mark.asyncio
async def test_miscalculated_windows_are_repaired_from_evidence(
    settings, repository
):
    llm = MiscalculatedTimestampLLM()
    service = SummarizationService(settings, repository, llm)

    summary = await service._request_chunk(
        "测试提示词",
        {7},
        {7: (120_000, 180_000)},
        expected_start_ms=120_000,
        expected_end_ms=180_000,
    )

    assert llm.calls == 1
    candidate = summary.timeline_candidates[0]
    assert (candidate.start_ms, candidate.end_ms) == (120_000, 180_000)
    highlight = summary.highlight_candidates[0]
    assert (highlight.start_ms, highlight.end_ms) == (120_000, 180_000)


def test_repair_clamps_overlong_evidence_span_to_max_duration():
    repaired = SummarizationService._repair_window(
        SummaryCandidate(
            start_ms=0,
            end_ms=900_000,
            title="跨度过长",
            detail="引用了很长的证据。",
            evidence_segment_ids=[1, 2],
        ),
        {1: (0, 10_000), 2: (600_000, 900_000)},
        bound_start_ms=0,
        bound_end_ms=900_000,
        require_evidence_overlap=True,
        max_duration_ms=MAX_TIMELINE_EVENT_DURATION_MS,
    )

    assert repaired.start_ms == 0
    assert repaired.end_ms == MAX_TIMELINE_EVENT_DURATION_MS


def test_repair_ignores_evidence_outside_the_current_chunk():
    repaired = SummarizationService._repair_window(
        SummaryCandidate(
            start_ms=0,
            end_ms=900_000,
            title="跨分段证据",
            detail="引用包含上一个分段和当前分段的字幕。",
            evidence_segment_ids=[1, 2],
        ),
        {1: (0, 10_000), 2: (700_000, 710_000)},
        bound_start_ms=100_000,
        bound_end_ms=900_000,
        require_evidence_overlap=True,
        max_duration_ms=MAX_TIMELINE_EVENT_DURATION_MS,
    )

    assert repaired.start_ms == 700_000
    assert repaired.end_ms == 710_000


def test_repair_leaves_sound_windows_untouched():
    item = TimelineItem(
        start_ms=130_000,
        end_ms=150_000,
        title="正常事件",
        detail="时间范围合理。",
        evidence_segment_ids=[7],
    )
    repaired = SummarizationService._repair_window(
        item,
        {7: (120_000, 180_000)},
        bound_start_ms=0,
        bound_end_ms=180_000,
        require_evidence_overlap=True,
        max_duration_ms=MAX_TIMELINE_EVENT_DURATION_MS,
    )

    assert repaired is item


def test_repair_skips_items_whose_evidence_is_unknown():
    item = TimelineItem(
        start_ms=0,
        end_ms=1000,
        title="幻觉证据",
        detail="引用了不存在的字幕。",
        evidence_segment_ids=[999],
    )
    repaired = SummarizationService._repair_window(
        item,
        {7: (120_000, 180_000)},
        bound_start_ms=0,
        bound_end_ms=180_000,
        require_evidence_overlap=True,
        max_duration_ms=MAX_TIMELINE_EVENT_DURATION_MS,
    )

    assert repaired is item


class EchoChunkLLM:
    def __init__(self):
        self.chunk_calls = 0
        self.final_calls = 0

    async def chat_json(self, *, user_prompt, response_model, **_):
        windows = [
            (int(sequence), int(start), int(end))
            for sequence, start, end in re.findall(
                r'<segment id="(\d+)" start_ms="(\d+)" end_ms="(\d+)"',
                user_prompt,
            )
        ]
        if response_model is ChunkSummary:
            self.chunk_calls += 1
            first, last = windows[0], windows[-1]
            return {
                "start_ms": first[1],
                "end_ms": last[2],
                "summary": "成员聊了近况。",
                "topics": [],
                "timeline_candidates": [
                    {
                        "start_ms": first[1],
                        "end_ms": first[2],
                        "title": "近况",
                        "detail": "成员聊了近况。",
                        "evidence_segment_ids": [first[0]],
                    }
                ],
                "highlight_candidates": [],
                "verification_needed": [],
                "evidence_segment_ids": [first[0]],
            }
        self.final_calls += 1
        return {
            "overview": "成员聊了近况。",
            "timeline": [],
            "topics": [],
            "highlights": [],
            "danmaku_peak_summaries": [],
            "verification_needed": [],
        }


@pytest.mark.asyncio
async def test_closed_chunks_summarized_while_recording_are_reused(
    settings, repository
):
    job, _ = repository.create_or_get_job(
        "https://h5.48.cn/2019appshare/memberLiveShare/index.html?id=123456",
        "123456",
    )
    minute_ms = 60_000
    segments = [
        TranscriptSegment(
            sequence=index + 1,
            start_ms=index * minute_ms,
            end_ms=index * minute_ms + 50_000,
            text=f"第{index + 1}分钟的内容。",
        )
        for index in range(20)
    ]
    llm = EchoChunkLLM()
    service = SummarizationService(settings, repository, llm)

    await service.summarize_closed_chunks(
        job_id=job.id, segments=segments[:13]
    )
    calls_while_recording = llm.chunk_calls
    await service.summarize(
        job_id=job.id,
        live_id=job.live_id,
        title="测试",
        member_name="成员",
        segments=segments,
        peaks=[],
    )

    all_chunks = build_transcript_chunks(
        segments,
        max_chars=settings.llm_max_input_chars,
        max_duration_ms=round(
            settings.llm_chunk_max_duration_minutes * minute_ms
        ),
        overlap_segments=settings.llm_chunk_overlap_segments,
    )
    assert calls_while_recording >= 1
    assert llm.chunk_calls == len(all_chunks)
    assert llm.final_calls == 1
