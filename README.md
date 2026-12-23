# Lingala voice agent

A Pipecat voice agent that runs a short qualitative interview in Lingala about vaccine perceptions. It greets the participant, gets verbal consent, checks that they are 18 or older, asks three open questions with follow-ups, and closes warmly. After each call, it writes a structured call record with the transcript, extracted answers and themes, and latency numbers.

- Sample call: [`samples/sample_call.md`](samples/sample_call.md) (readable summary), [`samples/sample_call.json`](samples/sample_call.json) (full record) and [`samples/sample_call.mp3`](samples/sample_call.mp3) (audio). The participant is simulated: a second ElevenLabs voice speaks scripted Lingala lines. The participant interrupts the greeting to ask what the study is for. The bot explains the study again, then asks for consent as a separate step. The participant mixes French into the answers and gets one follow-up.
- Results of that call: outcome `completed`, response time median **2.11 s**, p95 **3.00 s** (participant stops speaking → first bot audio).

## Run it

You need:

- An [ElevenLabs](https://elevenlabs.io) API key (speech to text, and the voice) and an [OpenAI](https://platform.openai.com) API key (the LLM). Calls use credits on both accounts.
- A microphone and headphones. Laptop speakers can feed the bot's voice back into the microphone.
- Docker on Linux, or [uv](https://docs.astral.sh/uv/) on Linux or macOS.

Get the code and add the two keys to `.env`:

```sh
git clone https://github.com/mrwick1/lingala-voice-agent.git
cd lingala-voice-agent
cp .env.example .env          # set ELEVENLABS_API_KEY and OPENAI_API_KEY
```

### With Docker (Linux)

```sh
docker compose up --build     # stop with Ctrl+C
```

The container writes `records/` as user 1000. If `id -u` does not print 1000, add your IDs to `.env` once:

```sh
printf 'UID=%s\nGID=%s\n' "$(id -u)" "$(id -g)" >> .env
```

The compose file uses host networking, because WebRTC sends audio over UDP on random ports. Docker Desktop is not tested with this setup. On a Mac, use the steps below.

### Without Docker (macOS or Linux)

```sh
uv sync                       # installs Python 3.12 and the locked packages
uv run python -m agent.bot    # stop with Ctrl+C
```

### Make a call

1. Open <http://localhost:7860/client>.
2. Allow the microphone and click **Connect**. The bot speaks first.
3. Answer in Lingala, with or without French words. Talk over the bot to interrupt it.
4. The bot ends the call after the closing line. You can also disconnect at any time.

After each call, `records/` gets two files: `<call_id>.json` (the full record) and `<call_id>.md` (a short readable summary). They appear a few seconds after the call, when the answers are extracted.

### Settings

`.env` needs only the two keys. [`.env.example`](.env.example) lists the optional settings: models, voice, reasoning effort, another OpenAI-compatible LLM endpoint, and a cheap voice for test runs. Restart the bot after a change. With Docker, run `docker compose up` again.

### If something goes wrong

| Problem                                   | Fix                                                                                                    |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| The browser does not ask for a microphone | Use `localhost`. Browsers block the microphone on plain `http://` pages from another machine.          |
| The bot interrupts itself                 | Use headphones.                                                                                        |
| The page does not load                    | Check that port 7860 is free, and read the log of `docker compose up`.                                 |
| Docker cannot write to `records/`         | Add `UID` and `GID` to `.env`, as shown above.                                                         |

### During a call

- Ask "what is this study for?" before you agree, and the bot explains the study again.
- During a question, ask the bot to repeat, and it says the last question again.
- Say "stop" at any time after consent, and the call ends with outcome `withdrawn`.
- Stay silent for about 8 s, and the bot asks if you are still there. After a second silence, it closes the call with outcome `no_response`.

## How it works

### Pipeline

One call is one Pipecat pipeline. Frames (audio, text, control signals) flow through the processors in order.

```mermaid
flowchart LR
    B[Browser mic] -->|WebRTC| TI[transport.input]
    TI --> STT[STT<br/>ElevenLabs Scribe v3 live<br/>Lingala + French]
    STT --> UA[user aggregator<br/>Silero VAD + Smart Turn]
    UA --> LLM[LLM<br/>GPT-5.6 Terra]
    LLM --> TTS[TTS<br/>ElevenLabs v4 turbo<br/>Lingala]
    TTS --> TO[transport.output]
    TO -->|WebRTC| S[Browser speaker]
    TO --> AA[assistant aggregator]
    FM[FlowManager<br/>flow.py] -. sets prompt, tools, fixed lines .-> LLM
    OBS[TranscriptObserver + latency observer<br/>record.py] -. watch every frame .-> TO
```

- **Turn-taking and interruptions.** Silero VAD detects speech. Smart Turn decides when the participant has finished. If the participant speaks while the bot talks, Pipecat stops the bot audio and drops the queued text. The transcript marks that bot turn as `interrupted`. Interim STT text does not start a turn, so the bot talks on over speech that is too quiet for the VAD.
- **Code-switching.** The STT runs with Lingala as the main language and French as a second language. The LLM prompt keeps common French words such as "vaccin". The TTS voice reads French words inside Lingala sentences.

### Interview flow

The interview is a state machine built with Pipecat Flows. Each step is a node. The LLM reports what it understood through a function call. The Python handler then picks the next node. So the script order lives in code, and the LLM cannot skip consent or the age check.

```mermaid
stateDiagram-v2
    [*] --> greeting
    greeting --> greeting: explain_study
    greeting --> consent: record_has_time(true)
    greeting --> exit_no_consent: record_has_time(false)
    consent --> greeting: explain_study
    consent --> consent: a yes before purpose and privacy were heard
    age_check --> withdrawn: withdraw
    question --> withdrawn: withdraw
    withdrawn --> [*]
    consent --> age_check: record_consent(true)
    consent --> exit_no_consent: record_consent(false)
    age_check --> question: record_age(true)
    age_check --> exit_under_18: record_age(false)
    question --> question: ask_follow_up (max 2 per question)
    question --> question: answer_done (next question)
    question --> question: repeat_question
    question --> close: answer_done (last question)
    close --> [*]
    exit_no_consent --> [*]
    exit_under_18 --> [*]
```

- **Fixed text for the gates.** The greeting, consent, age question, main questions and closing lines are fixed Lingala text in `prompts.py`. The bot speaks them word for word (`tts_say`). The LLM writes only short clarifications and the follow-up questions.
- **Consent and withdrawal.** A participant who asks about the study hears the greeting again, then the consent question, before the age check. A yes to consent counts only after the bot spoke the purpose of the study and the privacy line in full. If the participant talks over one of them, the consent step says it again. The code checks this, not the LLM. After consent, a request to stop ends the call with outcome `withdrawn`.
- **Repeat.** `repeat_question` says the last question or follow-up again. It does not count as a follow-up.
- **Silence.** After 8 s of silence on the participant's turn, the bot asks once if they are still there. A second silence in a row closes the call with outcome `no_response`. Any speech resets the count.
- **Follow-up cap in code.** After two follow-ups, the node no longer offers `ask_follow_up`. The participant can still end the interview.
- **One LLM call per turn.** A follow-up is the argument of `ask_follow_up`, and the bot speaks it directly. The LLM does not need a second call to phrase it.

### Call record

`TranscriptObserver` watches frames during the call. Each call ID includes a UUID. The recorder uses words released by the output transport and captures the end time before extraction. After hang-up, the agent extracts answers and themes from completed interviews and partial calls with at least one completed question. For withdrawn calls, the agent saves the local transcript and skips extraction. The record keeps a transcript only after the participant gives consent and does not say they are under 18. Otherwise the transcript is empty. If extraction fails, the outcome stays `completed` and `extraction.error` holds the reason. Each latency entry keeps Pipecat's named parts of the response time (`contributions`).

| Field                   | Content                                                                                                          |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `outcome`               | `completed`, `declined_consent`, `ineligible_under_18`, `withdrawn`, `no_response` or `hung_up_early`                          |
| `consent`, `is_18_plus` | Gate results, as recorded by the handlers                                                                        |
| `consent_proof`         | The participant's exact words when they agreed (`words`), and when they said them (`t`, seconds from the start). The sample call was made before this field was added. |
| `transcript`            | Each utterance with time offset and speaker. Bot turns have `interrupted` and `response_s`. Voice turns have start and end times, and an interrupted bot turn has the moment the participant cut in (`user_started_t`). The sample call was made before these times were added. |
| `follow_ups`            | Each follow-up question the bot asked, with its main question                                                    |
| `extraction`            | English summary per question, themes with sentiment and an exact quote, notes on code-switching and STT problems |
| `latency.summary`       | Median and p95 of the response time, and of each service's time to first byte                                    |

Next to each JSON record, the agent writes a Markdown summary: outcome, gates, duration, response time, answers, themes and the transcript.

The response time is measured from the moment the participant really stopped speaking (VAD stop time minus its silence wait) to the first bot audio.

## Code tour

| File                                               | What it does                                                                               |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| [`src/agent/bot.py`](src/agent/bot.py)             | Builds the pipeline for one call, starts the flow on connect, writes the record on hang-up |
| [`src/agent/flow.py`](src/agent/flow.py)           | The interview nodes and the handlers that choose the next node                             |
| [`src/agent/prompts.py`](src/agent/prompts.py)     | Fixed Lingala lines, questions, follow-up cap, LLM role                                    |
| [`src/agent/providers.py`](src/agent/providers.py) | Builds the STT, LLM and TTS services from `.env`                                           |
| [`src/agent/record.py`](src/agent/record.py)       | Transcript observer, latency summary, post-call extraction, JSON and Markdown writer       |
| [`harness/`](harness)                              | Scenarios for Pipecat's eval harness, and the participant voice                            |
| [`tests/`](tests)                                  | Unit tests for the flow rules and the record                                               |

## Design choices

| Choice                                                  | Why                                                                                                                                                                                | Alternative considered                                                                                                            |
| ------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Pipecat Flows state machine with gates in code          | A research script must not skip consent or eligibility. Branches and loops are plain Python.                                                                                       | One large prompt: simpler, but the LLM can skip or reorder steps.                                                                 |
| Fixed text for gates and main questions                 | The wording researchers approve is the wording the participant hears. No LLM translation risk at the gates.                                                                        | LLM-generated questions: more natural, but not reviewable in advance.                                                             |
| ElevenLabs Scribe v3 live (streaming STT)               | Lists Lingala, takes French as a second language, and streams, so the transcript is ready soon after the participant stops.                                                        | Whisper or MMS on a local GPU: free, but segmented (slower) and weak on French inside Lingala.                                    |
| GPT-5.6 Terra, reasoning off                            | In a 3-prompt Lingala test it had the cleanest output and a steady time to first token (1.1 to 1.4 s).                                                                             | GPT-5.6 Luna (faster, weaker Lingala), Gemini 3.8 Flash (natural, but added unrequested questions), Gemini 4 Hydrogen (3 to 5 s). |
| ElevenLabs Eleven v4 turbo (Text-to-Dialogue websocket) | Speaks Lingala and reads French words. The default voice (`TTS_VOICE_ID`) is an English stock voice; a native Lingala voice is a next step. Streams over a websocket; first audio in about 0.17 s.                                                                           | Local OmniVoice Lingala: no streaming, needs most of a 6 GB GPU.                                                                  |
| Providers from `.env`                                   | The LLM and TTS can change provider or model without code changes. The STT is fixed to ElevenLabs Scribe. The LLM accepts any OpenAI-compatible endpoint (`LLM_BASE_URL`), for example OpenRouter or a local llama.cpp server. | Hard-coded services.                                                                                                              |
| SmallWebRTC and Pipecat's prebuilt client page          | Peer-to-peer, no account, no custom UI.                                                                                                                                            | Daily or LiveKit rooms: need an account and a cloud service.                                                                      |
| Post-call extraction                                    | No delay in the live conversation. One call over the full transcript sees the context of every answer.                                                                             | Extraction per turn: adds latency and loses context.                                                                              |

## Tests and verification

**Unit tests** (no network, no models):

```sh
uv sync
uv run pytest tests/test_flow.py tests/test_record.py tests/test_providers.py tests/test_bot.py
```

They check the gates, the branches, the follow-up cap, repeat, silence handling, the Markdown summary, the latency math, and the transcript observer (interruption flag, response time), and that quiet speech does not start a turn.

**Scenario harness.** Pipecat's eval harness connects to the running bot and plays the participant. Each turn checks the function the LLM called, with its arguments.

```sh
# Terminal 1: the bot.
uv run python -m agent.bot        # or: docker compose up

# Terminal 2: the participant.
# Text mode: fast checks of the interview logic.
uv run python -m pipecat.evals run harness/scenarios/flow_text.yaml --logs-dir harness/runs
# Audio mode: spoken Lingala turns, real STT, an interruption, latency numbers.
uv run python -m pipecat.evals run harness/scenarios/call_audio.yaml --logs-dir harness/runs -a --record-dir harness/runs
```

| Scenario                                 | Checks                                                                 | Result                          |
| ---------------------------------------- | ---------------------------------------------------------------------- | ------------------------------- |
| `flow_text/happy_path`                   | Consent, age, a follow-up, French code-switching, all questions, close | Pass                            |
| `flow_text/no_consent`                   | `record_consent(false)` ends the call politely                         | Pass                            |
| `flow_text/no_time`                      | `record_has_time(false)` ends the call politely                        | Pass                            |
| `flow_text/under_18`                     | `record_age(false)` ends the call politely                             | Pass                            |
| `flow_text/follow_up_cap`                | Two follow-ups, then the bot must move on                              | Pass                            |
| `flow_text/withdrawal`                   | The participant stops during the first question                       | Pass                            |
| `flow_text/repeat_question`              | The participant asks to hear the first question again                  | Pass                            |
| `flow_text/silence`                      | Two silences: one prompt, then the close with outcome `no_response`    | Pass                            |
| `call_audio/interruption_then_full_call` | Barge-in, repeated greeting, then a full spoken call                   | Pass                            |

Last full run: 2026-12-23. All 8 text scenarios passed. The spoken scenario ran twice and passed once. In the other run, the bot asked one more follow-up at the last question than the scenario expects, and the scripted participant had no answer for it.

In audio mode, an ElevenLabs voice speaks the participant's Lingala lines. The harness caches each line, so a line costs TTS credits once. For cheap repeated runs, set `TTS_PROVIDER=openai` on the bot: it then speaks through OpenAI TTS (not a Lingala voice).

## Latency

From the sample call (8 bot replies, 1 call, from India to the providers' servers):

| Measure                             | Median | p95    |
| ----------------------------------- | ------ | ------ |
| Participant stops → first bot audio | 2.11 s | 3.00 s |
| LLM, request to complete tool call  | 1.21 s | 2.00 s |
| End of turn (speech stop → turn end) | 0.76 s | 0.80 s |
| STT time to first byte              | 0.54 s | 0.60 s |
| TTS time to first audio             | 0.18 s | 0.18 s |

Two earlier calls, before the greeting was split into two steps, gave medians of 2.13 s and 2.05 s, and p95 of 2.22 s and 2.51 s, over 7 replies each.

Where the time goes (from Pipecat's `contributions` in the record): the LLM is the largest part. The LLM row adds Pipecat's `llm_inference` and `llm_tool_call` parts: about 1.2 s for the complete function call, and 2.0 s in the slowest reply. The end of the turn takes about 0.76 s (0.2 s VAD silence wait, then the final transcript and Smart Turn). TTS starts in about 0.18 s. The record's `ttfb:OpenAILLMService` (median 0.13 s) is the time to the first streamed chunk, not to the complete function call.

Ways to cut it: a faster LLM for the turn decisions (for example GPT-5.6 Luna), a shorter VAD silence wait (risk: cutting off slow speakers), and speaking the next fixed question while the LLM call completes.

## Known limits

- **Lingala text is not reviewed by a native speaker.** All fixed lines in `prompts.py` need a review before real use.
- **Test speech is synthetic.** The harness participant is a TTS voice. Real speech, phone audio and noise will raise the STT error rate. The sample record shows small STT errors even on clean audio ("batomo susu" for "bato mosusu", and "Yo" for "Iyo").
- **Three calls measured.** The latency table comes from 8 replies in one call, and two earlier calls confirm the median. In 6 of the 8 replies, Pipecat's breakdown anchors part of the time at an earlier event, so only the LLM part is reliable for every reply.
- **Consent script.** It does not yet say that an AI runs the call, that the call is recorded, or that ElevenLabs and OpenAI process the audio and text.
- **Silence and repeat lines.** The silence prompt and the silence close in `prompts.py` are not reviewed by a native speaker. The 8 s wait is not tuned on real calls.
- **Record durability.** The record is written after extraction, so a crash during extraction loses it. A provider failure shows as `hung_up_early`.
- **Evals check decisions.** The scenarios check which function the LLM called. They do not grade follow-up quality or extraction accuracy.
- **One process.** All calls share one Python process, and WebRTC connections live in its memory. See [100 parallel calls](#100-parallel-calls).
- **Zulu not checked.** Pipecat's ElevenLabs v4 TTS language list does not include Zulu. A Zulu voice needs a test before any build.
- **Speaker echo.** In a test on laptop speakers, the STT heard the bot's own greeting as participant speech. Use headphones.
- **Smart Turn on Lingala.** It is trained mostly on other languages. In these runs it did not cut off a speaker, but it is not measured on real Lingala speech.
- **A pause inside an answer.** If the participant pauses for about half a second and then makes a short sound that the STT returns no text for, the bot can drop its reply. It stays silent until the silence prompt. Seen in test calls, not fixed yet.
- **Browser path.** The browser client and WebRTC run through the same pipeline as the harness, but the harness itself connects over a websocket.
- **No local-model version yet.** A planned profile with Whisper or MMS, a llama.cpp LLM and a local Lingala TTS is not built.

## 100 parallel calls

Not tested. The plan:

- Run several bot workers. A load balancer pins each call to one worker (session affinity), because the WebRTC connection lives in that worker's memory.
- Keep `OPENBLAS_NUM_THREADS=1` (set in the Dockerfile). Without it, each Smart Turn check uses every core (measured: 1049 ms CPU per check, 86 ms with the setting).
- Check provider limits: ElevenLabs concurrent STT and TTS streams, and OpenAI rate limits.
- Open a UDP port range for WebRTC on each worker, or use a TURN server.

## Next steps

1. Native-speaker review of every fixed line and of the follow-up style.
2. Real recordings (FLEURS `ln_cd`, and Congolese speakers mixing French) to measure STT error rate and Smart Turn cut-offs.
3. Scripts as data: load nodes, questions and branch rules from a YAML file, so researchers can change a script without code. Repeated loops (for example one block of questions per child) are the same pattern with a counter in `flow_manager.state`.
4. Telephony transport (SIP or a phone websocket) and load tests at 100 parallel calls.

## Data

All call records stay on the machine that runs the agent. Audio and text go to ElevenLabs and OpenAI for processing.
