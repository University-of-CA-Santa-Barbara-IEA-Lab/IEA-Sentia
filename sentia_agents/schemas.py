from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

_SANDBOX_WORKSPACE_PREFIX = "/workspace/"


class TableCandidate(BaseModel):
    table_id: str
    path: str
    readme_path: str = ""
    semantic_description: str = ""
    columns: list[str] = Field(default_factory=list)
    score: float = 0.0
    reason: str = ""

    @field_validator("path", "readme_path", mode="before")
    @classmethod
    def strip_workspace_prefix(cls, v: str) -> str:
        if isinstance(v, str) and v.startswith(_SANDBOX_WORKSPACE_PREFIX):
            return v[len(_SANDBOX_WORKSPACE_PREFIX):]
        return v


class SandboxArtifact(BaseModel):
    artifact_id: str
    artifact_type: Literal["table", "plotly_json", "markdown", "json"]
    path: str
    description: str = ""

    @field_validator("path", mode="before")
    @classmethod
    def strip_workspace_prefix(cls, v: str) -> str:
        if isinstance(v, str) and v.startswith(_SANDBOX_WORKSPACE_PREFIX):
            return v[len(_SANDBOX_WORKSPACE_PREFIX):]
        return v


class NonVisualizationArtifact(BaseModel):
    artifact_id: str
    artifact_type: Literal["table", "markdown", "json"]
    path: str
    description: str = ""


class AnalyticsResult(BaseModel):
    answer: str
    selected_tables: list[TableCandidate] = Field(default_factory=list)
    plot_ready_tables: list[str] = Field(default_factory=list)
    artifacts: list[NonVisualizationArtifact] = Field(default_factory=list)
    code: str = ""
    diagnostics: list[str] = Field(default_factory=list)


class VisualizationResult(BaseModel):
    plots: list[SandboxArtifact] = Field(default_factory=list)
    summary: str = ""
    diagnostics: list[str] = Field(default_factory=list)


class ManagerResult(BaseModel):
    answer: str
    tables: list[TableCandidate] = Field(default_factory=list)
    artifacts: list[SandboxArtifact] = Field(default_factory=list)
    session_id: str = ""
    diagnostics: list[str] = Field(default_factory=list)
