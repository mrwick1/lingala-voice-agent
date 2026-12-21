"""Call record: latency math, record shape, and the transcript observer."""

import time
from types import SimpleNamespace

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    TranscriptionFrame,
    TTSTextFrame,
    VADUserStoppedSpeakingFrame,
)

from agent.record import CallRecorder, TranscriptObserver, percentile, summarize_latency


def test_percentile_nearest_rank():
    assert percentile([], 95) is None
    assert percentile([1.0], 95) == 1.0
    assert percentile([float(i) for i in range(1, 21)], 95) == 19.0
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0


def test_summarize_latency():
    turns = [{"ttfb_s": {"STT": 0.5, "LLM": 0.8}}, {"ttfb_s": {"LLM": 1.2}}]
    s = summarize_latency([1.0, 2.0, 3.0], turns)
    assert s["user_stop_to_bot_audio"] == {"n": 3, "median_s": 2.0, "p95_s": 3.0}
    assert s["ttfb:LLM"]["n"] == 2 and s["ttfb:LLM"]["median_s"] == 1.0
    assert s["ttfb:STT"]["n"] == 1


def test_summarize_latency_empty():
    assert summarize_latency([], [])["user_stop_to_bot_audio"]["median_s"] is None


def test_record_defaults_to_hung_up_early():
    r = CallRecorder(models={"llm": "x"}).build({}, None)
    assert r["outcome"] == "hung_up_early"
    for key in ("call_id", "transcript", "extraction", "latency", "consent", "is_18_plus"):
        assert key in r


def push(frame):
    return SimpleNamespace(frame=frame, first_push=True)


def tts(text):
    return TTSTextFrame(text=text, text_type="word")


async def test_observer_builds_transcript_with_interruption_and_response_time():
    rec = CallRecorder(models={})
    obs = TranscriptObserver(rec)

    # Greeting, cut off by the participant.
    await obs.on_push_frame(push(BotStartedSpeakingFrame()))
    await obs.on_push_frame(push(tts("Mbote!")))
    await obs.on_push_frame(push(InterruptionFrame()))
    # Participant speaks and stops; the bot replies.
    await obs.on_push_frame(push(TranscriptionFrame(text="Iyo", user_id="u", timestamp="")))
    await obs.on_push_frame(push(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=time.time() - 1.0)))
    await obs.on_push_frame(push(BotStartedSpeakingFrame()))
    await obs.on_push_frame(push(tts("Matondo.")))
    await obs.on_push_frame(push(BotStoppedSpeakingFrame()))

    lines = [(t["speaker"], t["text"], t.get("interrupted")) for t in rec.transcript]
    assert lines == [("bot", "Mbote!", True), ("participant", "Iyo", None), ("bot", "Matondo.", False)]
    assert len(rec.responses) == 1 and 1.1 <= rec.responses[0] < 2.0
    assert rec.transcript[-1]["response_s"] == rec.responses[0]


async def test_observer_counts_each_frame_once():
    rec = CallRecorder(models={})
    obs = TranscriptObserver(rec)
    frame = TranscriptionFrame(text="Iyo", user_id="u", timestamp="")
    await obs.on_push_frame(push(frame))
    await obs.on_push_frame(SimpleNamespace(frame=frame, first_push=False))
    assert len(rec.transcript) == 1
