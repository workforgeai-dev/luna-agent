"""Política central de workspaces autorizados (P1-C Fase 2 / AUD-01).

O `cwd` de uma execução é uma raiz de mount. Não pode ser escolhido livremente:
tem de estar dentro de uma raiz explicitamente autorizada e não pode ser uma
credencial, pseudo-filesystem ou diretório de sistema. A validação é feita no
TaskManager e repetida no RuntimeExecutor; o executor nunca aceita uma raiz que
não passe por aqui.

Não é uma segunda PolicyEngine: é a validação estrutural de uma decisão que o
operador já tomou ao declarar `AI_WORKSPACE_ROOTS`.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from .state_boundary import StateBoundaryError, denial_reason

# Nomes de componentes que nunca são um workspace de tarefa.
_SENSITIVE_NAMES = frozenset({
    ".ssh", ".aws", ".gnupg", ".azure", ".config", ".local", ".cache",
    ".kube", ".docker", ".password-store", ".codex", ".claude", ".gnupg",
    ".netrc", ".pgpass", ".git-credentials", ".pypirc", ".npmrc",
    ".yarnrc", "keyrings", ".luna",
})

# Prefixos de sistema que não podem ser workspace, mesmo que um env mal
# configurado os liste.
_SENSITIVE_PREFIXES = tuple(
    Path(p) for p in ("/etc", "/proc", "/sys", "/dev", "/run", "/root",
                      "/boot", "/usr", "/var")
)


class WorkspaceError(ValueError):
    """Workspace fora da allowlist ou num caminho sensível."""


def _resolve_existing(path: Path) -> Path:
    try:
        st = path.lstat()
    except OSError as e:
        raise WorkspaceError(f"workspace inexistente/inacessível: {path}") from e
    if stat.S_ISLNK(st.st_mode):
        # Resolver symlinks antes de aplicar a allowlist; o alvo é o que será
        # montado, não o nome que o chamador forneceu.
        path = path.resolve()
    try:
        path = path.resolve(strict=True)
    except OSError as e:
        raise WorkspaceError(f"workspace não resolvido: {path}") from e
    if not path.is_dir():
        raise WorkspaceError(f"workspace não é diretório: {path}")
    return path


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _state_roots(state_roots=None) -> tuple[Path, ...]:
    """Roots efetivos; explicit roots are the sole authority when supplied."""
    candidates = []
    if state_roots is not None:
        candidates = list(state_roots)
    else:
        configured = os.environ.get("AI_STATE", "").strip()
        if configured:
            candidates.append(configured)
        candidates.append(str(Path.home() / "ai" / "state"))
    out = []
    for raw in candidates:
        try:
            out.append(Path(raw).expanduser().resolve())
        except OSError:
            if state_roots is not None:
                raise WorkspaceError(f"state root inválido: {raw}")
    return tuple(dict.fromkeys(out))


def _is_sensitive(path: Path, *, state_roots=None) -> bool:
    home = Path.home().resolve()
    if path == home or path in home.parents:
        return True
    # O state root configurado não pode ser workspace, mesmo que tenha um nome
    # diferente de "state". AI_STATE é a fonte usada pelo AgentConfig.
    for state in _state_roots(state_roots):
        try:
            if path == state:
                return True
            if state in path.parents:
                # `state/projects/<id>` é um workspace de projecto legítimo
                # (P1-B); o resto do state (tasks, logs, baseline, snapshots)
                # nunca é um cwd de execução.
                try:
                    first = path.relative_to(state).parts[0]
                except (ValueError, IndexError):
                    return True
                if first != "projects" or len(path.relative_to(state).parts) < 2:
                    return True
        except OSError:
            return True
    if any(_under(path, root.resolve()) for root in _SENSITIVE_PREFIXES):
        return True
    # Comparar nomes de componentes normalizados para credenciais e caches.
    if any(part.lower() in _SENSITIVE_NAMES for part in path.parts):
        return True
    return False


def roots_from_env() -> tuple[Path, ...]:
    """Raízes autorizadas pelo operador.

    `AI_WORKSPACE_ROOTS` usa o separador de paths do SO. Sem a variável, a
    única raiz implícita é `~/ai` (o projecto do operador). Uma raiz inválida
    falha fechada; não se ignora uma configuração ambígua.
    """
    raw = os.environ.get("AI_WORKSPACE_ROOTS", "")
    if not raw.strip():
        return (Path.home() / "ai",)
    out: list[Path] = []
    for item in raw.split(os.pathsep):
        item = item.strip()
        if not item:
            raise WorkspaceError("AI_WORKSPACE_ROOTS contém entrada vazia")
        p = Path(item).expanduser()
        if not p.is_absolute():
            raise WorkspaceError(f"raiz não absoluta em AI_WORKSPACE_ROOTS: {item}")
        p = _resolve_existing(p)
        if _is_sensitive(p):
            raise WorkspaceError(f"raiz sensível recusada em AI_WORKSPACE_ROOTS: {p}")
        out.append(p)
    if not out:
        raise WorkspaceError("AI_WORKSPACE_ROOTS não autorizou nenhuma raiz")
    return tuple(dict.fromkeys(out))


def validate_workspace(path, *, roots=None, state_roots=None) -> Path:
    """Resolve e valida um workspace; devolve sempre um caminho resolvido."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise WorkspaceError(f"workspace não absoluto: {path}")
    p = _resolve_existing(p)
    allowed = tuple(roots) if roots is not None else roots_from_env()
    if not allowed:
        raise WorkspaceError("sem raízes de workspace autorizadas")
    normalized: list[Path] = []
    for r in allowed:
        r = _resolve_existing(Path(r).expanduser())
        if _is_sensitive(r, state_roots=state_roots):
            raise WorkspaceError(f"raiz sensível autorizada: {r}")
        normalized.append(r)
    if not any(_under(p, r) for r in normalized):
        raise WorkspaceError(f"workspace fora das raízes autorizadas: {p}")
    if state_roots is None:
        try:
            reason = denial_reason(p)
        except StateBoundaryError as e:
            raise WorkspaceError(f"fronteira de state root indisponível: {e}") from e
        if reason:
            raise WorkspaceError(f"workspace recusado: {reason}")
    if any(p in state.parents for state in _state_roots(state_roots)):
        raise WorkspaceError(f"workspace é ancestral do state root: {p}")
    if _is_sensitive(p, state_roots=state_roots):
        raise WorkspaceError(f"workspace em caminho sensível: {p}")
    return p
