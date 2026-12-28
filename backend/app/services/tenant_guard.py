"""Fail-closed model-level SQLAlchemy tenant ownership & FK isolation guard.

Eliminates reliance on fragile request-body field-name allowlists by:
1. Building a deterministic Table -> Site ownership graph from ``Base.metadata``
   at startup (every ORM table must be in ``GLOBAL_TABLES`` or resolve to
   ``sites.site_id`` via direct column or FK hop chain).
2. Enforcing write/update/delete ownership and dynamic **all-ForeignKey**
   same-site integrity inside ``Session.before_flush``.
3. Enforcing read isolation on tenant-scoped ORM ``SELECT`` queries inside
   ``Session.do_orm_execute`` via SQLAlchemy Core ``with_loader_criteria``.

System/CLI/Alembic sessions without bound tenant context (or explicit
``tenant_bypass(db)`` blocks) are unaffected.
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import copy as _copy
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Set, Tuple

from fastapi import HTTPException, status
import re as _re
from sqlalchemy import Table, and_, event, inspect as sa_inspect, select
from sqlalchemy.orm import Session, with_loader_criteria
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BindParameter, ColumnClause, TextClause
from sqlalchemy.sql.selectable import (
    Alias,
    CompoundSelect,
    FromGrouping,
    Join,
    Select,
    TableClause,
    TextAsFrom,
)

from ..database import Base

# Truly global/auth/system tables not scoped to a single tenant site.
GLOBAL_TABLES: FrozenSet[str] = frozenset(
    {
        "alembic_version",
        "audit_logs",
        "auth_rate_limit_events",
        "precedence_templates",
        "roles",
        "sites",
        "transport_time_models",
        "user_roles",
        "user_sessions",
        "user_site_access",
        "users",
    }
)

# Tables where `site_id` is nullable (no site-scoped rows should be written by
# non-admin users with site_id=None).
_OPTIONAL_SITE_TABLES: FrozenSet[str] = frozenset()

_TENANT_USER_KEY = "tenant_user"
_TENANT_SITES_KEY = "authorized_sites"
_TENANT_BYPASS_KEY = "tenant_bypass_depth"

_GUARD_REGISTERED = False

# Map table_name -> list of (fk_col_name, parent_table_name, parent_pk_col_name)
# representing the shortest hop chain from table_name to a table with `site_id`.
_OWNERSHIP_PATHS: Optional[Dict[str, List[Tuple[str, str, str]]]] = None
_TABLE_TO_MODEL: Optional[Dict[str, Any]] = None


def _build_table_to_model() -> Dict[str, Any]:
    mapping: Dict[str, Any] = {}
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        tbl = getattr(cls, "__table__", None)
        if tbl is not None:
            mapping[tbl.name] = cls
    return mapping


def _single_pk_col(table: Table) -> Optional[str]:
    pks = [c.name for c in table.primary_key.columns]
    return pks[0] if len(pks) == 1 else None


def _compute_ownership_paths() -> Dict[str, List[Tuple[str, str, str]]]:
    """Compute shortest FK path from each tenant table to a direct ``site_id`` table."""
    tables = Base.metadata.tables
    paths: Dict[str, List[Tuple[str, str, str]]] = {}

    # Seed: all non-global tables with a direct `site_id` column.
    queue: deque[str] = deque()
    for name, tbl in tables.items():
        if name in GLOBAL_TABLES:
            continue
        if "site_id" in tbl.c:
            paths[name] = []
            queue.append(name)

    # Reverse BFS over FK edges preferring NON-NULLABLE FKs so child tables
    # never resolve ownership through optional/nullable foreign keys (e.g.
    # FlowNode must resolve via `network_id`, NOT nullable `operating_resource_id`).
    reverse_edges: Dict[str, List[Tuple[int, str, str, str]]] = {}
    for name, tbl in tables.items():
        if name in GLOBAL_TABLES:
            continue
        for col in tbl.columns:
            for fk in col.foreign_keys:
                parent_tbl = fk.column.table.name
                parent_col = fk.column.name
                if parent_tbl in GLOBAL_TABLES:
                    continue
                nullable_rank = 1 if col.nullable else 0
                reverse_edges.setdefault(parent_tbl, []).append(
                    (nullable_rank, name, col.name, parent_col)
                )

    for k in reverse_edges:
        reverse_edges[k].sort(key=lambda item: (item[0], item[1], item[2]))

    # Two-phase BFS: first using ONLY non-nullable FKs, then fill any remaining
    # unreachable tables with nullable FKs.
    for max_rank in (0, 1):
        changed = True
        while changed:
            changed = False
            for parent in list(paths.keys()):
                for nrank, child, fk_col, parent_col in reverse_edges.get(parent, []):
                    if nrank > max_rank:
                        continue
                    if child not in paths:
                        paths[child] = [(fk_col, parent, parent_col)] + paths[parent]
                        changed = True
            if max_rank == 0:
                while queue:
                    parent = queue.popleft()
                    for nrank, child, fk_col, parent_col in reverse_edges.get(parent, []):
                        if nrank > 0:
                            continue
                        if child not in paths:
                            paths[child] = [(fk_col, parent, parent_col)] + paths[parent]
                            queue.append(child)

    return paths


def get_ownership_paths() -> Dict[str, List[Tuple[str, str, str]]]:
    """Return cached table-to-site ownership paths."""
    global _OWNERSHIP_PATHS
    if _OWNERSHIP_PATHS is None:
        _OWNERSHIP_PATHS = _compute_ownership_paths()
    return _OWNERSHIP_PATHS


def get_table_to_model() -> Dict[str, Any]:
    """Return cached mapping from table name to mapped ORM class."""
    global _TABLE_TO_MODEL
    if _TABLE_TO_MODEL is None:
        _TABLE_TO_MODEL = _build_table_to_model()
    return _TABLE_TO_MODEL


def verify_all_tables_mapped() -> List[str]:
    """Return list of ORM tables that are neither global nor mapped to ``sites.site_id``."""
    paths = get_ownership_paths()
    unmapped = [
        name
        for name in sorted(Base.metadata.tables.keys())
        if name not in GLOBAL_TABLES and name not in paths
    ]
    return unmapped


def bind_tenant_session(db: Session, user: Any) -> None:
    """Attach authenticated tenant context to an ORM session."""
    db.info[_TENANT_USER_KEY] = user
    if getattr(user, "is_admin", False):
        db.info[_TENANT_SITES_KEY] = None
    else:
        raw_sites = getattr(user, "site_access", None) or ()
        db.info[_TENANT_SITES_KEY] = frozenset(str(s) for s in raw_sites if s)


def unbind_tenant_session(db: Session) -> None:
    """Remove tenant context from an ORM session."""
    db.info.pop(_TENANT_USER_KEY, None)
    db.info.pop(_TENANT_SITES_KEY, None)
    db.info.pop(_TENANT_BYPASS_KEY, None)


@contextmanager
def tenant_bypass(db: Session) -> Iterator[Session]:
    """Temporarily bypass session tenant guard for internal ownership lookups."""
    depth = int(db.info.get(_TENANT_BYPASS_KEY, 0))
    db.info[_TENANT_BYPASS_KEY] = depth + 1
    try:
        yield db
    finally:
        if depth <= 0:
            db.info.pop(_TENANT_BYPASS_KEY, None)
        else:
            db.info[_TENANT_BYPASS_KEY] = depth


def _is_guarded(session: Session) -> Tuple[bool, Optional[FrozenSet[str]]]:
    if int(session.info.get(_TENANT_BYPASS_KEY, 0)) > 0:
        return False, None
    if _TENANT_SITES_KEY not in session.info:
        return False, None
    sites = session.info.get(_TENANT_SITES_KEY)
    if sites is None:
        # Admin user — full access.
        return False, None
    return True, sites


def _lookup_pending_row(
    session: Session, table_name: str, pk_col: str, pk_val: Any
) -> Optional[Any]:
    """Find an in-flight ORM instance matching (table_name, pk_col == pk_val)."""
    if pk_val is None:
        return None
    for obj in session.new:
        tbl = getattr(obj, "__table__", None)
        if tbl is not None and tbl.name == table_name:
            if getattr(obj, pk_col, None) == pk_val:
                return obj
    for obj in session.identity_map.values():
        tbl = getattr(obj, "__table__", None)
        if tbl is not None and tbl.name == table_name:
            if getattr(obj, pk_col, None) == pk_val:
                return obj
    return None


def _resolve_table_row_site(
    session: Session,
    table_name: str,
    pk_col: str,
    pk_val: Any,
    visited: Optional[Set[Tuple[str, str, str]]] = None,
    db_only: bool = False,
) -> Optional[str]:
    """Resolve owning ``site_id`` for ``table_name`` row identified by ``pk_col=pk_val``."""
    if pk_val is None or table_name in GLOBAL_TABLES:
        return None
    key = (table_name, pk_col, str(pk_val))
    if visited is None:
        visited = set()
    if key in visited:
        return None
    visited.add(key)

    tbl = Base.metadata.tables.get(table_name)
    if tbl is None or pk_col not in tbl.c:
        return None

    paths = get_ownership_paths()
    path = paths.get(table_name)
    if path is None:
        return None

    # Fast path: direct `site_id` column on target table.
    if "site_id" in tbl.c:
        if not db_only:
            pending = _lookup_pending_row(session, table_name, pk_col, pk_val)
            if pending is not None:
                sid = getattr(pending, "site_id", None)
                if sid is not None:
                    return str(sid)
        stmt = select(tbl.c.site_id).where(tbl.c[pk_col] == pk_val).limit(1)
        row = session.execute(stmt, execution_options={"tenant_bypass": True}).first()
        return str(row[0]) if row and row[0] is not None else None

    # Indirect path: follow first hop to parent table.
    fk_col, parent_tbl, parent_col = path[0]
    fk_val: Any = None
    if not db_only:
        pending = _lookup_pending_row(session, table_name, pk_col, pk_val)
        if pending is not None:
            fk_val = getattr(pending, fk_col, None)
            if fk_val is None:
                # Try already-loaded relationship attribute if FK scalar not populated yet.
                pending_loaded = sa_inspect(pending).dict
                for rel in pending.__mapper__.relationships:
                    if rel.target.name == parent_tbl and rel.key in pending_loaded:
                        rel_obj = pending_loaded.get(rel.key)
                        if rel_obj is not None:
                            return _resolve_instance_site(session, rel_obj, visited)
    if fk_val is None:
        stmt = select(tbl.c[fk_col]).where(tbl.c[pk_col] == pk_val).limit(1)
        row = session.execute(stmt, execution_options={"tenant_bypass": True}).first()
        fk_val = row[0] if row else None
    if fk_val is None:
        return None
    return _resolve_table_row_site(session, parent_tbl, parent_col, fk_val, visited, db_only=db_only)


def _resolve_instance_site(
    session: Session,
    obj: Any,
    visited: Optional[Set[Tuple[str, str, str]]] = None,
) -> Optional[str]:
    """Resolve owning ``site_id`` for an ORM instance (pending, dirty, or deleted)."""
    tbl = getattr(obj, "__table__", None)
    if tbl is None or tbl.name in GLOBAL_TABLES:
        return None
    if "site_id" in tbl.c:
        sid = getattr(obj, "site_id", None)
        return str(sid) if sid is not None else None

    paths = get_ownership_paths()
    path = paths.get(tbl.name)
    if not path:
        return None

    fk_col, parent_tbl, parent_col = path[0]
    fk_val = getattr(obj, fk_col, None)
    if fk_val is None:
        # Check already-loaded in-flight relationship objects (avoid lazy loads).
        obj_loaded = sa_inspect(obj).dict
        for rel in obj.__mapper__.relationships:
            if rel.target.name == parent_tbl and rel.key in obj_loaded:
                rel_obj = obj_loaded.get(rel.key)
                if rel_obj is not None:
                    return _resolve_instance_site(session, rel_obj, visited)
        return None
    return _resolve_table_row_site(session, parent_tbl, parent_col, fk_val, visited)


def _row_exists_in_pending_or_db(
    session: Session, table_name: str, pk_col: str, pk_val: Any
) -> bool:
    if _lookup_pending_row(session, table_name, pk_col, pk_val) is not None:
        return True
    tbl = Base.metadata.tables.get(table_name)
    if tbl is None or pk_col not in tbl.c:
        return False
    stmt = select(tbl.c[pk_col]).where(tbl.c[pk_col] == pk_val).limit(1)
    return session.execute(stmt, execution_options={"tenant_bypass": True}).first() is not None


def _verify_scalar_fks(
    session: Session,
    obj: Any,
    tbl: Table,
    obj_site_id: str,
    authorized_sites: FrozenSet[str],
) -> None:
    """Dynamically verify EVERY populated ForeignKey column belongs to obj's authorized site."""
    for col in tbl.columns:
        if not col.foreign_keys:
            continue
        val = getattr(obj, col.name, None)
        if val is None:
            continue
        for fk in col.foreign_keys:
            target_tbl = fk.column.table.name
            target_col = fk.column.name
            if target_tbl == "sites":
                if str(val) not in authorized_sites or str(val) != obj_site_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied to site {val}",
                    )
                continue
            if target_tbl in GLOBAL_TABLES:
                continue
            if not _row_exists_in_pending_or_db(session, target_tbl, target_col, val):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Referenced {target_tbl} record '{val}' does not exist",
                )
            target_site_id = _resolve_table_row_site(
                session, target_tbl, target_col, val
            )
            if target_site_id is None or target_site_id not in authorized_sites:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Access denied: cross-tenant reference on "
                        f"{tbl.name}.{col.name}"
                    ),
                )
            if target_site_id != obj_site_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Cross-site reference forbidden on {tbl.name}.{col.name} "
                        f"(expected site {obj_site_id})"
                    ),
                )


