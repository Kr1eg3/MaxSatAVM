"""Parse AV2 spec HTML to extract syntax elements and their conditional relationships."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


@dataclass
class SyntaxLine:
    """A single line of pseudocode from the spec."""
    indent: float           # em indentation level
    text: str               # the code/variable text
    descriptor: str         # e.g., "f(1)", "f(2)", "" for code lines
    line_num: int           # line number in source HTML
    is_var_read: bool       # True if this is a variable being read (has descriptor f(N))
    is_code: bool           # True if this is control flow / assignment


@dataclass
class SyntaxFunction:
    """A syntax function (e.g., sequence_partition_config)."""
    name: str
    lines: list[SyntaxLine] = field(default_factory=list)
    html_line: int = 0      # starting line in HTML


@dataclass
class Relationship:
    """An extracted relationship between syntax elements."""
    type: str               # "gates", "requires", "conflicts", "forces"
    source: str             # condition variable(s)
    target: str             # gated/forced variable
    condition: str          # full condition text
    forced_value: Any       # for forces: the value forced
    function_name: str      # which syntax function this came from
    html_line: int          # approximate line in HTML
    notes: str = ""


class SpecHTMLParser(HTMLParser):
    """Extract syntax tables from AV2 spec HTML."""

    def __init__(self):
        super().__init__()
        self.functions: list[SyntaxFunction] = []
        self._current_func: SyntaxFunction | None = None
        self._in_td = False
        self._td_class = ""
        self._td_text = ""
        self._td_indent = 0.0
        self._in_span = False
        self._span_style = ""
        self._line_count = 0
        self._current_descriptor = ""
        self._pending_var_line: SyntaxLine | None = None

    def _flush_cell(self):
        """Process the accumulated cell content before starting a new cell."""
        if not self._in_td:
            return

        text = self._td_text.strip()
        text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")

        if self._td_class == "header":
            m = re.match(r"(\w+)\s*\(", text)
            if m:
                self._current_func = SyntaxFunction(
                    name=m.group(1),
                    html_line=self._line_count,
                )
                self.functions.append(self._current_func)

        elif self._td_class == "descriptor":
            self._current_descriptor = text
            if self._pending_var_line and self._current_func:
                self._pending_var_line.descriptor = text
                self._pending_var_line.is_var_read = bool(re.match(r"f\(\d+\)", text))
                self._current_func.lines.append(self._pending_var_line)
                self._pending_var_line = None

        elif self._td_class == "sdl-var-with-descriptor" and text and self._current_func:
            self._pending_var_line = SyntaxLine(
                indent=self._td_indent,
                text=text,
                descriptor="",
                line_num=self._line_count,
                is_var_read=False,
                is_code=False,
            )

        elif self._td_class == "sdl-code" and text and self._current_func:
            line = SyntaxLine(
                indent=self._td_indent,
                text=text,
                descriptor="",
                line_num=self._line_count,
                is_var_read=False,
                is_code=True,
            )
            self._current_func.lines.append(line)
            self._pending_var_line = None

        self._in_td = False
        self._td_class = ""

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)

        # Flush previous cell when a new cell/row starts (HTML has unclosed td/th)
        if tag in ("td", "th", "tr", "table"):
            self._flush_cell()

        if tag == "th" and attrs_dict.get("class") == "sdl-syntax-name":
            self._in_td = True
            self._td_class = "header"
            self._td_text = ""
        elif tag == "td":
            cls = attrs_dict.get("class", "")
            if cls in ("sdl-code", "sdl-var-with-descriptor"):
                self._in_td = True
                self._td_class = cls
                self._td_text = ""
                self._td_indent = 0.0
            elif cls == "sdl-descriptor":
                self._in_td = True
                self._td_class = "descriptor"
                self._td_text = ""
        elif tag == "span" and self._in_td:
            self._in_span = True
            style = attrs_dict.get("style", "")
            m = re.search(r"padding-left:\s*([\d.]+)em", style)
            if m:
                self._td_indent = float(m.group(1))

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._in_td:
            self._flush_cell()
        elif tag == "span":
            self._in_span = False

    def handle_data(self, data):
        if self._in_td:
            self._td_text += data
        self._line_count += data.count("\n")


def parse_spec(html_path: str | Path) -> list[SyntaxFunction]:
    """Parse the AV2 spec HTML and extract all syntax functions."""
    html_path = Path(html_path)
    content = html_path.read_text(encoding="utf-8")

    parser = SpecHTMLParser()
    parser.feed(content)

    return parser.functions


def extract_relationships(functions: list[SyntaxFunction]) -> list[Relationship]:
    """Extract conditional relationships from parsed syntax functions."""
    relationships = []

    for func in functions:
        _extract_from_function(func, relationships)

    return relationships


def _extract_from_function(func: SyntaxFunction, rels: list[Relationship]) -> None:
    """Extract relationships from a single syntax function."""
    # Build a stack of if-conditions with their indent levels
    condition_stack: list[tuple[float, str, bool]] = []  # (indent, condition, is_else)

    i = 0
    while i < len(func.lines):
        line = func.lines[i]
        text = line.text.strip()

        # Track if/else blocks
        if_match = re.match(r"if\s*\(\s*(.+?)\s*\)\s*\{", text)
        else_match = text == "} else {"
        close_match = text == "}"

        if if_match:
            condition = if_match.group(1)
            # Pop conditions at same or deeper indent
            while condition_stack and condition_stack[-1][0] >= line.indent:
                condition_stack.pop()
            condition_stack.append((line.indent, condition, False))

        elif else_match:
            # Flip the condition at current level
            if condition_stack:
                indent, cond, _ = condition_stack[-1]
                condition_stack[-1] = (indent, cond, True)

        elif close_match:
            # Pop the most recent condition at this indent level
            if condition_stack and condition_stack[-1][0] >= line.indent:
                condition_stack.pop()

        elif line.is_var_read and condition_stack:
            # A variable read inside a conditional = GATES relationship
            var_name = text.strip()
            for _, cond, is_else in condition_stack:
                effective_cond = f"!({cond})" if is_else else cond
                _emit_gates(func, line, var_name, effective_cond, rels)

        elif line.is_code and "=" in text and not text.startswith("if") and not text.startswith("for"):
            # Assignment in conditional = potential FORCE
            assign_match = re.match(r"(\w+(?:\[.*?\])?)\s*=\s*(.+)", text)
            if assign_match and condition_stack:
                var_name = assign_match.group(1).strip()
                value = assign_match.group(2).strip()
                for _, cond, is_else in condition_stack:
                    effective_cond = f"!({cond})" if is_else else cond
                    _emit_force(func, line, var_name, value, effective_cond, rels)

        i += 1


def _extract_condition_vars(condition: str) -> list[str]:
    """Extract variable names from a condition string."""
    # Remove operators and constants
    cleaned = condition.replace("!", "").replace("(", "").replace(")", "")
    cleaned = re.sub(r"&&|\|\||==|!=|>=|<=|>|<", " ", cleaned)
    tokens = cleaned.split()
    # Filter out numbers and known constants
    constants = {
        "0", "1", "2", "3", "4", "5", "6", "7", "8",
        "true", "false", "REFINE_NONE", "REFINE_ALL", "REFINE_SWITCHABLE",
        "SELECT_SCREEN_CONTENT_TOOLS", "SELECT_INTEGER_MV",
        "MOTION_MODES", "DELTAWARP", "KEY_FRAME", "INTRA_ONLY_FRAME",
        "INTER_FRAME", "SWITCH_FRAME", "BLOCK_64X64",
        "TIP_FRAME_DISABLED", "TIP_FRAME_AS_REF", "TIP_FRAME_AS_OUTPUT",
        "RESTORE_NONE", "RESTORE_PC_WIENER", "RESTORE_WIENER_NONSEP",
        "CDEF_ON_SKIP_TXFM_ADAPTIVE", "CDEF_ON_SKIP_TXFM_ALWAYS_ON",
        "CDEF_ON_SKIP_TXFM_DISABLED", "CWP_EQUAL",
        "DRL_REORDER_DISABLED", "DRL_REORDER_CONSTRAINT", "DRL_REORDER_ALWAYS",
        "COMPOUND_AVERAGE", "COMPOUND_WEDGE", "COMPOUND_DIFFWTD",
        "SIMPLE", "INTERINTRA", "LOCALWARP", "EXTENDWARP", "WARPMV",
        "MV_PRECISION_ONE_PEL", "MV_PRECISION_QTR_PEL",
        "CHROMA_PART", "BLOCK_128X128", "BLOCK_256X256",
        "i", "j", "k", "NumPlanes",
    }
    return [t for t in tokens if t and not t.isdigit() and t not in constants
            and not t.startswith("OBU_") and re.match(r"[a-zA-Z_]", t)]


def _emit_gates(func: SyntaxFunction, line: SyntaxLine,
                var_name: str, condition: str, rels: list[Relationship]) -> None:
    """Emit a gates relationship."""
    cond_vars = _extract_condition_vars(condition)
    for cv in cond_vars:
        rels.append(Relationship(
            type="gates",
            source=cv,
            target=var_name,
            condition=condition,
            forced_value=None,
            function_name=func.name,
            html_line=line.line_num,
            notes=f"In {func.name}: {var_name} read under condition '{condition}'",
        ))


def _emit_force(func: SyntaxFunction, line: SyntaxLine,
                var_name: str, value: str, condition: str, rels: list[Relationship]) -> None:
    """Emit a force relationship."""
    # Try to parse value as int
    forced_val: Any = value
    try:
        forced_val = int(value)
    except ValueError:
        pass

    cond_vars = _extract_condition_vars(condition)
    for cv in cond_vars:
        rels.append(Relationship(
            type="forces",
            source=cv,
            target=var_name,
            condition=condition,
            forced_value=forced_val,
            function_name=func.name,
            html_line=line.line_num,
            notes=f"In {func.name}: {var_name} = {value} under condition '{condition}'",
        ))


def print_summary(functions: list[SyntaxFunction], relationships: list[Relationship]) -> None:
    """Print a summary of extracted data."""
    print(f"=== Spec Parser Summary ===")
    print(f"Syntax functions: {len(functions)}")
    total_lines = sum(len(f.lines) for f in functions)
    total_reads = sum(1 for f in functions for l in f.lines if l.is_var_read)
    print(f"Total syntax lines: {total_lines}")
    print(f"Variable reads (f(N)): {total_reads}")
    print(f"Extracted relationships: {len(relationships)}")

    # Count by type
    by_type: dict[str, int] = {}
    for r in relationships:
        by_type[r.type] = by_type.get(r.type, 0) + 1
    for t, c in sorted(by_type.items()):
        print(f"  {t}: {c}")

    # Count by function
    by_func: dict[str, int] = {}
    for r in relationships:
        by_func[r.function_name] = by_func.get(r.function_name, 0) + 1
    print(f"\nRelationships by function:")
    for fn, c in sorted(by_func.items(), key=lambda x: -x[1])[:20]:
        print(f"  {fn}: {c}")


def get_target_functions() -> list[str]:
    """Return the list of key syntax functions to analyze for tool relationships."""
    return [
        "sequence_partition_config",
        "sequence_segment_config",
        "sequence_intra_config",
        "sequence_inter_config",
        "sequence_scc_config",
        "sequence_transform_quant_entropy_config",
        "sequence_filter_config",
        "uncompressed_header",
        "screen_content_params",
        "intrabc_params",
        "read_intra_y_mode",
        "read_intra_uv_mode",
        "inter_block_mode_info",
        "inter_frame_mode_info",
        "read_motion_mode",
        "read_compound_type",
        "cdef_params",
        "gdf_params",
        "lr_params",
        "ccso_params",
        "read_tx_type",
        "read_cctx",
        "delta_q_params",
        "segmentation_params",
        "loop_filter_params",
    ]


if __name__ == "__main__":
    import sys
    spec_path = sys.argv[1] if len(sys.argv) > 1 else "D:/WorkFolder/Spec/9_jan_AV2_Spec_Draft/index.html"

    print(f"Parsing: {spec_path}")
    functions = parse_spec(spec_path)
    print(f"Found {len(functions)} syntax functions")

    target_funcs = get_target_functions()
    filtered = [f for f in functions if f.name in target_funcs]
    print(f"Target functions found: {len(filtered)} / {len(target_funcs)}")
    for f in filtered:
        reads = sum(1 for l in f.lines if l.is_var_read)
        codes = sum(1 for l in f.lines if l.is_code)
        print(f"  {f.name}: {len(f.lines)} lines ({reads} reads, {codes} code)")

    print()
    rels = extract_relationships(filtered)
    print_summary(filtered, rels)

    # Show first 30 relationships
    print(f"\nFirst 30 relationships:")
    for r in rels[:30]:
        print(f"  [{r.type}] {r.source} -> {r.target} (condition: {r.condition}) [{r.function_name}]")
