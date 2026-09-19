"""Testes do launcher interactivo `ia` (Model Refresh 2026, Fase 2).

Cobertura: geração de menu a partir do catálogo, instalado/não-instalado,
filtragem por contexto, AUTO, override de sessão (puro, nunca aplicado ao
ambiente real), modelo inexistente, catálogo vazio/corrompido, fallback do
picker sem termios/tty, e não-regressão do broker/CLI existente.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.catalog import ModelCatalog  # noqa: E402
from agent.launcher import (AUTO_ID, build_items, available_contexts,  # noqa: E402
                            find_item, installed_ids, override_env_for, pretty_name,
                            slot_env_for)

_CATALOG_PATH = Path(__file__).resolve().parent.parent / "MODEL-CATALOG.json"


def _real_catalog() -> ModelCatalog:
    return ModelCatalog(_CATALOG_PATH)


def _fake_installed(*ids: str) -> set[str]:
    return set(ids)


# --- 1. catálogo válido -----------------------------------------------------
def test_catalogo_real_carrega_com_modelos():
    cat = _real_catalog()
    assert len(cat.models) > 0


# --- 2. geração dinâmica do menu (não hardcoded) ----------------------------
def test_build_items_deriva_do_catalogo_no_hardcoding():
    cat = _real_catalog()
    items = build_items(cat, installed=_fake_installed("qwen3.6:35b-a3b", "cy4k:latest"))
    # todo o item do menu (excepto AUTO) tem de vir de uma entrada real do catálogo
    catalogo_ids = {m["id"] for m in cat.models}
    for it in items:
        if it.is_auto:
            continue
        assert it.id in catalogo_ids


def test_auto_esta_sempre_presente_e_primeiro():
    cat = _real_catalog()
    items = build_items(cat, installed=set())
    assert items[0].id == AUTO_ID
    assert items[0].selectable


# --- 3/4. instalado vs não instalado ----------------------------------------
def test_installed_flag_reflecte_conjunto_injectado():
    cat = _real_catalog()
    items = build_items(cat, installed=_fake_installed("qwen3.6:35b-a3b"))
    by_id = {it.id: it for it in items}
    assert by_id["qwen3.6:35b-a3b"].installed is True
    outros_instalados = [it for it in items if it.id != "qwen3.6:35b-a3b"
                         and not it.is_auto and it.installed]
    assert outros_instalados == []


def test_nao_instalado_nao_e_seleccionavel():
    cat = _real_catalog()
    items = build_items(cat, installed=set())
    nao_auto = [it for it in items if not it.is_auto]
    assert nao_auto  # há candidatos
    assert all(not it.selectable for it in nao_auto)


def test_installed_ids_normaliza_sufixo_latest():
    class _R:
        returncode = 0
        stdout = "NAME  ID  SIZE  MODIFIED\nfoo:latest  abc  1GB  agora\n"
    ids = installed_ids(runner=lambda: _R())
    assert "foo:latest" in ids
    assert "foo" in ids  # forma sem tag também aceite (mismatch real encontrado em produção)


def test_installed_ids_falha_graciosamente_sem_ollama():
    def _boom():
        raise FileNotFoundError("ollama não existe")
    assert installed_ids(runner=_boom) == set()


# --- 5. PRIMARY/SECONDARY antes de RETIRED ----------------------------------
def test_ordem_prioriza_instalado_depois_status():
    cat = _real_catalog()
    items = build_items(cat, installed=_fake_installed(
        "qwen3.6:35b-a3b", "cy4k:latest", "qwen3.8:27b"))  # qwen3.8 é RETIRED mas instalado
    nao_auto = [it for it in items if not it.is_auto]
    # todos os instalados vêm antes dos não instalados
    instalados_idx = [i for i, it in enumerate(nao_auto) if it.installed]
    nao_instalados_idx = [i for i, it in enumerate(nao_auto) if not it.installed]
    if instalados_idx and nao_instalados_idx:
        assert max(instalados_idx) < min(nao_instalados_idx)
    # dentro dos instalados, PRIMARY vem antes de RETIRED
    primary_general = next(it for it in nao_auto if it.id == "qwen3.6:35b-a3b")
    retired_general = next(it for it in nao_auto if it.id == "qwen3.8:27b")
    assert nao_auto.index(primary_general) < nao_auto.index(retired_general)


# --- 6/12/13. filtragem por contexto ----------------------------------------
def test_context_filter_vision_so_devolve_vision():
    cat = _real_catalog()
    items = build_items(cat, context="VISION", installed=set())
    nao_auto = [it for it in items if not it.is_auto]
    assert nao_auto
    assert all("VISION" in it.capabilities for it in nao_auto)
    assert any("qwen3-vl" in it.id for it in nao_auto)


def test_context_filter_security_so_devolve_security():
    cat = _real_catalog()
    items = build_items(cat, context="SECURITY", installed=set())
    nao_auto = [it for it in items if not it.is_auto]
    assert nao_auto
    assert all("SECURITY" in it.capabilities for it in nao_auto)
    assert any("cy4k" in it.id for it in nao_auto)


def test_available_contexts_e_dinamico_nao_fixo():
    cat = _real_catalog()
    ctx = dict(available_contexts(cat))
    assert "SECURITY" in ctx and "VISION" in ctx and "GENERAL" in ctx
    # capabilities que não existem em nenhum modelo de chat não aparecem
    assert "CONTENT-IMAGE" not in ctx


# --- 7. AUTO -----------------------------------------------------------------
def test_auto_override_e_vazio():
    cat = _real_catalog()
    items = build_items(cat, installed=set())
    assert override_env_for(items[0]) == {}


# --- 8/9. override explícito e session-scoped (puro) ------------------------
def test_override_security_usa_slot_dedicado():
    cat = _real_catalog()
    item = find_item(cat, "cy4k:latest", installed=_fake_installed("cy4k:latest"))
    assert item is not None
    assert override_env_for(item) == {"AI_MODEL_SECURITY": "cy4k:latest"}


def test_override_vision_usa_slot_dedicado():
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    assert item is not None
    assert override_env_for(item) == {"AI_MODEL_VISION": "qwen3-vl:30b-a3b"}


def test_override_general_cai_no_slot_geral():
    cat = _real_catalog()
    item = find_item(cat, "qwen3.6:35b-a3b", installed=_fake_installed("qwen3.6:35b-a3b"))
    assert item is not None
    assert override_env_for(item) == {"AI_MODEL_GENERAL": "qwen3.6:35b-a3b"}


def test_slot_env_for_prioriza_security_sobre_general():
    assert slot_env_for(["GENERAL", "SECURITY"]) == "AI_MODEL_SECURITY"
    assert slot_env_for(["VISION", "GENERAL"]) == "AI_MODEL_VISION"
    assert slot_env_for(["DATA", "DOCS"]) == "AI_MODEL_GENERAL"


def test_override_e_puro_nunca_toca_no_ambiente_real():
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    antes = dict(os.environ)
    override_env_for(item)
    override_env_for(item)
    assert dict(os.environ) == antes  # nenhuma chamada muta os.environ


# --- 10. persistent config inalterada (integração com AgentConfig) ---------
def test_override_dict_nao_afecta_agentconfig_do_processo_actual():
    from agent.config import AgentConfig
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    before = AgentConfig().model_vision
    override_env_for(item)  # só devolve um dict — não aplica a este processo
    after = AgentConfig().model_vision
    assert before == after


# --- 14. modelo inexistente --------------------------------------------------
def test_find_item_modelo_inexistente_devolve_none():
    cat = _real_catalog()
    assert find_item(cat, "modelo-que-nao-existe:999b") is None


# --- 15. catálogo vazio/corrompido ------------------------------------------
def test_catalogo_corrompido_devolve_menu_so_com_auto(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ isto não é json valido ][")
    cat = ModelCatalog(bad)
    items = build_items(cat, installed=set())
    assert len(items) == 1
    assert items[0].is_auto


def test_catalogo_ausente_devolve_menu_so_com_auto(tmp_path):
    cat = ModelCatalog(tmp_path / "nao-existe.json")
    items = build_items(cat, installed=set())
    assert [it.id for it in items] == [AUTO_ID]


# --- pretty_name: não inventa, só limpa o id real ---------------------------
def test_pretty_name_preserva_informacao_do_id():
    assert "3.6" in pretty_name("qwen3.6:35b-a3b")
    assert "Qwen" in pretty_name("qwen3.6:35b-a3b")
    assert pretty_name("") == ""
    # remove sufixos de quantização comuns, não inventa nome novo
    p = pretty_name("hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF")
    assert "GGUF" not in p
    assert "Foundation" in p and "Sec" in p and "8B" in p


# --- fallback sem termios/tty (picker) --------------------------------------
def test_pick_fallback_nao_depende_de_termios(monkeypatch, capsys):
    from agent import launcher_cli
    cat = _real_catalog()
    items = build_items(cat, installed=_fake_installed("qwen3.6:35b-a3b"))
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")
    chosen = launcher_cli._pick_fallback(items, "titulo de teste")
    assert chosen is not None
    assert chosen.id == AUTO_ID  # Enter vazio -> AUTO (primeiro seleccionável)


def test_pick_usa_fallback_quando_stdin_nao_e_tty(monkeypatch):
    from agent import launcher_cli
    cat = _real_catalog()
    items = build_items(cat, installed=_fake_installed("qwen3.6:35b-a3b"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")
    chosen = launcher_cli.pick(items)
    assert chosen is not None and chosen.id == AUTO_ID


# --- 16/17. não-regressão do broker/CLI (o launcher não os toca) -----------
def test_broker_continua_a_funcionar_sem_o_selector():
    from agent.broker import decide, model_for
    from agent.routing import route
    assert model_for("SECURITY", general="g", security="s") == "s"
    p = decide(route("corrige este bug no ficheiro x.py"), general="g", security="s")
    assert p.model in ("g", "s")


def test_resolve_models_nao_foi_alterado_pelo_launcher():
    from agent.catalog import _SLOT_CAP
    assert set(_SLOT_CAP) == {"general", "security"}  # launcher não estendeu isto


# --- 18. CLI não-interactiva existente (ai) continua intacta ----------------
def test_ai_cli_list_flag_continua_a_funcionar(tmp_path, monkeypatch):
    from agent import cli
    monkeypatch.setenv("AI_STATE", str(tmp_path))
    rc = cli.main(["--list"])
    assert rc == 0


# --- bin/ia existe, é executável e segue o padrão de bin/ai -----------------
def test_bin_ia_existe_e_e_executavel():
    ia_bin = Path(__file__).resolve().parent.parent / "bin" / "ia"
    assert ia_bin.is_file()
    assert os.access(ia_bin, os.X_OK)
    content = ia_bin.read_text()
    assert "agent.launcher_cli" in content
    assert "AI_STATE" in content and "PYTHONPATH" in content


# --- ia --list-models não faz pull nem escreve nada -------------------------
def test_launcher_cli_list_models_nao_falha(capsys, monkeypatch):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids", lambda: set())
    rc = launcher_cli.main(["--list-models"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "AUTO" not in out.splitlines()[0]  # cabeçalho da tabela, não o AUTO
    assert "STATUS" in out


def test_launcher_cli_model_desconhecido_falha_com_mensagem(capsys, monkeypatch):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids", lambda: set())
    rc = launcher_cli.main(["--model", "isto-nao-existe:1b"])
    assert rc == 1
    assert "desconhecido" in capsys.readouterr().err
