"""T4 tests: repo_map.py - AST repo-map context builder.

Frozen API (tasks.json T4, ARCHITECTURE.md §3.5.1):
build_repo_map(root, include_globs=('*',.py'), exclude_dirs=(...), max_chars=12000) -> str.
Filesystem reads only; tmp_path trees; no subprocess/network/sleeps.
"""
import repo_map

MOD_PY = '''\
"""Module docstring."""

CONST: int = 5


class Greeter(Base):
    """Says hello.

    More doc lines here."""

    def greet(self, name: str) -> str:
        """Greet someone."""
        return name


def helper(a: int, b: str = "x") -> bool:
    """Helper doc."""
    return True


async def coro(values: list[int]) -> int:
    """Awaitable helper."""
    return len(values)


def kwonly(a, *, b: int = 2, **kwargs) -> None:
    """Kw-only doc."""


def posonly(a, /, b=1):
    """Pos-only doc."""
'''

OTHER_PY = "VALUE: int = 1\n"
BROKEN_PY = "def broken(:\n"


def _tree(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "mod.py").write_text(MOD_PY, encoding="utf-8")
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "other.py").write_text(OTHER_PY, encoding="utf-8")
    (root / "broken.py").write_text(BROKEN_PY, encoding="utf-8")
    (root / "README.md").write_text("# readme\n", encoding="utf-8")
    (root / ".venv").mkdir()
    (root / ".venv" / "skipme.py").write_text("Z: int = 1\n", encoding="utf-8")
    cache = root / "pkg" / "__pycache__"
    cache.mkdir()
    (cache / "cached.py").write_text("Y: int = 2\n", encoding="utf-8")
    deep = root / "pkg" / ".git"
    deep.mkdir()
    (deep / "deep.py").write_text("Z3: int = 3\n", encoding="utf-8")
    build = root / "build"
    build.mkdir()
    (build / "deep2.py").write_text("W4: int = 4\n", encoding="utf-8")
    return root


def test_map_renders_top_level_contract(tmp_path):
    m = repo_map.build_repo_map(_tree(tmp_path))
    assert "## pkg/mod.py" in m
    assert "class Greeter(Base):" in m
    assert '    """Says hello."""' in m
    assert "    def greet(self, name: str) -> str:" in m
    assert '        """Greet someone."""' in m
    assert "def helper(a: int, b: str = 'x') -> bool:" in m
    assert '    """Helper doc."""' in m
    assert "CONST: int = 5" in m
    assert "async def coro(values: list[int]) -> int:" in m
    assert "def kwonly(a, *, b: int = 2, **kwargs) -> None:" in m
    assert "def posonly(a, /, b=1):" in m


def test_map_skips_broken_and_excluded(tmp_path):
    m = repo_map.build_repo_map(_tree(tmp_path))
    assert "broken" not in m
    assert "skipme" not in m
    assert "Z: int = 1" not in m
    assert "Y: int = 2" not in m
    assert "Z3: int = 3" not in m
    assert "W4: int = 4" not in m
    assert "README" not in m
    assert ".venv" not in m
    assert "__pycache__" not in m
    # empty file (no renderable definitions) contributes nothing
    assert "__init__" not in m


def test_map_other_module(tmp_path):
    m = repo_map.build_repo_map(_tree(tmp_path))
    assert "## other.py" in m
    assert "VALUE: int = 1" in m


def test_map_docstring_first_line_only(tmp_path):
    m = repo_map.build_repo_map(_tree(tmp_path))
    assert "Says hello." in m
    assert "More doc lines here." not in m


def test_map_deterministic(tmp_path):
    root = _tree(tmp_path)
    assert repo_map.build_repo_map(root) == repo_map.build_repo_map(root)


def test_map_glob_filtering(tmp_path):
    root = _tree(tmp_path)
    m = repo_map.build_repo_map(root, include_globs=("pkg/*.py",))
    assert "## pkg/mod.py" in m
    assert "## other.py" not in m


def test_map_exclude_dirs_override(tmp_path):
    root = _tree(tmp_path)
    m = repo_map.build_repo_map(root, exclude_dirs=("nonexistent",))
    assert "Z: int = 1" in m   # .venv no longer excluded
    assert "Y: int = 2" in m   # __pycache__ no longer excluded
    assert "Z3: int = 3" in m  # .git no longer excluded


def test_map_max_chars_clipping(tmp_path):
    m = repo_map.build_repo_map(_tree(tmp_path), max_chars=60)
    assert len(m) <= 60
    assert "\n... [middle truncated] ...\n" in m


def test_map_max_chars_large_unchanged(tmp_path):
    root = _tree(tmp_path)
    full = repo_map.build_repo_map(root)
    m = repo_map.build_repo_map(root, max_chars=10_000_000)
    assert m == full
    assert "[middle truncated]" not in m


def test_map_empty_root(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert repo_map.build_repo_map(empty) == ""


def test_map_never_raises_on_broken_source(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    (root / "a.py").write_text("def (:\n\x00", encoding="utf-8")
    (root / "b.py").write_text("x: int = 1\n", encoding="utf-8")
    m = repo_map.build_repo_map(root)
    assert "a.py" not in m
    assert "x: int = 1" in m
