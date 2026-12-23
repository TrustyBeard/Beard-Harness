#!/usr/bin/env python3
"""repo_map.py - AST repo-map context builder (ticket T4).

ARCHITECTURE.md §3.5.1: deterministic signature/bases rendering of the repo's
top-level contract surface (classes with bases, functions/methods with full
signatures, first docstring line, module-level annotated assignments) so
tickets see exact cross-file contracts in minimal tokens.

stdlib only: ast, fnmatch, os. Pure filesystem read - no subprocess, no
network, no LLM calls; never raises on broken source.
"""
import ast
import fnmatch
import os

MIDDLE_SEPARATOR = "\n... [middle truncated] ...\n"

DEFAULT_INCLUDE_GLOBS = ("*.py",)
DEFAULT_EXCLUDE_DIRS = (".venv", ".git", "__pycache__", "build", "dist")
DEFAULT_MAX_CHARS = 12000


def _arg_str(arg):
    s = arg.arg
    if getattr(arg, "annotation", None) is not None:
        s += ": " + ast.unparse(arg.annotation)
    return s


def _fmt_arg(arg, default):
    s = _arg_str(arg)
    if default is not None:
        # CPython ast.unparse convention: annotated defaults get " = ",
        # plain defaults get "=".
        sep = " = " if getattr(arg, "annotation", None) is not None else "="
        s += sep + ast.unparse(default)
    return s


def _render_args(a):
    parts = []
    posonly = list(getattr(a, "posonlyargs", []))
    plain = list(a.args)
    positional = posonly + plain
    defaults = list(a.defaults)
    aligned = [None] * (len(positional) - len(defaults)) + defaults
    for i, arg in enumerate(posonly):
        parts.append(_fmt_arg(arg, aligned[i]))
    if posonly:
        parts.append("/")
    for i, arg in enumerate(plain):
        parts.append(_fmt_arg(arg, aligned[len(posonly) + i]))
    if a.vararg is not None:
        parts.append("*" + _arg_str(a.vararg))
    elif a.kwonlyargs:
        parts.append("*")
    for arg, d in zip(a.kwonlyargs, a.kw_defaults):
        parts.append(_fmt_arg(arg, d))
    if a.kwarg is not None:
        parts.append("**" + _arg_str(a.kwarg))
    return ", ".join(parts)


def _render_sig(node):
    sig = "(" + _render_args(node.args) + ")"
    if getattr(node, "returns", None) is not None:
        sig += " -> " + ast.unparse(node.returns)
    return sig


def _doc_line(node):
    doc = ast.get_docstring(node)
    if not doc:
        return None
    return doc.splitlines()[0].strip()


def _render_func(node, indent):
    pad = " " * indent
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    lines = [f"{pad}{prefix}{node.name}{_render_sig(node)}:"]
    doc = _doc_line(node)
    if doc:
        lines.append(f'{pad}    """{doc}"""')
    return lines


def _render_class(node):
    bases = ", ".join(ast.unparse(b) for b in node.bases)
    lines = [f"class {node.name}({bases}):" if bases else f"class {node.name}:"]
    doc = _doc_line(node)
    if doc:
        lines.append(f'    """{doc}"""')
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines.extend(_render_func(child, 4))
    return lines


def _render_module(tree):
    lines = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines.extend(_render_func(node, 0))
        elif isinstance(node, ast.ClassDef):
            lines.extend(_render_class(node))
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            target = ast.unparse(node.target)
            ann = ast.unparse(node.annotation)
            if node.value is not None:
                lines.append(f"{target}: {ann} = {ast.unparse(node.value)}")
            else:
                lines.append(f"{target}: {ann}")
    return lines


def build_repo_map(root, include_globs=DEFAULT_INCLUDE_GLOBS, exclude_dirs=DEFAULT_EXCLUDE_DIRS,
                   max_chars=DEFAULT_MAX_CHARS):
    """Deterministic sorted AST map of matching files, clipped to max_chars."""
    root = str(root)
    exclude = set(exclude_dirs)
    globs = list(include_globs)
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude)
        for fname in sorted(filenames):
            fpath = os.path.join(dirpath, fname)
            rel = os.path.relpath(fpath, root).replace(os.sep, "/")
            if not any(fnmatch.fnmatchcase(rel, g) for g in globs):
                continue
            try:
                with open(fpath, encoding="utf-8") as fh:
                    source = fh.read()
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            try:
                tree = ast.parse(source)
            except (SyntaxError, ValueError):
                continue
            lines = _render_module(tree)
            if not lines:
                continue
            entries.append("## " + rel + "\n" + "\n".join(lines))
    out = "\n\n".join(entries)
    if len(out) > max_chars:
        keep = max(max_chars - len(MIDDLE_SEPARATOR), 0)
        out = out[:keep] + MIDDLE_SEPARATOR
    return out
