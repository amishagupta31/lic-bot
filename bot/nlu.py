"""Intent recognition for the admin command channel.

bot.admin used to dispatch on a waterfall of regexes matched against the whole
message. That read "V3 band kro" as a request for V3's statistics, and let
"V2 pause karo" pause whichever ad happened to be live. This module replaces the
matching, not the handlers: parse() returns one of a fixed set of intents, and
every one of them maps onto a function bot.admin already had. It cannot name an
operation the bot cannot perform.

Deliberately offline and side-effect free — no Meta, WhatsApp, Sheets or Redis
call, and no model call either. The command path spends real money, so it stays
deterministic and exhaustively testable (see test_nlu.py). Backend state is
passed in through `context`; this module never reads it itself.
"""

import difflib
import re

from bot.validation import is_greeting

# ── The fixed intent list ────────────────────────────────────────────────────
# Nothing outside this list can ever come back from parse().

PAUSE_CURRENT     = 'PAUSE_CURRENT'      # "band karo", "isse rok do"
PAUSE_SPECIFIC    = 'PAUSE_SPECIFIC'     # "V3 band kro"
PAUSE_ALL         = 'PAUSE_ALL'          # "sab band karo"
ACTIVATE_SPECIFIC = 'ACTIVATE_SPECIFIC'  # "video 2 chalu karo"
BUDGET_SET        = 'BUDGET_SET'         # "budget ₹80"
REPORT_ALL        = 'REPORT_ALL'         # "report"
STATUS            = 'STATUS'             # "status" — which ads exist and what Meta says
STATS_SPECIFIC    = 'STATS_SPECIFIC'     # "video 2"
UNDO              = 'UNDO'               # "undo"
HELP              = 'HELP'               # "help"
CONFIRM_YES       = 'CONFIRM_YES'        # "haan" — only with a live pending
CONFIRM_NO        = 'CONFIRM_NO'         # "nahi" — only with a live pending
NEGATED           = 'NEGATED'            # "V3 band mat kro" — never executes
AMBIGUOUS         = 'AMBIGUOUS'          # target unclear; ask, never guess
GREETING          = 'GREETING'
UNKNOWN           = 'UNKNOWN'

INTENTS = frozenset({
    PAUSE_CURRENT, PAUSE_SPECIFIC, PAUSE_ALL, ACTIVATE_SPECIFIC, BUDGET_SET,
    REPORT_ALL, STATUS, STATS_SPECIFIC, UNDO, HELP, CONFIRM_YES, CONFIRM_NO,
    NEGATED, AMBIGUOUS, GREETING, UNKNOWN,
})

# Intents that change something. Everything else is read-only.
WRITE_INTENTS = frozenset({
    PAUSE_CURRENT, PAUSE_SPECIFIC, PAUSE_ALL, ACTIVATE_SPECIFIC, BUDGET_SET, UNDO,
})

# The action key handed to bot.admin's existing confirmation/execution path.
_ACTION = {
    PAUSE_CURRENT:     'pause',
    PAUSE_SPECIFIC:    'pause',
    PAUSE_ALL:         'pause_all',
    ACTIVATE_SPECIFIC: 'switch',
    BUDGET_SET:        'budget',
    UNDO:              'undo',
}

# Entity placeholders, resolved against live backend state by bot.admin.
CURRENT = 'CURRENT'
ALL = 'ALL'


class Decision:
    """What the admin asked for, as far as it can be established."""

    __slots__ = ('intent', 'action', 'entity', 'confidence', 'clarify', 'raw', 'text')

    def __init__(self, intent, entity=None, confidence='high', clarify=None,
                 raw='', text=''):
        self.intent = intent
        self.action = _ACTION.get(intent)
        self.entity = entity
        self.confidence = confidence
        self.clarify = clarify
        self.raw = raw
        self.text = text

    def __repr__(self):
        return (f"Decision(intent={self.intent}, action={self.action}, "
                f"entity={self.entity!r}, confidence={self.confidence})")

    def __eq__(self, other):
        return (isinstance(other, Decision)
                and self.intent == other.intent
                and self.entity == other.entity)


# ── Vocabulary ───────────────────────────────────────────────────────────────

