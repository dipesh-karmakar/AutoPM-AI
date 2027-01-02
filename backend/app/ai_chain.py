"""Compatibility exports for the shared AI package.

New workflows should import from ``app.ai``. This module keeps older internal
imports working while the migration is completed.
"""

from app.ai.models import (
    AutoPMChatModel,
    PassageRetriever,
    ProjectDocumentLoader,
    ProjectEmbeddings,
    ProjectTextSplitter,
    PROMPT,
    local_chat_model,
    run_chat,
    run_local_chat,
)
from app.ai.runtime import complete_text

__all__ = [
    "AutoPMChatModel", "PassageRetriever", "ProjectDocumentLoader", "ProjectEmbeddings",
    "ProjectTextSplitter", "PROMPT", "complete_text", "local_chat_model", "run_chat", "run_local_chat",
]
