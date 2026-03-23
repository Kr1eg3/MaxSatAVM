"""Tests for stream-level optimization."""

import pytest
from av2graph.loader import load_graph
from av2graph.stream import StreamSolver, FrameType


@pytest.fixture
def graph():
    return load_graph()


def test_stream_max_coverage(graph):
    """Stream with KEY + INTER frames should cover more than single frame."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage(
        frame_types=[FrameType.KEY_FRAME, FrameType.INTER_FRAME]
    )
    assert result.active_count > 0
    print(f"Stream coverage: {result.active_count}/{result.total_count}")
    # Stream should cover a majority of tools
    ratio = result.active_count / result.total_count
    assert ratio > 0.6, f"Expected >60% stream coverage, got {ratio:.1%}"


def test_stream_has_both_frame_types(graph):
    """Stream config should include configs for both frame types."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage(
        frame_types=[FrameType.KEY_FRAME, FrameType.INTER_FRAME]
    )
    assert len(result.frame_configs) == 2
    types = {fc.frame_type for fc in result.frame_configs}
    assert FrameType.KEY_FRAME in types
    assert FrameType.INTER_FRAME in types


def test_stream_seq_tools_present(graph):
    """Sequence-level tools should be present in seq_tools."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage()
    assert len(result.seq_tools) > 60, f"Expected 60+ seq tools, got {len(result.seq_tools)}"


def test_stream_intra_tools_in_key_frame(graph):
    """Key frame should have intra tools active."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage()
    key_config = next(fc for fc in result.frame_configs if fc.frame_type == FrameType.KEY_FRAME)
    # In key frame, inter tools should be off (FrameIsIntra context)
    assert not key_config.tool_assignment.get("allow_bawp", False)


def test_stream_inter_tools_in_inter_frame(graph):
    """Inter frame should have inter tools potentially active."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage()
    inter_config = next(fc for fc in result.frame_configs if fc.frame_type == FrameType.INTER_FRAME)
    # In inter frame, intra-only tools should be off (FrameIsInter context)
    assert not inter_config.tool_assignment.get("use_intrabc", False)


def test_stream_monochrome(graph):
    """Monochrome stream should have chroma tools off."""
    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage(
        extra_context={"Monochrome": True}
    )
    # Chroma tools should be disabled
    assert not result.seq_tools.get("enable_cfl_intra", False)
    assert not result.seq_tools.get("enable_cctx", False)
    assert not result.seq_tools.get("enable_sdp", False)


def test_stream_coverage_higher_than_single_frame(graph):
    """Stream with 2 frame types should cover more than intra-only."""
    solver = StreamSolver(graph)

    # Single intra frame
    intra_result = solver.maximize_stream_coverage(
        frame_types=[FrameType.KEY_FRAME]
    )

    # Full stream
    full_result = solver.maximize_stream_coverage(
        frame_types=[FrameType.KEY_FRAME, FrameType.INTER_FRAME]
    )

    assert full_result.active_count >= intra_result.active_count, \
        f"Stream ({full_result.active_count}) should cover >= intra-only ({intra_result.active_count})"
