"""Conservative three-way semantic comparison; unsupported languages block."""
import ast
import hashlib
import json

from acp.storage import ACPError

def _python_units(source: str) -> dict[str, tuple[str, str]]:
    tree = ast.parse(source)
    units = {}
    def add(prefix, node):
        name = prefix + node.name
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ast.dump(node.args, include_attributes=False)
            body = ast.dump(ast.Module(body=node.body, type_ignores=[]), include_attributes=False)
            units[name] = (args, hashlib.sha256(body.encode()).hexdigest())
        elif isinstance(node, ast.ClassDef):
            bases = ast.dump(ast.Tuple(elts=node.bases, ctx=ast.Load()), include_attributes=False)
            units[name] = (bases, "class")
            attrs = [ast.dump(child, include_attributes=False) for child in node.body
                     if isinstance(child, (ast.Assign, ast.AnnAssign))]
            units[name + ".__attrs__"] = ("", hashlib.sha256("|".join(attrs).encode()).hexdigest())
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    add(name + ".", child)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            add("", node)
    units["__imports__"] = (",".join(sorted(ast.dump(n, include_attributes=False) for n in tree.body
                                                if isinstance(n, (ast.Import, ast.ImportFrom)))), "")
    globals_ = [ast.dump(n, include_attributes=False) for n in tree.body
                if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign))]
    units["__globals__"] = ("", hashlib.sha256("|".join(globals_).encode()).hexdigest())
    return units

def _json_units(source: str) -> dict[str, tuple[str, str]]:
    value = json.loads(source)
    result = {}
    def visit(prefix, obj):
        if isinstance(obj, dict):
            for key, child in obj.items(): visit(prefix + "/" + str(key), child)
        else:
            encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"))
            result[prefix or "/"] = (encoded, "")
    visit("", value)
    return result

def analyze(language: str, base: str, ours: str, theirs: str) -> dict:
    parser = {"python": _python_units, "json": _json_units}.get(language)
    if parser is None:
        return {"status": "UNKNOWN", "conflicts": ["unsupported language; use file-level exclusive lock and human review"]}
    try:
        b, o, t = parser(base), parser(ours), parser(theirs)
    except (SyntaxError, ValueError, TypeError) as exc:
        return {"status": "UNKNOWN", "conflicts": [f"parse error: {exc}"]}
    conflicts = []
    for key in sorted(set(b) | set(o) | set(t)):
        changed_o = o.get(key) != b.get(key)
        changed_t = t.get(key) != b.get(key)
        if changed_o and changed_t and o.get(key) != t.get(key): conflicts.append(key)
    return {"status": "CONFLICT" if conflicts else "COMPATIBLE", "conflicts": conflicts,
            "ours_changed": sorted(k for k in set(b) | set(o) if o.get(k) != b.get(k)),
            "theirs_changed": sorted(k for k in set(b) | set(t) if t.get(k) != b.get(k))}
