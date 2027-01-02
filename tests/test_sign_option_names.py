"""The Rust field reader must know every option the row loop passes: an unknown one sends each row to Python, unnoticed.

Twice a new option did so (``card_side``, ``told``). This reads the source, so it needs neither the native module nor a
file that happens to set the option."""
import ast
from pathlib import Path

from app import statement_field_plan

APP = Path(__file__).parents[1] / "app"


def names_of(node, legends):
    """The names a dict of options holds; an unpacking this does not know fails."""
    if isinstance(node, ast.IfExp):
        return names_of(node.body, legends) | names_of(node.orelse, legends)
    if isinstance(node, ast.Constant) and node.value is None or isinstance(node, ast.Name) and node.id == "sign_options":
        return set()
    if isinstance(node, ast.Call) and ast.unparse(node.func) == "scoped_legends.for_row":
        return legends
    if isinstance(node, ast.Call) and ast.unparse(node.func) == "dict" and ast.unparse(node.args[0].func) == "zip":
        return set(ast.literal_eval(node.args[0].args[0]))
    assert isinstance(node, ast.Dict), f"line {node.lineno}: teach this test which options {ast.unparse(node)[:80]} holds"
    found = set()
    for key, value in zip(node.keys, node.values):
        found |= names_of(value, legends) if key is None else {ast.literal_eval(key)}
    return found


def passed():
    other = ast.parse((APP / "table_unseen_headings.py").read_text(encoding="utf-8"))
    for_row = next(node for node in ast.walk(other) if isinstance(node, ast.FunctionDef) and node.name == "for_row")
    legends = {name for node in ast.walk(for_row) if isinstance(node, ast.Return) for name in names_of(node.value, set())}
    found = set()
    for node in ast.walk(ast.parse((APP / "table_import.py").read_text(encoding="utf-8"))):
        targets = node.targets if isinstance(node, ast.Assign) else []
        if any(isinstance(target, ast.Name) and target.id == "sign_options" for target in targets):
            found |= names_of(node.value, legends)
        elif isinstance(node, ast.Dict) and any(key is None and isinstance(value, ast.Name) and value.id == "sign_options"
                                                for key, value in zip(node.keys, node.values)):
            found |= names_of(node, legends)
        found |= {ast.literal_eval(target.slice) for target in targets
                  if isinstance(target, ast.Subscript) and ast.unparse(target.value) == "sign_options"}
    return found


def test_the_rust_reader_knows_every_option_of_the_row_loop():
    found = passed()
    assert {"card_side", "legend", "status_columns", "override"} <= found  # The test still sees the options.
    assert found - statement_field_plan._SIGN_OPTIONS == set(), (
        "decide for each of these in statement_field_plan whether the Rust reader may still take the row")
