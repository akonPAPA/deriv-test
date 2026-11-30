"""Configuration and constants for the support pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PipelineConfig:
    """Tunables for deterministic retrieval, confidence and escalation."""

    top_k: int = 3
    # Normalized BM25 score required before a reply may claim to be grounded.
    min_grounding_score: float = 0.32
    # Additional hits must score at least this fraction of the top hit.
    relative_score_cutoff: float = 0.45
    # Below this final confidence the ticket is escalated.
    low_confidence_threshold: float = 0.50
    # A runner-up intent this close to the winner counts as conflicting.
    intent_conflict_ratio: float = 0.55
    max_reply_chars: int = 4000
    max_message_chars: int = 8000


@dataclass(frozen=True)
class LLMConfig:
    """OpenAI-compatible generation boundary. Optional at runtime."""

    base_url: str
    api_key: str
    model: str
    timeout_seconds: float = 30.0

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            base_url=os.environ.get("LLM_BASE_URL", "").strip(),
            api_key=os.environ.get("LLM_API_KEY", "").strip(),
            model=os.environ.get("LLM_MODEL", "").strip(),
            timeout_seconds=float(os.environ.get("LLM_TIMEOUT_SECONDS", "30") or "30"),
        )


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TICKETS_PATH = PROJECT_ROOT / "tickets.json"
DEFAULT_KB_PATH = PROJECT_ROOT / "kb_articles.json"
DEFAULT_RESULTS_PATH = PROJECT_ROOT / "results.json"
DEFAULT_DEBUG_PATH = PROJECT_ROOT / "debug_report.json"

PIPELINE_STAGES: tuple[str, ...] = (
    "LOAD_DATA",
    "INDEX_KB",
    "CLASSIFY_INTENT",
    "RETRIEVE_CONTEXT",
    "GENERATE_REPLY",
    "VALIDATE_OUTPUT",
    "WRITE_RESULTS",
)
