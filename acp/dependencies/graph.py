import ast
from pathlib import Path

from acp.storage import ACPError

def python_imports(source: str) -> set[str]:
    try: tree = ast.parse(source)
    except SyntaxError as exc: raise ACPError(f"Python syntax error: {exc}") from exc
    result = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import): result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module: result.add(node.module)
    return result

def graph(files: dict[str, str]) -> dict[str, list[str]]:
    modules = {str(Path(name).with_suffix("")).replace("/", "."): name for name in files}
    result = {}
    for name, content in files.items():
        if name.endswith(".py"):
            result[name] = sorted({modules[imp] for imp in python_imports(content) if imp in modules})
        else: result[name] = []
    return result
