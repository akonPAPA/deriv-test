"""Public contracts and small, swappable pipeline intermediates."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

Intent = Literal['deposit_issue', 'password_reset', 'withdrawal_issue', 'account_lock', 'trading_advice_request', 'other']
ALL_INTENTS = ('deposit_issue', 'password_reset', 'withdrawal_issue', 'account_lock', 'trading_advice_request', 'other')

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)

class Ticket(StrictModel):
    id: str = Field(min_length=1, max_length=240)
    message: str = Field(min_length=1, max_length=10000)
    language: str = Field(min_length=1, max_length=20)

    @field_validator('id', 'message', 'language')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('must not be blank')
        return value.strip()

class Article(StrictModel):
    article_id: str = Field(min_length=1, max_length=240)
    title: str = Field(min_length=1, max_length=1000)
    body: str = Field(min_length=1, max_length=20000)

    @field_validator('article_id', 'title', 'body')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('must not be blank')
        return value.strip()

class IntentPrediction(StrictModel):
    intent: Intent
    confidence: float
    matched_terms: list[str] = Field(default_factory=list)
    conflicting_intents: list[str] = Field(default_factory=list)
    advice_requested: bool = False

class RetrievedArticle(StrictModel):
    article_id: str
    title: str
    score: float
    coverage: float
    snippets: list[str]
    content_hash: str

class ReplySource(StrictModel):
    sentence: str
    article_id: str
    quote: str

class GenerationResult(StrictModel):
    reply_draft: str = Field(min_length=1, max_length=10000)
    sources: list[ReplySource]
    mode: str
    fallback_reason: str | None = None

class ModelCandidate(StrictModel):
    reply_draft: str = Field(min_length=1, max_length=10000)
    sources: list[ReplySource]

class TicketResult(StrictModel):
    ticket_id: str = Field(min_length=1)
    intent: Intent
    retrieved_articles: list[str] = Field(min_length=1, max_length=3)
    reply_draft: str = Field(min_length=1)
    grounded: bool
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human_escalation: bool
    safety_flags: list[str]
