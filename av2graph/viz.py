"""Visualization module: render tool graphs using Graphviz."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Optional

import graphviz

from .model import (
    EdgeType,
    ToolCategory,
    ToolGraph,
    ToolLevel,
)


def _safe_render(dot: graphviz.Digraph, output_path: str, cleanup: bool = True) -> str:
    """Render graph, falling back to saving .dot file if Graphviz binary is missing."""
    output_dir = Path(output_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    if shutil.which("dot"):
        return dot.render(output_path, cleanup=cleanup)
    else:
        dot_path = f"{output_path}.dot"
        with open(dot_path, "w", encoding="utf-8") as f:
            f.write(dot.source)
        return dot_path

# Category → color mapping
CATEGORY_COLORS = {
    "partition": "#4A90D9",      # blue
    "segment": "#7B68EE",        # medium slate blue
    "intra": "#2ECC71",          # green
    "inter": "#E67E22",          # orange
    "scc": "#9B59B6",            # purple
    "transform_quant": "#E74C3C", # red
    "filter": "#1ABC9C",         # teal
    "other": "#95A5A6",          # gray
}

# Level → shape mapping
LEVEL_SHAPES = {
    "sequence": "box",
    "frame": "ellipse",
    "block": "diamond",
}

# Edge type → style mapping
EDGE_STYLES = {
    EdgeType.GATES: {"color": "#333333", "style": "solid", "arrowhead": "normal"},
    EdgeType.REQUIRES: {"color": "#3498DB", "style": "dashed", "arrowhead": "normal"},
    EdgeType.CONFLICTS: {"color": "#E74C3C", "style": "dotted", "arrowhead": "none", "dir": "both"},
    EdgeType.FORCES: {"color": "#27AE60", "style": "bold", "arrowhead": "normal", "penwidth": "2.0"},
    EdgeType.CONTEXT: {"color": "#95A5A6", "style": "dashed", "arrowhead": "normal"},
}


def render_full_graph(
    tool_graph: ToolGraph,
    solution: dict[str, Any] | None = None,
    output_path: str = "output/full_graph",
    fmt: str = "svg",
    title: str = "AV2 Codec Tool Dependency Graph",
) -> str:
    """Render the complete tool graph.

    Args:
        tool_graph: The ToolGraph to render.
        solution: Optional dict of tool_id -> value (active tools highlighted).
        output_path: Output file path (without extension).
        fmt: Output format (svg, png, pdf).
        title: Graph title.

    Returns:
        Path to the rendered file.
    """
    dot = graphviz.Digraph(
        name="AV2_Tools",
        comment=title,
        format=fmt,
        graph_attr={
            "rankdir": "TB",
            "label": title,
            "labelloc": "t",
            "fontsize": "20",
            "fontname": "Helvetica",
            "nodesep": "0.4",
            "ranksep": "0.8",
            "splines": "ortho",
        },
        node_attr={
            "fontname": "Helvetica",
            "fontsize": "9",
        },
        edge_attr={
            "fontname": "Helvetica",
            "fontsize": "8",
        },
    )

    # Create subgraphs for each level (rank alignment)
    with dot.subgraph(name="cluster_seq") as seq:
        seq.attr(label="Sequence Level", style="dashed", color="#CCCCCC")
        for tool in tool_graph.tools.values():
            if tool.level == ToolLevel.SEQUENCE:
                _add_node(seq, tool, solution)

    with dot.subgraph(name="cluster_frame") as frame:
        frame.attr(label="Frame Level", style="dashed", color="#CCCCCC")
        for tool in tool_graph.tools.values():
            if tool.level == ToolLevel.FRAME:
                _add_node(frame, tool, solution)

    with dot.subgraph(name="cluster_block") as block:
        block.attr(label="Block Level", style="dashed", color="#CCCCCC")
        for tool in tool_graph.tools.values():
            if tool.level == ToolLevel.BLOCK:
                _add_node(block, tool, solution)

    # Add edges
    _add_edges(dot, tool_graph)

    # Render
    return _safe_render(dot, output_path)


def render_category_graph(
    tool_graph: ToolGraph,
    category: str,
    solution: dict[str, Any] | None = None,
    output_path: str | None = None,
    fmt: str = "svg",
) -> str:
    """Render a subgraph for a specific category with its dependencies."""
    if output_path is None:
        output_path = f"output/{category}_graph"

    # Collect tools in this category + their direct dependencies
    cat_tools = {t.id for t in tool_graph.tools.values() if t.category.value == category}
    related_tools = set(cat_tools)
    for edge in tool_graph.edges:
        if edge.source in cat_tools or edge.target in cat_tools:
            related_tools.add(edge.source)
            related_tools.add(edge.target)

    title = f"AV2 Tools: {category.replace('_', ' ').title()}"
    dot = graphviz.Digraph(
        name=f"AV2_{category}",
        comment=title,
        format=fmt,
        graph_attr={
            "rankdir": "TB",
            "label": title,
            "labelloc": "t",
            "fontsize": "16",
            "fontname": "Helvetica",
            "nodesep": "0.5",
            "ranksep": "0.7",
        },
        node_attr={"fontname": "Helvetica", "fontsize": "10"},
        edge_attr={"fontname": "Helvetica", "fontsize": "8"},
    )

    for tool_id in related_tools:
        tool = tool_graph.tools[tool_id]
        _add_node(dot, tool, solution, highlight_category=category)

    # Add only relevant edges
    for edge in tool_graph.edges:
        if edge.source in related_tools and edge.target in related_tools:
            _add_edge(dot, edge)

    return _safe_render(dot, output_path)


def render_feature_tree(
    tool_graph: ToolGraph,
    root_tool_id: str,
    solution: dict[str, Any] | None = None,
    output_path: str | None = None,
    fmt: str = "svg",
) -> str:
    """Render the dependency tree rooted at a specific tool (ancestors + descendants)."""
    if output_path is None:
        output_path = f"output/tree_{root_tool_id}"

    # Collect ancestors and descendants
    related = {root_tool_id}
    # Ancestors (backward through gates/requires)
    stack = [root_tool_id]
    while stack:
        node = stack.pop()
        for edge in tool_graph.edges:
            if edge.target == node and edge.type in (EdgeType.GATES, EdgeType.REQUIRES):
                if edge.source not in related:
                    related.add(edge.source)
                    stack.append(edge.source)
    # Descendants (forward through gates)
    stack = [root_tool_id]
    while stack:
        node = stack.pop()
        for edge in tool_graph.edges:
            if edge.source == node and edge.type == EdgeType.GATES:
                if edge.target not in related:
                    related.add(edge.target)
                    stack.append(edge.target)

    root_name = tool_graph.tools[root_tool_id].name
    title = f"Feature Tree: {root_name}"
    dot = graphviz.Digraph(
        name=f"tree_{root_tool_id}",
        comment=title,
        format=fmt,
        graph_attr={
            "rankdir": "TB",
            "label": title,
            "labelloc": "t",
            "fontsize": "16",
            "fontname": "Helvetica",
            "nodesep": "0.5",
            "ranksep": "0.7",
        },
        node_attr={"fontname": "Helvetica", "fontsize": "10"},
        edge_attr={"fontname": "Helvetica", "fontsize": "8"},
    )

    for tool_id in related:
        tool = tool_graph.tools[tool_id]
        is_root = tool_id == root_tool_id
        _add_node(dot, tool, solution, is_root=is_root)

    for edge in tool_graph.edges:
        if edge.source in related and edge.target in related:
            _add_edge(dot, edge)

    return _safe_render(dot, output_path)


def render_conflicts_graph(
    tool_graph: ToolGraph,
    solution: dict[str, Any] | None = None,
    output_path: str = "output/conflicts_graph",
    fmt: str = "svg",
) -> str:
    """Render only conflict edges and their participating tools."""
    conflict_tools = set()
    for edge in tool_graph.edges:
        if edge.type == EdgeType.CONFLICTS:
            conflict_tools.add(edge.source)
            conflict_tools.add(edge.target)

    title = "AV2 Tool Conflicts"
    dot = graphviz.Digraph(
        name="AV2_Conflicts",
        comment=title,
        format=fmt,
        graph_attr={
            "rankdir": "LR",
            "label": title,
            "labelloc": "t",
            "fontsize": "16",
            "fontname": "Helvetica",
            "nodesep": "0.8",
        },
        node_attr={"fontname": "Helvetica", "fontsize": "10"},
        edge_attr={"fontname": "Helvetica", "fontsize": "8"},
    )

    for tool_id in conflict_tools:
        tool = tool_graph.tools[tool_id]
        _add_node(dot, tool, solution)

    seen_pairs = set()
    for edge in tool_graph.edges:
        if edge.type == EdgeType.CONFLICTS:
            pair = tuple(sorted([edge.source, edge.target]))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                _add_edge(dot, edge)

    return _safe_render(dot, output_path)


def _add_node(
    dot: graphviz.Digraph,
    tool: Any,
    solution: dict[str, Any] | None = None,
    highlight_category: str | None = None,
    is_root: bool = False,
) -> None:
    """Add a tool node to the graph."""
    color = CATEGORY_COLORS.get(tool.category.value, "#95A5A6")
    shape = LEVEL_SHAPES.get(tool.level.value, "box")

    # Determine if active in solution
    is_active = False
    if solution:
        val = solution.get(tool.id)
        if val is not None:
            is_active = (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0)

    # Style based on state
    if is_active:
        fillcolor = color
        fontcolor = "white"
        style = "filled,bold"
    elif solution is not None:
        fillcolor = "#F5F5F5"
        fontcolor = "#AAAAAA"
        style = "filled"
    else:
        fillcolor = f"{color}30"  # transparent
        fontcolor = "#333333"
        style = "filled"

    if is_root:
        style = "filled,bold"
        fillcolor = "#FFD700"
        fontcolor = "#333333"

    # Dim tools outside the highlighted category
    if highlight_category and tool.category.value != highlight_category and not is_active:
        fillcolor = "#F0F0F0"
        fontcolor = "#BBBBBB"

    label = f"{tool.id}\\n{tool.name}"
    dot.node(
        tool.id,
        label=label,
        shape=shape,
        fillcolor=fillcolor,
        fontcolor=fontcolor,
        style=style,
        color=color,
        penwidth="2.0" if is_active or is_root else "1.0",
    )


def _add_edge(dot: graphviz.Digraph, edge: Any) -> None:
    """Add an edge to the graph."""
    style_map = EDGE_STYLES.get(edge.type, {})
    attrs = {
        "color": style_map.get("color", "#333333"),
        "style": style_map.get("style", "solid"),
        "arrowhead": style_map.get("arrowhead", "normal"),
        "penwidth": style_map.get("penwidth", "1.0"),
    }
    if "dir" in style_map:
        attrs["dir"] = style_map["dir"]

    # Add label for forces edges
    if edge.type == EdgeType.FORCES and edge.forced_value is not None:
        attrs["label"] = f" ={edge.forced_value}"

    dot.edge(edge.source, edge.target, **attrs)


def _add_edges(dot: graphviz.Digraph, tool_graph: ToolGraph) -> None:
    """Add all edges to the graph, deduplicating conflict pairs."""
    seen_conflict_pairs = set()
    for edge in tool_graph.edges:
        if edge.type == EdgeType.CONFLICTS:
            pair = tuple(sorted([edge.source, edge.target]))
            if pair in seen_conflict_pairs:
                continue
            seen_conflict_pairs.add(pair)
        _add_edge(dot, edge)
