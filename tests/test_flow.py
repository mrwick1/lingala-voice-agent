"""Interview flow rules: gates, branches and the follow-up cap. No audio, no models."""

from types import SimpleNamespace

from agent import flow, prompts


def fm():
    """A call in which the participant heard the greeting and the consent text."""
    lines = (prompts.GREETING, prompts.CONSENT)
    return SimpleNamespace(state={"transcript": [{"speaker": "bot", "text": s} for s in lines]})


def fn_names(node):
    return [f.__name__ for f in node["functions"]]


def said(node):
    return [a["text"] for a in node["pre_actions"] if a["type"] == "tts_say"]


async def test_greeting_yes_goes_to_consent_without_recording_it():
    m = fm()
    _, node = await flow.record_has_time(m, has_time=True)
    assert "consent" not in m.state
    assert node["name"] == "consent"
    assert said(node) == [prompts.CONSENT]


async def test_consent_does_not_count_until_purpose_and_privacy_were_heard():
    m = fm()
    m.state["transcript"] = [
        {"speaker": "bot", "text": "Mbote! Nkombo", "interrupted": True},
        {"speaker": "participant", "text": prompts.PURPOSE},  # an echo does not count
    ]
    _, node = await flow.record_has_time(m, has_time=True)
    assert said(node) == [prompts.CONSENT_WITH_PURPOSE]
    assert prompts.PURPOSE in prompts.CONSENT_WITH_PURPOSE
    # They talk over it again: the yes is not recorded.
    _, node = await flow.record_consent(m, agreed=True)
    assert "consent" not in m.state
    assert said(node) == [prompts.CONSENT_WITH_PURPOSE]
    # Purpose heard, privacy line cut off: only the consent text is repeated.
    m.state["transcript"].append(
        {"speaker": "bot", "text": f"Matondo. {prompts.PURPOSE} Biyano", "interrupted": True}
    )
    _, node = await flow.record_consent(m, agreed=True)
    assert "consent" not in m.state
    assert said(node) == [prompts.CONSENT]
    # Both heard now. A cut after the privacy line is fine.
    m.state["transcript"] += [
        {"speaker": "bot", "text": f"Matondo. {prompts.PRIVACY}", "interrupted": True},
        {"speaker": "participant", "text": "Iyo.", "t": 31.0, "started_t": 30.2},
        {"speaker": "participant", "text": "Nandimi.", "t": 32.5, "started_t": 31.6},
    ]
    _, node = await flow.record_consent(m, agreed=True)
    assert m.state["consent"] is True
    assert m.state["consent_proof"] == {"t": 30.2, "words": "Iyo. Nandimi."}
    assert node["name"] == "age_check"


async def test_refusal_counts_even_if_the_purpose_was_not_heard():
    m = SimpleNamespace(state={})
    _, node = await flow.record_consent(m, agreed=False)
    assert m.state["consent"] is False
    assert said(node) == [prompts.EXIT_NO_CONSENT]


async def test_no_time_ends_politely():
    m = fm()
    _, node = await flow.record_has_time(m, has_time=False)
    assert m.state["outcome"] == "declined_consent"
    assert said(node) == [prompts.EXIT_NO_CONSENT]
    assert {"type": "end_conversation"} in node["pre_actions"]


async def test_consent_yes_goes_to_age_check():
    m = fm()
    _, node = await flow.record_consent(m, agreed=True)
    assert m.state["consent"] is True
    assert node["name"] == "age_check"
    assert said(node) == [prompts.AGE_CHECK]


async def test_consent_no_ends_politely():
    m = fm()
    _, node = await flow.record_consent(m, agreed=False)
    assert m.state["outcome"] == "declined_consent"
    assert said(node) == [prompts.EXIT_NO_CONSENT]
    assert {"type": "end_conversation"} in node["pre_actions"]


async def test_under_18_ends_politely():
    m = fm()
    _, node = await flow.record_age(m, is_18_plus=False)
    assert m.state["outcome"] == "ineligible_under_18"
    assert said(node) == [prompts.EXIT_UNDER_18]


async def test_adult_goes_to_first_question():
    m = fm()
    _, node = await flow.record_age(m, is_18_plus=True)
    assert said(node) == [prompts.QUESTIONS[0]["ln"]]


def test_gates_offer_only_their_own_functions():
    assert fn_names(flow.greeting_node()) == ["record_has_time", "explain_study"]
    assert fn_names(flow.consent_node()) == ["record_consent", "explain_study"]
    assert fn_names(flow.age_check_node()) == ["record_age", "withdraw"]