def _verify_loaded_relationships(
    session: Session,
    obj: Any,
    tbl: Table,
    obj_site_id: Optional[str],
    authorized_sites: FrozenSet[str],
    paths: Dict[str, List[Tuple[str, str, str]]],
) -> None:
    """SEC-R2: Verify already-loaded ORM relationship targets without triggering lazy loads."""
    state = sa_inspect(obj)
    loaded = state.dict
    for rel in state.mapper.relationships:
        if rel.key not in loaded:
            continue
        raw_val = loaded[rel.key]
        if raw_val is None:
            continue
        targets = list(raw_val) if rel.uselist else [raw_val]
        for rel_obj in targets:
            if rel_obj is None:
                continue
            rel_tbl = getattr(rel_obj, "__table__", None)
            if rel_tbl is None or rel_tbl.name in GLOBAL_TABLES:
                continue
            if rel_tbl.name == "sites":
                rel_site = getattr(rel_obj, "site_id", None)
                rel_site_str = str(rel_site) if rel_site is not None else None
            elif rel_tbl.name in paths:
                rel_site_str = _resolve_instance_site(session, rel_obj)
            else:
                continue
            if rel_site_str is None or rel_site_str not in authorized_sites:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Access denied: cross-tenant relationship on "
                        f"{tbl.name}.{rel.key}"
                    ),
                )
            if obj_site_id is not None and rel_site_str != obj_site_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Cross-site relationship forbidden on {tbl.name}.{rel.key} "
                        f"(expected site {obj_site_id})"
                    ),
                )