# Hindi script maps onto the Hinglish token the rest of this module matches on.
_DEVANAGARI = {
    'बंद': 'band', 'बन्द': 'band', 'रोक': 'rok', 'रोको': 'roko',
    'चालू': 'chalu', 'चलाओ': 'chalao', 'शुरू': 'shuru', 'चालु': 'chalu',
    'हाँ': 'haan', 'हां': 'haan', 'हा': 'haan', 'जी': 'ji',
    'नहीं': 'nahi', 'नही': 'nahi', 'ना': 'na', 'मत': 'mat',
    'सब': 'sab', 'सारे': 'saare', 'सभी': 'sab',
    'रिपोर्ट': 'report', 'मदद': 'help', 'बजट': 'budget',
    'करो': 'karo', 'करदो': 'kardo', 'ठीक': 'theek', 'वापस': 'wapas',
    'इसे': 'isse', 'उसे': 'usse', 'अभी': 'abhi',
}

_DEV = r'\u0900-\u097F'  # Devanagari, incl. the combining marks \w drops
_PUNCT_RE = re.compile(rf'[^\w\s{_DEV}]', re.UNICODE)

# "video 2", "V3", "poster1", "p 1" — a type word or letter followed by a number.
# \b after the digits keeps "v3" out of longer tokens, and the letter forms
# cannot swallow "pause" or "video" because digits must follow immediately.
_AD_CODE_RE = re.compile(r'\b(?:(video|vid|v)|(poster|post|p))\s*0*(\d{1,2})\b')

# Spends money, so no shortcuts: a pause verb must be an actual pause word.
_PAUSE_WORDS = {
    'band', 'bnd', 'bandh', 'bnd', 'bandd', 'baand', 'bans',
    'pause', 'paus', 'pous', 'pouse', 'puase',
    'rok', 'roko', 'rokdo', 'rokna', 'rokde', 'roke',
    'stop', 'stp', 'close', 'off', 'hatao', 'hata',
}
_ACTIVATE_WORDS = {
    'chalu', 'chaalu', 'chaloo', 'chalao', 'chalaao', 'chala', 'chalu',
    'shuru', 'suru', 'shru', 'start', 'strat', 'resume', 'activate', 'enable',
}
# Too common in other phrasings ("jo live hai", "on hai") to count on their own:
# these need a karo-style suffix after them, or must end the message.
_ACTIVATE_WORDS_SUFFIXED = {'on', 'live'}

_SUFFIX_WORDS = {
    'karo', 'kro', 'kar', 'kardo', 'krdo', 'kr', 'karna', 'karni', 'karde',
    'do', 'de', 'dijiye', 'dijiyega', 'dena', 'den', 'deejiye', 'dalo',
}

# A statement, not an order: "office band hai", "net band tha isliye late".
# Without this, any sentence containing "band" queued a pause of the live ad.
_COPULAS = {'hai', 'hain', 'tha', 'the', 'thi', 'thin', 'ho', 'hua', 'hui',
            'gaya', 'gayi', 'gyi', 'raha', 'rahi', 'rha', 'hoga', 'hogi', 'hona'}

_SCOPE_WORDS = {'sab', 'sb', 'sabhi', 'sabko', 'saare', 'sare', 'saara', 'sara',
                'all', 'everything', 'dono', 'both'}

# "which one" words. Resolved against the running ad, never guessed at.
_REFERENCE_PHRASES = (
    'jo abhi chal raha hai', 'jo abhi chal rha hai', 'jo chal raha hai',
    'jo chal rha hai', 'jo chalu hai', 'jo live hai', 'jo on hai',
    'current wala', 'current wale', 'currently wala', 'abhi wala',
    'chalu wala', 'live wala', 'current ad', 'chalne wala', 'chalta hua',
)
_REFERENCE_WORDS = {
    'isse', 'ise', 'isey', 'isko', 'iske', 'usse', 'use', 'usey', 'usko',
    'uske', 'ye', 'yeh', 'yah', 'wo', 'woh', 'vo', 'current', 'currently',
    'abhi', 'inko', 'unko', 'iss', 'uss',
}
_REF_MARKER = '__ref__'

_REPORT_WORDS = ('report', 'reprt', 'repot', 'rpt', 'ripot', 'stats', 'stat',
                 'performance', 'aankde', 'numbers', 'data')

