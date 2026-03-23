"""CLI interface for AV2 Tool Graph."""

from __future__ import annotations

import sys
from typing import Any

import click
from tabulate import tabulate

from .loader import load_graph, validate_graph
from .graph import build_nx_graph, get_stats, get_ancestors, get_descendants, get_conflicts
from .solver import ToolSolver
from .stream import StreamSolver, FrameType
from .viz import (
    render_full_graph,
    render_category_graph,
    render_feature_tree,
    render_conflicts_graph,
)


def _load():
    graph = load_graph()
    errors = validate_graph(graph)
    if errors:
        click.echo(click.style("Validation errors:", fg="red"))
        for e in errors:
            click.echo(f"  - {e}")
        sys.exit(1)
    return graph


def _format_value(val: Any) -> str:
    if isinstance(val, bool):
        return click.style("ON", fg="green") if val else click.style("OFF", fg="red")
    elif isinstance(val, int):
        return click.style(str(val), fg="green") if val > 0 else click.style("0", fg="red")
    return str(val)


@click.group()
def cli():
    """AV2 Codec Tool Dependency Graph & Optimizer."""
    pass


@cli.command()
def stats():
    """Show graph statistics."""
    graph = _load()
    G = build_nx_graph(graph)
    s = get_stats(G)

    click.echo(click.style("=== AV2 Tool Graph Stats ===", fg="cyan", bold=True))
    click.echo(f"Total tools:  {s['num_nodes']}")
    click.echo(f"Total edges:  {s['num_edges']}")
    click.echo(f"DAG valid:    {'Yes' if s['is_dag'] else 'No'}")
    click.echo()
    click.echo(click.style("By level:", bold=True))
    for level, count in sorted(s["levels"].items()):
        click.echo(f"  {level:12s} {count}")
    click.echo()
    click.echo(click.style("By category:", bold=True))
    for cat, count in sorted(s["categories"].items()):
        click.echo(f"  {cat:20s} {count}")
    click.echo()
    click.echo(click.style("By edge type:", bold=True))
    for etype, count in sorted(s["edge_types"].items()):
        click.echo(f"  {etype:12s} {count}")


@cli.command("max-coverage")
@click.option("--frame-types", "-f", default="key,inter",
              help="Comma-separated frame types: key, inter, intra_only, switch")
@click.option("--monochrome", is_flag=True, help="Monochrome color format")
@click.option("--lossless", is_flag=True, help="Lossless coding mode")
@click.option("--format", "-o", "fmt", default="table",
              type=click.Choice(["table", "json", "compact"]),
              help="Output format")
def max_coverage(frame_types: str, monochrome: bool, lossless: bool, fmt: str):
    """Find maximum tool coverage for a video stream."""
    graph = _load()

    ft_map = {
        "key": FrameType.KEY_FRAME,
        "inter": FrameType.INTER_FRAME,
        "intra_only": FrameType.INTRA_ONLY_FRAME,
        "switch": FrameType.SWITCH_FRAME,
    }
    fts = []
    for ft_str in frame_types.split(","):
        ft_str = ft_str.strip().lower()
        if ft_str in ft_map:
            fts.append(ft_map[ft_str])
        else:
            click.echo(f"Unknown frame type: {ft_str}")
            sys.exit(1)

    extra_ctx: dict[str, Any] = {}
    if monochrome:
        extra_ctx["Monochrome"] = True
    if lossless:
        extra_ctx["CodedLossless"] = True

    solver = StreamSolver(graph)
    result = solver.maximize_stream_coverage(frame_types=fts, extra_context=extra_ctx)

    ratio = result.active_count / result.total_count if result.total_count > 0 else 0
    click.echo(click.style(
        f"\n=== Max Coverage: {result.active_count}/{result.total_count} ({ratio:.1%}) ===",
        fg="cyan", bold=True,
    ))
    click.echo(f"Frame types: {', '.join(ft.value for ft in fts)}")
    if monochrome:
        click.echo("Mode: Monochrome")
    if lossless:
        click.echo("Mode: Lossless")
    click.echo()

    if fmt == "compact":
        _print_compact(graph, result)
    elif fmt == "json":
        _print_json(graph, result)
    else:
        _print_table(graph, result)