def _before_flush_tenant_guard(
    session: Session, _flush_context: Any, _instances: Any
) -> None:
    """Enforce object-level site ownership, loaded relationships, and scalar FK isolation."""
    guarded, authorized_sites = _is_guarded(session)
    if not guarded or authorized_sites is None:
        return

    with tenant_bypass(session):
        deleted_set = set(session.deleted)
        touched = list(session.new) + list(session.dirty) + list(session.deleted)
        paths = get_ownership_paths()

        for obj in touched:
            tbl = getattr(obj, "__table__", None)
            if tbl is None:
                continue
            if tbl.name == "sites":
                # SEC-F01: Non-admin guarded sessions cannot create/modify/delete foreign Site rows.
                s_id = getattr(obj, "site_id", None)
                if not s_id or str(s_id) not in authorized_sites:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied to site {s_id}",
                    )
                continue
            if tbl.name in GLOBAL_TABLES:
                continue
            if tbl.name not in paths:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Tenant ownership undefined for table '{tbl.name}'",
                )

            # TG-07: If persistent/dirty, verify the PREVIOUS (DB-persisted) owner is authorized.
            if obj in session.dirty or obj in deleted_set:
                pk_col = _single_pk_col(tbl)
                if pk_col is not None:
                    pk_val = getattr(obj, pk_col, None)
                    if pk_val is not None:
                        prev_site = _resolve_table_row_site(session, tbl.name, pk_col, pk_val, db_only=True)
                        if prev_site is not None and prev_site not in authorized_sites:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Access denied: cannot modify foreign-tenant row in '{tbl.name}'",
                            )

            obj_site_id = _resolve_instance_site(session, obj)
            # Check loaded relationships before failing on derived site_id=None so
            # cross-site relationship assignments always raise cleanly (SEC-R2).
            if obj not in deleted_set:
                _verify_loaded_relationships(
                    session, obj, tbl, obj_site_id, authorized_sites, paths
                )
            if obj_site_id is None:
                if tbl.name in _OPTIONAL_SITE_TABLES:
                    continue
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied: missing tenant site ownership for '{tbl.name}'",
                )
            if obj_site_id not in authorized_sites:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied to site {obj_site_id}",
                )

            if obj in deleted_set:
                continue

            _verify_scalar_fks(session, obj, tbl, obj_site_id, authorized_sites)


def _after_flush_tenant_guard(session: Session, _flush_context: Any) -> None:
    """SEC-R2: Re-verify persisted scalar FKs in the same transaction after relationship sync."""
    guarded, authorized_sites = _is_guarded(session)
    if not guarded or authorized_sites is None:
        return

    with tenant_bypass(session):
        paths = get_ownership_paths()
        checked = list(session.new) + list(session.dirty)
        for obj in checked:
            if obj in session.deleted:
                continue
            tbl = getattr(obj, "__table__", None)
            if tbl is None:
                continue
            if tbl.name == "sites":
                s_id = getattr(obj, "site_id", None)
                if not s_id or str(s_id) not in authorized_sites:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied to site {s_id}",
                    )
                continue
            if tbl.name in GLOBAL_TABLES:
                continue
            if tbl.name not in paths:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Tenant ownership undefined for table '{tbl.name}'",
                )
            obj_site_id = _resolve_instance_site(session, obj)
            if obj_site_id is None:
                if tbl.name in _OPTIONAL_SITE_TABLES:
                    continue
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied: missing tenant site ownership for '{tbl.name}'",
                )
            if obj_site_id not in authorized_sites:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied to site {obj_site_id}",
                )
            _verify_scalar_fks(session, obj, tbl, obj_site_id, authorized_sites)


def _build_site_filter_expr(
    table_name: str, model_cls: Any, authorized_sites: FrozenSet[str]
):
    """Build concrete SQLAlchemy loader-criteria expression (avoids lambda caching bugs)."""
    paths = get_ownership_paths()
    tables = Base.metadata.tables
    path = paths.get(table_name)
    if path is None:
        return None
    if not path:
        return model_cls.site_id.in_(authorized_sites)

    first_fk, _, _ = path[0]
    sub_expr = None
    for idx in range(len(path) - 1, -1, -1):
        _fk_col, parent_tbl_name, parent_pk_col = path[idx]
        p_tbl = tables[parent_tbl_name]
        if idx == len(path) - 1:
            sub_expr = select(p_tbl.c[parent_pk_col]).where(
                p_tbl.c.site_id.in_(authorized_sites)
            )
        else:
            next_fk_col, _, _ = path[idx + 1]
            sub_expr = select(p_tbl.c[parent_pk_col]).where(
                p_tbl.c[next_fk_col].in_(sub_expr)
            )
    if sub_expr is None:
        return None
    return getattr(model_cls, first_fk).in_(sub_expr)


def _build_table_site_filter_expr(
    table_name: str, tbl: Any, authorized_sites: FrozenSet[str]
):
    """Build concrete SQLAlchemy Core Table-column site filter (works for bulk DML & subqueries)."""
    if table_name == "sites":
        return tbl.c.site_id.in_(authorized_sites)
    paths = get_ownership_paths()
    tables = Base.metadata.tables
    path = paths.get(table_name)
    if path is None:
        return None
    if not path:
        return tbl.c.site_id.in_(authorized_sites)

    first_fk, _, _ = path[0]
    sub_expr = None
    for idx in range(len(path) - 1, -1, -1):
        _fk_col, parent_tbl_name, parent_pk_col = path[idx]
        p_tbl = tables[parent_tbl_name]
        if idx == len(path) - 1:
            sub_expr = select(p_tbl.c[parent_pk_col]).where(
                p_tbl.c.site_id.in_(authorized_sites)
            )
        else:
            next_fk_col, _, _ = path[idx + 1]
            sub_expr = select(p_tbl.c[parent_pk_col]).where(
                p_tbl.c[next_fk_col].in_(sub_expr)
            )
    if sub_expr is None:
        return None
    return tbl.c[first_fk].in_(sub_expr)


def _resolve_bindparam_values(v: BindParameter, parameters: Any) -> Tuple[bool, List[Any], bool]:
    """Resolve a BindParameter's concrete value(s) from statement/execute parameters (TG-06)."""
    if isinstance(parameters, dict) and v.key in parameters:
        return True, [parameters[v.key]], False
    if isinstance(parameters, (list, tuple)) and parameters and all(isinstance(r, dict) for r in parameters):
        if all(v.key in r for r in parameters):
            return True, [r[v.key] for r in parameters], False
        return True, [], True
    if v.value is not None:
        return True, [v.value], False
    if v.expanding:
        return False, [], False
    # Auto-keyed literal NULL (v.unique=True) is literal None unless explicitly overridden in parameters.
    if getattr(v, "unique", False):
        return True, [None], False
    # Named bindparam whose key is absent from parameters (or positional args) — fail closed.
    if v.key and parameters is not None:
        return True, [], True
    return True, [None], False


