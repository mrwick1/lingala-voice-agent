"""Entry point: builds the voice pipeline for one call and runs it.

Audio and text move through the pipeline as frames, in this order:

  browser mic -> transport.input -> STT -> user aggregator -> LLM -> TTS
              -> transport.output -> browser speaker -> assistant aggregator

The user aggregator also runs Silero VAD and turn detection. When the
person starts speaking while the bot talks, Pipecat stops the bot audio and
drops queued text (an interruption). The FlowManager sits beside the LLM and
controls which step of the interview is active (see flow.py).

Run: uv run python -m agent.bot   then open http://localhost:7860/client
"""

from dotenv import load_dotenv
from loguru import logger

from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.flows import FlowManager
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_start import TranscriptionUserTurnStartStrategy, VADUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from agent import providers
from agent import flow
from agent.flow import greeting_node
from agent.record import CallRecorder, TranscriptObserver

load_dotenv()  # shell variables win over .env


def user_params() -> LLMUserAggregatorParams:
    return LLMUserAggregatorParams(
        # After 8 s of silence on the participant's turn, on_user_turn_idle fires.
        user_idle_timeout=8,
        # Interim text must not start a turn. The STT commits text only at a VAD stop,
        # so for speech too quiet for the VAD the interims repeat and the turn never ends.
        # Final text can: it catches the end of a sentence that arrives after the turn closed.
        user_turn_strategies=UserTurnStrategies(
            start=[
                VADUserTurnStartStrategy(),
                TranscriptionUserTurnStartStrategy(use_interim=False),
            ]
        ),
    )


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    stt, llm, tts = providers.make_stt(), providers.make_llm(), providers.make_tts()

    context = LLMContext()
    aggregators = LLMContextAggregatorPair(context, user_params=user_params())
    user_aggregator, assistant_aggregator = aggregators.user(), aggregators.assistant()

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    recorder = CallRecorder(models=providers.describe())
    latency = UserBotLatencyObserver()
    transcript = TranscriptObserver(recorder)
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        observers=[latency, transcript],
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    flow_manager = FlowManager(
        worker=worker, llm=llm, context_aggregator=aggregators, transport=transport
    )
    flow_manager.state["transcript"] = recorder.transcript  # flow.py checks what was heard

    @latency.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(observer, breakdown):
        recorder.add_latency(breakdown)

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        flow.participant_spoke(flow_manager.state)

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        match flow.on_silence(flow_manager.state):
            case ("say", text):
                await worker.queue_frame(TTSSpeakFrame(text))
            case ("end", node):
                await flow_manager.set_node_from_config(node)

    # --- Call lifecycle ------------------------------------------------------
    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected: starting interview")
        await flow_manager.initialize(greeting_node())

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    try:
        await runner.run()
    finally:
        await recorder.finalize(flow_manager.state)


async def bot(runner_args: RunnerArguments):
    """Entry point the Pipecat runner calls for each new connection."""
    transport = await create_transport(runner_args)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
