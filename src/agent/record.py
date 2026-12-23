"""Call record: transcript, flow results, latency, and post-call extraction.

During the call, TranscriptObserver watches frames in the pipeline and
feeds CallRecorder: each participant utterance, each bot utterance (with an
"interrupted" flag), and each latency breakdown from Pipecat's
UserBotLatencyObserver (wired in bot.py).
After hang-up, finalize() runs one LLM call to extract answers and themes,
then writes records/<call_id>.json. Extraction is off the live path, so it
adds no delay to the conversation.
"""

import json
import math
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from loguru import logger
from openai import AsyncOpenAI
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    TranscriptionFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frameworks.rtvi.frames import RTVISendTextFrame
from pipecat.transports.base_output import BaseOutputTransport

from agent import prompts

THEMES = [
    "trust_in_vaccines",
    "distrust_or_fear",
    "side_effects",
    "access_and_cost",
    "religion_or_tradition",
    "misinformation_or_rumours",
    "information_sources",
    "health_workers",
    "family_and_children",
    "past_experience",
]

EXTRACTION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answers", "themes", "language_notes"],
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["question_id", "summary_en", "answered"],
                "properties": {
                    "question_id": {"type": "string"},
                    "summary_en": {"type": "string"},
                    "answered": {"type": "boolean"},
                },
            },
        },
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["theme", "sentiment", "quote"],
                "properties": {
                    "theme": {"type": "string", "enum": THEMES},
                    "sentiment": {"type": "string", "enum": ["positive", "negative", "mixed"]},
                    "quote": {"type": "string"},
                },
            },
        },
        "language_notes": {"type": "string"},
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile. Small samples are fine for a demo call."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def summarize_latency(responses: list[float], turns: list[dict]) -> dict:
    """Median and p95 of the response time and of each service's time to first byte.

    responses: seconds from the moment the participant stopped speaking to
    the first bot audio, one per bot reply (measured by TranscriptObserver).
    turns: Pipecat latency breakdowns; used for the per-service TTFB only.
    """

    def stats(values: list[float]) -> dict:
        if not values:
            return {"n": 0, "median_s": None, "p95_s": None}
        return {
            "n": len(values),
            "median_s": round(statistics.median(values), 3),
            "p95_s": round(percentile(values, 95), 3),
        }

    summary = {"user_stop_to_bot_audio": stats(responses)}
    services = sorted({name for t in turns for name in t["ttfb_s"]})
    for name in services:
        summary[f"ttfb:{name}"] = stats([t["ttfb_s"][name] for t in turns if name in t["ttfb_s"]])
    return summary