def _print_table(graph, result):
    """Print detailed table of all tools and their status."""
    rows = []
    # Merge all assignments
    all_assignments: dict[str, dict] = {}

    for tool_id in graph.tools:
        tool = graph.tools[tool_id]
        entry = {"id": tool_id, "name": tool.name, "level": tool.level.value,
                 "category": tool.category.value}

        seq_val = result.seq_tools.get(tool_id)
        if seq_val is not None:
            entry["status"] = seq_val
            entry["frame_types"] = "-"
        else:
            active_in = []
            val = None
            for fc in result.frame_configs:
                fval = fc.tool_assignment.get(tool_id)
                if fval is not None:
                    if (isinstance(fval, bool) and fval) or (isinstance(fval, int) and fval > 0):
                        active_in.append(fc.frame_type.value)
                    if val is None:
                        val = fval
                    # Take the "most active" value
                    if (isinstance(fval, bool) and fval) or (isinstance(fval, int) and fval > 0):
                        val = fval
            entry["status"] = val if val is not None else False
            entry["frame_types"] = ", ".join(active_in) if active_in else "-"

        all_assignments[tool_id] = entry

    # Sort by category then level
    sorted_entries = sorted(all_assignments.values(),
                            key=lambda x: (x["category"], x["level"], x["id"]))

    table_rows = []
    for e in sorted_entries:
        table_rows.append([
            e["id"],
            e["name"][:30],
            e["level"],
            e["category"],
            _format_value(e["status"]),
            e["frame_types"],
        ])

    click.echo(tabulate(
        table_rows,
        headers=["Tool ID", "Name", "Level", "Category", "Status", "Frame Types"],
        tablefmt="simple",
    ))

    # Summary of inactive
    inactive = [e for e in sorted_entries
                if not ((isinstance(e["status"], bool) and e["status"]) or
                        (isinstance(e["status"], int) and e["status"] > 0))]
    if inactive:
        click.echo(click.style(f"\nInactive tools ({len(inactive)}):", fg="yellow"))
        for e in inactive:
            click.echo(f"  - {e['id']}: {e['name']}")


def _print_compact(graph, result):
    """Print compact summary: only active/inactive lists."""
    active = []
    inactive = []
    for tool_id in sorted(graph.tools.keys()):
        val = result.seq_tools.get(tool_id)
        if val is None:
            for fc in result.frame_configs:
                fval = fc.tool_assignment.get(tool_id)
                if fval is not None:
                    if (isinstance(fval, bool) and fval) or (isinstance(fval, int) and fval > 0):
                        val = fval
                        break
            if val is None:
                val = False

        is_on = (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0)
        if is_on:
            active.append(tool_id)
        else:
            inactive.append(tool_id)

    click.echo(click.style(f"Active ({len(active)}):", fg="green"))
    for tid in active:
        click.echo(f"  + {tid}")
    click.echo()
    click.echo(click.style(f"Inactive ({len(inactive)}):", fg="red"))
    for tid in inactive:
        click.echo(f"  - {tid}")


def _print_json(graph, result):
    """Print JSON output."""
    import json
    output = {
        "active_count": result.active_count,
        "total_count": result.total_count,
        "seq_tools": {k: v for k, v in result.seq_tools.items()},
        "frame_configs": [
            {
                "frame_type": fc.frame_type.value,
                "tools": fc.tool_assignment,
            }
            for fc in result.frame_configs
        ],
    }
    click.echo(json.dumps(output, indent=2, default=str))


@cli.command()
@click.argument("tool_id")
def query(tool_id: str):
    """Query information about a specific tool: prerequisites, dependents, conflicts."""
    graph = _load()
    G = build_nx_graph(graph)

    if tool_id not in graph.tools:
        click.echo(click.style(f"Unknown tool: {tool_id}", fg="red"))
        sys.exit(1)

    tool = graph.tools[tool_id]
    click.echo(click.style(f"\n=== {tool.id} ===", fg="cyan", bold=True))
    click.echo(f"Name:     {tool.name}")
    click.echo(f"Level:    {tool.level.value}")
    click.echo(f"Category: {tool.category.value}")
    click.echo(f"Context:  {tool.frame_context.value}")
    click.echo(f"Spec:     {tool.spec_section}")
    if tool.description:
        click.echo(f"Desc:     {tool.description}")

    # Prerequisites
    solver = ToolSolver(graph)
    prereqs = solver.find_prerequisites(tool_id)
    if prereqs:
        click.echo(click.style(f"\nPrerequisites ({len(prereqs)}):", fg="yellow"))
        for pid in sorted(prereqs):
            p = graph.tools[pid]
            click.echo(f"  <- {pid} ({p.name})")

    # Descendants
    desc = get_descendants(G, tool_id)
    if desc:
        click.echo(click.style(f"\nDependents ({len(desc)}):", fg="green"))
        for did in sorted(desc):
            d = graph.tools[did]
            click.echo(f"  -> {did} ({d.name})")

    # Conflicts
    confs = get_conflicts(G, tool_id)
    if confs:
        click.echo(click.style(f"\nConflicts ({len(confs)}):", fg="red"))
        for cid in sorted(confs):
            c = graph.tools[cid]
            click.echo(f"  <> {cid} ({c.name})")

    # What-if disable
    forced_off = solver.what_if_disable(tool_id)
    if forced_off:
        click.echo(click.style(f"\nIf disabled, also off ({len(forced_off)}):", fg="magenta"))
        for fid in sorted(forced_off):
            f = graph.tools[fid]
            click.echo(f"  X  {fid} ({f.name})")


