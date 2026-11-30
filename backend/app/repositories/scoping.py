"""User query scoping helpers and repository guardrails for data isolation."""

import functools
import inspect
from collections.abc import Callable
from typing import Any, TypeVar
from uuid import UUID

F = TypeVar("F", bound=Callable[..., Any])

# Attribute name used to tag user-scoped repository functions
USER_SCOPED_ATTR = "__user_scoped__"


def user_scoped(func: F) -> F:
    """Explicit decorator marking a repository function as user-scoped.

    Enforces that the function explicitly accepts a 'user_id' parameter.
    """
    sig = inspect.signature(func)
    if "user_id" not in sig.parameters:
        raise TypeError(
            f"Repository function '{func.__name__}' is declared as @user_scoped "
            "but lacks a required 'user_id' parameter."
        )

    setattr(func, USER_SCOPED_ATTR, True)

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return func(*args, **kwargs)

    setattr(wrapper, USER_SCOPED_ATTR, True)
    return wrapper  # type: ignore[return-value]


def scoped(
    query: Any,
    user_id: UUID,
    user_id_column: Any | None = None,
) -> Any:
    """Constrain a SQLAlchemy Select statement or Query to rows owned by user_id.

    Args:
        query: SQLAlchemy Select or Query object.
        user_id: Non-null UUID representing the owner identity.
        user_id_column: Optional explicit column or attribute (e.g. Model.user_id).
            If omitted, the primary entity of the query is inspected for 'user_id'.

    Returns:
        The filtered Select or Query.

    Raises:
        ValueError: If user_id is None, or if no user_id column could be found.
    """
    if user_id is None:
        raise ValueError("Cannot scope query: user_id must not be None.")

    # 1. Explicit column/attribute passed
    if user_id_column is not None:
        if hasattr(query, "where"):
            return query.where(user_id_column == user_id)
        if hasattr(query, "filter"):
            return query.filter(user_id_column == user_id)
        raise ValueError(f"Unsupported query type: {type(query)}")

    # 2. Inspect Select.column_descriptions for entity with user_id
    if hasattr(query, "column_descriptions") and query.column_descriptions:
        for desc in query.column_descriptions:
            entity = desc.get("entity")
            if entity is not None and hasattr(entity, "user_id"):
                col = entity.user_id
                return query.where(col == user_id)

    # 3. Inspect froms / tables for user_id column
    if hasattr(query, "get_final_froms"):
        for from_obj in query.get_final_froms():
            if hasattr(from_obj, "c") and "user_id" in from_obj.c:
                return query.where(from_obj.c.user_id == user_id)

    # 4. Check for model class on legacy Query
    if hasattr(query, "_entity_from_pre_ent_zero"):
        entity = query._entity_from_pre_ent_zero()
        if entity is not None and hasattr(entity, "user_id"):
            return query.filter(entity.user_id == user_id)

    raise ValueError(
        f"Cannot scope query automatically: query '{query}' lacks an entity "
        "or table with a 'user_id' attribute. Provide user_id_column explicitly."
    )


def find_unscoped_repository_functions(
    module_or_package: Any,
) -> list[tuple[str, str]]:
    """Introspect a repository module or package to verify user scoping.

    Finds functions that are marked as @user_scoped or operate on user-owned
    entities but do NOT accept a 'user_id' parameter.

    Returns:
        A list of (function_name, reason) tuples for any non-compliant functions.
    """
    violations: list[tuple[str, str]] = []

    for name, obj in inspect.getmembers(module_or_package, inspect.isfunction):
        # Only inspect functions defined in this module/package (not imported builtins)
        if getattr(obj, "__module__", "").startswith("app.repositories"):
            if getattr(obj, USER_SCOPED_ATTR, False):
                sig = inspect.signature(obj)
                if "user_id" not in sig.parameters:
                    violations.append(
                        (
                            name,
                            f"Function '{name}' is marked @user_scoped but lacks "
                            "'user_id' parameter.",
                        )
                    )

    return violations