class CallRecorder:
    def __init__(self, models: dict, records_dir: str = "records"):
        self.call_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex
        self.records_dir = Path(records_dir)
        self.models = models
        self.started_at = _now()
        self._t0 = time.monotonic()
        self.transcript: list[dict] = []
        self.latency_turns: list[dict] = []
        self.responses: list[float] = []

    def _offset(self) -> float:
        return round(time.monotonic() - self._t0, 2)

    def add_user(self, text: str | None, **times: float) -> None:
        if text:
            self.transcript.append({"t": self._offset(), "speaker": "participant", "text": text, **times})

    def add_bot(self, text: str, interrupted: bool, t: float, **times: float) -> None:
        if text or interrupted:
            self.transcript.append({"t": t, "speaker": "bot", "text": text, "interrupted": interrupted, **times})

    def add_response(self, secs: float) -> None:
        self.responses.append(round(secs, 3))
        if self.transcript and self.transcript[-1]["speaker"] == "bot":
            self.transcript[-1]["response_s"] = round(secs, 3)

    def add_latency(self, breakdown) -> None:
        """Store one Pipecat LatencyBreakdown (one user-stop to bot-audio cycle)."""
        ttfb: dict[str, float] = {}
        for m in breakdown.ttfb:
            # Keep the first TTFB per service; later ones belong to retries or extra sentences.
            ttfb.setdefault(m.processor.split("#")[0], round(m.duration_secs, 3))
        self.latency_turns.append(
            {
                "t": self._offset(),
                "user_turn_s": round(breakdown.user_turn_secs, 3) if breakdown.user_turn_secs else None,
                "ttfb_s": ttfb,
                "function_calls": [
                    {"name": f.function_name, "s": round(f.duration_secs, 3)} for f in breakdown.function_calls
                ],
                # Pipecat's named parts of the response time (VAD wait, STT, LLM tool call, TTS).
                # Some parts can start at an earlier event, so they do not always sum to it.
                "contributions": [
                    {"key": c.key, "s": round(c.duration_secs, 3)} for c in breakdown.contributions
                ],
            }
        )

    def build(self, flow_state: dict, extraction: dict | None) -> dict:
        # Keep words only from people who consented and are not under 18.
        keep_words = flow_state.get("consent") is True and flow_state.get("is_18_plus") is not False
        return {
            "call_id": self.call_id,
            "started_at": self.started_at,
            "ended_at": _now(),
            "duration_s": self._offset(),
            "models": self.models,
            "outcome": flow_state.get("outcome", "hung_up_early"),
            "consent": flow_state.get("consent"),
            "consent_proof": flow_state.get("consent_proof") if keep_words else None,
            "is_18_plus": flow_state.get("is_18_plus"),
            "questions_completed": flow_state.get("questions_completed", 0),
            "follow_ups": flow_state.get("follow_up_log", []),
            "transcript": self.transcript if keep_words else [],
            "extraction": extraction,
            "latency": {
                "summary": summarize_latency(self.responses, self.latency_turns),
                "breakdowns": self.latency_turns,
            },
        }

    async def finalize(self, flow_state: dict) -> Path:
        record = self.build(flow_state, None)
        if record["outcome"] == "completed" or (
            record["outcome"] in ("hung_up_early", "no_response") and record["questions_completed"]
        ):
            try:
                record["extraction"] = await extract(self.transcript)
            except Exception as e:  # the record must still be written
                logger.error(f"Extraction failed: {e}")
                record["extraction"] = {"error": str(e)}
        self.records_dir.mkdir(parents=True, exist_ok=True)
        path = self.records_dir / f"{self.call_id}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
        path.with_suffix(".md").write_text(summary_markdown(record))
        logger.info(f"Call record written: {path} (summary: {path.with_suffix('.md').name})")
        return path


class TranscriptObserver(BaseObserver):
    """Builds the transcript from frames, in the order things were said.

    - Participant: final STT transcriptions (voice) or RTVI send-text (text-mode harness).
    - Bot: the words the TTS spoke between "bot started speaking" and
      "bot stopped speaking". An interruption in between marks the turn as
      interrupted and keeps only the words spoken before it.
    - Times (seconds from the start of the call): "ended_t" is when the speech
      stopped. "started_t" is when the participant started to talk, from the VAD.
      An interrupted bot turn has "user_started_t": when the participant cut in.
    - Response time: from the moment the participant really stopped speaking
      (VAD stop time minus its silence wait) to the first bot audio.
    """

    def __init__(self, recorder: CallRecorder):
        super().__init__()
        self._recorder = recorder
        self._speaking = False
        self._words: list[str] = []
        self._start_t = 0.0
        self._user_silent_at: float | None = None  # wall clock, from the last VAD stop
        self._pending_response: float | None = None
        self._user_times: dict[str, float] = {}  # started_t, ended_t since the last transcription
        self._talking_since: float | None = None  # start of the speech in progress

    def _flush(self, interrupted: bool) -> None:
        text = " ".join(" ".join(self._words).split())
        times = {"ended_t": self._recorder._offset()}
        if interrupted and "started_t" in self._user_times:
            times["user_started_t"] = self._user_times["started_t"]
        self._recorder.add_bot(text, interrupted, self._start_t, **times)
        if self._pending_response is not None:
            self._recorder.add_response(self._pending_response)
            self._pending_response = None
        self._words, self._speaking = [], False

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if isinstance(frame, TTSTextFrame):
            # TTS queues words ahead of playback. The output transport releases
            # each word on its clock and drops queued words on interruption.
            if self._speaking and isinstance(data.source, BaseOutputTransport):
                self._words.append(frame.text)
            return
        if not data.first_push:
            return
        if isinstance(frame, VADUserStartedSpeakingFrame):
            # VAD confirms speech start_secs after it began. Keep the first start of the utterance.
            self._talking_since = round(self._recorder._offset() - frame.start_secs, 2)
            self._user_times.setdefault("started_t", self._talking_since)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._user_silent_at = frame.timestamp - frame.stop_secs
            self._talking_since = None
            self._user_times["ended_t"] = round(self._recorder._offset() - frame.stop_secs, 2)
        elif isinstance(frame, TranscriptionFrame):
            self._recorder.add_user(frame.text, **self._user_times)
            # The next sentence can start before this transcription arrives.
            self._user_times = {} if self._talking_since is None else {"started_t": self._talking_since}
        elif isinstance(frame, RTVISendTextFrame):
            self._recorder.add_user(frame.text)
        elif isinstance(frame, BotStartedSpeakingFrame) and not self._speaking:
            self._speaking, self._words = True, []
            self._user_times = {}  # a noise that gave no transcription
            self._start_t = self._recorder._offset()
            if self._user_silent_at is not None:  # a reply to the participant, not the greeting
                self._pending_response = time.time() - self._user_silent_at
                self._user_silent_at = None
        elif isinstance(frame, InterruptionFrame) and self._speaking:
            self._flush(interrupted=True)
        elif isinstance(frame, BotStoppedSpeakingFrame) and self._speaking:
            self._flush(interrupted=False)


