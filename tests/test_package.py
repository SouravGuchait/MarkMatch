"""Import and boundary checks for the application package."""

import ast
import importlib
import pkgutil
from pathlib import Path

import app

_FORBIDDEN = frozenset(
    {
        "fastapi",
        "celery",
        "redis",
        "sqlalchemy",
        "openai",
        "langchain",
        "langgraph",
        "pinecone",
    }
)


def test_app_modules_import() -> None:
    for module in pkgutil.walk_packages(app.__path__, prefix="app."):
        importlib.import_module(module.name)


def test_domain_has_no_framework_imports() -> None:
    for path in Path("app/domain").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            assert _import_root(node) not in _FORBIDDEN


def _import_root(node: ast.AST) -> str:
    if isinstance(node, ast.Import):
        return node.names[0].name.split(".", maxsplit=1)[0]
    if isinstance(node, ast.ImportFrom) and node.module is not None:
        return node.module.split(".", maxsplit=1)[0]
    return ""
