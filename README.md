# Lingala voice agent

A Pipecat voice agent that runs a short qualitative interview in Lingala about vaccine perceptions. It greets the participant, gets verbal consent, checks that they are 18 or older, asks three open questions with follow-ups, and closes warmly. After each call, it writes a structured call record with the transcript, extracted answers and themes, and latency numbers.

- Sample call: [`samples/sample_call.json`](samples/sample_call.json) (record) and [`samples/sample_call.mp3`](samples/sample_call.mp3) (audio). The participant interrupts the greeting to ask what the study is for. The bot explains and asks for consent again. The participant mixes French into the answers and gets one follow-up.
- Results of that call: outcome `completed`, response time median **1.99 s**, p95 **3.84 s** (participant stops speaking → first bot audio).

## Run it

Needs Docker on Linux, an ElevenLabs API key, and an OpenAI API key.

```sh
cp .env.example .env          # add ELEVENLABS_API_KEY and OPENAI_API_KEY
docker compose up --build
```

Open <http://localhost:7860/client> in a browser, allow the microphone, and click **Connect**. The bot speaks first. Each call writes `records/<call_id>.json`.

The compose file uses host networking, because WebRTC sends audio over UDP on random ports. Docker Desktop on macOS does not support host networking for this. On a Mac, run without Docker:

```sh
uv sync
uv run python -m agent.bot    # then open http://localhost:7860/client
```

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

- **Turn-taking and interruptions.** Silero VAD detects speech. Smart Turn decides when the participant has finished. If the participant speaks while the bot talks, Pipecat stops the bot audio and drops the queued text. The transcript marks that bot turn as `interrupted`.
- **Code-switching.** The STT runs with Lingala as the main language and French as a second language. The LLM prompt keeps common French words such as "vaccin". The TTS voice reads French words inside Lingala sentences.

### Interview flow

The interview is a state machine built with Pipecat Flows. Each step is a node. The LLM reports what it understood through a function call. The Python handler then picks the next node. So the script order lives in code, and the LLM cannot skip consent or the age check.

```mermaid
stateDiagram-v2
    [*] --> greeting_consent
    greeting_consent --> greeting_consent: explain_study
    age_check --> withdrawn: withdraw
    question --> withdrawn: withdraw
    withdrawn --> [*]
    greeting_consent --> age_check: record_consent(true)
    greeting_consent --> exit_no_consent: record_consent(false)
    age_check --> question: record_age(true)
    age_check --> exit_under_18: record_age(false)
    question --> question: ask_follow_up (max 2 per question)
    question --> question: answer_done (next question)
    question --> close: answer_done (last question)
    close --> [*]
    exit_no_consent --> [*]
    exit_under_18 --> [*]
```

- **Fixed text for the gates.** The greeting, consent, age question, main questions and closing lines are fixed Lingala text in `prompts.py`. The bot speaks them word for word (`tts_say`). The LLM writes only short clarifications and the follow-up questions.
- **Consent and withdrawal.** A participant who asks about the study hears the consent script again before the age check. After consent, a request to stop ends the call with outcome `withdrawn`.
- **Follow-up cap in code.** After two follow-ups, the node no longer offers `ask_follow_up`. The participant can still end the interview.
- **One LLM call per turn.** A follow-up is the argument of `ask_follow_up`, and the bot speaks it directly. The LLM does not need a second call to phrase it.

### Call record

`TranscriptObserver` watches frames during the call. Each call ID includes a UUID. The recorder uses words released by the output transport and captures the end time before extraction. After hang-up, the agent extracts answers and themes from completed interviews and partial calls with at least one completed question. For withdrawn calls, the agent saves the local transcript and skips extraction. For people who refuse consent or are under 18, the record keeps no transcript. Each latency entry keeps Pipecat's named parts of the response time (`contributions`).

| Field                   | Content                                                                                                          |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `outcome`               | `completed`, `declined_consent`, `ineligible_under_18`, `withdrawn` or `hung_up_early`                                        |
| `consent`, `is_18_plus` | Gate results, as recorded by the handlers                                                                        |
| `transcript`            | Each utterance with time offset and speaker. Bot turns have `interrupted` and `response_s`.                      |
| `follow_ups`            | Each follow-up question the bot asked, with its main question                                                    |
| `extraction`            | English summary per question, themes with sentiment and an exact quote, notes on code-switching and STT problems |
| `latency.summary`       | Median and p95 of the response time, and of each service's time to first byte                                    |

