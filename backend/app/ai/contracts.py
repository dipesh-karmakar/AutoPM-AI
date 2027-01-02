"""Common metadata and execution configuration for AI workflows."""

from dataclasses import dataclass
from uuid import uuid4

from app.ai.prompts import prompt_manifest


@dataclass(frozen=True)
class WorkflowContext:
    """Non-secret context shared by graph entry points and checkpoint metadata."""

    name: str
    model: str | None = None
    project_id: str | None = None
    user_id: str | None = None
    operation_id: str | None = None
    prompt_keys: tuple[str, ...] = ()

    def runnable_config(self, recursion_limit: int | None = None) -> dict:
        metadata = {
            "autopm.workflow": self.name,
            "autopm.model": self.model,
            "autopm.project_id": self.project_id,
            "autopm.user_id": self.user_id,
            "autopm.operation_id": self.operation_id,
            "autopm.prompt_versions": prompt_manifest(self.prompt_keys),
        }
        config = {"metadata": {key: value for key, value in metadata.items() if value is not None}}
        config["configurable"] = {"thread_id": self.operation_id or str(uuid4())}
        if recursion_limit is not None:
            config["recursion_limit"] = recursion_limit
        return config