def _extract_ownership_col_values(stmt: Any, parameters: Any, col_name: str) -> Tuple[bool, List[Any], bool]:
    """Extract literal/bound values assigned to col_name on INSERT/UPDATE.

    Returns (found, values, has_unverifiable_expr).
    """
    found = False
    values: List[Any] = []
    unverifiable = False

    stmt_vals = getattr(stmt, "_values", None)
    if stmt_vals:
        for k, v in stmt_vals.items():
            kname = getattr(k, "name", None) or (k if isinstance(k, str) else None)
            if kname != col_name:
                continue
            found = True
            if isinstance(v, BindParameter):
                _, r_vals, r_unv = _resolve_bindparam_values(v, parameters)
                values.extend(r_vals)
                if r_unv:
                    unverifiable = True
            elif hasattr(v, "__clause_element__") or hasattr(v, "_compiler_dispatch"):
                # Non-literal SQL expression (e.g. subquery/func) cannot be statically proven safe.
                unverifiable = True
            else:
                values.append(v)

    multi_vals = getattr(stmt, "_multi_values", None)
    if multi_vals:
        for row_list in multi_vals:
            row_seen = [any((getattr(k, "name", None) or (k if isinstance(k, str) else None)) == col_name for k in rd) for rd in row_list]
            if any(row_seen):
                found = True
                for rd, has_col in zip(row_list, row_seen):
                    if not has_col:
                        values.append(None)
                        unverifiable = True
                        continue
                    for k, v in rd.items():
                        kname = getattr(k, "name", None) or (k if isinstance(k, str) else None)
                        if kname != col_name:
                            continue
                        if isinstance(v, BindParameter):
                            _, r_vals, r_unv = _resolve_bindparam_values(v, parameters)
                            values.extend(r_vals)
                            if r_unv:
                                unverifiable = True
                        elif hasattr(v, "__clause_element__") or hasattr(v, "_compiler_dispatch"):
                            unverifiable = True
                        else:
                            values.append(v)

    if isinstance(parameters, dict):
        if col_name in parameters:
            found = True
            values.append(parameters[col_name])
    elif isinstance(parameters, (list, tuple)):
        if any(isinstance(r, dict) and col_name in r for r in parameters):
            found = True
            for row in parameters:
                if isinstance(row, dict) and col_name in row:
                    values.append(row[col_name])
                else:
                    # Executemany row omits ownership/FK column — fail closed via None/unverifiable.
                    values.append(None)
                    unverifiable = True

    return found, values, unverifiable


def _verify_parent_fk_ids_in_sites(
    session: Session,
    path: List[Tuple[str, str, str]],
    fk_values: List[Any],
    authorized_sites: FrozenSet[str],
    table_name: str,
) -> None:
    """Verify all non-null first-hop FK values resolve to rows inside authorized_sites."""
    tables = Base.metadata.tables
    non_null_ids = {v for v in fk_values if v is not None}
    if not non_null_ids:
        if table_name not in _OPTIONAL_SITE_TABLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: missing tenant ownership FK for '{table_name}'",
            )
        return
    if any(v is None for v in fk_values) and table_name not in _OPTIONAL_SITE_TABLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: NULL tenant ownership FK for '{table_name}'",
        )

    _first_fk, first_parent_tbl_name, first_parent_pk = path[0]
    first_parent_tbl = tables[first_parent_tbl_name]
    with tenant_bypass(session), session.no_autoflush:
        if len(path) == 1:
            rows = session.execute(
                select(first_parent_tbl.c[first_parent_pk], first_parent_tbl.c.site_id).where(
                    first_parent_tbl.c[first_parent_pk].in_(non_null_ids)
                )
            ).fetchall()
            allowed_ids = {r[0] for r in rows if str(r[1]) in authorized_sites}
        else:
            # Build nested subquery checking parent ownership chain down to site_id.
            sub_expr = None
            for idx in range(len(path) - 1, 0, -1):
                _fk_col, parent_tbl_name, parent_pk_col = path[idx]
                p_tbl = tables[parent_tbl_name]
                if idx == len(path) - 1:
                    sub_expr = select(p_tbl.c[parent_pk_col]).where(
                        p_tbl.c.site_id.in_(authorized_sites)
                    )
                else:
                    next_fk_col, _, _ = path[idx + 1]
                    sub_expr = select(p_tbl.c[parent_pk_col]).where(
                        p_tbl.c[next_fk_col].in_(sub_expr)
                    )
            next_fk_col = path[1][0]
            rows = session.execute(
                select(first_parent_tbl.c[first_parent_pk]).where(
                    first_parent_tbl.c[first_parent_pk].in_(non_null_ids),
                    first_parent_tbl.c[next_fk_col].in_(sub_expr),
                )
            ).fetchall()
            allowed_ids = {r[0] for r in rows}

    unauthorized = non_null_ids - allowed_ids
    if unauthorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cross-site ownership assignment forbidden for '{table_name}'",
        )


_ALLOWED_GUARDED_TEXT_RE = _re.compile(
    r"^\s*SELECT\s+(?:1|pg_advisory_(?:xact_)?(?:un)?lock\(\s*:[a-z_][a-z0-9_]*\s*\))\s*;?\s*$",
    _re.IGNORECASE,
)


def _iter_from_tables(fobj: Any) -> List[Tuple[str, Any]]:
    """Recursively unwrap Join, FromGrouping, and nested Alias trees into (table_name, col_holder)."""
    out: List[Tuple[str, Any]] = []
    if isinstance(fobj, FromGrouping):
        return _iter_from_tables(fobj.element)
    if isinstance(fobj, Join):
        out.extend(_iter_from_tables(fobj.left))
        out.extend(_iter_from_tables(fobj.right))
        return out
    if isinstance(fobj, Alias):
        inner = fobj.element
        while isinstance(inner, (Alias, FromGrouping)):
            inner = inner.element
        if isinstance(inner, Table):
            out.append((inner.name, fobj))
        elif isinstance(inner, Join):
            # Fail closed on Alias(Join(...)): inner table predicates cannot safely bind outside the alias.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Aliased join (join().alias()) is forbidden on tenant-scoped sessions; use subquery() instead",
            )
        return out
    if isinstance(fobj, Table):
        out.append((fobj.name, fobj))
    return out


def _verify_secondary_fks_in_dml(
    session: Session,
    stmt: Any,
    parameters: Any,
    target_tbl: Table,
    authorized_sites: FrozenSet[str],
    table_name: str,
    skip_col: Optional[str] = None,
) -> None:
    """Validate EVERY populated non-global FK column in Core INSERT/UPDATE statements."""
    for col in target_tbl.columns:
        if col.name == skip_col or not col.foreign_keys:
            continue
        for fk in col.foreign_keys:
            parent_tbl_name = fk.column.table.name
            parent_pk_col = fk.column.name
            if parent_tbl_name in GLOBAL_TABLES and parent_tbl_name != "sites":
                continue
            found, vals, unverifiable = _extract_ownership_col_values(stmt, parameters, col.name)
            if not found:
                continue
            if unverifiable:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Unverifiable FK expression on {table_name}.{col.name}",
                )
            non_null = [v for v in vals if v is not None]
            if not non_null:
                continue
            if parent_tbl_name == "sites":
                for v in non_null:
                    if str(v) not in authorized_sites:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied to site {v}",
                        )
            else:
                paths = get_ownership_paths()
                p_path = paths.get(parent_tbl_name)
                if p_path is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Tenant ownership undefined for FK target '{parent_tbl_name}'",
                    )
                hop = [(col.name, parent_tbl_name, parent_pk_col)] + p_path
                _verify_parent_fk_ids_in_sites(session, hop, non_null, authorized_sites, table_name)


