"""Rule-based validation for the customer recruitment flow.

The flow asks one free-text question (name); every other step is a WhatsApp
button. So this module covers the name, the four standing commands, and
recognising when a reply is casual chatter rather than an answer.
"""

import re

_DEV = r'\u0900-\u097F'  # Devanagari, for names typed in Hindi
_PUNCT_RE = re.compile(rf'[^\w\s{_DEV}]', re.UNICODE)
_NAME_RE = re.compile(rf'^[A-Za-z{_DEV}][A-Za-z{_DEV}\s.\'-]*$')

MAX_RETRIES = 3

# Matched against the whole message, so ordinary sentences never trigger these
COMMANDS = {
    'help':    ('help', 'madad', 'sahayata', 'sahayta'),
    'stop':    ('stop', 'unsubscribe', 'mat bhejo', 'message mat karo',
                'band karo', 'bandh karo'),
    'human':   ('human', 'agent', 'insaan', 'admin', 'baat karao',
                'baat karni hai', 'call karo'),
    'restart': ('restart', 'reset', 'start', 'phir se', 'dobara',
                'dobara shuru', 'shuru se'),
}

_NOT_A_NAME = {
    'hi', 'hello', 'hey', 'namaste', 'namaskar', 'ok', 'okay', 'k',
    'haan', 'han', 'nahi', 'yes', 'no', 'kya', 'kaun', 'pata nahi',
    'kuch nahi', 'main', 'mai', 'test', 'abc', 'asdf', 'qwerty',
}

# "mai pagal hu", "tum pgl ho" — a pronoun with a copula is a sentence, not a name.
# Both halves are required, so ordinary names never match.
_PRONOUNS = {'mai', 'main', 'me', 'i', 'tum', 'tu', 'aap', 'you', 'hum', 'ye',
             'yeh', 'wo', 'woh', 'vo', 'mera', 'meri', 'tera', 'teri'}
_COPULAS = {'hu', 'hun', 'hoon', 'ho', 'hai', 'hain', 'h', 'am', 'is', 'are'}

_GREETING_RE = re.compile(
    r'^(hi|hii+|hello|hey|namaste|namaskar|salam|kaise ho|kaisi ho|kya haal|'
    r'good morning|good evening)\b',
    re.IGNORECASE,
)

# A message that is nothing but a greeting. Distinct from _GREETING_RE, which
# matches any message that *starts* with one ("hi, salary kitni hai?" is a
# real question and must still be answered).
_BARE_GREETING_RE = re.compile(
    r'^(hi+|hey+|hell?o+|namaste+|namaskar|salam|ram ram|good\s+(morning|afternoon|evening|night))'
    r'[\s!.,\u0964]*'
    r'(ji|sir|madam|mam|bhai|bhaiya|there|everyone)?'
    r'[\s!.,?\u0964\U0001F300-\U0001FAFF\u2600-\u27BF]*$',
    re.IGNORECASE,
)

_BARE_GREETING_WORDS = {'\u0928\u092e\u0938\u094d\u0924\u0947', '\u0928\u092e\u0938\u094d\u0915\u093e\u0930',
                        '\u0939\u093e\u092f', '\u0939\u0948\u0932\u094b', '\u0930\u093e\u092e \u0930\u093e\u092e'}


def is_bare_greeting(text):
    """True when the whole message is a greeting and nothing else."""
    stripped = (text or '').strip()
    if not stripped:
        return False
    if stripped in _BARE_GREETING_WORDS:
        return True
    return bool(_BARE_GREETING_RE.match(stripped))


NAME_NUDGES = {
    'empty':      "Aapka naam likhkar bhejein please. 🙂",
    'sentence':   "Woh naam nahi laga 😊 Sirf apna naam likhein — jaise 'Sunita Devi'.",
    'not_a_name': "Woh naam nahi laga. Apna asli naam likhein — jaise 'Sunita Devi'.",
    'has_digits': "Naam mein number nahi aate. Sirf apna naam likhein.",
    'too_short':  "Thoda poora naam likhein please.",
    'too_long':   "Bas apna naam likhein — pehla aur last naam kaafi hai.",
    'junk':       "Yeh naam samajh nahi aaya. Apna naam likhein — jaise 'Sunita Devi'.",
}

BUTTON_NUDGES = (
    "Upar diye gaye buttons mein se ek chunein 👆",
    "Neeche buttons hain — unme se ek tap karein 👆",
    "Bas button daba dijiye, type karne ki zarurat nahi 👆",
)

OFFTOPIC_ACKS = (
    "Haha, koi baat nahi! 😊",
    "Theek hai! 🙂",
    "Samajh gaye! 😊",
)

CUSTOMER_HELP = (
    "🙋 *Main kaise madad karoon?*\n\n"
    "• Sawaalon ka jawab buttons se dein\n"
    "• *human* — hamari team se baat karein\n"
    "• *restart* — shuru se dobara\n"
    "• *stop* — message aana band\n\n"
    "Kamai, fees ya process ke baare mein kuch bhi poochh sakte hain."
)

STOP_MESSAGE = (
    "Theek hai, ab hum aapko message nahi bhejenge. 🙏\n\n"
    "Kabhi dobara jaankari chahiye ho toh *start* bhej dijiyega."
)

HUMAN_HELP_MESSAGE = (
    "Koi baat nahi! 🙂 Hamari team aapse khud baat kar legi — "
    "aapka number unke paas pahunch gaya hai.\n\n"
    "Tab tak chahein toh neeche buttons se jawab de sakte hain."
)


def normalize(text):
    return ' '.join((text or '').split())


def detect_command(text):
    """Returns 'help' | 'stop' | 'human' | 'restart' | None."""
    t = _PUNCT_RE.sub('', normalize(text)).lower().strip()
    if not t:
        return None
    for name, phrases in COMMANDS.items():
        if t in phrases:
            return name
    return None


def is_greeting(text):
    return bool(_GREETING_RE.match(normalize(text)))


def _is_sentence(text):
    words = {w.strip('.,!?').lower() for w in text.split()}
    return bool(words & _PRONOUNS) and bool(words & _COPULAS)


def validate_name(text):
    """Returns (ok, reason) where reason is a key into NAME_NUDGES."""
    t = normalize(text)
    if not t:
        return False, 'empty'
    if t.lower() in _NOT_A_NAME:
        return False, 'not_a_name'
    if _is_sentence(t):
        return False, 'sentence'
    if any(ch.isdigit() for ch in t):
        return False, 'has_digits'
    if len(t.replace(' ', '')) < 2:
        return False, 'too_short'
    if len(t) > 50 or len(t.split()) > 5:
        return False, 'too_long'
    if not _NAME_RE.match(t):
        return False, 'junk'
    return True, None


def pick(options, attempt):
    """Rotate through message variants so the bot never repeats itself twice."""
    return options[attempt % len(options)]