def extraction_messages(transcript: list[dict]) -> list[dict]:
    lines = "\n".join(f"{t['speaker']}: {t['text']}" for t in transcript if t.get("text"))
    questions = "\n".join(f"- {q['id']}: {q['en']}" for q in prompts.QUESTIONS)
    return [
        {
            "role": "system",
            "content": (
                "You analyse a qualitative research interview about vaccine perceptions. "
                "The transcript is in Lingala, sometimes mixed with French. For each question, "
                "summarise the participant's answer in English. Tag themes only when the "
                "participant expressed them; quote their exact words (original language). "
                "Do not invent content. In language_notes, mention French code-switching "
                "and any transcription problems you notice."
            ),
        },
        {"role": "user", "content": f"Questions:\n{questions}\n\nTranscript:\n{lines}"},
    ]


async def extract(transcript: list[dict]) -> dict:
    async with AsyncOpenAI(
        api_key=os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY"),
        base_url=os.getenv("LLM_BASE_URL") or None,
    ) as client:
        response = await client.chat.completions.create(
            model=os.getenv("EXTRACTION_MODEL") or os.getenv("LLM_MODEL", "gpt-5.6-terra"),
            messages=extraction_messages(transcript),
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "call_extraction", "strict": True, "schema": EXTRACTION_SCHEMA},
            },
        )
    return json.loads(response.choices[0].message.content)


def summary_markdown(record: dict) -> str:
    """A short, readable version of the record for a person, written next to the JSON."""
    response = record["latency"]["summary"]["user_stop_to_bot_audio"]
    lines = [
        f"# Call {record['call_id']}",
        "",
        f"- Outcome: **{record['outcome']}**",
        f"- Consent: {record['consent']}, 18 or older: {record['is_18_plus']}",
        f"- Questions completed: {record['questions_completed']} of {len(prompts.QUESTIONS)}",
        f"- Duration: {record['duration_s']} s",
        f"- Response time: median {response['median_s']} s, p95 {response['p95_s']} s ({response['n']} replies)"
        if response["n"]
        else "- Response time: no replies measured",
    ]
    extraction = record.get("extraction") or {}
    if extraction.get("answers"):
        lines += ["", "## Answers", ""]
        lines += [f"- **{a['question_id']}**: {a['summary_en']}" for a in extraction["answers"]]
    if extraction.get("themes"):
        lines += ["", "## Themes", ""]
        lines += [f"- {t['theme']} ({t['sentiment']}): \"{t['quote']}\"" for t in extraction["themes"]]
    if extraction.get("language_notes"):
        lines += ["", "## Language notes", "", extraction["language_notes"]]
    if record["transcript"]:
        lines += ["", "## Transcript", ""]
        for t in record["transcript"]:
            mark = " *(interrupted)*" if t.get("interrupted") else ""
            lines.append(f"- `{t['t']:>6.1f}s` **{t['speaker']}**: {t['text']}{mark}")
    return "\n".join(lines) + "\n"