# "Which ads exist and what is Meta actually doing with them." Kept apart from
# the report, which is about leads and money rather than ad state.
# Matched exactly, not fuzzily: "stats" is one character from "status" and
# means the report, so typo tolerance here would quietly steal it.
_STATUS_EXACT = frozenset({
    'status', 'statas', 'stauts', 'satus', 'ad status', 'ads status',
    'ads', 'ad list', 'ads list', 'list', 'ad', 'available ads', 'live ads',
    'kaun chalu hai', 'konsa chalu hai', 'kaunsa chalu hai',
})
_STATUS_PHRASES = ('kaun chal raha hai', 'kaunsa chal raha hai',
                   'konsa chal raha hai', 'kaun sa chal raha hai',
                   'kya chal raha hai', 'kaun chal rha hai',
                   'konsa ad chalu hai', 'kaunsa ad chalu hai',
                   'abhi kya chal raha hai', 'kaun kaun chal raha hai')
_UNDO_WORDS = ('undo', 'undu', 'undoo', 'wapas karo', 'wapas lao', 'wapis karo',
               'revert', 'palat do', 'pehle wala karo')
_HELP_WORDS = ('help', 'hlp', 'halp', 'commands', 'command list', 'madad',
               'mdd', 'sahayata')

_BUDGET_WORDS = ('budget', 'budjet', 'bajet', 'bugdet', 'budgt')

# Only ever read as a confirmation when a pending action is actually waiting.
CONFIRM_YES_WORDS = frozenset({
    'haan', 'ha', 'han', 'haa', 'haan ji', 'haanji', 'hanji', 'ji', 'ji haan',
    'h', 'hn', 'yes', 'y', 'ya', 'yeah', 'yep', 'yup', 'sure',
    'ok', 'okay', 'okey', 'k', 'oke',
    'theek', 'theek hai', 'thik', 'thik hai', 'sahi', 'sahi hai', 'accha',
    'acha', 'bilkul', 'confirm', 'confirmed', 'proceed', 'go ahead',
    'karo', 'kar do', 'kardo', 'kr do', 'krdo', 'kar dijiye', 'do it',
    'haan karo', 'haan kar do', 'haan kardo', 'ok kar do', 'ok karo',
    'ji kar do', 'bilkul karo', 'haan bilkul', 'chalo',
})
CONFIRM_NO_WORDS = frozenset({
    'nahi', 'nhi', 'nahin', 'na', 'no', 'nope', 'n', 'nai',
    'nahi karo', 'nahi karna', 'mat karo', 'mat', 'rehne do', 'rehne de',
    'cancel', 'cancel karo', 'chodo', 'chhodo', 'ruko', 'ruk jao',
    'abhi nahi', 'baad mein', 'nahi chahiye', 'nahi ji', 'ji nahi',
})
_YES_EMOJI = {'👍', '✅', '🆗', '✔', '✔️'}
_NO_EMOJI = {'👎', '❌', '✖', '✖️'}

# "mat" is unambiguous in this domain; "nahi" is not — it also corrects a
# target mid-sentence ("V3 nahi V2 band kro"), so it only negates next to a verb.
_NEGATION_WORDS = {'mat', 'matt', 'nako'}
_NEGATION_PHRASES = ('nahi karo', 'nahi karna', 'na karo', 'na karna',
                     'nahi karni', 'mat karo', 'mat kro', 'dont', 'do not',
                     'nahi chahiye', 'rehne do', 'rehne de')
# Bounded, so "apna karo" cannot match the phrase "na karo".
_NEGATION_RE = re.compile(r'\b(?:' + '|'.join(_NEGATION_PHRASES) + r')\b')
_SOFT_NEGATION = {'nahi', 'nhi', 'nahin', 'na', 'nai'}


# ── Normalisation ────────────────────────────────────────────────────────────

def normalize(text):
    """Lowercase, strip punctuation, collapse spaces, romanise Hindi words."""
    stripped = _PUNCT_RE.sub(' ', (text or '').lower())
    return ' '.join(_DEVANAGARI.get(w, w) for w in stripped.split())


def _close(text, variants, cutoff=0.82):
    """Whole-message typo tolerance, for keyword commands only."""
    for v in variants:
        if text == v or difflib.SequenceMatcher(None, text, v).ratio() >= cutoff:
            return True
    return False


def _contains_word(tokens, vocab):
    return any(tok in vocab for tok in tokens)


def ad_codes(text):
    """Every ad code named in the message, in the order written."""
    found = []
    for m in _AD_CODE_RE.finditer(text):
        code = ('V' if m.group(1) else 'P') + str(int(m.group(3)))
        if code not in found:
            found.append(code)
    return found


