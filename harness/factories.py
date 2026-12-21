"""Services the eval harness uses to play the participant.

The participant's turns are spoken in Lingala by an ElevenLabs voice that is
different from the bot's. The harness caches each synthesized line, so a
line costs TTS credits only on its first run.
"""

import os

from dotenv import load_dotenv
from pipecat.services.elevenlabs.tts import ElevenLabsHttpTTSService
from pipecat.transcriptions.language import Language

load_dotenv()

PARTICIPANT_VOICE = "EXAVITQu4vr4xnSDxMaL"  # ElevenLabs premade voice, unlike the bot's


def participant_voice(config: dict):
    import aiohttp

    return ElevenLabsHttpTTSService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        aiohttp_session=aiohttp.ClientSession(),
        settings=ElevenLabsHttpTTSService.Settings(
            model="eleven_v4_turbo",
            voice=config.get("voice") or PARTICIPANT_VOICE,
            language=Language.LN,
        ),
    )