def _verify_on_conflict_update(
    session: Session,
    stmt: Any,
    parameters: Any,
    target_tbl: Table,
    path: List[Tuple[str, str, str]],
    authorized_sites: FrozenSet[str],
    table_name: str,
) -> None:
    """Validate PostgreSQL ON CONFLICT DO UPDATE `set_` assignments against tenant scope."""
    post = getattr(stmt, "_post_values_clause", None)
    if post is None:
        return
    upd_vals = getattr(post, "update_values_to_set", None) or ()
    if not upd_vals:
        return
    fk_cols = {
        col.name: [(fk.column.table.name, fk.column.name) for fk in col.foreign_keys]
        for col in target_tbl.columns
        if col.foreign_keys
    }
    first_fk = path[0][0] if path else "site_id"
    paths = get_ownership_paths()
    for col_key, expr in upd_vals:
        cname = getattr(col_key, "name", None) or (col_key if isinstance(col_key, str) else None)
        if not cname:
            continue
        is_owner = cname == first_fk or (not path and cname == "site_id")
        fk_targets = fk_cols.get(cname, [])
        if not is_owner and not fk_targets:
            continue
        if isinstance(expr, BindParameter):
            _, r_vals, r_unv = _resolve_bindparam_values(expr, parameters)
            if r_unv:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Unverifiable ON CONFLICT bindparam on {table_name}.{cname}",
                )
            for val in r_vals:
                if val is None:
                    if is_owner and table_name not in _OPTIONAL_SITE_TABLES:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"NULL ownership assignment forbidden in ON CONFLICT UPDATE on '{table_name}'",
                        )
                    continue
                if not path and cname == "site_id":
                    if str(val) not in authorized_sites:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Cross-site ON CONFLICT reassignment forbidden on '{table_name}'",
                        )
                else:
                    for p_tbl, p_pk in fk_targets:
                        if p_tbl == "sites":
                            if str(val) not in authorized_sites:
                                raise HTTPException(
                                    status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"Cross-site ON CONFLICT reassignment forbidden on '{table_name}'",
                                )
                        elif p_tbl not in GLOBAL_TABLES:
                            p_path = paths.get(p_tbl)
                            if p_path is None:
                                raise HTTPException(
                                    status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"Tenant ownership undefined for '{p_tbl}'",
                                )
                            _verify_parent_fk_ids_in_sites(
                                session, [(cname, p_tbl, p_pk)] + p_path, [val], authorized_sites, table_name
                            )
        else:
            # Non-literal expression (e.g. excluded.site_id) — fail closed on ownership/FK columns.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unverifiable ON CONFLICT UPDATE assignment on {table_name}.{cname}",
            )
    # TG-03: Clone `_post_values_clause` so statement reuse never leaks tenant predicates across tenants,
    # filter nested Select subqueries inside non-FK `set_` expressions and `index_where`,
    # and AND-in tenant ownership into `update_whereclause`.
    post_copy = _copy.copy(post)
    stmt._post_values_clause = post_copy
    model_map = get_table_to_model()
    new_upd_vals = []
    mutated_vals = False
    for col_key, expr in upd_vals:
        if any(isinstance(n, Select) for n in visitors.iterate(expr)):
            expr = _apply_nested_select_site_filters(expr, model_map, paths, authorized_sites)
            mutated_vals = True
        new_upd_vals.append((col_key, expr))
    if mutated_vals:
        post_copy.update_values_to_set = new_upd_vals
    idx_where = getattr(post_copy, "inferred_target_whereclause", None)
    if idx_where is not None and any(isinstance(n, Select) for n in visitors.iterate(idx_where)):
        post_copy.inferred_target_whereclause = _apply_nested_select_site_filters(
            idx_where, model_map, paths, authorized_sites
        )
    owner_expr = _build_table_site_filter_expr(table_name, target_tbl, authorized_sites)
    if owner_expr is not None:
        existing_where = getattr(post_copy, "update_whereclause", None)
        if existing_where is not None:
            existing_where = _apply_nested_select_site_filters(
                existing_where, model_map, paths, authorized_sites
            )
            post_copy.update_whereclause = and_(existing_where, owner_expr)
        else:
            post_copy.update_whereclause = owner_expr


def _apply_nested_select_site_filters(
    stmt: Any,
    model_map: Dict[str, Any],
    paths: Dict[str, List[Tuple[str, str, str]]],
    authorized_sites: FrozenSet[str],
    skip_table: Optional[Table] = None,
) -> Any:
    """Post-order inject tenant WHERE predicates into ALL nested Select/CTE/subquery/DML FROM trees."""

    def _build_preds_for_froms(froms: Any, _skip: Optional[Table] = None) -> List[Any]:
        extra_preds: List[Any] = []
        for fobj in froms:
            for tname, col_holder in _iter_from_tables(fobj):
                if _skip is not None and col_holder is _skip:
                    continue
                if tname == "sites":
                    extra_preds.append(col_holder.c.site_id.in_(authorized_sites))
                elif tname not in GLOBAL_TABLES and tname in paths:
                    expr = _build_table_site_filter_expr(tname, col_holder, authorized_sites)
                    if expr is not None:
                        extra_preds.append(expr)
        return extra_preds

    _in_progress: Set[int] = set()
    _rewritten: Dict[int, Any] = {}

    def _inject(elem: Any) -> Any:
        if not isinstance(elem, Select):
            return None
        eid = id(elem)
        if eid in _rewritten:
            return _rewritten[eid]
        if eid in _in_progress:
            return None
        _in_progress.add(eid)
        try:
            # Post-order: rewrite ALL nested subqueries inside `elem` BEFORE adding WHERE,
            # caching rewritten nodes so shared Subquery/CTE/Select references stay filtered.
            inner = visitors.replacement_traverse(elem, {}, _inject)
            extra_preds = _build_preds_for_froms(inner.get_final_froms(), _skip=None)
            res = inner.where(*extra_preds) if extra_preds else inner
            _rewritten[eid] = res
            return res if res is not elem else None
        finally:
            _in_progress.discard(eid)

    stmt = visitors.replacement_traverse(stmt, {}, _inject)

    # Also filter top-level PostgreSQL UPDATE ... FROM / DELETE ... USING sources.
    if not isinstance(stmt, (Select, CompoundSelect)) and hasattr(stmt, "get_final_froms"):
        try:
            dml_froms = stmt.get_final_froms()
        except Exception:
            dml_froms = ()
        extra_dml_preds = _build_preds_for_froms(dml_froms, _skip=skip_table)
        if extra_dml_preds:
            stmt = stmt.where(*extra_dml_preds)

    return stmt


