"""No module of the program defines a name twice: the later function silently replaces the earlier one for every caller."""
import ast
from collections import Counter
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
NAMED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def twice(source):
    tree = ast.parse(source)
    bodies = [tree.body, *(node.body for node in tree.body if isinstance(node, ast.ClassDef))]
    # A property's setter and an overload carry a decorator and share the name on purpose.
    return [name for body in bodies for name, count in Counter(
        node.name for node in body if isinstance(node, NAMED) and not node.decorator_list).items() if count > 1]


def test_no_module_replaces_a_function_of_its_own():
    assert twice("def marked(heading, value): ...\ndef marked(disposition, details): ...") == ["marked"]
    found = {str(path.relative_to(APP)): names for path in sorted(APP.rglob("*.py"))
             if (names := twice(path.read_text(encoding="utf-8")))}
    assert found == {}
