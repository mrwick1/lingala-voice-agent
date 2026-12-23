"""Turn-taking settings of the voice pipeline. No audio, no models."""

from pipecat.frames.frames import (
    InterimTranscriptionFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.tests.utils import run_test

from agent.bot import user_params


async def starts_a_turn(frame):
    aggregator = LLMContextAggregatorPair(LLMContext(), user_params=user_params()).user()
    down, _ = await run_test(aggregator, frames_to_send=[frame])
    return any(isinstance(f, UserStartedSpeakingFrame) for f in down)


async def test_speech_too_quiet_for_the_vad_does_not_start_a_turn():
    # The VAD never stops, so the STT never commits the text and the turn would not end.
    assert not await starts_a_turn(InterimTranscriptionFrame("What ?", "", "now"))


async def test_final_text_that_arrives_late_starts_a_turn():
    assert await starts_a_turn(TranscriptionFrame("Mpo na nini ?", "", "now"))
