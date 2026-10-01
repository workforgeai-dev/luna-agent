"""ia: entrada universal da LUNA, sessão interactiva de intenção livre (N1).

Interface de entrada sobre a arquitectura já existente. Sem argumentos, entra
directamente na sessão em AUTO (o broker decide modelo/capability/plano); o
selector de modelo/contexto passou a opt-in (`--model`, `--context`, `--pick`).
Lê o `ModelCatalog` (via `agent/launcher.py`) e despacha para o `ai` de sempre
(`bin/ai` -> `agent.cli.main()`) com um override de ambiente que só existe no
processo filho: nunca escreve em `os.environ` persistente, `AI_MODEL_*`
universal, nem no catálogo.

Fluxo (missão, Parte 12):
    ia (CLI) -> selecção -> override de ambiente transitório -> bin/ai
             -> resolve_models() -> broker.decide() -> runtime

Não existe um segundo broker aqui: este módulo nunca decide "qual é o modelo
certo para esta tarefa" (isso é o broker) — só "qual VARIÁVEL DE AMBIENTE
definir para a sessão", reaproveitando os slots que `agent/config.py` já lê.
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .catalog import ModelCatalog
from .launcher import (AUTO_ID, MenuItem, available_contexts, build_items,
                       find_item, installed_ids, override_env_for)

_AI_BIN = Path(__file__).resolve().parent.parent / "bin" / "ai"

_TTY = sys.stdout.isatty()


def _c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if _TTY else s


DIM = lambda s: _c("2", s)
BOLD = lambda s: _c("1", s)
CYAN = lambda s: _c("36", s)
GRN = lambda s: _c("32", s)
YEL = lambda s: _c("33", s)

try:
    import termios
    import tty
    _RAW_AVAILABLE = True
except ImportError:  # plataforma sem termios (ex.: Windows) — só fallback
    _RAW_AVAILABLE = False


def _status_marker(item: MenuItem) -> str:
    if item.is_auto:
        return CYAN("AUTO")
    if item.status == "PRIMARY":
        return GRN("PRIMARY")
    if item.status == "RETIRED":
        return DIM("RETIRED")
    return YEL(item.status)


def _installed_marker(item: MenuItem) -> str:
    if item.is_auto:
        return " "
    return GRN("●") if item.installed else DIM("○")


def _render_line(idx: int, item: MenuItem, selected: bool) -> str:
    cursor = CYAN("▸") if selected else " "
    caps = "/".join(item.capabilities) if item.capabilities else ""
    head = f"{cursor} {idx:2}  {_installed_marker(item)}  {BOLD(item.display_name):<28} {_status_marker(item)}"
    sub = f"       {DIM(item.id)}" + (f"  ·  {DIM(caps)}" if caps else "")
    return head + "\n" + sub


def _render_menu(items: list[MenuItem], selected: int, title: str) -> str:
    selectable = [it for it in items if it.selectable]
    other = [it for it in items if not it.selectable]
    lines = [BOLD(f"╭{'─' * 62}╮"), BOLD(f"│{title.center(62)}│"), BOLD(f"╰{'─' * 62}╯"), ""]
    for i, item in enumerate(selectable):
        lines.append(_render_line(i, item, i == selected))
    if other:
        lines.append("")
        lines.append(DIM("OTHER CATALOG MODELS (não instalados / retirados — não seleccionáveis)"))
        for item in other:
            lines.append(DIM(f"     {_installed_marker(item)}  {item.display_name:<28} {item.id}"))
    lines.append("")
    lines.append(DIM("↑ ↓ seleccionar   ENTER confirmar   q sair"))
    return "\n".join(lines)


def _read_key() -> str:
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            rest = sys.stdin.read(2)
            return {"[A": "UP", "[B": "DOWN"}.get(rest, "ESC")
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch in ("q", "Q"):
            return "QUIT"
        if ch == "\x03":  # Ctrl-C
            return "QUIT"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _pick_arrows(items: list[MenuItem], title: str) -> Optional[MenuItem]:
    selectable = [it for it in items if it.selectable]
    if not selectable:
        return None
    idx = 0
    print("\033[?25l", end="")  # esconder cursor
    try:
        while True:
            print("\033[2J\033[H", end="")
            print(_render_menu(items, idx, title))
            key = _read_key()
            if key == "UP":
                idx = (idx - 1) % len(selectable)
            elif key == "DOWN":
                idx = (idx + 1) % len(selectable)
            elif key == "ENTER":
                return selectable[idx]
            elif key in ("QUIT", "ESC"):
                return None
    finally:
        print("\033[?25h", end="")  # mostrar cursor


def _pick_fallback(items: list[MenuItem], title: str) -> Optional[MenuItem]:
    selectable = [it for it in items if it.selectable]
    other = [it for it in items if not it.selectable]
    print(title)
    print()
    for i, item in enumerate(selectable):
        caps = "/".join(item.capabilities) if item.capabilities else ""
        print(f"  {i:2}  {item.display_name:<28} [{item.status}]  {item.id}"
              + (f"  ({caps})" if caps else ""))
    if other:
        print()
        print("  OTHER CATALOG MODELS (não instalados/retirados — não seleccionáveis):")
        for item in other:
            print(f"      {item.display_name:<28} {item.id}")
    print()
    try:
        raw = input("Escolhe um número (Enter para AUTO, q para sair): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if raw.lower() in ("q", "sair", "quit"):
        return None
    if raw == "":
        return next((it for it in selectable if it.is_auto), selectable[0])
    if not raw.isdigit() or not (0 <= int(raw) < len(selectable)):
        print("opção inválida.", file=sys.stderr)
        return None
    return selectable[int(raw)]


def pick(items: list[MenuItem], title: str = "IA — LOCAL · escolher modelo / contexto") -> Optional[MenuItem]:
    """Selector interactivo com fallback automático. Nunca depende de fzf/gum
    nem de nenhuma dependência fora da stdlib."""
    use_arrows = _RAW_AVAILABLE and sys.stdin.isatty() and sys.stdout.isatty()
    if use_arrows:
        try:
            return _pick_arrows(items, title)
        except (termios.error, OSError):
            pass  # terminal não suporta raw mode — cai para o fallback
    return _pick_fallback(items, title)


def pick_context(catalog: ModelCatalog) -> Optional[str]:
    """Primeira camada opcional (missão Parte 7): escolher um contexto antes
    de ver os modelos. Devolve a capability escolhida, ou None para "todos"."""
    contexts = available_contexts(catalog)
    print("IA — O QUE VAI FAZER?")
    print()
    for i, (_, label) in enumerate(contexts, 1):
        print(f"  {i}  {label}")
    print("  0  Todos os modelos / AUTO")
    print()
    try:
        raw = input("Contexto (Enter para todos): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not raw or raw == "0":
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(contexts):
        return contexts[int(raw) - 1][0]
    return None


def _print_matrix(catalog: ModelCatalog) -> None:
    installed = installed_ids()
    items = build_items(catalog, installed=installed)
    print(f"{'ID':45} {'NOME':22} {'STATUS':12} {'INSTALADO':10} {'CAPS'}")
    for item in items:
        if item.is_auto:
            continue
        marca = "sim" if item.installed else "não"
        print(f"{item.id:45} {item.display_name:22} {item.status:12} {marca:10} "
              f"{'/'.join(item.capabilities)}")


def _print_selected(item: MenuItem, overrides: dict) -> None:
    if item.is_auto:
        print()
        print(BOLD("LUNA"))
        print("Intenção livre. O que queres fazer?")
        print()
        print(DIM("Escreve o que precisas; a LUNA decide o resto. Ctrl-D ou 'sair' para terminar."))
        print()
        return
    print()
    print(BOLD("Selected:"))
    caps = "/".join(item.capabilities)
    print(f"  {item.display_name}")
    print(f"  {caps}")
    print(f"  Model: {item.id}")
    if overrides:
        alvo = "todos os slots de modelo (incl. vision)" if "AI_MODEL_VISION" in overrides \
            else "slots de texto (general/coding/planner/security/heavy)"
        print(DIM(f"  (sessão, {alvo}) -> {item.id}"))
    print()
    print(DIM("A iniciar sessão local... (Ctrl-D ou 'sair' para terminar)"))
    print()


def _dispatch(argv: list[str], session_env: dict) -> int:
    return subprocess.run([str(_AI_BIN), *argv], env=session_env).returncode


def _session_loop(session_env: dict) -> int:
    last = 0
    while True:
        try:
            line = input("ia> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return last
        line = line.strip()
        if not line:
            continue
        if line.lower() in ("sair", "exit", "quit", ":q"):
            return last
        try:
            argv = shlex.split(line)
        except ValueError as e:
            print(f"erro a interpretar a linha: {e}", file=sys.stderr)
            continue
        last = _dispatch(argv, session_env)
    return last


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ia", description="Sessão LUNA de intenção livre. Sem opções, entra directamente; modelo/contexto são opcionais.")
    ap.add_argument("request", nargs="*", help="pedido opcional (one-shot); sem isto entra em sessão interactiva")
    ap.add_argument("--auto", action="store_true", help="router automático (é já o comportamento por omissão)")
    ap.add_argument("--model", metavar="ID", help="escolher um modelo do catálogo directamente pelo id")
    ap.add_argument("--context", metavar="NOME", help="escolher o modelo dentro de um contexto (ex.: vision, security, coding)")
    ap.add_argument("--pick", action="store_true", help="abrir o selector interactivo de contexto/modelo (opt-in)")
    ap.add_argument("--list-models", action="store_true", help="listar o catálogo (instalado/não instalado) e sair")
    ap.add_argument("--interaction", type=str.lower, default="",
                    choices=["autonomous", "collaborative", "explanatory"],
                    help="modo de interação só desta sessão (apresentação; NÃO é autorização)")
    return ap


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)

    catalog = ModelCatalog()
    if not catalog.models:
        print("catálogo de modelos vazio ou corrompido — sem candidatos para o launcher.", file=sys.stderr)
        return 1

    if args.list_models:
        _print_matrix(catalog)
        return 0

    installed = installed_ids()
    selection: Optional[MenuItem] = None

    if args.model:
        selection = find_item(catalog, args.model, installed=installed)
        if selection is None:
            print(f"modelo desconhecido no catálogo: {args.model!r}", file=sys.stderr)
            return 1
        if not selection.selectable:
            motivo = "não instalado" if not selection.installed else "RETIRED"
            print(f"'{args.model}' existe no catálogo mas não é utilizável agora ({motivo}).",
                  file=sys.stderr)
            return 1
    elif args.auto:
        selection = next(it for it in build_items(catalog, installed=installed) if it.id == AUTO_ID)
    elif args.context:
        context = args.context.upper()
        items = build_items(catalog, context=context, installed=installed)
        if len(items) <= 1:  # só o AUTO
            print(f"nenhum modelo instalado para o contexto {args.context!r}.", file=sys.stderr)
            return 1
        selection = pick(items, title=f"IA — {args.context.upper()}")
        if selection is None:
            return 130
    elif args.pick:
        context = pick_context(catalog) if sys.stdin.isatty() else None
        items = build_items(catalog, context=context, installed=installed)
        selection = pick(items)
        if selection is None:
            return 130
    else:
        # N1: entrada universal. Sem flags, intenção livre directa em AUTO,
        # sem escolher modelo/contexto. O backend (broker) decide tudo.
        selection = next(it for it in build_items(catalog, installed=installed)
                         if it.id == AUTO_ID)

    overrides = override_env_for(selection)
    session_env = {**os.environ, **overrides}
    if args.interaction:
        # L2: escolha explícita da sessão; não grava preferência nenhuma
        session_env["AI_INTERACTION"] = args.interaction
    request_text = args.request

    if request_text:
        return _dispatch(request_text, session_env)

    _print_selected(selection, overrides)
    if args.interaction:
        print(f"  interação: {args.interaction} (só nesta sessão; não é autorização)")
    return _session_loop(session_env)


if __name__ == "__main__":
    raise SystemExit(main())
