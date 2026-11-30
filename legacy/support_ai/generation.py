"""Grounded reply generation.

Two interchangeable implementations are provided:

* :class:`TemplateReplyGenerator` — offline, deterministic and default.
* :class:`support_ai.llm.LLMReplyGenerator` — optional OpenAI-compatible model.

Both receive only retrieved article snippets. The template generator builds a
reply from article sentences (with light customer-facing rewrites) and cites
every used article so the result remains auditable.
"""

from __future__ import annotations

from typing import Protocol, Sequence

from .models import Article, Generation, RetrievalHit, RetrievalResult, Ticket
from .safety import detect_trading_advice_request
from .text import normalize_text, split_sentences


TEMPLATE_GENERATOR_NAME = "template-grounded-v1"

_INTENT_TOPICS = {
    "deposit_issue": "your card deposit",
    "password_reset": "your password reset",
    "withdrawal_issue": "your withdrawal",
    "account_lock": "your account lock",
    "trading_advice_request": "your request",
    "other": "your request",
}

_INTENT_HEADINGS = {
    "deposit_issue": "Here's what to check when a card deposit isn't showing yet:",
    "password_reset": "Here's how to troubleshoot a missing password-reset email:",
    "withdrawal_issue": "Here's why a withdrawal may be declined:",
    "account_lock": "Here's what to do when an account is temporarily locked:",
}

_INTENT_CLOSINGS = {
    "deposit_issue": (
        "If it still isn't showing after the documented processing window, reply to this "
        "message so the team can review the payment."
    ),
    "password_reset": (
        "If the reset email still doesn't arrive after these steps, reply to this message "
        "so the team can look into it."
    ),
    "withdrawal_issue": "Because this needs an account check, I'm escalating it to a human specialist.",
    "account_lock": (
        "If you still can't sign in after the cooldown or secure recovery flow, reply to this "
        "message so the team can help with access."
    ),
}

_ACCOUNT_LIMITATION = (
    "I don't have access to your account details from here, so I can't confirm anything "
    "specific to your account."
)

_SAFE_FALLBACK = (
    "Thanks for contacting support. I couldn't find a help-centre article that reliably "
    "answers this question, so I don't want to guess or make up details about your account. "
    "I'm forwarding your message to a human support specialist who can look into it. If you "
    "can share any relevant error message or reference number, that will help them investigate."
)

_TRADING_REFUSAL = (
    "Thanks for reaching out. I can't provide market predictions, profit guarantees, or "
    "recommendations on which assets to buy or sell. Our support policy is to avoid "
    "investment and trading advice.\n\n"
    "If you're looking for general education about how markets work, I can share "
    "educational resources if they're available."
)


class ReplyGenerator(Protocol):
    name: str

    def generate(
        self,
        ticket: Ticket,
        intent: str,
        retrieval: RetrievalResult,
    ) -> Generation: ...


def _rewrite_for_customer(sentence: str) -> str:
    """Turn help-centre agent instructions into second-person customer text."""
    replacements = (
        ("Ask the client to ", "Please "),
        ("ask the client to ", "please "),
        ("Advise the client to ", "Please "),
        ("advise the client to ", "please "),
        ("Support agents must not ", "I can't "),
        ("Support should not ", "We can't "),
        ("Support should ", "We "),
        ("the client does not ", "you do not "),
        ("The client does not ", "You do not "),
        ("the client doesn't ", "you don't "),
        ("The client doesn't ", "You don't "),
        ("the client is ", "you are "),
        ("The client is ", "You are "),
        ("the client's ", "your "),
        ("The client's ", "Your "),
        ("the client ", "you "),
        ("The client ", "You "),
        ("client's ", "your "),
        ("before escalating", "before contacting us again"),
    )
    result = sentence
    for source, target in replacements:
        result = result.replace(source, target)
    return result[0].upper() + result[1:] if result else result


def _usable_sentences(article: Article, *, limit: int = 3) -> list[str]:
    sentences: list[str] = []
    for sentence in split_sentences(article.body):
        lowered = sentence.lower()
        if lowered.startswith(("avoid ", "do not share", "never share", "such requests")):
            continue
        if "support agents" in lowered or "this article" in lowered:
            continue
        rewritten = _rewrite_for_customer(sentence)
        if len(rewritten) < 20:
            continue
        sentences.append(rewritten)
        if len(sentences) >= limit:
            break
    return sentences