def has_scope_word(text):
    """Whether the message asks for every ad ("sab", "saare", "all")."""
    return _contains_word(normalize(text).split(), _SCOPE_WORDS)


def _mark_references(text):
    """Replace "jo live hai" style phrases with a single marker, so their words
    cannot later be mistaken for verbs ("chalu wala band karo" is a pause)."""
    for phrase in _REFERENCE_PHRASES:
        text = text.replace(phrase, _REF_MARKER)
    return text


def _is_imperative_at(tokens, i):
    """Whether the verb at index i is an order: followed by a karo-style word,
    or ending the message. "band karo" and "V3 off" are; "band hai" is not."""
    rest = tokens[i + 1:]
    if not rest:
        return True
    if rest[0] in _SUFFIX_WORDS:
        return True
    return len(rest) >= 2 and ' '.join(rest[:2]) in _SUFFIX_WORDS


def _has_command_verb(tokens, vocab, require_imperative=False):
    """A verb counts as a command only in imperative form, or in a message with
    no copula at all. "V3 band karo" is an order; "V3 band hai kya" is a
    question about V3, and answering it with a pause prompt is how an admin ends
    up one reflexive "haan" away from stopping a live ad.

    require_imperative covers words too common to trust on their own ("on",
    "live"), which must be followed by a suffix or end the message.
    """
    has_copula = _contains_word(tokens, _COPULAS)
    for i, tok in enumerate(tokens):
        if tok not in vocab:
            continue
        if _is_imperative_at(tokens, i):
            return True
        if not require_imperative and not has_copula:
            return True
    return False


def _is_negated(text, tokens, codes):
    if _contains_word(tokens, _NEGATION_WORDS):
        return True
    if _NEGATION_RE.search(text):
        return True
    # "nahi band karo" — a refusal in front of the verb. With two ad codes it is
    # a corrected target instead ("V3 nahi V2 band kro"), which is ambiguity.
    if len(codes) < 2:
        for i, tok in enumerate(tokens):
            if tok not in _SOFT_NEGATION:
                continue
            rest = tokens[i + 1:]
            if (_contains_word(rest, _PAUSE_WORDS)
                    or _contains_word(rest, _ACTIVATE_WORDS)
                    or _contains_word(rest, _ACTIVATE_WORDS_SUFFIXED)):
                return True
    return False


def is_confirmation_word(text):
    """Whether the message is nothing but a yes/no, regardless of any pending."""
    raw = (text or '').strip()
    if raw in _YES_EMOJI or raw in _NO_EMOJI:
        return True
    t = normalize(raw)
    return t in CONFIRM_YES_WORDS or t in CONFIRM_NO_WORDS


def _confirmation(raw, t):
    if raw in _YES_EMOJI or t in CONFIRM_YES_WORDS:
        return CONFIRM_YES
    if raw in _NO_EMOJI or t in CONFIRM_NO_WORDS:
        return CONFIRM_NO
    return None


# ── Contextual replies (§6) ──────────────────────────────────────────────────

def _ad_list(ad_map):
    codes = sorted(ad_map or {})
    return ', '.join(codes) if codes else 'koi ad registered nahi hai'


def _which_ad(ad_map, verb='manage'):
    return (f"Kaunsa ad {verb} karna hai? Ad code bhejein — "
            f"{_ad_list(ad_map)} mein se.")


# ── The parser ───────────────────────────────────────────────────────────────

