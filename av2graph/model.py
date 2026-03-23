"""Core data model: Tool, Edge, ToolGraph."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class ToolLevel(str, Enum):
    SEQUENCE = "sequence"
    FRAME = "frame"
    BLOCK = "block"


class ToolCategory(str, Enum):
    PARTITION = "partition"
    SEGMENT = "segment"
    INTRA = "intra"
    INTER = "inter"
    SCC = "scc"
    TRANSFORM_QUANT = "transform_quant"
    FILTER = "filter"
    OTHER = "other"


class FrameContext(str, Enum):
    ALL = "all"
    INTRA_ONLY = "intra_only"
    INTER_ONLY = "inter_only"
    NON_LOSSLESS = "non_lossless"


class EdgeType(str, Enum):
    GATES = "gates"
    REQUIRES = "requires"
    CONFLICTS = "conflicts"
    FORCES = "forces"
    CONTEXT = "context"


class ConflictType(str, Enum):
    MUTEX = "mutex"
    FORCE_OFF = "force_off"
    CONDITIONAL_FORCE_OFF = "conditional_force_off"


class DomainType(str, Enum):
    BOOL = "bool"
    ENUM = "enum"
    INT_RANGE = "int_range"


@dataclass
class ToolDomain:
    type: DomainType = DomainType.BOOL
    values: list[int] | None = None       # for enum
    min_val: int | None = None            # for int_range
    max_val: int | None = None            # for int_range


@dataclass
class Condition:
    tool: str
    op: str      # "==", "!=", ">", "<", ">=", "<="
    value: int


@dataclass
class EdgeCondition:
    also_requires_all: list[Condition] | None = None
    also_requires_any: list[Condition] | None = None


@dataclass
class Tool:
    id: str
    name: str
    level: ToolLevel
    category: ToolCategory
    domain: ToolDomain = field(default_factory=ToolDomain)
    frame_context: FrameContext = FrameContext.ALL
    spec_section: str = ""
    description: str = ""


@dataclass
class Edge:
    type: EdgeType
    source: str
    target: str
    condition: EdgeCondition | None = None
    conflict_type: ConflictType | None = None
    forced_value: int | None = None
    notes: str = ""


@dataclass
class ContextRule:
    """A context variable (e.g., FrameIsIntra) that kills/enables sets of tools."""
    context_variable: str
    context_value: Any
    kills_tools: list[str] = field(default_factory=list)
    enables_tools: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class ToolGraph:
    """Central in-memory representation of all tools and their relationships."""
    tools: dict[str, Tool] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    context_rules: list[ContextRule] = field(default_factory=list)

    def add_tool(self, tool: Tool) -> None:
        self.tools[tool.id] = tool

    def add_edge(self, edge: Edge) -> None:
        self.edges.append(edge)

    def add_context_rule(self, rule: ContextRule) -> None:
        self.context_rules.append(rule)

    def get_tool(self, tool_id: str) -> Tool | None:
        return self.tools.get(tool_id)

    def get_edges_for(self, tool_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == tool_id or e.target == tool_id]

    def get_tools_by_level(self, level: ToolLevel) -> list[Tool]:
        return [t for t in self.tools.values() if t.level == level]

    def get_tools_by_category(self, category: ToolCategory) -> list[Tool]:
        return [t for t in self.tools.values() if t.category == category]
