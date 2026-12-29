"""Read the versioned research methods captured with a completed analysis."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class SkillRevision(BaseModel):
    """Only provenance from the saved report, without prompts or local paths."""

    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    version: str = Field(pattern=r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$")
    source: Literal["builtin", "local"]
    markets: list[Literal["cn", "hk", "us", "jp", "kr", "tw", "au"]] = Field(min_length=1, max_length=7)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def stored_skill_revisions(raw_result: Any) -> list[SkillRevision]:
    """Malformed legacy entries cannot invalidate the report or trigger a lookup."""
    rows = raw_result.get("skill_versions") if isinstance(raw_result, dict) else None
    if not isinstance(rows, list):
        return []
    revisions = []
    for row in rows[:12]:
        try:
            revisions.append(SkillRevision.model_validate(row))
        except ValidationError:
            continue
    return revisions
