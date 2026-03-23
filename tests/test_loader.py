"""Tests for YAML loader and graph validation."""

import pytest
from av2graph.loader import load_graph, load_tools, load_relationships, validate_graph
from av2graph.model import ToolLevel, ToolCategory


def test_load_tools():
    tools = load_tools()
    assert len(tools) > 100, f"Expected 100+ tools, got {len(tools)}"
    ids = [t.id for t in tools]
    assert len(ids) == len(set(ids)), "Duplicate tool IDs found"


def test_load_relationships():
    edges, context_rules = load_relationships()
    assert len(edges) > 50, f"Expected 50+ edges, got {len(edges)}"
    assert len(context_rules) > 0, "Expected context rules"


def test_load_full_graph():
    graph = load_graph()
    assert len(graph.tools) > 100
    assert len(graph.edges) > 50
    assert len(graph.context_rules) > 0


def test_validate_graph_no_errors():
    graph = load_graph()
    errors = validate_graph(graph)
    assert errors == [], f"Validation errors: {errors}"


def test_tool_levels():
    graph = load_graph()
    seq_tools = graph.get_tools_by_level(ToolLevel.SEQUENCE)
    frame_tools = graph.get_tools_by_level(ToolLevel.FRAME)
    block_tools = graph.get_tools_by_level(ToolLevel.BLOCK)
    assert len(seq_tools) > 60, f"Expected 60+ seq tools, got {len(seq_tools)}"
    assert len(frame_tools) > 20, f"Expected 20+ frame tools, got {len(frame_tools)}"
    assert len(block_tools) > 10, f"Expected 10+ block tools, got {len(block_tools)}"


def test_tool_categories():
    graph = load_graph()
    inter_tools = graph.get_tools_by_category(ToolCategory.INTER)
    assert len(inter_tools) > 20, f"Expected 20+ inter tools, got {len(inter_tools)}"
    intra_tools = graph.get_tools_by_category(ToolCategory.INTRA)
    assert len(intra_tools) > 4, f"Expected 4+ intra tools, got {len(intra_tools)}"
    filter_tools = graph.get_tools_by_category(ToolCategory.FILTER)
    assert len(filter_tools) > 5, f"Expected 5+ filter tools, got {len(filter_tools)}"


def test_known_tools_exist():
    graph = load_graph()
    expected = [
        "enable_tcq", "enable_tip", "enable_bawp", "enable_cdef",
        "enable_restoration", "enable_sdp", "enable_fsc",
        "allow_tcq", "allow_bawp", "use_bawp_block", "use_optflow",
        "single_picture_header_flag",
    ]
    for tool_id in expected:
        assert tool_id in graph.tools, f"Expected tool '{tool_id}' not found"
