"""Tests for NetworkX graph construction and queries."""

import pytest
from av2graph.loader import load_graph
from av2graph.graph import (
    build_nx_graph,
    get_ancestors,
    get_descendants,
    get_conflicts,
    get_subgraph,
    validate_dag,
    get_stats,
)


@pytest.fixture
def graph():
    tool_graph = load_graph()
    return build_nx_graph(tool_graph)


def test_graph_node_count(graph):
    assert graph.number_of_nodes() > 100


def test_graph_edge_count(graph):
    assert graph.number_of_edges() > 50


def test_dag_validity(graph):
    assert validate_dag(graph), "Gates/requires edges should form a DAG"


def test_ancestors_uneven_4way(graph):
    """enable_uneven_4way_partitions requires enable_ext_partitions."""
    ancestors = get_ancestors(graph, "enable_uneven_4way_partitions")
    assert "enable_ext_partitions" in ancestors


def test_descendants_enable_tip(graph):
    """enable_tip gates multiple TIP-related tools."""
    desc = get_descendants(graph, "enable_tip")
    assert "tip_frame_mode" in desc
    assert "allow_tip_hole_fill" in desc


def test_descendants_enable_tcq(graph):
    desc = get_descendants(graph, "enable_tcq")
    assert "allow_tcq" in desc
    assert "choose_tcq_per_frame" in desc


def test_conflicts_superblock(graph):
    conflicts = get_conflicts(graph, "use_256x256_superblock")
    assert "use_128x128_superblock" in conflicts


def test_conflicts_bidirectional(graph):
    c1 = get_conflicts(graph, "use_256x256_superblock")
    c2 = get_conflicts(graph, "use_128x128_superblock")
    assert "use_128x128_superblock" in c1
    assert "use_256x256_superblock" in c2


def test_subgraph_by_category(graph):
    inter_sub = get_subgraph(graph, category="inter")
    for _, data in inter_sub.nodes(data=True):
        assert data["category"] == "inter"


def test_subgraph_by_level(graph):
    seq_sub = get_subgraph(graph, level="sequence")
    for _, data in seq_sub.nodes(data=True):
        assert data["level"] == "sequence"


def test_stats(graph):
    stats = get_stats(graph)
    assert stats["num_nodes"] > 100
    assert stats["is_dag"] is True
    assert "gates" in stats["edge_types"]
