"""YAML loader: parses tools.yaml and relationships.yaml into ToolGraph."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .model import (
    Condition,
    ConflictType,
    ContextRule,
    DomainType,
    Edge,
    EdgeCondition,
    EdgeType,
    FrameContext,
    Tool,
    ToolCategory,
    ToolDomain,
    ToolGraph,
    ToolLevel,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _parse_domain(raw: dict[str, Any] | None) -> ToolDomain:
    if raw is None:
        return ToolDomain()
    dtype = DomainType(raw.get("type", "bool"))
    return ToolDomain(
        type=dtype,
        values=raw.get("values"),
        min_val=raw.get("min_val"),
        max_val=raw.get("max_val"),
    )


def _parse_condition(raw: dict[str, Any] | None) -> EdgeCondition | None:
    if raw is None:
        return None
    all_conds = None
    any_conds = None
    if "also_requires_all" in raw:
        all_conds = [
            Condition(tool=c["tool"], op=c["op"], value=c["value"])
            for c in raw["also_requires_all"]
        ]
    if "also_requires_any" in raw:
        any_conds = [
            Condition(tool=c["tool"], op=c["op"], value=c["value"])
            for c in raw["also_requires_any"]
        ]
    if all_conds is None and any_conds is None:
        return None
    return EdgeCondition(also_requires_all=all_conds, also_requires_any=any_conds)


def load_tools(path: Path | None = None) -> list[Tool]:
    """Load tool definitions from YAML."""
    path = path or DATA_DIR / "tools.yaml"
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    tools = []
    for t in data["tools"]:
        tool = Tool(
            id=t["id"],
            name=t["name"],
            level=ToolLevel(t["level"]),
            category=ToolCategory(t["category"]),
            domain=_parse_domain(t.get("domain")),
            frame_context=FrameContext(t.get("frame_context", "all")),
            spec_section=t.get("spec_section", ""),
            description=t.get("description", ""),
        )
        tools.append(tool)
    return tools


def load_relationships(path: Path | None = None) -> tuple[list[Edge], list[ContextRule]]:
    """Load relationship definitions from YAML."""
    path = path or DATA_DIR / "relationships.yaml"
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    edges = []
    for r in data.get("relationships", []):
        edge = Edge(
            type=EdgeType(r["type"]),
            source=r["source"],
            target=r["target"],
            condition=_parse_condition(r.get("condition")),
            conflict_type=ConflictType(r["conflict_type"]) if r.get("conflict_type") else None,
            forced_value=r.get("forced_value"),
            notes=r.get("notes", ""),
        )
        edges.append(edge)

    context_rules = []
    for cr in data.get("context_rules", []):
        rule = ContextRule(
            context_variable=cr["context_variable"],
            context_value=cr["context_value"],
            kills_tools=cr.get("kills_tools", []),
            enables_tools=cr.get("enables_tools", []),
            notes=cr.get("notes", ""),
        )
        context_rules.append(rule)

    return edges, context_rules


def load_graph(
    tools_path: Path | None = None,
    relationships_path: Path | None = None,
) -> ToolGraph:
    """Load a complete ToolGraph from YAML files."""
    tools = load_tools(tools_path)
    edges, context_rules = load_relationships(relationships_path)

    graph = ToolGraph()
    for tool in tools:
        graph.add_tool(tool)
    for edge in edges:
        graph.add_edge(edge)
    for rule in context_rules:
        graph.add_context_rule(rule)

    return graph


def validate_graph(graph: ToolGraph) -> list[str]:
    """Validate graph integrity. Returns list of error messages (empty if valid)."""
    errors = []
    tool_ids = set(graph.tools.keys())

    for edge in graph.edges:
        if edge.source not in tool_ids:
            errors.append(f"Edge references unknown source tool: '{edge.source}' (target: '{edge.target}')")
        if edge.target not in tool_ids:
            errors.append(f"Edge references unknown target tool: '{edge.target}' (source: '{edge.source}')")
        if edge.condition:
            for cond_list in [edge.condition.also_requires_all, edge.condition.also_requires_any]:
                if cond_list:
                    for cond in cond_list:
                        if cond.tool not in tool_ids:
                            errors.append(f"Edge condition references unknown tool: '{cond.tool}'")

    for rule in graph.context_rules:
        for tid in rule.kills_tools:
            if tid not in tool_ids:
                errors.append(f"Context rule '{rule.context_variable}' kills unknown tool: '{tid}'")
        for tid in rule.enables_tools:
            if tid not in tool_ids:
                errors.append(f"Context rule '{rule.context_variable}' enables unknown tool: '{tid}'")

    return errors
