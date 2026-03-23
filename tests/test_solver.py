"""Tests for Z3 constraint solver."""

import pytest
from av2graph.loader import load_graph
from av2graph.solver import ToolSolver


@pytest.fixture
def graph():
    return load_graph()


def test_maximize_coverage_sat(graph):
    """Basic max coverage should find a SAT solution."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    assert result["status"] == "sat"
    assert result["active_count"] > 0
    print(f"Max coverage: {result['active_count']}/{result['total_count']}")


def test_maximize_coverage_high(graph):
    """Max coverage should activate a significant portion of tools."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    # Expect at least 60% coverage without any context constraints
    ratio = result["active_count"] / result["total_count"]
    assert ratio > 0.6, f"Expected >60% coverage, got {ratio:.1%}"


def test_gate_propagation(graph):
    """If enable_tcq=0, allow_tcq must be 0."""
    solver = ToolSolver(graph, context={})
    result = solver.maximize_coverage()
    assignment = result["assignment"]

    # enable_tcq gates allow_tcq: if enable_tcq is False, allow_tcq must be False
    if not assignment.get("enable_tcq", False):
        assert not assignment.get("allow_tcq", False), \
            "allow_tcq should be off when enable_tcq is off"


def test_conflict_superblock(graph):
    """use_256x256 and use_128x128 cannot both be true."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    sb256 = a.get("use_256x256_superblock", False)
    sb128 = a.get("use_128x128_superblock", False)
    assert not (sb256 and sb128), "Superblock sizes are mutually exclusive"


def test_conflict_cdef_skip(graph):
    """cdef_on_skip_txfm_always_on and cdef_on_skip_txfm_disabled cannot both be true."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    always_on = a.get("cdef_on_skip_txfm_always_on", False)
    disabled = a.get("cdef_on_skip_txfm_disabled", False)
    assert not (always_on and disabled), "CDEF skip flags are mutually exclusive"


def test_force_fsc_idtx(graph):
    """enable_fsc=1 should force enable_idtx_intra=1."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("enable_fsc", False):
        assert a.get("enable_idtx_intra", False), \
            "enable_fsc=1 should force enable_idtx_intra=1"


def test_intra_context(graph):
    """In intra-only context, inter tools should be off."""
    solver = ToolSolver(graph, context={"FrameIsIntra": True})
    result = solver.maximize_coverage()
    a = result["assignment"]
    # Inter-only frame tools should be off
    assert not a.get("allow_bawp", False), "allow_bawp should be off in intra context"
    assert not a.get("use_optflow", False), "use_optflow should be off in intra context"


def test_find_prerequisites(graph):
    """Prerequisites of enable_uneven_4way should include enable_ext_partitions."""
    solver = ToolSolver(graph)
    prereqs = solver.find_prerequisites("enable_uneven_4way_partitions")
    assert "enable_ext_partitions" in prereqs


def test_find_prerequisites_tip(graph):
    """Prerequisites of enable_tip_hole_fill should include enable_tip."""
    solver = ToolSolver(graph)
    prereqs = solver.find_prerequisites("enable_tip_hole_fill")
    assert "enable_tip" in prereqs


def test_what_if_disable_tip(graph):
    """Disabling enable_tip should cascade to TIP-related tools."""
    solver = ToolSolver(graph)
    forced_off = solver.what_if_disable("enable_tip")
    assert "tip_frame_mode" in forced_off
    assert "allow_tip_hole_fill" in forced_off


def test_validate_valid_config(graph):
    """A config with everything off should be valid."""
    solver = ToolSolver(graph)
    assignment = {tid: False for tid, t in graph.tools.items()
                  if t.domain.type.value == "bool"}
    for tid, t in graph.tools.items():
        if t.domain.type.value in ("enum", "int_range"):
            assignment[tid] = 0
    is_valid, violations = solver.validate_config(assignment)
    assert is_valid, f"All-off config should be valid. Violations: {violations}"


# ============================================================
# New constraint tests from spec audit
# ============================================================

def test_conflict_force_integer_mv_warp(graph):
    """force_integer_mv=1 should prevent use_local_warp and use_extend_warp."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("force_integer_mv", False):
        assert not a.get("use_local_warp", False), \
            "force_integer_mv=1 should disable use_local_warp"
        assert not a.get("use_extend_warp", False), \
            "force_integer_mv=1 should disable use_extend_warp"


def test_conflict_bawp_motion_modes(graph):
    """use_bawp_block=1 should kill all warp motion modes."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("use_bawp_block", False):
        assert not a.get("use_local_warp", False)
        assert not a.get("use_extend_warp", False)
        assert not a.get("warp_mv", False)


def test_conflict_skip_mode_motion(graph):
    """skip_mode=1 should kill all motion modes and BAWP."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("skip_mode", False):
        assert not a.get("use_local_warp", False)
        assert not a.get("use_extend_warp", False)
        assert not a.get("warp_mv", False)
        assert not a.get("use_bawp_block", False)


def test_conflict_intrabc_dip(graph):
    """use_intrabc=1 should prevent use_dip."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("use_intrabc", False):
        assert not a.get("use_dip", False), \
            "use_intrabc=1 should prevent use_dip"


def test_conflict_equal_ac_dc_q(graph):
    """equal_ac_dc_q=1 should prevent y_dc_delta_q_enabled."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("equal_ac_dc_q", False):
        assert not a.get("y_dc_delta_q_enabled", False)
        assert not a.get("uv_dc_delta_q_enabled", False)
        assert not a.get("uv_ac_delta_q_enabled", False)


def test_conflict_allow_tcq_parity(graph):
    """allow_tcq=1 should force allow_parity_hiding=0."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("allow_tcq", False):
        assert not a.get("allow_parity_hiding", False), \
            "allow_tcq=1 should force allow_parity_hiding=0"


def test_conflict_screen_content_mvd_sign(graph):
    """allow_screen_content_tools=1 should prevent enable_mvd_sign_derive."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("allow_screen_content_tools", False):
        assert not a.get("enable_mvd_sign_derive", False), \
            "allow_screen_content_tools=1 should prevent mvd_sign_derive"


def test_conflict_optflow_amvd(graph):
    """use_optflow=1 should prevent use_amvd."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("use_optflow", False):
        assert not a.get("use_amvd", False)


def test_conflict_intrabc_bawp(graph):
    """use_intrabc=1 should prevent use_bawp_block."""
    solver = ToolSolver(graph)
    result = solver.maximize_coverage()
    a = result["assignment"]
    if a.get("use_intrabc", False):
        assert not a.get("use_bawp_block", False)


def test_scc_gating_chain(graph):
    """SCC gating: seq_force → allow_screen_content → force_integer_mv."""
    solver = ToolSolver(graph)
    prereqs = solver.find_prerequisites("force_integer_mv")
    assert "allow_screen_content_tools" in prereqs, \
        "force_integer_mv should require allow_screen_content_tools"
