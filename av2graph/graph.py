"""NetworkX graph wrapper with query methods."""

from __future__ import annotations

from typing import Optional

import networkx as nx

from .model import EdgeType, ToolCategory, ToolGraph, ToolLevel


def build_nx_graph(tool_graph: ToolGraph) -> nx.DiGraph:
    """Build a NetworkX DiGraph from ToolGraph."""
    G = nx.DiGraph()

    for tool in tool_graph.tools.values():
        G.add_node(
            tool.id,
            name=tool.name,
            level=tool.level.value,
            category=tool.category.value,
            frame_context=tool.frame_context.value,
        )

    for edge in tool_graph.edges:
        if edge.type == EdgeType.CONFLICTS:
            # Conflicts are bidirectional
            G.add_edge(edge.source, edge.target, type=edge.type.value,
                       conflict_type=edge.conflict_type.value if edge.conflict_type else None,
                       notes=edge.notes)
            G.add_edge(edge.target, edge.source, type=edge.type.value,
                       conflict_type=edge.conflict_type.value if edge.conflict_type else None,
                       notes=edge.notes)
        else:
            G.add_edge(edge.source, edge.target, type=edge.type.value,
                       forced_value=edge.forced_value, notes=edge.notes)

    return G


def get_ancestors(G: nx.DiGraph, tool_id: str, edge_types: set[str] | None = None) -> set[str]:
    """Get all tools that `tool_id` depends on (following gates/requires edges backward)."""
    if edge_types is None:
        edge_types = {"gates", "requires"}

    visited = set()
    stack = [tool_id]
    while stack:
        node = stack.pop()
        for pred in G.predecessors(node):
            edge_data = G.edges[pred, node]
            if edge_data.get("type") in edge_types and pred not in visited:
                visited.add(pred)
                stack.append(pred)
    return visited


def get_descendants(G: nx.DiGraph, tool_id: str, edge_types: set[str] | None = None) -> set[str]:
    """Get all tools gated/dependent on `tool_id`."""
    if edge_types is None:
        edge_types = {"gates", "requires"}

    visited = set()
    stack = [tool_id]
    while stack:
        node = stack.pop()
        for succ in G.successors(node):
            edge_data = G.edges[node, succ]
            if edge_data.get("type") in edge_types and succ not in visited:
                visited.add(succ)
                stack.append(succ)
    return visited


def get_conflicts(G: nx.DiGraph, tool_id: str) -> set[str]:
    """Get all tools that conflict with `tool_id`."""
    conflicts = set()
    for succ in G.successors(tool_id):
        edge_data = G.edges[tool_id, succ]
        if edge_data.get("type") == "conflicts":
            conflicts.add(succ)
    return conflicts


def get_subgraph(
    G: nx.DiGraph,
    category: Optional[str] = None,
    level: Optional[str] = None,
) -> nx.DiGraph:
    """Get a filtered subgraph by category and/or level."""
    nodes = []
    for node, data in G.nodes(data=True):
        if category and data.get("category") != category:
            continue
        if level and data.get("level") != level:
            continue
        nodes.append(node)
    return G.subgraph(nodes).copy()


def validate_dag(G: nx.DiGraph, edge_types: set[str] | None = None) -> bool:
    """Check that gates/requires edges form a DAG (no cycles)."""
    if edge_types is None:
        edge_types = {"gates", "requires"}

    filtered_edges = [
        (u, v) for u, v, d in G.edges(data=True) if d.get("type") in edge_types
    ]
    sub = nx.DiGraph(filtered_edges)
    return nx.is_directed_acyclic_graph(sub)


def get_stats(G: nx.DiGraph) -> dict:
    """Return basic graph statistics."""
    edge_types_count: dict[str, int] = {}
    for _, _, d in G.edges(data=True):
        etype = d.get("type", "unknown")
        edge_types_count[etype] = edge_types_count.get(etype, 0) + 1

    level_count: dict[str, int] = {}
    category_count: dict[str, int] = {}
    for _, d in G.nodes(data=True):
        lvl = d.get("level", "unknown")
        cat = d.get("category", "unknown")
        level_count[lvl] = level_count.get(lvl, 0) + 1
        category_count[cat] = category_count.get(cat, 0) + 1

    return {
        "num_nodes": G.number_of_nodes(),
        "num_edges": G.number_of_edges(),
        "edge_types": edge_types_count,
        "levels": level_count,
        "categories": category_count,
        "is_dag": validate_dag(G),
    }
