"""Stream-level optimization: maximize coverage across multiple frame types."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import z3

from .model import DomainType, EdgeType, ConflictType, ToolGraph, ToolLevel


class FrameType(str, Enum):
    KEY_FRAME = "KEY_FRAME"
    INTER_FRAME = "INTER_FRAME"
    INTRA_ONLY_FRAME = "INTRA_ONLY_FRAME"
    SWITCH_FRAME = "SWITCH_FRAME"


@dataclass
class FrameConfig:
    frame_type: FrameType
    tool_assignment: dict[str, Any] = field(default_factory=dict)


@dataclass
class StreamConfig:
    seq_tools: dict[str, Any] = field(default_factory=dict)
    frame_configs: list[FrameConfig] = field(default_factory=list)
    active_count: int = 0
    total_count: int = 0


# Map frame types to the context they imply
FRAME_TYPE_CONTEXTS = {
    FrameType.KEY_FRAME: {"FrameIsIntra": True, "FrameIsInter": False},
    FrameType.INTER_FRAME: {"FrameIsIntra": False, "FrameIsInter": True},
    FrameType.INTRA_ONLY_FRAME: {"FrameIsIntra": True, "FrameIsInter": False},
    FrameType.SWITCH_FRAME: {"FrameIsIntra": False, "FrameIsInter": True},
}


class StreamSolver:
    """Optimizes tool coverage across a video stream with multiple frame types."""

    def __init__(self, graph: ToolGraph):
        self.graph = graph

    def _create_vars(self, prefix: str) -> dict[str, z3.ExprRef]:
        """Create a set of Z3 variables with a given prefix."""
        variables = {}
        for tool in self.graph.tools.values():
            name = f"{prefix}_{tool.id}"
            if tool.domain.type == DomainType.BOOL:
                variables[tool.id] = z3.Bool(name)
            elif tool.domain.type == DomainType.ENUM:
                variables[tool.id] = z3.Int(name)
            elif tool.domain.type == DomainType.INT_RANGE:
                variables[tool.id] = z3.Int(name)
        return variables

    def _is_active(self, tool_id: str, variables: dict[str, z3.ExprRef]) -> z3.ExprRef:
        tool = self.graph.tools[tool_id]
        v = variables[tool_id]
        if tool.domain.type == DomainType.BOOL:
            return v
        else:
            return v > 0

    def _add_domain_constraints(self, opt: z3.Optimize, variables: dict[str, z3.ExprRef]) -> None:
        for tool in self.graph.tools.values():
            v = variables[tool.id]
            if tool.domain.type == DomainType.ENUM and tool.domain.values:
                opt.add(z3.Or([v == val for val in tool.domain.values]))
            elif tool.domain.type == DomainType.INT_RANGE:
                if tool.domain.min_val is not None:
                    opt.add(v >= tool.domain.min_val)
                if tool.domain.max_val is not None:
                    opt.add(v <= tool.domain.max_val)

    def _add_edge_constraints(self, opt: z3.Optimize, variables: dict[str, z3.ExprRef]) -> None:
        for edge in self.graph.edges:
            src = variables.get(edge.source)
            tgt = variables.get(edge.target)
            if src is None or tgt is None:
                continue

            src_active = self._is_active(edge.source, variables)
            tgt_active = self._is_active(edge.target, variables)

            if edge.type == EdgeType.GATES:
                opt.add(z3.Implies(tgt_active, src_active))

            elif edge.type == EdgeType.REQUIRES:
                base_constraint = z3.Implies(tgt_active, src_active)
                if edge.condition:
                    if edge.condition.also_requires_all:
                        tool = self.graph.tools.get(edge.condition.also_requires_all[0].tool)
                        extra = z3.And([
                            self._eval_cond(c.tool, c.op, c.value, variables)
                            for c in edge.condition.also_requires_all
                        ])
                        opt.add(z3.Implies(tgt_active, z3.And(src_active, extra)))
                    elif edge.condition.also_requires_any:
                        extra = z3.Or([
                            self._eval_cond(c.tool, c.op, c.value, variables)
                            for c in edge.condition.also_requires_any
                        ])
                        opt.add(z3.Implies(tgt_active, z3.And(src_active, extra)))
                    else:
                        opt.add(base_constraint)
                else:
                    opt.add(base_constraint)

            elif edge.type == EdgeType.CONFLICTS:
                if edge.conflict_type == ConflictType.FORCE_OFF:
                    opt.add(z3.Implies(src_active, z3.Not(tgt_active)))
                else:
                    opt.add(z3.Not(z3.And(tgt_active, src_active)))

            elif edge.type == EdgeType.FORCES:
                if edge.forced_value is not None:
                    tgt_tool = self.graph.tools[edge.target]
                    if edge.condition and edge.condition.also_requires_all:
                        extra_conds = z3.And([
                            self._eval_cond(c.tool, c.op, c.value, variables)
                            for c in edge.condition.also_requires_all
                        ])
                        trigger = z3.And(src_active, extra_conds)
                    else:
                        trigger = src_active

                    if tgt_tool.domain.type == DomainType.BOOL:
                        forced = tgt if edge.forced_value else z3.Not(tgt)
                        opt.add(z3.Implies(trigger, forced))
                    else:
                        opt.add(z3.Implies(trigger, tgt == edge.forced_value))

    def _eval_cond(self, tool_id: str, op: str, value: int,
                   variables: dict[str, z3.ExprRef]) -> z3.ExprRef:
        v = variables[tool_id]
        tool = self.graph.tools[tool_id]
        if tool.domain.type == DomainType.BOOL:
            v_int = z3.If(v, 1, 0)
        else:
            v_int = v

        ops = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b,
               ">": lambda a, b: a > b, "<": lambda a, b: a < b,
               ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
        return ops[op](v_int, value)

    def _add_context_constraints(self, opt: z3.Optimize, variables: dict[str, z3.ExprRef],
                                  context: dict[str, Any]) -> None:
        for rule in self.graph.context_rules:
            ctx_val = context.get(rule.context_variable)
            if ctx_val is None:
                continue

            if rule.context_variable in variables:
                ctx_tool = self.graph.tools[rule.context_variable]
                if ctx_val:
                    if ctx_tool.domain.type == DomainType.BOOL:
                        opt.add(variables[rule.context_variable])
                    else:
                        opt.add(variables[rule.context_variable] > 0)
                else:
                    if ctx_tool.domain.type == DomainType.BOOL:
                        opt.add(z3.Not(variables[rule.context_variable]))
                    else:
                        opt.add(variables[rule.context_variable] == 0)

            if ctx_val == rule.context_value:
                for tool_id in rule.kills_tools:
                    if tool_id in variables:
                        tool = self.graph.tools[tool_id]
                        if tool.domain.type == DomainType.BOOL:
                            opt.add(z3.Not(variables[tool_id]))
                        else:
                            opt.add(variables[tool_id] == 0)

    def _link_seq_to_frame(self, opt: z3.Optimize,
                            seq_vars: dict[str, z3.ExprRef],
                            frame_vars: dict[str, z3.ExprRef]) -> None:
        """Sequence-level vars must be shared across frames: frame seq-level == global seq-level."""
        for tool in self.graph.tools.values():
            if tool.level == ToolLevel.SEQUENCE:
                opt.add(frame_vars[tool.id] == seq_vars[tool.id])

    def maximize_stream_coverage(
        self,
        frame_types: list[FrameType] | None = None,
        extra_context: dict[str, Any] | None = None,
    ) -> StreamConfig:
        """Maximize tool coverage across a video stream.

        Args:
            frame_types: List of frame types in the stream. Defaults to [KEY_FRAME, INTER_FRAME].
            extra_context: Additional context variables (e.g., Monochrome, CodedLossless).

        Returns:
            StreamConfig with the optimal assignment.
        """
        if frame_types is None:
            frame_types = [FrameType.KEY_FRAME, FrameType.INTER_FRAME]

        extra_context = extra_context or {}
        opt = z3.Optimize()

        # Create shared sequence-level variables
        seq_vars = self._create_vars("seq")
        self._add_domain_constraints(opt, seq_vars)

        # Create per-frame-type variables
        frame_var_sets: dict[FrameType, dict[str, z3.ExprRef]] = {}
        for ft in frame_types:
            prefix = f"frame_{ft.value}"
            fvars = self._create_vars(prefix)
            frame_var_sets[ft] = fvars

            self._add_domain_constraints(opt, fvars)
            self._add_edge_constraints(opt, fvars)

            # Link sequence-level variables
            self._link_seq_to_frame(opt, seq_vars, fvars)

            # Apply frame-type context
            context = {**FRAME_TYPE_CONTEXTS.get(ft, {}), **extra_context}
            # Ensure single_picture_header is off for multi-frame streams
            if len(frame_types) > 1:
                context["single_picture_header_flag"] = False
            self._add_context_constraints(opt, fvars, context)

        # Objective: maximize union coverage
        # A tool is "covered" if active in at least one frame type
        covered_exprs = []
        for tool_id in self.graph.tools:
            per_frame_active = [
                self._is_active(tool_id, frame_var_sets[ft])
                for ft in frame_types
            ]
            is_covered = z3.Or(per_frame_active) if len(per_frame_active) > 1 else per_frame_active[0]
            covered_exprs.append(z3.If(is_covered, 1, 0))

        opt.maximize(z3.Sum(covered_exprs))

        if opt.check() == z3.sat:
            model = opt.model()

            # Extract sequence-level assignment
            seq_assignment = {}
            for tool_id, var in seq_vars.items():
                tool = self.graph.tools[tool_id]
                if tool.level == ToolLevel.SEQUENCE:
                    val = model.eval(var, model_completion=True)
                    if isinstance(val, z3.BoolRef):
                        seq_assignment[tool_id] = bool(val)
                    else:
                        seq_assignment[tool_id] = val.as_long() if val is not None else 0

            # Extract per-frame assignments
            frame_configs = []
            for ft in frame_types:
                fvars = frame_var_sets[ft]
                frame_assignment = {}
                for tool_id, var in fvars.items():
                    tool = self.graph.tools[tool_id]
                    if tool.level != ToolLevel.SEQUENCE:
                        val = model.eval(var, model_completion=True)
                        if isinstance(val, z3.BoolRef):
                            frame_assignment[tool_id] = bool(val)
                        else:
                            frame_assignment[tool_id] = val.as_long() if val is not None else 0
                frame_configs.append(FrameConfig(frame_type=ft, tool_assignment=frame_assignment))

            # Count coverage
            covered = set()
            for tool_id in self.graph.tools:
                val = seq_assignment.get(tool_id)
                if val is not None:
                    if (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0):
                        covered.add(tool_id)
                for fc in frame_configs:
                    val = fc.tool_assignment.get(tool_id)
                    if val is not None:
                        if (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0):
                            covered.add(tool_id)

            return StreamConfig(
                seq_tools=seq_assignment,
                frame_configs=frame_configs,
                active_count=len(covered),
                total_count=len(self.graph.tools),
            )
        else:
            return StreamConfig(
                active_count=0,
                total_count=len(self.graph.tools),
            )