async def test_follow_up_is_spoken_and_counted():
    m = fm()
    _, node = await flow.ask_follow_up(m, question="Mpo na nini?")
    assert m.state["follow_ups"] == 1
    assert said(node) == ["Mpo na nini?"]
    assert m.state["follow_up_log"][0]["question_id"] == prompts.QUESTIONS[0]["id"]


async def test_follow_up_cap_removes_the_option():
    m = fm()
    node = None
    for _ in range(prompts.MAX_FOLLOW_UPS):
        _, node = await flow.ask_follow_up(m, question="?")
    assert fn_names(node) == ["answer_done", "repeat_question", "withdraw"]


async def test_follow_up_past_cap_moves_on():
    m = fm()
    m.state["follow_ups"] = prompts.MAX_FOLLOW_UPS
    _, node = await flow.ask_follow_up(m, question="?")
    assert said(node) == [prompts.QUESTIONS[1]["ln"]]


async def test_all_questions_then_close():
    m = fm()
    asked = []
    for _ in prompts.QUESTIONS:
        _, node = await flow.answer_done(m)
        asked += said(node)
    assert asked == [q["ln"] for q in prompts.QUESTIONS[1:]] + [prompts.CLOSE]
    assert m.state["outcome"] == "completed"
    assert m.state["questions_completed"] == len(prompts.QUESTIONS)


async def test_new_question_resets_follow_up_count():
    m = fm()
    await flow.ask_follow_up(m, question="?")
    _, node = await flow.answer_done(m)
    assert m.state["follow_ups"] == 0
    assert "ask_follow_up" in fn_names(node)


async def test_study_question_repeats_the_greeting_before_consent():
    m = fm()
    for node in (flow.greeting_node(), flow.consent_node()):
        assert "explain_study" in fn_names(node)
    _, node = await flow.explain_study(m)
    assert said(node) == [prompts.GREETING]
    assert "consent" not in m.state
    assert "record_consent" not in fn_names(node)


async def test_withdraw_at_age_or_any_question_including_follow_up_cap():
    m = fm()
    await flow.record_consent(m, True)
    for node in [flow.age_check_node()] + [
        flow.question_node(i, count)
        for i in range(len(prompts.QUESTIONS))
        for count in range(prompts.MAX_FOLLOW_UPS + 1)
    ]:
        assert "withdraw" in fn_names(node)
    _, end = await flow.withdraw(m)
    assert m.state["outcome"] == "withdrawn"
    assert not end["functions"]
    assert end["pre_actions"][-1] == {"type": "end_conversation"}


async def test_gates_need_a_real_boolean():
    # A malformed string must not pass a gate: "false" is truthy in Python.
    for handler, arg in (
        (flow.record_has_time, "has_time"),
        (flow.record_consent, "agreed"),
        (flow.record_age, "is_18_plus"),
    ):
        m = fm()
        result, node = await handler(m, **{arg: "false"})
        assert node is None and "error" in result
        assert m.state.keys() == {"transcript"}


async def test_repeat_question_says_it_again_without_using_a_follow_up():
    m = fm()
    await flow.ask_follow_up(m, question="Mpo na nini?")
    _, node = await flow.repeat_question(m)
    assert said(node) == ["Mpo na nini?"]
    assert m.state["follow_ups"] == 1
    assert len(m.state["follow_up_log"]) == 1
    _, node = await flow.answer_done(m)
    _, node = await flow.repeat_question(m)
    assert said(node) == [prompts.QUESTIONS[1]["ln"]]


def test_questions_offer_repeat():
    assert "repeat_question" in fn_names(flow.question_node(0))
    assert "repeat_question" in fn_names(flow.question_node(0, prompts.MAX_FOLLOW_UPS))


def test_silence_prompts_once_then_closes():
    state = {}
    assert flow.on_silence(state) == ("say", prompts.SILENCE_PROMPT)
    action, node = flow.on_silence(state)
    assert action == "end" and state["outcome"] == "no_response"
    assert said(node) == [prompts.SILENCE_CLOSE]
    assert flow.on_silence(state) is None  # call already ending


def test_silence_count_resets_when_the_participant_speaks():
    state = {}
    flow.on_silence(state)
    flow.participant_spoke(state)
    assert flow.on_silence(state) == ("say", prompts.SILENCE_PROMPT)
