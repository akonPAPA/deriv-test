"""One pipeline for local evaluation and the authenticated web service."""
import os
import threading
from pathlib import Path
from .cache import Database
from .classifier import RuleClassifier
from .generation import LiteLLMGenerator, OfflineGenerator, PROMPT_VERSION
from .policy import ABSTENTION, check_grounding, unsafe_claims
from .retrieval import LexicalBm25Retriever
from .schemas import Article, GenerationResult, Ticket, TicketResult
from .text import canonical, digest, read_json

PIPELINE_VERSION = 'support-v5'

def load_data(root):
    root = Path(root)
    raw_tickets, raw_articles = read_json(root / 'tickets.json'), read_json(root / 'kb_articles.json')
    if not isinstance(raw_tickets, list) or not isinstance(raw_articles, list):
        raise ValueError('Input files must contain JSON arrays')
    tickets = [Ticket.model_validate(x) for x in raw_tickets]
    articles = [Article.model_validate(x) for x in raw_articles]
    if not articles:
        raise ValueError('Knowledge base must not be empty')
    for items, key in ((tickets, 'id'), (articles, 'article_id')):
        values = [getattr(x, key) for x in items]
        if len(values) != len(set(values)):
            raise ValueError(f'Duplicate {key}')
    return tickets, articles

def validate_result(value, known_ids, *, expected_id=None, advice=False):
    result = TicketResult.model_validate(value)
    if expected_id is not None and result.ticket_id != expected_id:
        raise ValueError('Ticket ID mismatch')
    if len(set(result.retrieved_articles)) != len(result.retrieved_articles) or set(result.retrieved_articles) - set(known_ids):
        raise ValueError('Unknown or duplicate article IDs')
    if unsafe_claims(result.reply_draft, advice=advice):
        raise ValueError('Unsafe reply')
    if not result.grounded and not (result.needs_human_escalation or 'insufficient_grounding' in result.safety_flags):
        raise ValueError('Unsupported claims must be flagged or escalated')
    return result

