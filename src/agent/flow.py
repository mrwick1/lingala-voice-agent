"""Interview flow: the steps of the call and the rules between them.

Each function that returns a NodeConfig is one step (node). A node has:
  - pre_actions: what the bot says when the node starts (fixed text),
  - task_messages: what the LLM must do while in the node,
  - functions: the only ways out of the node.

The LLM calls a function to report what it understood. The Python handler
then picks the next node. So the order of the script lives in code, and
the LLM cannot skip consent or the age check.

    greeting --yes--> consent --yes--> age_check --18+--> question 1..N --> close
        |no                 |no            |under 18
        +--> exit_no_consent <--+          +--> exit_under_18

Consent counts only after the participant heard the purpose of the study and the
privacy line. If they talked over one, the consent step says it again. Any
question node can also repeat itself or end on withdrawal. Two silences in a row
end the call politely (on_silence).
"""

from pipecat.flows import ActionConfig, FlowManager, NodeConfig

from agent import prompts


def _say(text: str) -> ActionConfig:
    return {"type": "tts_say", "text": text}


def _task(content: str) -> list[dict]:
    return [{"role": "developer", "content": content}]


# --- Step 1: greeting, then consent -----------------------------------------


def greeting_node() -> NodeConfig:
    return NodeConfig(
        name="greeting",
        role_message=prompts.ROLE,
        task_messages=_task(
            "You greeted the person and asked if they have five minutes to talk. If they "
            "ask about the study, even alongside a yes, call explain_study alone and wait "
            "for a fresh answer. If they have time or agree to talk, call "
            "record_has_time(true). If they have no time, refuse or ask to stop, call "
            "record_has_time(false). If unclear, ask again politely."
        ),
        functions=[record_has_time, explain_study],
        pre_actions=[_say(prompts.GREETING)],
        respond_immediately=False,  # wait for the person to answer
    )


async def record_has_time(flow_manager: FlowManager, has_time: bool) -> tuple[bool, NodeConfig]:
    """Record whether the person has time to talk now. This is not consent.

    Args:
        has_time: True if the person has time or agrees to talk. False if they refused.
    """
    if error := _not_bool("has_time", has_time):
        return error
    if has_time:
        return has_time, consent_node(_heard(flow_manager.state, prompts.PURPOSE))
    flow_manager.state["outcome"] = "declined_consent"
    return has_time, end_node("exit_no_consent", prompts.EXIT_NO_CONSENT)


def _heard(state: dict, line: str) -> bool:
    """The transcript keeps only the words the bot spoke before an interruption."""
    return any(
        turn["speaker"] == "bot" and line in turn["text"]
        for turn in state.get("transcript", [])
    )


def _last_words(transcript: list[dict]) -> dict:
    """What the participant said since the bot last spoke, and when it began."""
    turns = []
    for turn in reversed(transcript):
        if turn["speaker"] == "bot":
            break
        turns.insert(0, turn)
    return {
        "t": turns[0].get("started_t", turns[0]["t"]) if turns else None,
        "words": " ".join(turn["text"] for turn in turns),
    }


def consent_node(heard_purpose: bool = True) -> NodeConfig:
    return NodeConfig(
        name="consent",
        task_messages=_task(
            "If they refuse or ask to stop, call record_consent(false). "
            "If they ask about the study, even alongside a yes, call explain_study "
            "alone and wait for a fresh answer. Only call record_consent(true) for "
            "clear agreement. If unclear, ask again politely."
        ),
        functions=[record_consent, explain_study],
        pre_actions=[_say(prompts.CONSENT if heard_purpose else prompts.CONSENT_WITH_PURPOSE)],
        respond_immediately=False,
    )


async def explain_study(flow_manager: FlowManager) -> tuple[None, NodeConfig]:
    """Explain the study again, when the person asks what it is about."""
    return None, greeting_node()


def _not_bool(name: str, value) -> tuple[dict, None] | None:
    """A gate needs a real boolean: the string "false" is truthy in Python.

    Returns an error for the LLM and no next node, so the gate stays open.
    """
    if isinstance(value, bool):
        return None
    return {"error": f"{name} must be true or false"}, None


async def record_consent(flow_manager: FlowManager, agreed: bool) -> tuple[bool | str, NodeConfig]:
    """Record whether the person agreed to take part in the interview.

    Args:
        agreed: True only if the person clearly agreed. False if they refused.
    """
    if error := _not_bool("agreed", agreed):
        return error
    state = flow_manager.state
    heard_purpose = _heard(state, prompts.PURPOSE)
    if agreed and not (heard_purpose and _heard(state, prompts.PRIVACY)):
        return "not recorded: they have not heard the full consent text", consent_node(heard_purpose)
    state["consent"] = agreed
    if agreed:
        state["consent_proof"] = _last_words(state["transcript"])
        return agreed, age_check_node()
    state["outcome"] = "declined_consent"
    return agreed, end_node("exit_no_consent", prompts.EXIT_NO_CONSENT)


# --- Step 2: eligibility (18+) ----------------------------------------------


def age_check_node() -> NodeConfig:
    return NodeConfig(
        name="age_check",
        task_messages=_task(
            "You asked if the person is 18 years old or older. When they answer with a "
            "yes, a no, or an age, call record_age. If the answer is unclear, ask again."
        ),
        functions=[record_age, withdraw],
        pre_actions=[_say(prompts.AGE_CHECK)],
        respond_immediately=False,
    )