def _verify_insert_from_select(
    session: Session,
    stmt: Any,
    target_tbl: Table,
    sel_src: Any,
    parameters: Any,
    paths: Dict[str, List[Tuple[str, str, str]]],
    authorized_sites: FrozenSet[str],
    tname: str,
) -> None:
    """Verify destination ownership & projected FK values on INSERT ... SELECT."""
    if tname == "sites":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="INSERT ... SELECT into 'sites' is forbidden for non-admin sessions",
        )
    select_names = [
        (getattr(n, "name", None) or n) for n in (getattr(stmt, "_select_names", None) or ())
    ]
    path = paths[tname]
    owner_col = path[0][0] if path else "site_id"
    if owner_col not in select_names:
        if tname not in _OPTIONAL_SITE_TABLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: INSERT ... SELECT into '{tname}' missing '{owner_col}'",
            )
        return
    if not isinstance(sel_src, Select):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Unverifiable INSERT ... SELECT source for '{tname}'",
        )
    selected_cols = list(sel_src.selected_columns)
    if len(select_names) != len(selected_cols) or len(set(select_names)) != len(select_names):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Mismatched or duplicate column names in INSERT ... SELECT into '{tname}'",
        )
    owner_idx = select_names.index(owner_col)
    owner_expr = selected_cols[owner_idx]
    # TG-01: Must unwrap Alias to a REAL Table (never Subquery/CTE/Lateral!) and verify it's in FROM.
    def _unwrap_real_table(expr_obj: Any) -> Optional[Table]:
        src_tbl = getattr(expr_obj, "table", None)
        while isinstance(src_tbl, Alias):
            src_tbl = src_tbl.element
        return src_tbl if isinstance(src_tbl, Table) else None

    real_from_tables = {
        tbl_name for fobj in sel_src.get_final_froms() for tbl_name, _ in _iter_from_tables(fobj)
    }

    if isinstance(owner_expr, BindParameter):
        _, r_vals, r_unv = _resolve_bindparam_values(owner_expr, parameters)
        if r_unv:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unverifiable ownership bindparam in INSERT ... SELECT into '{tname}'",
            )
        for val in r_vals:
            if val is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"NULL ownership value in INSERT ... SELECT into '{tname}'",
                )
            if not path:
                if str(val) not in authorized_sites:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied to site {val}",
                    )
            else:
                _verify_parent_fk_ids_in_sites(session, path, [val], authorized_sites, tname)
    else:
        src_tbl = _unwrap_real_table(owner_expr)
        src_name = src_tbl.name if src_tbl is not None else None
        if not src_name or src_name not in real_from_tables or (src_name != "sites" and src_name not in paths):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unverifiable ownership expression in INSERT ... SELECT into '{tname}'",
            )
        src_col_name = getattr(owner_expr, "name", None)
        if not path and src_name == "sites" and src_col_name == "site_id":
            pass
        elif not path and src_col_name == "site_id" and paths.get(src_name) == []:
            pass
        elif path and src_name == path[0][1] and src_col_name == path[0][2]:
            pass
        elif path and src_name == tname and src_col_name == owner_col:
            pass
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unverifiable cross-column ownership mapping in INSERT ... SELECT into '{tname}'",
            )

    # TG-02: Validate EVERY projected secondary FK column in INSERT ... SELECT (resolving bindparams!).
    for col in target_tbl.columns:
        if col.name == owner_col or not col.foreign_keys or col.name not in select_names:
            continue
        col_idx = select_names.index(col.name)
        fk_expr = selected_cols[col_idx]
        for fk in col.foreign_keys:
            p_tbl = fk.column.table.name
            p_pk = fk.column.name
            if p_tbl in GLOBAL_TABLES and p_tbl != "sites":
                continue
            if isinstance(fk_expr, BindParameter):
                _, r_vals, r_unv = _resolve_bindparam_values(fk_expr, parameters)
                if r_unv:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Unverifiable secondary FK bindparam '{col.name}' in INSERT ... SELECT into '{tname}'",
                    )
                for val in r_vals:
                    if val is None:
                        continue
                    if p_tbl == "sites":
                        if str(val) not in authorized_sites:
                            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Access denied to site {val}")
                    else:
                        p_path = paths.get(p_tbl)
                        if p_path is None:
                            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Undefined tenant ownership for '{p_tbl}'")
                        _verify_parent_fk_ids_in_sites(session, [(col.name, p_tbl, p_pk)] + p_path, [val], authorized_sites, tname)
            else:
                fk_src_tbl = _unwrap_real_table(fk_expr)
                fk_src_name = fk_src_tbl.name if fk_src_tbl is not None else None
                fk_src_col = getattr(fk_expr, "name", None)
                if not fk_src_name or fk_src_name not in real_from_tables:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Unverifiable secondary FK '{col.name}' in INSERT ... SELECT into '{tname}'",
                    )
                if (fk_src_name == p_tbl and fk_src_col == p_pk) or (fk_src_name == tname and fk_src_col == col.name):
                    continue
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Cross-column secondary FK '{col.name}' in INSERT ... SELECT into '{tname}'",
                )