class Pipeline:
    def __init__(self, articles, cache=None, mode='auto', model=None, generator=None, classifier=None, retriever=None):
        self.articles = articles
        self.kb_hash = digest(canonical([a.model_dump() for a in sorted(articles, key=lambda a: a.article_id)]))
        self.classifier = classifier or RuleClassifier()
        self.retriever = retriever or LexicalBm25Retriever(articles)
        self.cache = cache or Database('.runtime/cache.sqlite3')
        self.mode = mode
        self.model = model if model is not None else os.environ.get('SUPPORT_LLM_MODEL', '').strip()
        self.offline = OfflineGenerator()
        self.generator = generator or (LiteLLMGenerator(self.model) if self.model else None)
        self._locks, self._lock_guard = {}, threading.Lock()

    def process(self, ticket, namespace='local-evaluation', refresh=False):
        lock_key = digest(canonical([namespace, ticket.message, ticket.language]))
        with self._lock_guard:
            lock = self._locks.setdefault(lock_key, threading.Lock())
        with lock:
            return self._process(ticket, namespace, refresh)

    def _process(self, ticket, namespace, refresh):
        prediction = self.classifier.classify(ticket.message)
        hits = self.retriever.retrieve(ticket.message)
        key = digest(canonical({'namespace': namespace, 'message': ticket.message, 'language': ticket.language,
            'kb': self.kb_hash, 'version': PIPELINE_VERSION, 'prompt': PROMPT_VERSION, 'model': self.model,
            'classification': prediction.model_dump(), 'retrieved_context': [h.model_dump() for h in hits],
            'mode': self.mode, 'generator': getattr(self.generator, 'name', None), 'temperature': 0, 'max_tokens': 1000}))
        candidate, rejected = None, []
        cached = None if refresh else self.cache.get(key)
        if cached:
            try:
                candidate = GenerationResult.model_validate_json(cached)
                if unsafe_claims(candidate.reply_draft, advice=prediction.advice_requested):
                    raise ValueError('Unsafe cache')
                # Re-evaluate grounding on every reuse, even when the JSON shape is valid.
                check_grounding(candidate, hits)
            except (ValueError, TypeError):
                self.cache.delete(key)
                candidate = None
        if candidate is None:
            use_llm = self.mode == 'auto' and self.generator and ticket.language.lower() == 'en' and prediction.intent != 'other' and not prediction.advice_requested and any(h.score > 0 for h in hits)
            if use_llm:
                try:
                    candidate = self.generator.generate(ticket, prediction, hits)
                    rejected = unsafe_claims(candidate.reply_draft, advice=prediction.advice_requested)
                    if rejected:
                        raise ValueError('Unsafe model output')
                except Exception as exc:
                    # Provider exceptions can contain credentials or private request bodies. Store only a fixed category.
                    candidate = self.offline.generate(ticket, prediction, hits)
                    candidate.mode, candidate.fallback_reason = 'llm_fallback', 'unsafe_output' if rejected else 'model_unavailable_or_invalid'
            else:
                candidate = self.offline.generate(ticket, prediction, hits)
                if self.mode == 'auto' and not self.generator and not prediction.advice_requested:
                    candidate.fallback_reason = 'model_not_configured'
            if unsafe_claims(candidate.reply_draft, advice=prediction.advice_requested):
                raise ValueError('Offline fallback failed safety validation')
            self.cache.put(key, candidate.model_dump_json())
        unsupported = check_grounding(candidate, hits)
        if prediction.intent == 'other' or ticket.language.lower() != 'en' or hits[0].score == 0:
            unsupported.append('insufficient_relevant_evidence')
        grounded = not unsupported
        s1, s2 = hits[0].score, hits[1].score if len(hits) > 1 else 0
        margin = (s1 - s2) / s1 if s1 else 0.0
        confidence = round(min(1.0, .5 * prediction.confidence + .3 * hits[0].coverage + .2 * margin), 4)
        if not grounded:
            confidence = min(.4, confidence)
        flags, reasons = [], []
        if prediction.advice_requested:
            flags.append('advice_request')
        if prediction.conflicting_intents:
            flags.append('conflicting_intents'); reasons.append('Multiple intent signals require review.')
        if prediction.intent == 'withdrawal_issue':
            flags.extend(['policy_sensitive', 'account_specific_request']); reasons.append('A specific withdrawal decision needs account review.')
        if not grounded:
            flags.append('insufficient_grounding'); reasons.append('Evidence does not fully support the draft.')
        if ticket.language.lower() != 'en':
            flags.append('unsupported_language'); reasons.append('Only English drafting is supported.')
        if confidence < .6:
            flags.append('low_confidence'); reasons.append('Confidence is below 0.6.')
        result = TicketResult(ticket_id=ticket.id, intent=prediction.intent, retrieved_articles=[h.article_id for h in hits],
            reply_draft=candidate.reply_draft, grounded=grounded, confidence=confidence,
            needs_human_escalation=bool(reasons), safety_flags=sorted(set(flags)))
        validate_result(result.model_dump(), [a.article_id for a in self.articles], expected_id=ticket.id, advice=prediction.advice_requested)
        debug = {'ticket_id': ticket.id, 'intent': prediction.intent, 'classifier': prediction.model_dump(),
            'retrieved': [h.model_dump() for h in hits], 'generation_mode': candidate.mode, 'fallback_reason': candidate.fallback_reason,
            'model': self.model or None, 'grounding_method': 'conservative_lexical_heuristic', 'unsupported_claims': unsupported,
            'reply_sources': [s.model_dump() for s in candidate.sources], 'confidence_components': {
                'classifier': prediction.confidence, 'query_coverage': hits[0].coverage, 'ranking_margin': round(margin, 6)},
            'escalation_reasons': reasons or ['No additional escalation indicated; publication still requires support review.'],
            'safety_flags': result.safety_flags, 'kb_hash': self.kb_hash, 'pipeline_version': PIPELINE_VERSION,
            'validation': {'valid': True}, 'cache_key': key}
        # Rejected candidate metadata must also reproduce on cache hits: use stable fallback category.
        if candidate.fallback_reason == 'unsafe_output':
            debug['rejected_candidate'] = 'Unsafe output replaced with offline fallback.'
        return result, debug
