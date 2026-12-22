"""Builds the STT, LLM and TTS services from environment variables.

Swap a provider or model by editing .env, not code. The LLM works with any
OpenAI-compatible endpoint (OpenAI, OpenRouter, Groq, a local llama.cpp
server) through LLM_BASE_URL.
"""

import os

from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService
from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transcriptions.language import Language


def env(name: str, default: str | None = None) -> str:
    value = os.getenv(name) or default  # an empty value counts as unset
    if not value:
        raise RuntimeError(f"Missing environment variable: {name}")
    return value


def make_stt() -> ElevenLabsRealtimeSTTService:
    # Streaming STT: audio goes up while the person speaks, so the final
    # text is ready soon after they stop. Lingala first, French as a second
    # language for code-switching.
    return ElevenLabsRealtimeSTTService(
        api_key=env("ELEVENLABS_API_KEY"),
        settings=ElevenLabsRealtimeSTTService.Settings(
            model=env("STT_MODEL", "scribe_v3_live"),
            language=Language.LN,
            secondary_languages=["fra"],
            keyterms=["vaccin", "vaccination", "piqûre"],
        ),
    )


def make_llm() -> OpenAILLMService:
    effort = os.getenv("LLM_REASONING_EFFORT", "none")  # empty: send no reasoning_effort
    return OpenAILLMService(
        api_key=os.getenv("LLM_API_KEY") or env("OPENAI_API_KEY"),
        base_url=os.getenv("LLM_BASE_URL") or None,
        settings=OpenAILLMService.Settings(
            model=env("LLM_MODEL", "gpt-5.6-terra"),
            # Low reasoning keeps time to first token short for live talk.
            # One tool call per reply: two calls would run two transitions, and the
            # last one would win (skip a question or undo a withdrawal).
            extra={"parallel_tool_calls": False} | ({"reasoning_effort": effort} if effort else {}),
        ),
    )


def make_tts():
    if env("TTS_PROVIDER", "elevenlabs") == "openai":
        # Cheap option for automated test runs. Not a Lingala voice.
        from pipecat.services.openai.tts import OpenAITTSService

        return OpenAITTSService(api_key=env("OPENAI_API_KEY"))
    # The standard TTS websocket does not serve Eleven v3/v4 (the models with
    # Lingala). The Text-to-Dialogue websocket streams them, hence the Dialogue
    # service. HTTP streaming also serves them (the harness uses it).
    return ElevenLabsDialogueTTSService(
        api_key=env("ELEVENLABS_API_KEY"),
        settings=ElevenLabsDialogueTTSService.Settings(
            model=env("TTS_MODEL", "eleven_v4_turbo"),
            voice=env("TTS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb"),
            language=Language.LN,
        ),
    )


def describe() -> dict:
    """Model names for the call record."""
    return {
        "stt": f"elevenlabs/{env('STT_MODEL', 'scribe_v3_live')}",
        "llm": env("LLM_MODEL", "gpt-5.6-terra"),
        "tts": "openai/gpt-4o-mini-tts"
        if env("TTS_PROVIDER", "elevenlabs") == "openai"
        else f"elevenlabs/{env('TTS_MODEL', 'eleven_v4_turbo')}",
    }
