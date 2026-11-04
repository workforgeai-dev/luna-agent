"""Fonte autoritativa dos state roots e da fronteira de workspaces (P1-C F1.1).

O executor não pode depender do `protected` opcional fornecido pelo chamador:
qualquer instância de `AgentConfig` regista aqui o state root efetivo, e
`AI_STATE`/default são incluídos para arranque e compatibilidade.

Regras:
- state root, seus ascendentes e descendentes internos (excepto
  `state/projects/**`) não são workspaces de execução;
- projetos em `state/projects/**` continuam permitidos;
- um root inválido/ambíguo falha fechado, nunca é ignorado.

O módulo não importa `AgentConfig` para evitar ciclos; `AgentConfig` chama
`register_state_root` no `__post_init__`.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path


class StateBoundaryError(RuntimeError):
    pass


_LOCK = threading.RLock()
_REGISTERED: set[Path] = set()
_DEFAULT = Path.home() / "ai" / "state"


def _resolve(raw) -> Path:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise StateBoundaryError(f"state root não absoluto: {raw}")
    try:
        return p.resolve()
    except OSError as e:
        raise StateBoundaryError(f"state root não resolvido: {raw}") from e


def register_state_root(path) -> Path:
    """Regista uma raiz efetiva (ex.: `AgentConfig(state_root=...)`)."""
    p = _resolve(path)
    if p == Path("/") or p == Path.home():
        raise StateBoundaryError(f"state root inválido: {p}")
    with _LOCK:
        _REGISTERED.add(p)
    return p


def state_roots() -> tuple[Path, ...]:
    """Todas as raízes conhecidas; falha fechado se `AI_STATE` for inválido."""
    with _LOCK:
        roots = set(_REGISTERED)
    configured = os.environ.get("AI_STATE", "").strip()
    if configured:
        roots.add(_resolve(configured))
    roots.add(_resolve(_DEFAULT))
    return tuple(sorted(roots))


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def internal_denial_reason(path, *, allow_projects: bool = True) -> str | None:
    """Recusa dentro do state root; não trata ascendentes (para allowlists)."""
    p = Path(path).expanduser()
    try:
        p = p.resolve()
    except OSError as e:
        raise StateBoundaryError(f"caminho não resolvido: {path}") from e
    for root in state_roots():
        if p == root or root in p.parents:
            rel = p.relative_to(root) if p != root else Path(".")
            if not rel.parts or rel == Path("."):
                return f"caminho dentro do state root: {p}"
            if (not allow_projects or rel.parts[0] != "projects"
                    or len(rel.parts) < 2):
                return f"caminho interno do state root: {p}"
    return None


def denial_reason(path, *, allow_projects: bool = True) -> str | None:
    """Motivo de recusa para um CWD/mount, ou None se permitido.

    Inclui ascendentes do state root. `state/projects/**` é a exceção
    legítima existente. Para mounts de ficheiros, usar
    `allow_projects=False`.
    """
    p = Path(path).expanduser()
    try:
        p = p.resolve()
    except OSError as e:
        raise StateBoundaryError(f"caminho não resolvido: {path}") from e
    for root in state_roots():
        if p == root or p in root.parents:
            return f"caminho dentro/acima do state root: {p}"
    return internal_denial_reason(p, allow_projects=allow_projects)


def assert_allowed(path, *, allow_projects: bool = True) -> Path:
    p = Path(path).expanduser().resolve()
    reason = denial_reason(p, allow_projects=allow_projects)
    if reason:
        raise StateBoundaryError(reason)
    return p


def protected_roots(extra=()) -> tuple[Path, ...]:
    """Roots a excluir de uma cópia privada: state roots + protegidos extra."""
    out: set[Path] = set(state_roots())
    for item in extra:
        out.add(_resolve(item))
    return tuple(sorted(out))


def is_under_state(path, *, allow_projects: bool = False) -> bool:
    return denial_reason(path, allow_projects=allow_projects) is not None