def _do_orm_execute_tenant_guard(execute_state: Any) -> None:
    """Attach tenant-isolation predicates to ORM SELECT, Core SELECT, INSERT, UPDATE, DELETE, and raw SQL."""
    if execute_state.execution_options.get("tenant_bypass"):
        return
    session = execute_state.session
    guarded, authorized_sites = _is_guarded(session)
    if not guarded or authorized_sites is None:
        return

    # Fail-closed guard against raw SQL text(), TextAsFrom, or TableClause bypasses (TG-04).
    if isinstance(execute_state.statement, TextClause):
        sql_txt = str(execute_state.statement.text or "")
        if not _ALLOWED_GUARDED_TEXT_RE.match(sql_txt):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Raw SQL execution is forbidden on tenant-scoped sessions",
            )
        return
    for _node in visitors.iterate(execute_state.statement):
        if isinstance(_node, (TextClause, TextAsFrom)):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Embedded raw SQL text() is forbidden on tenant-scoped sessions",
            )
        if isinstance(_node, TableClause) and not isinstance(_node, Table):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Raw TableClause '{_node.name}' is forbidden on tenant-scoped sessions",
            )
        if (
            isinstance(_node, ColumnClause)
            and getattr(_node, "is_literal", False)
            and getattr(_node, "table", None) is None
            and getattr(_node, "name", None) != "*"
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Embedded literal_column() SQL is forbidden on tenant-scoped sessions",
            )

    model_map = get_table_to_model()
    paths = get_ownership_paths()

    # NEW-01: Guard Core insert() / bulk_insert_mappings() / insert().from_select() / on_conflict_do_update().
    if execute_state.is_insert:
        stmt = execute_state.statement
        target_tbl = getattr(stmt, "table", None)
        if isinstance(target_tbl, Table):
            tname = target_tbl.name
            if tname == "sites":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Non-admin Core INSERT into 'sites' is forbidden",
                )
            if tname in GLOBAL_TABLES:
                if any(isinstance(n, Select) for n in visitors.iterate(stmt)):
                    execute_state.statement = _apply_nested_select_site_filters(
                        stmt, model_map, paths, authorized_sites
                    )
                return
            if tname not in paths:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Tenant ownership undefined for table '{tname}'",
                )
            sel_src = getattr(stmt, "select", None)
            if sel_src is not None:
                _verify_insert_from_select(
                    session, stmt, target_tbl, sel_src, execute_state.parameters, paths, authorized_sites, tname
                )
                filtered_sel = _apply_nested_select_site_filters(
                    sel_src, model_map, paths, authorized_sites
                )
                new_stmt = stmt.from_select(
                    getattr(stmt, "_select_names", []), filtered_sel
                )
                _verify_on_conflict_update(
                    session, new_stmt, execute_state.parameters, target_tbl, paths.get(tname, []), authorized_sites, tname
                )
                # Filter any nested Select scalar subqueries inside RETURNING / ON CONFLICT index_where.
                if any(isinstance(n, Select) for n in visitors.iterate(new_stmt)):
                    new_stmt = _apply_nested_select_site_filters(
                        new_stmt, model_map, paths, authorized_sites
                    )
                execute_state.statement = new_stmt
                return
            path = [] if tname == "sites" else paths[tname]
            skip_fk = None
            if not path:
                found, vals, unverifiable = _extract_ownership_col_values(
                    stmt, execute_state.parameters, "site_id"
                )
                if unverifiable:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Unverifiable site_id expression in INSERT into '{tname}'",
                    )
                if not found:
                    if tname not in _OPTIONAL_SITE_TABLES:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied: missing site_id in INSERT into '{tname}'",
                        )
                else:
                    for v in vals:
                        if v is None:
                            if tname not in _OPTIONAL_SITE_TABLES:
                                raise HTTPException(
                                    status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"Access denied: NULL site_id in INSERT into '{tname}'",
                                )
                        elif str(v) not in authorized_sites:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Access denied to site {v}",
                            )
                skip_fk = "site_id"
            else:
                first_fk = path[0][0]
                skip_fk = first_fk
                found, vals, unverifiable = _extract_ownership_col_values(
                    stmt, execute_state.parameters, first_fk
                )
                if unverifiable:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Unverifiable ownership FK expression in INSERT into '{tname}'",
                    )
                if found:
                    _verify_parent_fk_ids_in_sites(session, path, vals, authorized_sites, tname)
                elif tname not in _OPTIONAL_SITE_TABLES:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied: missing ownership FK '{first_fk}' in INSERT into '{tname}'",
                    )
            _verify_secondary_fks_in_dml(
                session, stmt, execute_state.parameters, target_tbl, authorized_sites, tname, skip_col=skip_fk
            )
            _verify_on_conflict_update(
                session, stmt, execute_state.parameters, target_tbl, path, authorized_sites, tname
            )
            # Filter any nested Select scalar subqueries inside INSERT ... VALUES(...).
            if any(isinstance(n, Select) for n in visitors.iterate(stmt)):
                execute_state.statement = _apply_nested_select_site_filters(
                    stmt, model_map, paths, authorized_sites
                )
        return

    # SEC-F01 / SIX-10 / NEW-03 / TG-08: Enforce tenant WHERE predicate AND validate SET ownership on bulk UPDATE/DELETE.
    if execute_state.is_update or execute_state.is_delete:
        stmt = execute_state.statement
        raw_target = getattr(stmt, "table", None)
        target_holder = raw_target
        target_tbl = raw_target
        while isinstance(target_tbl, (Alias, FromGrouping)):
            target_tbl = target_tbl.element
        if isinstance(target_tbl, Table):
            tname = target_tbl.name
            if tname == "sites":
                if execute_state.is_update:
                    found, vals, unverifiable = _extract_ownership_col_values(
                        stmt, execute_state.parameters, "site_id"
                    )
                    if unverifiable or (found and any(str(v) not in authorized_sites for v in vals)):
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Cross-site ownership reassignment forbidden",
                        )
                stmt = stmt.where(target_holder.c.site_id.in_(authorized_sites))
            elif tname in GLOBAL_TABLES:
                if any(isinstance(n, Select) for n in visitors.iterate(stmt)):
                    execute_state.statement = _apply_nested_select_site_filters(
                        stmt, model_map, paths, authorized_sites
                    )
                return
            elif tname in paths:
                skip_fk = None
                if execute_state.is_update:
                    path = paths[tname]
                    if not path:
                        skip_fk = "site_id"
                        found, vals, unverifiable = _extract_ownership_col_values(
                            stmt, execute_state.parameters, "site_id"
                        )
                        if unverifiable:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Cross-site ownership reassignment forbidden on '{tname}'",
                            )
                        if found:
                            for v in vals:
                                if v is None:
                                    if tname not in _OPTIONAL_SITE_TABLES:
                                        raise HTTPException(
                                            status_code=status.HTTP_403_FORBIDDEN,
                                            detail=f"NULL site_id assignment forbidden on '{tname}'",
                                        )
                                elif str(v) not in authorized_sites:
                                    raise HTTPException(
                                        status_code=status.HTTP_403_FORBIDDEN,
                                        detail=f"Cross-site ownership reassignment forbidden on '{tname}'",
                                    )
                    else:
                        first_fk = path[0][0]
                        skip_fk = first_fk
                        found, vals, unverifiable = _extract_ownership_col_values(
                            stmt, execute_state.parameters, first_fk
                        )
                        if unverifiable:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Unverifiable ownership FK reassignment forbidden on '{tname}'",
                            )
                        if found:
                            _verify_parent_fk_ids_in_sites(session, path, vals, authorized_sites, tname)
                    _verify_secondary_fks_in_dml(
                        session, stmt, execute_state.parameters, target_tbl, authorized_sites, tname, skip_col=skip_fk
                    )
                expr = _build_table_site_filter_expr(tname, target_holder, authorized_sites)
                if expr is not None:
                    stmt = stmt.where(expr)
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Tenant ownership undefined for table '{tname}'",
                )
        # Filter nested subqueries/CTEs AND PostgreSQL UPDATE ... FROM / DELETE ... USING sources.
        stmt = _apply_nested_select_site_filters(
            stmt, model_map, paths, authorized_sites, skip_table=target_holder if isinstance(target_tbl, Table) else None
        )
        execute_state.statement = stmt
        return

    if not execute_state.is_select:
        return

    stmt = execute_state.statement
    # Inspect ALL tables across column descriptions (guarded for CompoundSelect), joins, aliases, subqueries, and CTEs.
    target_tables: Set[str] = set()
    orm_entity_tables: Set[str] = set()
    col_descs = getattr(stmt, "column_descriptions", None) or ()
    for desc in col_descs:
        entity = desc.get("entity")
        tbl = getattr(entity, "__table__", None) if entity is not None else None
        if tbl is not None:
            target_tables.add(tbl.name)
            orm_entity_tables.add(tbl.name)
    for node in visitors.iterate(stmt):
        if isinstance(node, Table) and node.name in model_map:
            target_tables.add(node.name)

    criteria_opts = []
    for tname in target_tables:
        if tname == "sites":
            site_cls = model_map.get("sites")
            if site_cls is not None:
                criteria_opts.append(
                    with_loader_criteria(
                        site_cls,
                        site_cls.site_id.in_(authorized_sites),
                        include_aliases=True,
                        track_closure_variables=False,
                    )
                )
            continue
        if tname in GLOBAL_TABLES or tname not in paths:
            continue
        cls = model_map.get(tname)
        if cls is None:
            continue
        expr = _build_site_filter_expr(tname, cls, authorized_sites)
        if expr is not None:
            criteria_opts.append(
                with_loader_criteria(
                    cls, expr, include_aliases=True, track_closure_variables=False
                )
            )

    # Apply explicit subquery/CTE/Join/Alias/CompoundSelect/Core-table filters whenever any
    # nested select, compound query, or non-ORM raw Core Table is present (fixes mixed ORM+Core join!).
    has_nested_select = isinstance(stmt, CompoundSelect) or any(
        isinstance(node, Select) and node is not stmt
        for node in visitors.iterate(stmt)
    )
    has_raw_core_table = bool(target_tables - orm_entity_tables)
    if (has_nested_select or not orm_entity_tables or has_raw_core_table) and target_tables:
        stmt = _apply_nested_select_site_filters(stmt, model_map, paths, authorized_sites)
    if criteria_opts and hasattr(stmt, "options"):
        stmt = stmt.options(*criteria_opts)
    execute_state.statement = stmt


_ORIG_BULK_INSERT_MAPPINGS = Session.bulk_insert_mappings
_ORIG_BULK_UPDATE_MAPPINGS = Session.bulk_update_mappings
_ORIG_BULK_SAVE_OBJECTS = Session.bulk_save_objects


def _check_mapping_secondary_fks(
    session: Session, tbl: Table, rows: List[Any], authorized_sites: FrozenSet[str], skip_col: Optional[str] = None
) -> None:
    paths = get_ownership_paths()
    for col in tbl.columns:
        if col.name == skip_col or not col.foreign_keys:
            continue
        vals = [r.get(col.name) for r in rows if isinstance(r, dict) and col.name in r and r.get(col.name) is not None]
        if not vals:
            continue
        for fk in col.foreign_keys:
            p_tbl = fk.column.table.name
            p_pk = fk.column.name
            if p_tbl == "sites":
                for v in vals:
                    if str(v) not in authorized_sites:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied to site {v}",
                        )
            elif p_tbl not in GLOBAL_TABLES:
                p_path = paths.get(p_tbl)
                if p_path is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Tenant ownership undefined for FK target '{p_tbl}'",
                    )
                _verify_parent_fk_ids_in_sites(
                    session, [(col.name, p_tbl, p_pk)] + p_path, vals, authorized_sites, tbl.name
                )


