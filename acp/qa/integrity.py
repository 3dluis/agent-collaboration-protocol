"""Conservative Python test-integrity preflight; cannot prove test correctness."""
import ast
from pathlib import PurePosixPath

def is_test_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return path.endswith(".py") and ("tests" in parts or "test" in parts or path.split("/")[-1].startswith("test_"))

def inventory(source: str) -> dict:
    tree = ast.parse(source)
    tests = set()
    assertions = 0
    skips = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            tests.add(node.name)
        if isinstance(node, ast.Assert): assertions += 1
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else (
                node.func.id if isinstance(node.func, ast.Name) else "")
            if name.startswith("assert"): assertions += 1
            if name in ("skip", "skipIf", "skipUnless", "xfail"): skips += 1
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            skips += sum(1 for d in node.decorator_list
                         if isinstance(d.func if isinstance(d, ast.Call) else d, ast.Attribute)
                         and (d.func if isinstance(d, ast.Call) else d).attr.startswith("skip"))
    return {"tests": sorted(tests), "assertions": assertions, "skips": skips}

def compare(path: str, before: str, after: str) -> dict:
    if not is_test_path(path): return {"status": "NOT_TEST"}
    try:
        old, new = inventory(before), inventory(after)
    except SyntaxError:
        return {"status": "REVIEW_REQUIRED", "reasons": ["unparseable_test"]}
    reasons = []
    removed = sorted(set(old["tests"]) - set(new["tests"]))
    if removed: reasons.append("removed_tests")
    if new["assertions"] < old["assertions"]: reasons.append("fewer_assertions")
    if new["skips"] > old["skips"]: reasons.append("new_skips")
    return {"status": "REVIEW_REQUIRED" if reasons else "PASS", "reasons": reasons,
            "removed_tests": removed, "before": old, "after": new}
