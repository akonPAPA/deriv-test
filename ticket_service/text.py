"""Deterministic English normalization; policy matching keeps negation intact."""
import hashlib
import json
import re

STOPWORDS = set('a an the i my me you your we our is are was were be been have has had do does did to of for from on in at by and or but with it its this that still what which why how can could would should will am so as after before ago today please'.split())

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)

def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def stem(word):
    if word in ('coin', 'coins', 'stock', 'stocks', 'token', 'tokens', 'instrument', 'instruments'):
        return 'asset'
    irregular = {'forgotten': 'forgot', 'withdrawal': 'withdraw', 'withdrew': 'withdraw', 'withdrawn': 'withdraw', 'deposited': 'deposit', 'deposits': 'deposit', 'receiving': 'receive', 'received': 'receive', 'locked': 'lock', 'declined': 'decline', 'declines': 'decline', 'recommendations': 'recommendation', 'predictions': 'prediction', 'guarantees': 'guarantee'}
    if word in irregular:
        return irregular[word]
    if len(word) > 4 and word.endswith('s'):
        return word[:-1]
    return word

def tokens(text, *, stop=True):
    words = re.findall(r'[a-z0-9]+', text.lower().replace('’', "'"))
    return [stem(w) for w in words if not stop or w not in STOPWORDS]

def sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+', text.strip()) if s.strip()]

def read_json(path):
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f'duplicate JSON key: {k}')
            obj[k] = v
        return obj
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique,
                      parse_constant=lambda s: (_ for _ in ()).throw(ValueError(f'invalid JSON number: {s}')))