The response time is measured from the moment the participant really stopped speaking (VAD stop time minus its silence wait) to the first bot audio.

## Code tour

| File                                               | What it does                                                                               |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| [`src/agent/bot.py`](src/agent/bot.py)             | Builds the pipeline for one call, starts the flow on connect, writes the record on hang-up |
| [`src/agent/flow.py`](src/agent/flow.py)           | The interview nodes and the handlers that choose the next node                             |
| [`src/agent/prompts.py`](src/agent/prompts.py)     | Fixed Lingala lines, questions, follow-up cap, LLM role                                    |
| [`src/agent/providers.py`](src/agent/providers.py) | Builds the STT, LLM and TTS services from `.env`                                           |
| [`src/agent/record.py`](src/agent/record.py)       | Transcript observer, latency summary, post-call extraction, JSON writer                    |
| [`harness/`](harness)                              | Scenarios for Pipecat's eval harness, and the participant voice                            |
| [`tests/`](tests)                                  | Unit tests for the flow rules and the record                                               |

## Design choices

| Choice                                                  | Why                                                                                                                                                                                | Alternative considered                                                                                                            |
| ------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Pipecat Flows state machine with gates in code          | A research script must not skip consent or eligibility. Branches and loops are plain Python.                                                                                       | One large prompt: simpler, but the LLM can skip or reorder steps.                                                                 |
| Fixed text for gates and main questions                 | The wording researchers approve is the wording the participant hears. No LLM translation risk at the gates.                                                                        | LLM-generated questions: more natural, but not reviewable in advance.                                                             |
| ElevenLabs Scribe v3 live (streaming STT)               | Lists Lingala, takes French as a second language, and streams, so the transcript is ready soon after the participant stops.                                                        | Whisper or MMS on a local GPU: free, but segmented (slower) and weak on French inside Lingala.                                    |
| GPT-5.6 Terra, reasoning off                            | In a 3-prompt Lingala test it had the cleanest output and a steady time to first token (1.1 to 1.4 s).                                                                             | GPT-5.6 Luna (faster, weaker Lingala), Gemini 3.8 Flash (natural, but added unrequested questions), Gemini 4 Hydrogen (3 to 5 s). |
| ElevenLabs Eleven v4 turbo (Text-to-Dialogue websocket) | Has a Lingala voice that also reads French words. Streams over a websocket; first audio in about 0.17 s.                                                                           | Local OmniVoice Lingala: no streaming, needs most of a 6 GB GPU.                                                                  |
| Providers from `.env`                                   | Each stage can change provider or model without code changes. The LLM accepts any OpenAI-compatible endpoint (`LLM_BASE_URL`), for example OpenRouter or a local llama.cpp server. | Hard-coded services.                                                                                                              |
| SmallWebRTC and Pipecat's prebuilt client page          | Peer-to-peer, no account, no custom UI.                                                                                                                                            | Daily or LiveKit rooms: need an account and a cloud service.                                                                      |
| Post-call extraction                                    | No delay in the live conversation. One call over the full transcript sees the context of every answer.                                                                             | Extraction per turn: adds latency and loses context.                                                                              |

## Tests and verification

**Unit tests** (no network, no models):

```sh
uv sync
uv run pytest tests/test_flow.py tests/test_record.py tests/test_providers.py
```

They check the gates, the branches, the follow-up cap, the latency math, and the transcript observer (interruption flag, response time).

**Scenario harness.** Pipecat's eval harness connects to the running bot and plays the participant. Each turn checks the function the LLM called, with its arguments.

```sh
uv run python -m agent.bot        # or: docker compose up
# Text mode: fast checks of the interview logic.
uv run python -m pipecat.evals run harness/scenarios/flow_text.yaml --logs-dir harness/runs
# Audio mode: spoken Lingala turns, real STT, an interruption, latency numbers.
uv run python -m pipecat.evals run harness/scenarios/call_audio.yaml --logs-dir harness/runs -a --record-dir harness/runs
```

