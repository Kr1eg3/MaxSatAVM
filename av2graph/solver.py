"""Z3 constraint solver for AV2 tool optimization."""

from __future__ import annotations

from typing import Any, Optional

import z3

from .model import (
    ConflictType,
    DomainType,
    EdgeType,
    ToolGraph,
)


class ToolSolver:
    """Formulates and solves constraint problems over AV2 coding tools."""

    def __init__(self, graph: ToolGraph, context: dict[str, Any] | None = None):
        """
        Args:
            graph: The loaded ToolGraph.
            context: Optional dict of context variables and their values, e.g.:
                     {"FrameIsIntra": True, "Monochrome": False, "CodedLossless": False}
        """
        self.graph = graph
        self.context = context or {}
        self.vars: dict[str, z3.ExprRef] = {}
        self._build_variables()

    def _build_variables(self) -> None:
        """Create Z3 variables for each tool."""
        for tool in self.graph.tools.values():
            if tool.domain.type == DomainType.BOOL:
                self.vars[tool.id] = z3.Bool(tool.id)
            elif tool.domain.type == DomainType.ENUM:
                self.vars[tool.id] = z3.Int(tool.id)
            elif tool.domain.type == DomainType.INT_RANGE:
                self.vars[tool.id] = z3.Int(tool.id)

    def _add_domain_constraints(self, opt: z3.Optimize) -> None:
        """Add domain bounds for enum/int_range variables."""
        for tool in self.graph.tools.values():
            v = self.vars[tool.id]
            if tool.domain.type == DomainType.ENUM and tool.domain.values:
                opt.add(z3.Or([v == val for val in tool.domain.values]))
            elif tool.domain.type == DomainType.INT_RANGE:
                if tool.domain.min_val is not None:
                    opt.add(v >= tool.domain.min_val)
                if tool.domain.max_val is not None:
                    opt.add(v <= tool.domain.max_val)

    def _tool_is_active(self, tool_id: str) -> z3.ExprRef:
        """Return Z3 expression for 'tool is active/enabled'."""
        tool = self.graph.tools[tool_id]
        v = self.vars[tool_id]
        if tool.domain.type == DomainType.BOOL:
            return v
        else:
            # For enum/int: active means value > 0
            return v > 0

    def _eval_condition(self, tool_id: str, op: str, value: int) -> z3.ExprRef:
        """Evaluate a condition like tool_id op value."""
        v = self.vars[tool_id]
        tool = self.graph.tools[tool_id]
        # For bool variables, convert to int comparison
        if tool.domain.type == DomainType.BOOL:
            v_int = z3.If(v, 1, 0)
        else:
            v_int = v

        if op == "==":
            return v_int == value
        elif op == "!=":
            return v_int != value
        elif op == ">":
            return v_int > value
        elif op == "<":
            return v_int < value
        elif op == ">=":
            return v_int >= value
        elif op == "<=":
            return v_int <= value
        else:
            raise ValueError(f"Unknown operator: {op}")

    def _add_edge_constraints(self, opt: z3.Optimize) -> None:
        """Add constraints for all edges."""
        for edge in self.graph.edges:
            src = self.vars.get(edge.source)
            tgt = self.vars.get(edge.target)
            if src is None or tgt is None:
                continue

            src_active = self._tool_is_active(edge.source)
            tgt_active = self._tool_is_active(edge.target)

            if edge.type == EdgeType.GATES:
                # target can only be active if source is active: tgt => src
                opt.add(z3.Implies(tgt_active, src_active))

            elif edge.type == EdgeType.REQUIRES:
                # target requires source: tgt => src
                base = z3.Implies(tgt_active, src_active)
                if edge.condition:
                    if edge.condition.also_requires_all:
                        extra = z3.And([
                            self._eval_condition(c.tool, c.op, c.value)
                            for c in edge.condition.also_requires_all
                        ])
                        opt.add(z3.Implies(tgt_active, z3.And(src_active, extra)))
                    elif edge.condition.also_requires_any:
                        extra = z3.Or([
                            self._eval_condition(c.tool, c.op, c.value)
                            for c in edge.condition.also_requires_any
                        ])
                        opt.add(z3.Implies(tgt_active, z3.And(src_active, extra)))
                    else:
                        opt.add(base)
                else:
                    opt.add(base)

            elif edge.type == EdgeType.CONFLICTS:
                if edge.conflict_type == ConflictType.MUTEX:
                    # Cannot both be active
                    opt.add(z3.Not(z3.And(tgt_active, src_active)))
                elif edge.conflict_type == ConflictType.FORCE_OFF:
                    # src active => tgt inactive
                    opt.add(z3.Implies(src_active, z3.Not(tgt_active)))
                else:
                    # Default: mutual exclusion
                    opt.add(z3.Not(z3.And(tgt_active, src_active)))

            elif edge.type == EdgeType.FORCES:
                # src active => tgt == forced_value
                if edge.forced_value is not None:
                    tgt_tool = self.graph.tools[edge.target]
                    if edge.condition:
                        # Conditional force
                        if edge.condition.also_requires_all:
                            extra_conds = z3.And([
                                self._eval_condition(c.tool, c.op, c.value)
                                for c in edge.condition.also_requires_all
                            ])
                            trigger = z3.And(src_active, extra_conds)
                        else:
                            trigger = src_active
                    else:
                        trigger = src_active

                    if tgt_tool.domain.type == DomainType.BOOL:
                        forced = tgt if edge.forced_value else z3.Not(tgt)
                        opt.add(z3.Implies(trigger, forced))
                    else:
                        opt.add(z3.Implies(trigger, tgt == edge.forced_value))

    def _add_context_constraints(self, opt: z3.Optimize) -> None:
        """Apply context rules based on current context."""
        for rule in self.graph.context_rules:
            ctx_val = self.context.get(rule.context_variable)
            if ctx_val is None:
                continue

            # Check if the context variable is a tool (e.g., single_picture_header_flag)
            if rule.context_variable in self.vars:
                ctx_tool = self.graph.tools[rule.context_variable]
                if ctx_val:
                    if ctx_tool.domain.type == DomainType.BOOL:
                        opt.add(self.vars[rule.context_variable])
                    else:
                        opt.add(self.vars[rule.context_variable] > 0)
                else:
                    if ctx_tool.domain.type == DomainType.BOOL:
                        opt.add(z3.Not(self.vars[rule.context_variable]))
                    else:
                        opt.add(self.vars[rule.context_variable] == 0)

            if ctx_val == rule.context_value:
                for tool_id in rule.kills_tools:
                    if tool_id in self.vars:
                        tool = self.graph.tools[tool_id]
                        if tool.domain.type == DomainType.BOOL:
                            opt.add(z3.Not(self.vars[tool_id]))
                        else:
                            opt.add(self.vars[tool_id] == 0)

    def maximize_coverage(self) -> dict[str, Any]:
        """Find the assignment that maximizes the number of active tools.

        Returns:
            Dict with 'assignment' (tool_id -> value), 'active_count', 'total_count'.
        """
        opt = z3.Optimize()
        self._add_domain_constraints(opt)
        self._add_edge_constraints(opt)
        self._add_context_constraints(opt)

        # Objective: maximize number of active tools
        active_exprs = []
        for tool_id in self.graph.tools:
            active_exprs.append(z3.If(self._tool_is_active(tool_id), 1, 0))

        opt.maximize(z3.Sum(active_exprs))

        if opt.check() == z3.sat:
            model = opt.model()
            assignment = {}
            for tool_id, var in self.vars.items():
                val = model.eval(var, model_completion=True)
                if isinstance(val, z3.BoolRef):
                    assignment[tool_id] = bool(val)
                else:
                    assignment[tool_id] = val.as_long() if val is not None else 0

            active_count = sum(
                1 for tool_id, val in assignment.items()
                if (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0)
            )
            return {
                "status": "sat",
                "assignment": assignment,
                "active_count": active_count,
                "total_count": len(self.graph.tools),
            }
        else:
            return {"status": "unsat", "assignment": {}, "active_count": 0, "total_count": len(self.graph.tools)}

    def find_prerequisites(self, tool_id: str) -> set[str]:
        """Find all tools that must be enabled for `tool_id` to be active.

        Uses backward traversal on gates/requires edges.
        """
        prerequisites = set()
        stack = [tool_id]
        visited = set()

        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)

            for edge in self.graph.edges:
                if edge.target == current and edge.type in (EdgeType.GATES, EdgeType.REQUIRES):
                    prerequisites.add(edge.source)
                    stack.append(edge.source)

        return prerequisites

    def validate_config(self, assignment: dict[str, Any]) -> tuple[bool, list[str]]:
        """Validate a proposed tool assignment.

        Returns:
            Tuple of (is_valid, list_of_violations).
        """
        solver = z3.Solver()

        # Add domain constraints
        for tool in self.graph.tools.values():
            v = self.vars[tool.id]
            if tool.domain.type == DomainType.ENUM and tool.domain.values:
                solver.add(z3.Or([v == val for val in tool.domain.values]))
            elif tool.domain.type == DomainType.INT_RANGE:
                if tool.domain.min_val is not None:
                    solver.add(v >= tool.domain.min_val)
                if tool.domain.max_val is not None:
                    solver.add(v <= tool.domain.max_val)

        # Fix variables from assignment
        for tool_id, value in assignment.items():
            if tool_id in self.vars:
                v = self.vars[tool_id]
                tool = self.graph.tools[tool_id]
                if tool.domain.type == DomainType.BOOL:
                    solver.add(v == value)
                else:
                    solver.add(v == value)

        # Add named edge constraints to track violations
        violations = []
        for i, edge in enumerate(self.graph.edges):
            src = self.vars.get(edge.source)
            tgt = self.vars.get(edge.target)
            if src is None or tgt is None:
                continue

            src_active = self._tool_is_active(edge.source)
            tgt_active = self._tool_is_active(edge.target)

            constraint_name = f"edge_{i}_{edge.type.value}_{edge.source}_{edge.target}"

            if edge.type == EdgeType.GATES:
                solver.assert_and_track(
                    z3.Implies(tgt_active, src_active),
                    z3.Bool(constraint_name),
                )
            elif edge.type == EdgeType.REQUIRES:
                solver.assert_and_track(
                    z3.Implies(tgt_active, src_active),
                    z3.Bool(constraint_name),
                )
            elif edge.type == EdgeType.CONFLICTS:
                solver.assert_and_track(
                    z3.Not(z3.And(tgt_active, src_active)),
                    z3.Bool(constraint_name),
                )

        result = solver.check()
        if result == z3.sat:
            return True, []
        else:
            core = solver.unsat_core()
            return False, [str(c) for c in core]

    def what_if_disable(self, tool_id: str) -> set[str]:
        """Find which tools must also be disabled if `tool_id` is disabled.

        Returns set of tool IDs that become forced-off.
        """
        forced_off = set()
        stack = [tool_id]
        visited = set()

        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)

            for edge in self.graph.edges:
                if edge.source == current and edge.type == EdgeType.GATES:
                    forced_off.add(edge.target)
                    stack.append(edge.target)

        return forced_off