def parse(text, context=None):
    """Read one admin message.

    context: {'pending': <pending record or None>,
              'running_ad': 'V3' | None,
              'ad_map': {'V2': id, ...}}
    """
    ctx = context or {}
    pending = ctx.get('pending')
    ad_map = ctx.get('ad_map') or {}
    running = ctx.get('running_ad')

    raw = (text or '').strip()
    t = normalize(raw)

    def decide(intent, entity=None, confidence='high', clarify=None):
        return Decision(intent, entity=entity, confidence=confidence,
                        clarify=clarify, raw=raw, text=t)

    if not t and raw not in _YES_EMOJI and raw not in _NO_EMOJI:
        return decide(UNKNOWN, clarify="Khaali message aaya. `help` bhejein commands ke liye.")

    marked = _mark_references(t)
    tokens = marked.split()

    codes = ad_codes(t)
    has_scope = _contains_word(tokens, _SCOPE_WORDS)
    has_reference = _REF_MARKER in tokens or _contains_word(tokens, _REFERENCE_WORDS)
    wants_pause = _has_command_verb(tokens, _PAUSE_WORDS)
    wants_activate = (_has_command_verb(tokens, _ACTIVATE_WORDS)
                      or _has_command_verb(tokens, _ACTIVATE_WORDS_SUFFIXED,
                                           require_imperative=True))

    # 1. Negation, before anything else can act on the verb it negates.
    if _is_negated(marked, tokens, codes):
        return decide(
            NEGATED,
            clarify="Theek hai, koi action nahi liya. ✅",
            confidence='high',
        )

    # 2. A bare yes/no, and only against a real pending action (§5).
    confirmation = _confirmation(raw, t)
    if confirmation:
        if pending:
            return decide(confirmation)
        return decide(
            UNKNOWN,
            clarify=("Abhi koi action confirm karne ke liye pending nahi hai.\n\n"
                     "Pehle command bhejein — jaise `band karo` ya `report`."),
        )

    # 3. Keyword commands. Typo tolerance stays whole-message, so it cannot
    #    reinterpret a sentence that happens to contain the word.
    if _close(t, _HELP_WORDS):
        return decide(HELP)
    # Only when no ad is named: "V3 kaisa chal raha hai" is about V3, not a
    # request for the whole list.
    if not codes and (t in _STATUS_EXACT or _close(t, _STATUS_PHRASES)):
        return decide(STATUS)
    if _close(t, _UNDO_WORDS):
        return decide(UNDO)
    if any(w in t for w in _BUDGET_WORDS):
        return decide(BUDGET_SET)

    # 4. Ad operations. Resolution runs narrow-to-wide and never widens scope.
    if wants_pause and wants_activate:
        return decide(
            AMBIGUOUS, confidence='low',
            clarify=("Band karna hai ya chalu? Ek command bhejein — "
                     "jaise `V3 band karo` ya `V3 chalu karo`."),
        )

    if len(codes) > 1 and (wants_pause or wants_activate):
        verb = 'band' if wants_pause else 'chalu'
        return decide(
            AMBIGUOUS, confidence='low',
            clarify=(f"Ek saath do ad likhe hain: {', '.join(codes)}.\n\n"
                     f"Kaunsa {verb} karna hai? Sirf ek ad code bhejein."),
        )

    if has_scope and wants_pause:
        return decide(PAUSE_ALL, entity=ALL)

    if has_scope and wants_activate:
        # Not a supported operation — one ad runs at a time. Ask, never invent.
        return decide(
            AMBIGUOUS, confidence='low',
            clarify=("Ek time par ek hi ad chalu ho sakta hai.\n\n"
                     + _which_ad(ad_map, 'chalu')),
        )

    if codes and wants_activate:
        return decide(ACTIVATE_SPECIFIC, entity=codes[0])

    if codes and wants_pause:
        return decide(PAUSE_SPECIFIC, entity=codes[0])

    if wants_pause:
        # No code named: "band karo", "isse rok do", "jo live hai usse band karo"
        if running:
            return decide(PAUSE_CURRENT, entity=CURRENT,
                          confidence='high' if not has_reference else 'medium')
        return decide(
            UNKNOWN,
            clarify="Abhi koi ad chal nahi raha.",
        )

    if wants_activate:
        return decide(
            AMBIGUOUS, confidence='low',
            clarify=_which_ad(ad_map, 'chalu'),
        )

    # 5. An ad code with no verb is a stats request — the narrow case now,
    #    not the catch-all it used to be.
    if codes:
        if len(codes) > 1:
            return decide(
                AMBIGUOUS, confidence='low',
                clarify=(f"{', '.join(codes)} — kiski stats chahiye? "
                         f"Ek ad code bhejein."),
            )
        return decide(STATS_SPECIFIC, entity=codes[0])

    if _close(t, _REPORT_WORDS) or t in ('aaj ki report', 'report do', 'report bhejo'):
        return decide(REPORT_ALL)

    # 6. Nothing actionable.
    if is_greeting(t):
        return decide(GREETING)

    if has_reference or has_scope:
        return decide(
            AMBIGUOUS, confidence='low',
            clarify=("Samajh gaye ki kisi ad ke baare mein baat ho rahi hai, "
                     "lekin kya karna hai yeh clear nahi.\n\n"
                     "Jaise: `V3 band karo`, `V3 chalu karo`, ya `V3` stats ke liye."),
        )

    return decide(UNKNOWN, confidence='low')
