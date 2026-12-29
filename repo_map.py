# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""repo_map.py - AST repo-map context builder (ticket T4).

ARCHITECTURE.md §3.5.1: deterministic signature/bases rendering of the repo's
top-level contract surface (classes with bases, functions/methods with full
signatures, first docstring line, module-level annotated assignments) so
tickets see exact cross-file contracts in minimal tokens.

stdlib only: ast, fnmatch, os + T93 (section 43): hashlib, json for the
cached symbol graph. Pure filesystem read - no subprocess, no
network, no LLM calls; never raises on broken source.
"""
import ast
import fnmatch
import hashlib
import json
import os
import tempfile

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


# ---------------------------------------------------------------------------
# T93 (§43): cached AST symbol subgraph. build_symbol_graph parses every
# matching *.py file once (top-level signature lines, raw + in-repo-resolved
# imports, called names, top-level symbol names) and caches the per-file
# mtime + SHA-256 record in .harness_repo_graph.json at the mapped repo
# root; query_relevant_subgraph renders only the compact neighbor
# signatures relevant to the ticket's scope files (in-repo import edges in
# both directions + name-matched call edges, max_hops deep), clipped with
# the T4 MIDDLE_SEPARATOR convention. Append-only: the T4 build_repo_map
# above stays byte-identical. Never raises.
# ---------------------------------------------------------------------------

GRAPH_CACHE_FILE = ".harness_repo_graph.json"
GRAPH_CACHE_VERSION = 1
GRAPH_DEFAULT_MAX_HOPS = 1
GRAPH_DEFAULT_MAX_CHARS = 4000


def _graph_walk(root, include_globs, exclude_dirs):
    """Sorted [(rel, fpath)] pairs matching the globs, skipping excluded
    dirs (the graph twin of the T4 walk - build_repo_map stays untouched)."""
    root = str(root)
    exclude = set(exclude_dirs)
    globs = list(include_globs)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude)
        for fname in sorted(filenames):
            fpath = os.path.join(dirpath, fname)
            rel = os.path.relpath(fpath, root).replace(os.sep, "/")
            if any(fnmatch.fnmatchcase(rel, g) for g in globs):
                out.append((rel, fpath))
    return out


def _parse_file_graph(fpath):
    """One file's graph record (mtime, sha256, raw imports, called names,
    top-level names + source-order signature lines); None on unreadable or
    broken source. Never raises."""
    try:
        with open(fpath, "rb") as fh:
            data = fh.read()
            mtime = os.fstat(fh.fileno()).st_mtime
    except (OSError, ValueError):
        return None
    digest = hashlib.sha256(data).hexdigest()
    try:
        tree = ast.parse(data.decode("utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return None
    imports = []
    calls = set()
    names = []
    sigs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(node.name)
            prefix = ("async def " if isinstance(node, ast.AsyncFunctionDef)
                      else "def ")
            sigs.append(prefix + node.name + _render_sig(node) + ":")
        elif isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            names.append(node.name)
            sigs.append(("class %s(%s):" % (node.name, bases)) if bases
                        else ("class %s:" % node.name))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level:
                if mod:
                    imports.append("." * node.level + mod)
                else:
                    for alias in node.names:
                        imports.append("." * node.level + alias.name)
            elif mod:
                imports.append(mod)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                calls.add(func.id)
            elif isinstance(func, ast.Attribute):
                calls.add(func.attr)
    return {"mtime": mtime, "sha256": digest,
            "imports": sorted(set(imports)),
            "imports_resolved": [],
            "calls": sorted(calls),
            "names": sorted(set(names)),
            "sigs": sigs}


def _dotted_to_rel(dotted, file_set):
    """The repo-relative .py path a dotted module name resolves to, or
    None (both ``a.b`` -> ``a/b.py`` and ``a`` -> ``a/__init__.py``)."""
    cand = dotted.replace(".", "/")
    if cand + ".py" in file_set:
        return cand + ".py"
    if cand + "/__init__.py" in file_set:
        return cand + "/__init__.py"
    return None


def _resolve_import_rels(rel, imports, file_set):
    """Resolve raw import entries (absolute dotted names and level-prefixed
    relative entries) against the walked file set; unresolvable entries
    stay raw in ``imports``. Deterministic sorted output; never raises."""
    resolved = []
    dir_parts = rel.split("/")[:-1]
    for entry in imports:
        candidates = []
        if entry.startswith("."):
            level = len(entry) - len(entry.lstrip("."))
            rest = entry.lstrip(".")
            up = level - 1
            if up > len(dir_parts):
                continue
            base = dir_parts[:len(dir_parts) - up] if up else list(dir_parts)
            parts = [p for p in (".".join(base), rest) if p]
            candidates.append(".".join(parts))
        else:
            candidates.append(entry)
        for cand in candidates:
            target = _dotted_to_rel(cand, file_set)
            if target is not None and target != rel and target not in resolved:
                resolved.append(target)
    return sorted(resolved)


def _load_graph_cache(cache_path):
    """The parsed cache payload or None (missing/corrupt/wrong version)."""
    try:
        with open(cache_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict)
            or data.get("version") != GRAPH_CACHE_VERSION
            or not isinstance(data.get("files"), dict)):
        return None
    return data


def _save_graph_cache(cache_path, payload):
    """Atomic best-effort cache write (unique mkstemp tmp + os.replace;
    T97 (L-3): the transient tmp name is mkstemp-unique instead of a fixed
    ".tmp" sibling, so concurrent builders can never clobber each other's
    temp file; the *.tmp line in .gitignore still covers the transient);
    a cache problem never breaks the build. Never raises."""
    tmp = None
    try:
        cache_path = str(cache_path)
        parent = os.path.dirname(cache_path) or "."
        fd, tmp = tempfile.mkstemp(dir=parent,
                                   prefix=os.path.basename(cache_path) + ".",
                                   suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, sort_keys=True)
        os.replace(tmp, cache_path)
        return True
    except (OSError, ValueError):
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def build_symbol_graph(repo_dir, cache_file=None,
                       include_globs=DEFAULT_INCLUDE_GLOBS,
                       exclude_dirs=DEFAULT_EXCLUDE_DIRS):
    """T93 (§43): the cached AST symbol graph of ``repo_dir``.

    Every matching *.py file is parsed once; the per-file mtime + SHA-256
    records live in ``cache_file`` (default: ``.harness_repo_graph.json``
    at the repo root) and a file is re-parsed only when either changed.
    Record shape: {mtime, sha256, imports (raw), imports_resolved (in-repo
    rel-paths), calls, names, sigs (source-order signature lines)}.
    Broken source is skipped; a corrupt cache silently rebuilds; never
    raises (a non-directory root degrades to the empty graph)."""
    try:
        root = str(repo_dir)
        if not root or not os.path.isdir(root):
            return {"version": GRAPH_CACHE_VERSION, "files": {}}
        cache_path = (str(cache_file) if cache_file
                      else os.path.join(root, GRAPH_CACHE_FILE))
        entries = _graph_walk(root, include_globs, exclude_dirs)
        file_set = set(rel for rel, _fpath in entries)
        cached = _load_graph_cache(cache_path)
        cached_files = (cached or {}).get("files") or {}
        files = {}
        for rel, fpath in entries:
            rec = _parse_file_graph(fpath)
            if rec is None:
                continue
            old = cached_files.get(rel)
            if (isinstance(old, dict)
                    and old.get("mtime") == rec["mtime"]
                    and old.get("sha256") == rec["sha256"]
                    and isinstance(old.get("sigs"), list)):
                rec = old  # cache hit - reuse the stored record verbatim
            files[rel] = rec
        for rel, rec in files.items():
            rec["imports_resolved"] = _resolve_import_rels(
                rel, rec.get("imports") or [], file_set)
        payload = {"version": GRAPH_CACHE_VERSION, "files": files}
        _save_graph_cache(cache_path, payload)
        return payload
    except Exception:
        return {"version": GRAPH_CACHE_VERSION, "files": {}}


def query_relevant_subgraph(repo_dir, target_files,
                            max_hops=GRAPH_DEFAULT_MAX_HOPS,
                            max_chars=GRAPH_DEFAULT_MAX_CHARS, graph=None):
    """T93 (§43): the compact neighbor subgraph around ``target_files``.

    BFS over in-repo import edges (both directions) + name-matched call
    edges, ``max_hops`` levels deep (default 1, clamped at 0); renders
    deterministic ``relpath: signature`` lines - the targets first, then
    each hop's neighbors sorted - clipped to ``max_chars`` with the T4
    MIDDLE_SEPARATOR convention. Only the modules relevant to the given
    scope files ride the context; unrelated modules never leak in.
    ``graph`` accepts a prebuilt graph (test seam); a corrupt/missing
    cache rebuilds silently. Never raises."""
    try:
        if graph is None:
            graph = build_symbol_graph(repo_dir)
        files = (graph or {}).get("files") or {}
        if not isinstance(files, dict) or not files:
            return ""
        wanted = []
        for entry in (target_files or []):
            rel = str(entry).replace(os.sep, "/").strip()
            if rel and rel not in wanted:
                wanted.append(rel)
        known = sorted(t for t in wanted if t in files)
        if not known:
            return ""
        try:
            hops = int(max_hops)
        except (TypeError, ValueError):
            hops = GRAPH_DEFAULT_MAX_HOPS
        hops = max(0, hops)
        importers = {}
        definers = {}
        callers = {}
        for rel, rec in files.items():
            if not isinstance(rec, dict):
                continue
            for tgt in rec.get("imports_resolved") or []:
                if tgt in files:
                    importers.setdefault(tgt, set()).add(rel)
            for nm in rec.get("names") or []:
                definers.setdefault(nm, []).append(rel)
            for c in rec.get("calls") or []:
                callers.setdefault(c, set()).add(rel)

        def _neighbors(rel):
            rec = files.get(rel) or {}
            out = set()
            for tgt in rec.get("imports_resolved") or []:
                if tgt in files:
                    out.add(tgt)
            out.update(importers.get(rel) or set())
            for c in rec.get("calls") or []:
                for dep in definers.get(c) or []:
                    if dep != rel:
                        out.add(dep)
            for nm in rec.get("names") or []:
                for caller in callers.get(nm) or set():
                    if caller != rel:
                        out.add(caller)
            return out

        ordered = list(known)
        visited = set(known)
        frontier = list(known)
        for _ in range(hops):
            hop_set = set()
            for rel in frontier:
                hop_set.update(_neighbors(rel))
            hop_set -= visited
            nxt = sorted(hop_set)
            if not nxt:
                break
            visited.update(nxt)
            ordered.extend(nxt)
            frontier = nxt
        lines = []
        for rel in ordered:
            rec = files.get(rel) or {}
            for sig in rec.get("sigs") or []:
                lines.append(rel + ": " + str(sig))
        out = "\n".join(lines)
        if len(out) > max_chars:
            keep = max(max_chars - len(MIDDLE_SEPARATOR), 0)
            out = out[:keep] + MIDDLE_SEPARATOR
        return out
    except Exception:
        return ""