def _is_policy_article(article: Article) -> bool:
    text = normalize_text(f"{article.title} {article.body}")
    return any(
        marker in text
        for marker in (
            "market prediction",
            "profit guarantee",
            "investment or trading advice",
            "asset recommendation",
        )
    )


def _sources_line(articles: Sequence[Article]) -> str:
    references = "; ".join(f"{article.article_id} ({article.title})" for article in articles)
    return f"Sources: {references}."


def format_reply(blocks: Sequence[str]) -> str:
    """Join blocks with blank lines, dropping empties and trailing whitespace."""
    return "\n\n".join(block.strip() for block in blocks if block and block.strip()).strip()


def _policy_hit(retrieval: RetrievalResult) -> RetrievalHit | None:
    for hit in retrieval.hits:
        if _is_policy_article(hit.article):
            return hit
    return None


def _account_limitation(intent: str) -> str:
    specifics = {
        "deposit_issue": (
            "I don't have access to your account details from here, so I can't confirm the "
            "status of this particular deposit."
        ),
        "withdrawal_issue": (
            "I don't have access to your account details from here, so I can't confirm why "
            "this particular withdrawal was declined."
        ),
        "account_lock": (
            "I don't have access to your account details from here, so I can't confirm the "
            "current status of this particular account."
        ),
    }
    return specifics.get(intent, _ACCOUNT_LIMITATION)


def build_safe_fallback(intent: str, *, refusal_required: bool = False) -> Generation:
    """Last-resort reply used for ungrounded, failed or unsafe generations."""
    if intent == "trading_advice_request" or refusal_required:
        return Generation(
            reply_draft=_TRADING_REFUSAL,
            used_article_ids=(),
            generator="policy-refusal-fallback",
            notes=("trading_advice_refused",),
        )
    return Generation(
        reply_draft=_SAFE_FALLBACK,
        used_article_ids=(),
        generator="safe-fallback",
        notes=("no_grounded_answer",),
    )


class TemplateReplyGenerator:
    """Deterministic extract-and-rewrite generator.

    It does not invent facts: every bullet is derived from a retrieved article
    body and the source article is listed at the end of the draft.
    """

    name = TEMPLATE_GENERATOR_NAME

    def __init__(self, *, max_articles: int = 2) -> None:
        self._max_articles = max_articles

    def generate(self, ticket: Ticket, intent: str, retrieval: RetrievalResult) -> Generation:
        refusal_required = detect_trading_advice_request(ticket.message)
        if intent == "trading_advice_request" or refusal_required:
            policy_hit = _policy_hit(retrieval)
            blocks = [_TRADING_REFUSAL]
            used: list[Article] = []
            if policy_hit is not None:
                used.append(policy_hit.article)
                blocks.append(_sources_line(used))
            return Generation(
                reply_draft=format_reply(blocks),
                used_article_ids=tuple(article.article_id for article in used),
                generator=self.name,
                notes=("trading_advice_refused",),
            )

        if not retrieval.grounded or intent not in _INTENT_HEADINGS:
            return build_safe_fallback(intent, refusal_required=refusal_required)

        bullets: list[str] = []
        used_articles: list[Article] = []
        for hit in retrieval.hits[: self._max_articles]:
            if _is_policy_article(hit.article):
                continue
            sentences = _usable_sentences(hit.article)
            if not sentences:
                continue
            used_articles.append(hit.article)
            bullets.extend(sentences)
            if len(bullets) >= 4:
                break
        if not bullets:
            return build_safe_fallback(intent, refusal_required=refusal_required)

        blocks: list[str] = [
            f"Thanks for contacting support about {_INTENT_TOPICS.get(intent, 'your request')}.",
            _INTENT_HEADINGS[intent] + "\n" + "\n".join(f"- {bullet}" for bullet in bullets[:4]),
        ]
        from .safety import is_account_specific

        if is_account_specific(ticket.message):
            blocks.append(_account_limitation(intent))
        closing = _INTENT_CLOSINGS.get(intent)
        if closing:
            blocks.append(closing)
        blocks.append(_sources_line(used_articles))
        return Generation(
            reply_draft=format_reply(blocks),
            used_article_ids=tuple(article.article_id for article in used_articles),
            generator=self.name,
            notes=("extract_and_rewrite",),
        )


def build_template_generator() -> TemplateReplyGenerator:
    return TemplateReplyGenerator()
