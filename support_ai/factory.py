"""Composition root for swap-friendly components."""

from __future__ import annotations

from .classify import IntentClassifier, build_intent_classifier
from .config import LLMConfig, PipelineConfig
from .generation import ReplyGenerator, TemplateReplyGenerator, build_template_generator
from .llm import build_llm_generator
from .pipeline import SupportPipeline
from .retrieval import Retriever, build_retriever


def build_pipeline(
    generator_kind: str = "auto",
    *,
    config: PipelineConfig | None = None,
    llm_config: LLMConfig | None = None,
    classifier: IntentClassifier | None = None,
    retriever: Retriever | None = None,
) -> tuple[SupportPipeline, str | None]:
    """Assemble a pipeline; returns ``(pipeline, selection_note)``.

    ``auto`` uses the hosted LLM only when all LLM settings are present and
    silently stays offline otherwise. ``llm`` requested without settings falls
    back offline with an explanatory note (never a crash).
    """
    cfg = config or PipelineConfig()
    resolved_classifier = classifier or build_intent_classifier(
        "rules", conflict_ratio=cfg.intent_conflict_ratio
    )
    resolved_retriever = retriever or build_retriever("bm25", config=cfg)
    template = build_template_generator()

    permissive_kind = generator_kind.strip().lower()
    if permissive_kind not in {"auto", "template", "llm"}:
        raise ValueError(f"unknown generator {generator_kind!r}; choose auto, template or llm")

    resolved_llm_config = llm_config or LLMConfig.from_env()
    primary: ReplyGenerator = template
    note: str | None = None
    if permissive_kind == "template":
        primary = template
    elif permissive_kind == "llm":
        if resolved_llm_config.enabled:
            primary = build_llm_generator(resolved_llm_config)
        else:
            note = (
                "LLM generator requested but LLM_BASE_URL/LLM_API_KEY/LLM_MODEL are incomplete; "
                "using the offline template generator"
            )
    elif resolved_llm_config.enabled:
        primary = build_llm_generator(resolved_llm_config)
        note = f"auto-selected hosted generator {primary.name}"

    pipeline = SupportPipeline(
        classifier=resolved_classifier,
        retriever=resolved_retriever,
        generator=primary,
        fallback_generator=template,
        config=cfg,
    )
    return pipeline, note


def build_offline_pipeline(
    *,
    config: PipelineConfig | None = None,
    classifier: IntentClassifier | None = None,
    retriever: Retriever | None = None,
) -> SupportPipeline:
    """Explicit offline constructor used by validation and tests."""
    generator: TemplateReplyGenerator = build_template_generator()
    cfg = config or PipelineConfig()
    return SupportPipeline(
        classifier=classifier or build_intent_classifier(
            "rules", conflict_ratio=cfg.intent_conflict_ratio
        ),
        retriever=retriever or build_retriever("bm25", config=cfg),
        generator=generator,
        fallback_generator=generator,
        config=cfg,
    )
