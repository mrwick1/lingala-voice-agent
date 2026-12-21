"""Interview flow rules: gates, branches and the follow-up cap. No audio, no models."""

from types import SimpleNamespace

from agent import flow, prompts


def fm():
    return SimpleNamespace(state={})


def fn_names(node):
    return [f.__name__ for f in node["functions"]]


def said(node):
    return [a["text"] for a in node["pre_actions"] if a["type"] == "tts_say"]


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


def test_gates_offer_only_their_own_function():
    # The LLM cannot skip a gate: the only way out is the gate's function.
    assert fn_names(flow.greeting_consent_node()) == ["record_consent"]
    assert fn_names(flow.age_check_node()) == ["record_age"]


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
    assert fn_names(node) == ["answer_done"]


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