async def withdraw(flow_manager: FlowManager) -> tuple[None, NodeConfig]:
    """End the interview when the participant asks to stop after consenting."""
    flow_manager.state["outcome"] = "withdrawn"
    return None, end_node("withdrawn", prompts.EXIT_NO_CONSENT)


async def record_age(flow_manager: FlowManager, is_18_plus: bool) -> tuple[bool, NodeConfig]:
    """Record whether the person is 18 years old or older.

    Args:
        is_18_plus: True if the person is 18 or older. False if younger than 18.
    """
    if error := _not_bool("is_18_plus", is_18_plus):
        return error
    flow_manager.state["is_18_plus"] = is_18_plus
    if is_18_plus:
        return is_18_plus, question_node(0)
    flow_manager.state["outcome"] = "ineligible_under_18"
    return is_18_plus, end_node("exit_under_18", prompts.EXIT_UNDER_18)


# --- Step 3: open questions with follow-ups -----------------------------------


def question_node(index: int, follow_ups: int = 0, say: str | None = None) -> NodeConfig:
    """One main question. Re-entered once per follow-up.

    The follow-up cap is enforced by construction: when the cap is reached,
    the node no longer offers ask_follow_up, so the LLM can move on or end the call.
    """
    question = prompts.QUESTIONS[index]
    can_follow_up = follow_ups < prompts.MAX_FOLLOW_UPS
    if can_follow_up:
        task = (
            f"Main question: '{question['ln']}' (meaning: {question['en']}). "
            "Listen to the answer. Call ask_follow_up only if the answer is short, vague, "
            "or gives no reason; pass one short, open, neutral follow-up question in "
            "Lingala about what they said. If the answer gives at least one clear idea "
            "with a reason or an example, call answer_done. If they ask to hear the "
            "question again, call repeat_question. Only call a function; do not speak any "
            "other text, except to decline medical advice as your role says."
        )
    else:
        task = (
            f"Main question: '{question['ln']}'. You have asked enough follow-ups. "
            "Unless they ask to stop or to hear the question again, call answer_done now. "
            "Do not speak any other text, except to decline medical advice."
        )
    return NodeConfig(
        name=f"{question['id']}#{follow_ups}",
        task_messages=_task(task),
        functions=([ask_follow_up] if can_follow_up else []) + [answer_done, repeat_question, withdraw],
        pre_actions=[_say(say or question["ln"])],
        respond_immediately=False,
    )


def _current(flow_manager: FlowManager) -> tuple[int, int]:
    return flow_manager.state.get("question_index", 0), flow_manager.state.get("follow_ups", 0)


async def ask_follow_up(flow_manager: FlowManager, question: str) -> tuple[str | None, NodeConfig]:
    """Ask one short follow-up question about the person's last answer.

    Args:
        question: The follow-up question, in Lingala, one short sentence.
    """
    index, follow_ups = _current(flow_manager)
    if follow_ups >= prompts.MAX_FOLLOW_UPS:  # defence in depth; node should not offer it
        return await answer_done(flow_manager)
    flow_manager.state["follow_ups"] = follow_ups + 1
    flow_manager.state["last_said"] = question
    flow_manager.state.setdefault("follow_up_log", []).append(
        {"question_id": prompts.QUESTIONS[index]["id"], "text": question}
    )
    return question, question_node(index, follow_ups + 1, say=question)


async def repeat_question(flow_manager: FlowManager) -> tuple[None, NodeConfig]:
    """Say the current question again, when the person asks to hear it again."""
    index, follow_ups = _current(flow_manager)
    return None, question_node(index, follow_ups, say=flow_manager.state.get("last_said"))


async def answer_done(flow_manager: FlowManager) -> tuple[None, NodeConfig]:
    """Move on: the person has answered the current question fully."""
    index, _ = _current(flow_manager)
    next_index = index + 1
    flow_manager.state["questions_completed"] = next_index
    flow_manager.state["follow_ups"] = 0
    flow_manager.state.pop("last_said", None)
    if next_index < len(prompts.QUESTIONS):
        flow_manager.state["question_index"] = next_index
        return None, question_node(next_index)
    flow_manager.state["outcome"] = "completed"
    return None, end_node("close", prompts.CLOSE)


# --- Step 4: end of call ------------------------------------------------------


def end_node(name: str, text: str) -> NodeConfig:
    """Say the fixed closing line, then hang up."""
    return NodeConfig(
        name=name,
        task_messages=_task("The interview is over. Do not say anything else."),
        functions=[],
        pre_actions=[_say(text), {"type": "end_conversation"}],
        respond_immediately=False,
    )


# --- Silence -------------------------------------------------------------------


def on_silence(state: dict) -> tuple[str, str] | tuple[str, NodeConfig] | None:
    """Pick what to do when the participant says nothing on their turn (bot.py).

    First silence: ask once whether they are still there. Second silence in a
    row: close politely. Returns None once the call is already ending.
    """
    if "outcome" in state:
        return None
    state["silences"] = state.get("silences", 0) + 1
    if state["silences"] == 1:
        return "say", prompts.SILENCE_PROMPT
    state["outcome"] = "no_response"
    return "end", end_node("no_response", prompts.SILENCE_CLOSE)


def participant_spoke(state: dict) -> None:
    state["silences"] = 0
