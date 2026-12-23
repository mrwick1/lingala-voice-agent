"""Call record: latency math, record shape, and the transcript observer."""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    TranscriptionFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.transports.base_output import BaseOutputTransport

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
    if isinstance(frame, TTSTextFrame):
        return SimpleNamespace(frame=frame, source=Mock(spec=BaseOutputTransport), first_push=False)
    return SimpleNamespace(frame=frame, first_push=True, source=None)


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


async def test_interruption_and_speech_times(monkeypatch):
    rec = CallRecorder(models={})
    obs = TranscriptObserver(rec)

    async def at(t, frame):
        monkeypatch.setattr(rec, "_offset", lambda: t)
        await obs.on_push_frame(push(frame))

    await at(0.1, VADUserStartedSpeakingFrame(start_secs=0.2))  # noise before the greeting
    await at(1.0, BotStartedSpeakingFrame())
    await at(1.5, tts("Mbote!"))
    # VAD reports speech 0.2 s after it began, and silence 0.2 s after it began.
    await at(5.2, VADUserStartedSpeakingFrame(start_secs=0.2))
    await at(5.21, InterruptionFrame())
    await at(7.2, VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await at(7.6, TranscriptionFrame(text="Pardon", user_id="u", timestamp=""))
    await at(9.0, BotStartedSpeakingFrame())
    await at(9.5, tts("Matondo."))
    await at(10.0, BotStoppedSpeakingFrame())

    cut, user, reply = rec.transcript
    assert (cut["t"], cut["user_started_t"], cut["ended_t"]) == (1.0, 5.0, 5.21)
    assert (user["started_t"], user["ended_t"], user["t"]) == (5.0, 7.0, 7.6)
    assert reply["ended_t"] == 10.0 and "user_started_t" not in reply


async def test_speech_that_starts_before_the_last_transcription_keeps_its_start(monkeypatch):
    rec = CallRecorder(models={})
    obs = TranscriptObserver(rec)

    async def at(t, frame):
        monkeypatch.setattr(rec, "_offset", lambda: t)
        await obs.on_push_frame(push(frame))

    await at(1.2, VADUserStartedSpeakingFrame(start_secs=0.2))
    await at(2.2, VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await at(2.5, VADUserStartedSpeakingFrame(start_secs=0.2))  # the next sentence
    await at(2.6, TranscriptionFrame(text="Iyo.", user_id="u", timestamp=""))
    await at(4.2, VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await at(4.6, TranscriptionFrame(text="Nandimi.", user_id="u", timestamp=""))

    assert [(t["started_t"], t["ended_t"]) for t in rec.transcript] == [(1.0, 2.0), (2.3, 4.0)]


async def test_observer_counts_each_frame_once():
    rec = CallRecorder(models={})
    obs = TranscriptObserver(rec)
    frame = TranscriptionFrame(text="Iyo", user_id="u", timestamp="")
    await obs.on_push_frame(push(frame))
    await obs.on_push_frame(SimpleNamespace(frame=frame, first_push=False))
    assert len(rec.transcript) == 1


async def test_interrupted_turn_excludes_queued_words():
    rec = CallRecorder({})
    obs = TranscriptObserver(rec)
    await obs.on_push_frame(push(BotStartedSpeakingFrame()))
    first = tts("Mbote!")
    for word in [first, tts("Ondimi?")]:
        await obs.on_push_frame(SimpleNamespace(frame=word, first_push=True, source=None))
    await obs.on_push_frame(push(first))
    await obs.on_push_frame(push(InterruptionFrame()))
    assert rec.transcript[0]["text"] == "Mbote!"


async def test_same_second_calls_keep_both_records(tmp_path, monkeypatch):
    from agent import record

    monkeypatch.setattr(record, "datetime", Mock(now=Mock(return_value=record.datetime.now())))
    a = await CallRecorder({}, tmp_path).finalize({"consent": True})
    b = await CallRecorder({}, tmp_path).finalize({"consent": False})
    assert a != b
    assert json.loads(a.read_text())["consent"] is True


async def test_end_time_precedes_extraction(tmp_path, monkeypatch):
    rec = CallRecorder({}, tmp_path)
    monkeypatch.setattr("agent.record._now", lambda: "hangup")
    monkeypatch.setattr(rec, "_offset", lambda: 10)

    async def extract(transcript):
        monkeypatch.setattr("agent.record._now", lambda: "later")
        monkeypatch.setattr(rec, "_offset", lambda: 15)
        return {"answers": []}

    monkeypatch.setattr("agent.record.extract", extract)
    path = await rec.finalize({"outcome": "completed"})
    data = json.loads(path.read_text())
    assert (data["ended_at"], data["duration_s"]) == ("hangup", 10)
    assert data["extraction"] == {"answers": []}


async def test_withdrawal_skips_extraction_after_answer(tmp_path, monkeypatch):
    extract = AsyncMock(return_value={})
    monkeypatch.setattr("agent.record.extract", extract)
    path = await CallRecorder({}, tmp_path).finalize({"outcome": "withdrawn", "questions_completed": 1})
    extract.assert_not_awaited()
    assert json.loads(path.read_text())["extraction"] is None


async def test_silent_partial_call_gets_extraction(tmp_path, monkeypatch):
    extract = AsyncMock(return_value={"answers": []})
    monkeypatch.setattr("agent.record.extract", extract)
    path = await CallRecorder({}, tmp_path).finalize({"outcome": "no_response", "questions_completed": 1})
    extract.assert_awaited_once()
    assert json.loads(path.read_text())["extraction"] == {"answers": []}


async def test_refused_and_minor_calls_keep_no_transcript(tmp_path):
    for state in (
        {"outcome": "declined_consent", "consent": False},
        {"outcome": "ineligible_under_18", "consent": True, "is_18_plus": False},
    ):
        rec = CallRecorder({}, tmp_path)
        rec.add_user("Te, nalingi te.")
        data = json.loads((await rec.finalize(state)).read_text())
        assert data["transcript"] == []


def test_latency_keeps_contributions(tmp_path):
    rec = CallRecorder({}, tmp_path)
    part = SimpleNamespace(key="llm_tool_call", label="LLM tool call", duration_secs=0.9123)
    rec.add_latency(SimpleNamespace(ttfb=[], user_turn_secs=None, function_calls=[], contributions=[part]))
    assert rec.latency_turns[0]["contributions"] == [{"key": "llm_tool_call", "s": 0.912}]


async def test_hang_up_before_consent_keeps_no_transcript(tmp_path):
    rec = CallRecorder({}, tmp_path)
    rec.add_user("Mbote.")
    data = json.loads((await rec.finalize({})).read_text())
    assert data["transcript"] == []


def test_p95_rounds_rank_up():
    assert percentile(list(range(1, 12)), 95) == 11


async def test_readable_summary_next_to_the_record(tmp_path, monkeypatch):
    extraction = {
        "answers": [{"question_id": "q1_first_thoughts", "summary_en": "Vaccines protect children.", "answered": True}],
        "themes": [{"theme": "trust_in_vaccines", "sentiment": "positive", "quote": "vaccin ezali malamu"}],
        "language_notes": "French: vaccin.",
    }
    monkeypatch.setattr("agent.record.extract", AsyncMock(return_value=extraction))
    rec = CallRecorder({}, tmp_path)
    rec.add_user("Moi je pense que vaccin ezali malamu.")
    path = await rec.finalize({"outcome": "completed", "consent": True, "is_18_plus": True, "questions_completed": 3})
    md = path.with_suffix(".md").read_text()
    for text in ("completed", "Vaccines protect children.", "trust_in_vaccines", "vaccin ezali malamu", "Moi je pense"):
        assert text in md


def test_consent_words_are_kept_only_with_the_transcript(tmp_path):
    proof = {"t": 30.2, "words": "Iyo. Nandimi."}
    recorder = CallRecorder(models={}, records_dir=str(tmp_path))
    state = {"consent": True, "consent_proof": proof}
    assert recorder.build(state, None)["consent_proof"] == proof
    assert recorder.build(state | {"is_18_plus": False}, None)["consent_proof"] is None