| Scenario                                 | Checks                                                                 | Result                          |
| ---------------------------------------- | ---------------------------------------------------------------------- | ------------------------------- |
| `flow_text/happy_path`                   | Consent, age, a follow-up, French code-switching, all questions, close | Pass                            |
| `flow_text/no_consent`                   | `record_consent(false)` ends the call politely                         | Pass                            |
| `flow_text/under_18`                     | `record_age(false)` ends the call politely                             | Pass                            |
| `flow_text/follow_up_cap`                | Two follow-ups, then the bot must move on                              | Pass                            |
| `flow_text/withdrawal`                   | The participant stops during the first question                       | Pass                            |
| `call_audio/interruption_then_full_call` | Barge-in, repeated consent script, then a full spoken call             | Pass                            |

In audio mode, an ElevenLabs voice speaks the participant's Lingala lines. The harness caches each line, so a line costs TTS credits once. For cheap repeated runs, set `TTS_PROVIDER=openai` on the bot: it then speaks through OpenAI TTS (not a Lingala voice).

## Latency

From the sample call (7 bot replies, 1 call, from India to the providers' servers):

| Measure                             | Median | p95    |
| ----------------------------------- | ------ | ------ |
| Participant stops → first bot audio | 1.99 s | 3.84 s |
| LLM, request to complete tool call  | 1.03 s | 2.21 s |
| STT time to first byte              | 0.54 s | 0.57 s |
| TTS time to first audio             | 0.17 s | 0.34 s |

Where the time goes (from Pipecat's `contributions` in the record): the LLM is the largest part. It needs about 1.0 s to return the complete function call, and one reply took 2.2 s. The end of the turn takes about 0.57 s (0.2 s VAD silence wait, then about 0.37 s for the final transcript). TTS starts in about 0.17 s. Pipecat's own "LLM time to first token" (median 0.12 s) only measures the first chunk of the reply, so it hides most of the LLM time.

Ways to cut it: a faster LLM for the turn decisions (for example GPT-5.6 Luna), a shorter VAD silence wait (risk: cutting off slow speakers), and speaking the next fixed question while the LLM call completes.

## Known limits

- **Lingala text is not reviewed by a native speaker.** All fixed lines in `prompts.py` need a review before real use.
- **Test speech is synthetic.** The harness participant is a TTS voice. Real speech, phone audio and noise will raise the STT error rate. The sample record shows small STT errors even on clean audio ("Pembala mosusu" for "mbala mosusu", and "batomo susu" for "bato mosusu").
- **One call measured.** The latency numbers come from 7 replies in one call. In 4 of the 7 replies, Pipecat's breakdown anchors part of the time at an earlier event, so only the LLM part is reliable for every reply.
- **Consent after a cut-off greeting.** If the participant talks over the greeting, the LLM decides whether to replay it (`explain_study`). The code does not force a replay.
- **Consent script.** It does not yet say that an AI runs the call, that the call is recorded, or that ElevenLabs and OpenAI process the audio and text.
- **Silence and repeats.** The bot does not prompt again after silence, and there is no separate "repeat the question" step.
- **Record durability.** The record is written after extraction, so a crash during extraction loses it. A provider failure shows as `hung_up_early`.
- **Evals check decisions.** The scenarios check which function the LLM called. They do not grade follow-up quality or extraction accuracy.
- **One process.** All calls share one Python process, and WebRTC connections live in its memory. 100 parallel calls need several workers, with each call pinned to one worker, and a load test.
- **Zulu not checked.** Pipecat's ElevenLabs v4 TTS language list does not include Zulu. A Zulu voice needs a test before any build.
- **Smart Turn on Lingala.** It is trained mostly on other languages. In these runs it did not cut off a speaker, but it is not measured on real Lingala speech.
- **Browser path.** The browser client and WebRTC run through the same pipeline as the harness, but the harness itself connects over a websocket.
- **No local-model version yet.** A planned profile with Whisper or MMS, a llama.cpp LLM and a local Lingala TTS is not built.

## Next steps

1. Native-speaker review of every fixed line and of the follow-up style.
2. Real recordings (FLEURS `ln_cd`, and Congolese speakers mixing French) to measure STT error rate and Smart Turn cut-offs.
3. Scripts as data: load nodes, questions and branch rules from a YAML file, so researchers can change a script without code. Repeated loops (for example one block of questions per child) are the same pattern with a counter in `flow_manager.state`.
4. Telephony transport (SIP or a phone websocket) and load tests at 100 parallel calls.

## Licenses and data

All call records stay on the machine that runs the agent. Audio and text go to ElevenLabs and OpenAI for processing.