def _guarded_bulk_insert_mappings(self: Session, mapper: Any, mappings: Any, *args: Any, **kwargs: Any):
    """NEW-01: Enforce tenant site/FK ownership (incl. secondary FKs) on Session.bulk_insert_mappings()."""
    guarded, authorized_sites = _is_guarded(self)
    if guarded and authorized_sites is not None:
        mapped_cls = mapper if hasattr(mapper, "__table__") else getattr(mapper, "class_", None)
        tbl = getattr(mapped_cls, "__table__", None) if mapped_cls is not None else None
        if isinstance(tbl, Table):
            tname = tbl.name
            if tname == "sites":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Non-admin bulk_insert_mappings into 'sites' is forbidden",
                )
            if tname not in GLOBAL_TABLES:
                paths = get_ownership_paths()
                if tname not in paths:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Tenant ownership undefined for table '{tname}'",
                    )
                path = paths[tname]
                rows = list(mappings) if not isinstance(mappings, list) else mappings
                if not path:
                    for row in rows:
                        sid = row.get("site_id") if isinstance(row, dict) else None
                        if sid is None:
                            if tname not in _OPTIONAL_SITE_TABLES:
                                raise HTTPException(
                                    status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"Access denied: missing site_id in bulk insert into '{tname}'",
                                )
                        elif str(sid) not in authorized_sites:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Access denied to site {sid}",
                            )
                    _check_mapping_secondary_fks(self, tbl, rows, authorized_sites, skip_col="site_id")
                else:
                    first_fk = path[0][0]
                    fk_vals = [row.get(first_fk) if isinstance(row, dict) else None for row in rows]
                    _verify_parent_fk_ids_in_sites(self, path, fk_vals, authorized_sites, tname)
                    _check_mapping_secondary_fks(self, tbl, rows, authorized_sites, skip_col=first_fk)
                mappings = rows
    return _ORIG_BULK_INSERT_MAPPINGS(self, mapper, mappings, *args, **kwargs)


def _guarded_bulk_update_mappings(self: Session, mapper: Any, mappings: Any, *args: Any, **kwargs: Any):
    """Enforce tenant site/FK ownership on existing rows & updated values in Session.bulk_update_mappings()."""
    guarded, authorized_sites = _is_guarded(self)
    if guarded and authorized_sites is not None:
        mapped_cls = mapper if hasattr(mapper, "__table__") else getattr(mapper, "class_", None)
        tbl = getattr(mapped_cls, "__table__", None) if mapped_cls is not None else None
        if isinstance(tbl, Table):
            tname = tbl.name
            if tname == "sites":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Non-admin bulk_update_mappings on 'sites' is forbidden",
                )
            if tname not in GLOBAL_TABLES:
                paths = get_ownership_paths()
                if tname not in paths:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Tenant ownership undefined for table '{tname}'",
                    )
                rows = list(mappings) if not isinstance(mappings, list) else mappings
                pk_col = _single_pk_col(tbl)
                if pk_col is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"bulk_update_mappings forbidden on composite-PK table '{tname}'",
                    )
                # 1. Verify every target row currently belongs to authorized_sites (no_autoflush prevents bypass!).
                with tenant_bypass(self), self.no_autoflush:
                    for row in rows:
                        if not isinstance(row, dict) or pk_col not in row:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Missing PK '{pk_col}' in bulk_update_mappings on '{tname}'",
                            )
                        pk_val = row[pk_col]
                        row_site = _resolve_table_row_site(self, tname, pk_col, pk_val, db_only=True)
                        if row_site is None or row_site not in authorized_sites:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Access denied: cross-site bulk update on '{tname}'",
                            )
                        # 2. If ownership col (site_id or indirect first_fk) is updated, reject NULL/foreign (TG-09).
                        path = paths[tname]
                        owner_col = path[0][0] if path else "site_id"
                        if owner_col in row:
                            new_owner = row[owner_col]
                            if new_owner is None and tname not in _OPTIONAL_SITE_TABLES:
                                raise HTTPException(
                                    status_code=status.HTTP_403_FORBIDDEN,
                                    detail=f"NULL {owner_col} assignment forbidden on '{tname}'",
                                )
                            if new_owner is not None:
                                if not path and str(new_owner) not in authorized_sites:
                                    raise HTTPException(
                                        status_code=status.HTTP_403_FORBIDDEN,
                                        detail=f"Cross-site reassignment forbidden on '{tname}'",
                                    )
                                if path:
                                    _verify_parent_fk_ids_in_sites(self, path, [new_owner], authorized_sites, tname)
                    _check_mapping_secondary_fks(
                        self, tbl, rows, authorized_sites, skip_col=(paths[tname][0][0] if paths[tname] else "site_id")
                    )
                mappings = rows
    return _ORIG_BULK_UPDATE_MAPPINGS(self, mapper, mappings, *args, **kwargs)


def _guarded_bulk_save_objects(self: Session, objects: Any, *args: Any, **kwargs: Any):
    """Enforce tenant site/FK ownership on Session.bulk_save_objects()."""
    guarded, authorized_sites = _is_guarded(self)
    if guarded and authorized_sites is not None:
        objs = list(objects)
        paths = get_ownership_paths()
        with tenant_bypass(self), self.no_autoflush:
            for obj in objs:
                tbl = getattr(obj, "__table__", None)
                if tbl is None:
                    continue
                if tbl.name == "sites":
                    s_id = getattr(obj, "site_id", None)
                    if not s_id or str(s_id) not in authorized_sites:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied to site {s_id}",
                        )
                    continue
                if tbl.name in GLOBAL_TABLES:
                    continue
                if tbl.name not in paths:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Tenant ownership undefined for table '{tbl.name}'",
                    )
                # TG-07: Check persisted DB row owner for existing PKs + loaded relationships.
                pk_col = _single_pk_col(tbl)
                if pk_col is not None:
                    pk_val = getattr(obj, pk_col, None)
                    if pk_val is not None:
                        prev_site = _resolve_table_row_site(self, tbl.name, pk_col, pk_val, db_only=True)
                        if prev_site is not None and prev_site not in authorized_sites:
                            raise HTTPException(
                                status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Access denied: bulk_save_objects cannot modify foreign-tenant row in '{tbl.name}'",
                            )
                obj_site_id = _resolve_instance_site(self, obj)
                _verify_loaded_relationships(self, obj, tbl, obj_site_id, authorized_sites, paths)
                if obj_site_id is None:
                    if tbl.name in _OPTIONAL_SITE_TABLES:
                        continue
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied: missing tenant site ownership for '{tbl.name}'",
                    )
                if obj_site_id not in authorized_sites:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied to site {obj_site_id}",
                    )
                _verify_scalar_fks(self, obj, tbl, obj_site_id, authorized_sites)
        objects = objs
    return _ORIG_BULK_SAVE_OBJECTS(self, objects, *args, **kwargs)


def register_tenant_guard() -> None:
    """Idempotently register SQLAlchemy Session tenant listeners and bulk-DML guards."""
    global _GUARD_REGISTERED
    if _GUARD_REGISTERED:
        return
    event.listen(Session, "before_flush", _before_flush_tenant_guard)
    event.listen(Session, "after_flush", _after_flush_tenant_guard)
    event.listen(Session, "do_orm_execute", _do_orm_execute_tenant_guard)
    Session.bulk_insert_mappings = _guarded_bulk_insert_mappings  # type: ignore[method-assign]
    Session.bulk_update_mappings = _guarded_bulk_update_mappings  # type: ignore[method-assign]
    Session.bulk_save_objects = _guarded_bulk_save_objects  # type: ignore[method-assign]
    _GUARD_REGISTERED = True