@cli.command("what-if")
@click.option("--disable", "-d", "disable_tools", multiple=True,
              help="Tool IDs to disable (can specify multiple)")
def what_if(disable_tools: tuple[str, ...]):
    """Show cascade effects of disabling tools."""
    graph = _load()
    solver = ToolSolver(graph)

    all_forced_off: set[str] = set()
    for tool_id in disable_tools:
        if tool_id not in graph.tools:
            click.echo(click.style(f"Unknown tool: {tool_id}", fg="red"))
            continue
        forced = solver.what_if_disable(tool_id)
        all_forced_off.update(forced)
        click.echo(click.style(f"\nDisabling {tool_id}:", fg="yellow"))
        if forced:
            for fid in sorted(forced):
                click.echo(f"  X  {fid} ({graph.tools[fid].name})")
        else:
            click.echo("  (no cascade effects)")

    if len(disable_tools) > 1 and all_forced_off:
        click.echo(click.style(f"\nTotal cascade: {len(all_forced_off)} tools forced off", fg="red"))


@cli.command()
@click.option("--category", "-c", default=None,
              type=click.Choice(["partition", "segment", "intra", "inter", "scc",
                                 "transform_quant", "filter"]),
              help="Render only this category (with dependencies)")
@click.option("--tool", "-t", "tool_id", default=None,
              help="Render feature tree for this tool")
@click.option("--conflicts-only", is_flag=True,
              help="Render only conflict edges")
@click.option("--solution", is_flag=True,
              help="Overlay max-coverage solution on the graph")
@click.option("--output", "-o", default=None, help="Output path (without extension)")
@click.option("--format", "-f", "fmt", default="svg",
              type=click.Choice(["svg", "png", "pdf"]),
              help="Output format")
def visualize(category, tool_id, conflicts_only, solution, output, fmt):
    """Generate graph visualization."""
    graph = _load()

    sol_data = None
    if solution:
        solver = StreamSolver(graph)
        result = solver.maximize_stream_coverage()
        # Merge all assignments into one dict
        sol_data = dict(result.seq_tools)
        for fc in result.frame_configs:
            for tid, val in fc.tool_assignment.items():
                existing = sol_data.get(tid)
                if existing is None:
                    sol_data[tid] = val
                else:
                    # Keep the "most active" value
                    if (isinstance(val, bool) and val) or (isinstance(val, int) and val > 0):
                        sol_data[tid] = val

    if conflicts_only:
        out = output or "output/conflicts"
        path = render_conflicts_graph(graph, solution=sol_data, output_path=out, fmt=fmt)
        click.echo(f"Conflicts graph rendered: {path}")

    elif tool_id:
        if tool_id not in graph.tools:
            click.echo(click.style(f"Unknown tool: {tool_id}", fg="red"))
            sys.exit(1)
        out = output or f"output/tree_{tool_id}"
        path = render_feature_tree(graph, tool_id, solution=sol_data, output_path=out, fmt=fmt)
        click.echo(f"Feature tree rendered: {path}")

    elif category:
        out = output or f"output/{category}"
        path = render_category_graph(graph, category, solution=sol_data, output_path=out, fmt=fmt)
        click.echo(f"Category graph rendered: {path}")

    else:
        out = output or "output/full_graph"
        path = render_full_graph(graph, solution=sol_data, output_path=out, fmt=fmt)
        click.echo(f"Full graph rendered: {path}")


@cli.command("list-tools")
@click.option("--level", "-l", default=None,
              type=click.Choice(["sequence", "frame", "block"]))
@click.option("--category", "-c", default=None,
              type=click.Choice(["partition", "segment", "intra", "inter", "scc",
                                 "transform_quant", "filter", "other"]))
def list_tools(level, category):
    """List all tools, optionally filtered by level or category."""
    graph = _load()

    tools = list(graph.tools.values())
    if level:
        tools = [t for t in tools if t.level.value == level]
    if category:
        tools = [t for t in tools if t.category.value == category]

    tools.sort(key=lambda t: (t.category.value, t.level.value, t.id))

    rows = []
    for t in tools:
        rows.append([t.id, t.name[:35], t.level.value, t.category.value, t.frame_context.value])

    click.echo(tabulate(
        rows,
        headers=["ID", "Name", "Level", "Category", "Context"],
        tablefmt="simple",
    ))
    click.echo(f"\nTotal: {len(tools)} tools")


def main():
    cli()


if __name__ == "__main__":
    main()
