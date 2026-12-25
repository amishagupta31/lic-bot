SCORES = {
    'district_karnal': 25,
    'district_other':  0,     # not a failure on its own — the place decides
    'dist_near':       25,    # another district, but inside the catchment
    'dist_far':        None,  # gate fail
    'age_yes':         0,     # gate only
    'age_no':          None,  # gate fail
    'edu_cert':        25,
    'edu_no_cert':     10,
    'edu_fail':        None,  # gate fail
    'mot_yes':         5,
    'mot_maybe':       2,
    'comm_yes':        25,
    'comm_maybe':      12,
    'comm_no':         0,
    'time_yes':        20,
    'time_maybe':      10,
    'time_no':         0,
}

GATE_CHECKS = [
    {'key': 'age',       'fail_id': 'age_no',   'label': 'Age 18+'},
    {'key': 'education', 'fail_id': 'edu_fail', 'label': 'Education'},
]

GATE_FAILURES = {
    'district_distance': 'dist_far',
    'age':               'age_no',
    'education':         'edu_fail',
}


def _district_flag(answers, completed):
    """The location gate, which takes two answers rather than one.

    Karnal passes outright. Another district passes too when the place turns
    out to be within 50 km; only "usse door" fails. A district answer of
    "doosra" with no place resolution behind it is an unanswered gate, not a
    pass, so a half-finished location can never qualify.
    """
    distance = answers.get('district_distance')
    if distance == 'dist_far':
        return 'District'
    if distance == 'dist_near':
        return None
    if answers.get('district') == 'district_karnal':
        return None
    return 'District (unanswered)' if completed else None


def score_session(answers, completed=False):
    """completed=True means the whole flow ran, so every gate must have an answer.
    A gate left blank there was skipped, and an unasked gate is not a pass."""
    total = 0
    flags = []

    district = _district_flag(answers, completed)
    if district:
        flags.append(district)

    for gate in GATE_CHECKS:
        answer = answers.get(gate['key'])
        if answer == gate['fail_id']:
            flags.append(gate['label'])
        elif completed and not answer:
            flags.append(f"{gate['label']} (unanswered)")

    if flags:
        return 0, 'NOT_QUALIFIED', flags

    for key, answer in answers.items():
        s = SCORES.get(answer, 0)
        if s is not None:
            total += s

    if total >= 85:
        category = 'HOT'
    elif total >= 60:
        category = 'WARM'
    else:
        category = 'COLD'

    return total, category, flags
