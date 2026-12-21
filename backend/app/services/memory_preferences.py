import unicodedata
import re

VALUES = {
    'response_language': {'zh','en'},
    'answer_length': {'concise','normal','detailed'},
    'answer_format': {'prose','bullets','table'},
    'preferred_time_of_day': {'morning','afternoon','evening'},
}


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC',value).split()).casefold()


def same_preference(left, right):
    return normalized(left) == normalized(right)


def preference_rank(basis):
    return {'inferred':0,'explicit':1,'manual':2}[basis]


def valid_value(key, value):
    if not re.fullmatch(r'[a-z][a-z0-9]*(?:_[a-z0-9]+)*',key) or len(key)>64: return False
    # Stable preferences only; these categories are never profile material.
    forbidden={'identity','student','studentid','id','email','phone','contact','address','password',
        'secret','credential','token','key','health','medical','diagnosis','finance','financial','bank','income',
        'instruction','instructions','prompt','system','command','execute'}
    if key in ('name','full_name','real_name','user_name') or set(key.split('_')) & forbidden: return False
    if not value.strip() or len(value)>80 or any(ord(c)<32 for c in value): return False
    if key in VALUES: return normalized(value) in VALUES[key]
    return len(value) <= (40 if key=='preferred_sport' else 80)


def accept_candidate(candidate, messages, min_confidence):
    users = {m.id for m in messages if m.role=='user'}
    sources = {m.id for m in messages}
    return (candidate.confidence >= min_confidence and valid_value(candidate.preference_key,candidate.value)
        and bool(set(candidate.source_message_ids) & users)
        and set(candidate.source_message_ids) <= sources)
