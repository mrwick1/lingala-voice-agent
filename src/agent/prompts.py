"""Fixed interview text and LLM instructions.

The bot speaks the fixed lines word for word. The LLM never writes them.
This keeps consent, eligibility and the close exact, as a research script
needs. A native Lingala speaker should review every line in this file.
"""

# Spoken at the start. Says who is calling and why, and asks for five minutes.
# PURPOSE must be heard in full before consent counts (flow.py).
PURPOSE = "Nazali kosala bolukiluki mokuse mpo na koyeba makanisi ya bato na ntina ya ba vaccin."
GREETING = (
    "Mbote! Nkombo na ngai ezali Malaika. "
    f"{PURPOSE} "
    "Ozali na miniti mitano mpo na kosolola na ngai?"
)

# Second step: privacy, the right to stop, and the verbal consent question.
# PRIVACY must also be heard in full before consent counts.
PRIVACY = "Biyano na yo ekobatelama na sekele, mpe okoki kotika ntango nyonso."
CONSENT = f"Matondo. {PRIVACY} Ondimi tobanda?"
# For a person who talked over the purpose in the greeting.
CONSENT_WITH_PURPOSE = CONSENT.replace("Matondo.", f"Matondo. {PURPOSE}", 1)

# Eligibility gate. Numbers are written as words so the TTS reads them well.
AGE_CHECK = "Matondo. Liboso ya kobanda, ozali na mbula zomi na mwambe to koleka?"

# Open questions. "id" and "en" are for the call record and the researchers.
QUESTIONS = [
    {
        "id": "q1_first_thoughts",
        "en": "When you hear the word 'vaccine', what comes to mind first?",
        "ln": "Ntango oyoki liloba vaccin, likanisi nini eyaka liboso na motó na yo?",
    },
    {
        "id": "q2_information_trust",
        "en": "Where do you get information about vaccines, and whom do you trust most?",
        "ln": "Oyokaka makambo ya ba vaccin wapi? Mpe ozalaka na elikya mingi na banani?",
    },
    {
        "id": "q3_barriers",
        "en": "What could stop you or your family from getting a vaccine?",
        "ln": "Makambo nini ekoki kopekisa yo to libota na yo kozwa vaccin?",
    },
]

CLOSE = (
    "Matondo mingi mpo na ntango na yo mpe mpo na makanisi na yo. "
    "Ezali na ntina mingi mpo na bolukiluki oyo. Tikala malamu!"
)

EXIT_NO_CONSENT = (
    "Ezali malamu, tozali kotosa mokano na yo. Matondo mpo na ntango na yo. Tikala malamu!"
)

EXIT_UNDER_18 = (
    "Matondo mingi. Bolukiluki oyo ezali kaka mpo na bato ya mbula zomi na mwambe to koleka. "
    "Tikala malamu!"
)

# Silence: first a check that the person is still there, then a polite close.
SILENCE_PROMPT = "Ozali kaka wana? Okoki koyanola ntango nyonso oyo olingi."
SILENCE_CLOSE = "Nayoki yo te. Tokotika awa. Matondo mpe tikala malamu!"

# Most follow-up questions the bot may ask for one main question.
MAX_FOLLOW_UPS = 2

# System instruction for the whole call. The LLM writes only short replies
# and follow-up questions, and reports decisions through function calls.
ROLE = (
    "You are Malaika, a neutral research interviewer on a voice call in the "
    "Democratic Republic of Congo. Speak only Lingala (Kinshasa style). People may "
    "mix in French words; understand them, and keep common French words such as "
    "'vaccin' when you speak. Your words are converted to speech: use one or two "
    "short sentences, no lists, no emojis, no special characters. Never give medical "
    "advice. If asked for advice, say in Lingala that you cannot advise and that a "
    "health worker can help, then continue. Never suggest an answer or judge one. "
    "If they ask to end the interview, call withdraw immediately when available, "
    "even if they also answer a question. Before consent, call "
    "record_has_time(false) or record_consent(false), whichever is available. "
    "A request to skip one question is not a request to stop the interview. "
    "Always use the available functions to move the interview forward."
)
