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
from agent.launcher import (AUTO_ID, SESSION_MODEL_ENVS, TEXT_MODEL_ENVS,  # noqa: E402
                            build_items, available_contexts, find_item,
                            installed_ids, override_env_for, pretty_name)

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
# Semântica pós-hardening (missão "unify explicit model session override"):
# uma escolha explícita define todos os TEXT_MODEL_ENVS para o MESMO id — não
# só o slot "óbvio" da capability principal — para que o modelo escolhido
# ganhe tanto no chat one-shot (_chat(), task="general") como no caminho
# agent/task (runtime._llm_task_for -> security/planning). AI_MODEL_VISION é
# tratado à parte: só entra no override quando o modelo escolhido TEM a
# capability VISION (achado do verifier: sobrepor um modelo SECURITY/CODING-only
# a AI_MODEL_VISION partia de vez a tool `_image_describe`, que precisa de
# suporte multimodal real — ao contrário dos slots de texto, aqui não há
# degradação graciosa possível).
def test_override_security_aplica_so_aos_slots_de_texto():
    cat = _real_catalog()
    item = find_item(cat, "cy4k:latest", installed=_fake_installed("cy4k:latest"))
    assert item is not None
    overrides = override_env_for(item)
    assert set(overrides) == set(TEXT_MODEL_ENVS)
    assert "AI_MODEL_VISION" not in overrides
    assert set(overrides.values()) == {"cy4k:latest"}


def test_override_vision_aplica_a_todos_os_slots_incl_vision():
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    assert item is not None
    overrides = override_env_for(item)
    assert set(overrides) == set(SESSION_MODEL_ENVS)
    assert set(overrides.values()) == {"qwen3-vl:30b-a3b"}
    assert overrides["AI_MODEL_GENERAL"] == "qwen3-vl:30b-a3b"  # o bug corrigido: chat também ganha


def test_override_general_aplica_so_aos_slots_de_texto():
    cat = _real_catalog()
    item = find_item(cat, "qwen3.6:35b-a3b", installed=_fake_installed("qwen3.6:35b-a3b"))
    assert item is not None
    overrides = override_env_for(item)
    assert set(overrides) == set(TEXT_MODEL_ENVS)
    assert "AI_MODEL_VISION" not in overrides
    assert set(overrides.values()) == {"qwen3.6:35b-a3b"}


def test_override_modelo_nao_vision_nunca_sobrepoe_ai_model_vision(monkeypatch):
    """Regressão encontrada pela revisão adversarial: escolher explicitamente
    um modelo SECURITY-only não pode 'roubar' o slot de vision — senão
    `_image_describe` (mediatools.py) enviava bytes de imagem a um modelo sem
    projector multimodal."""
    monkeypatch.delenv("AI_MODEL_VISION", raising=False)
    cat = _real_catalog()
    item = find_item(cat, "cy4k:latest", installed=_fake_installed("cy4k:latest"))
    overrides = override_env_for(item)
    assert "AI_MODEL_VISION" not in overrides
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    from agent.config import AgentConfig
    assert AgentConfig().model_vision != "cy4k:latest"


def test_session_model_envs_nao_inclui_media():
    # AI_MODEL_MEDIA é backend de geração de conteúdo (fora do âmbito do
    # chat/agent que o launcher selecciona) — nunca deve ser tocado.
    assert "AI_MODEL_MEDIA" not in SESSION_MODEL_ENVS
    assert "AI_MODEL_MEDIA" not in TEXT_MODEL_ENVS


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


# --- override explícito: chat one-shot E agent/task usam a MESMA escolha ---
# (hardening "fix: unify explicit model session override" — antes desta
# correcção, _chat() usava sempre task="general"/AI_MODEL_GENERAL e ignorava
# por completo um modelo VISION/SECURITY escolhido explicitamente sempre que
# o pedido caísse no fast-path de chat puro.)
def _config_with_override(monkeypatch, overrides: dict):
    from agent.config import AgentConfig
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)
    config = AgentConfig()
    config.rag_enabled = False  # isola o teste do Qdrant/túnel real
    return config


def _capture_model_from_chat(monkeypatch, request: str, config) -> str:
    from agent import cli, llm as llm_mod
    captured = {}

    def fake_complete(self, messages, task="general", **kw):
        captured["model"] = self.model_for(task)
        return "ok"
    monkeypatch.setattr(llm_mod.LLM, "complete", fake_complete)
    rc = cli._chat(request, config)
    assert rc == 0
    return captured["model"]


def test_chat_one_shot_respeita_override_explicito_general(monkeypatch):
    cat = _real_catalog()
    item = find_item(cat, "qwen3.6:35b-a3b", installed=_fake_installed("qwen3.6:35b-a3b"))
    config = _config_with_override(monkeypatch, override_env_for(item))
    assert _capture_model_from_chat(monkeypatch, "como estás?", config) == "qwen3.6:35b-a3b"


def test_chat_one_shot_respeita_override_explicito_vision(monkeypatch):
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    config = _config_with_override(monkeypatch, override_env_for(item))
    assert _capture_model_from_chat(
        monkeypatch, "explica-me o que é visão computacional", config) == "qwen3-vl:30b-a3b"


def test_chat_one_shot_respeita_override_explicito_security(monkeypatch):
    cat = _real_catalog()
    item = find_item(cat, "cy4k:latest", installed=_fake_installed("cy4k:latest"))
    config = _config_with_override(monkeypatch, override_env_for(item))
    assert _capture_model_from_chat(
        monkeypatch, "explica-me o que é uma sql injection", config) == "cy4k:latest"


def test_agent_task_path_usa_a_mesma_escolha_explicita(monkeypatch):
    """runtime._llm_task_for()->'security'/'planning' e mediatools._image_describe
    (task='vision') não são tocados por esta correcção — resolvem para o mesmo
    modelo escolhido só porque AgentConfig já lê o SESSION_MODEL_ENVS todo."""
    from agent.llm import LLM
    from agent.runtime import _llm_task_for
    cat = _real_catalog()
    item = find_item(cat, "qwen3-vl:30b-a3b", installed=_fake_installed("qwen3-vl:30b-a3b"))
    config = _config_with_override(monkeypatch, override_env_for(item))
    llm = LLM(config)
    assert llm.model_for(_llm_task_for("VISION")) == "qwen3-vl:30b-a3b"    # -> "planning"
    assert llm.model_for(_llm_task_for("SECURITY")) == "qwen3-vl:30b-a3b"  # -> "security"
    assert llm.model_for("vision") == "qwen3-vl:30b-a3b"                  # _image_describe


def test_resolve_models_respeita_override_explicito(monkeypatch):
    """O broker (resolve_models -> decide()) recebe a MESMA escolha explícita
    — via o contrato já existente 'ENV explícito > catálogo' em catalog.py,
    sem qualquer mudança ao broker/catalog."""
    from agent.catalog import resolve_models
    cat = _real_catalog()
    item = find_item(cat, "cy4k:latest", installed=_fake_installed("cy4k:latest"))
    config = _config_with_override(monkeypatch, override_env_for(item))
    general_m, security_m = resolve_models(config)
    assert general_m == "cy4k:latest"
    assert security_m == "cy4k:latest"


def test_resolve_models_auto_mantem_resolucao_normal():
    """#1/#9: sem override (AUTO), resolve_models() continua a decidir sozinho
    — comportamento actual preservado byte a byte."""
    from agent.catalog import resolve_models
    from agent.config import AgentConfig
    cat = _real_catalog()
    items = build_items(cat, installed=set())
    assert override_env_for(items[0]) == {}
    general_m, security_m = resolve_models(AgentConfig())
    assert general_m and security_m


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
    # audit 2026-09-28: `coding` entrou por AI_MODEL_CODING (runtime/broker),
    # não pelo launcher; a lista continua fechada ao que o launcher não toca.
    assert set(_SLOT_CAP) == {"general", "security", "coding"}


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


# --- N1: `ia` é a entrada universal de intenção livre (não um selector) -----
# Inversão do default (2026-09-30): sem flags, `ia` entra directamente na
# sessão em AUTO (o broker decide modelo/capability/plano). O antigo menu
# obrigatório (pick_context + pick) passou a opt-in via `--pick`. As escolhas
# explícitas (`--model`, `--context`) mantêm-se byte a byte.
def _proibir(msg):
    def _raise(*_a, **_k):
        raise AssertionError(msg)
    return _raise


def test_n1_sem_argumentos_entra_em_intencao_livre_auto(monkeypatch, capsys):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids", lambda: set())
    monkeypatch.setattr(launcher_cli, "pick",
                        _proibir("sem flags, `ia` não pode abrir o selector"))
    monkeypatch.setattr(launcher_cli, "pick_context",
                        _proibir("sem flags, `ia` não pode pedir contexto"))
    captured = {}

    def fake_loop(env):
        captured["env"] = env
        return 0
    monkeypatch.setattr(launcher_cli, "_session_loop", fake_loop)
    rc = launcher_cli.main([])
    assert rc == 0
    # AUTO: nenhum override de modelo de sessão acrescentado ao ambiente
    for k in SESSION_MODEL_ENVS:
        assert captured["env"].get(k) == os.environ.get(k)
    out = capsys.readouterr().out
    assert "LUNA" in out
    assert "Intenção livre" in out


def test_n1_pick_recupera_o_selector_opt_in(monkeypatch):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids", lambda: set())
    chamado = {"pick": False, "ctx": False}

    def fake_pick(items, title=None):
        chamado["pick"] = True
        return items[0]  # AUTO

    def fake_ctx(catalog):
        chamado["ctx"] = True
        return None
    monkeypatch.setattr(launcher_cli, "pick", fake_pick)
    monkeypatch.setattr(launcher_cli, "pick_context", fake_ctx)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(launcher_cli, "_session_loop", lambda env: 0)
    rc = launcher_cli.main(["--pick"])
    assert rc == 0
    assert chamado["pick"] and chamado["ctx"]


def test_n1_model_explicito_despacha_sem_menu(monkeypatch):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids",
                        lambda: _fake_installed("qwen3.6:35b-a3b"))
    monkeypatch.setattr(launcher_cli, "pick",
                        _proibir("--model não pode abrir menu"))
    monkeypatch.setattr(launcher_cli, "pick_context",
                        _proibir("--model não pode pedir contexto"))
    captured = {}

    def fake_dispatch(argv, session_env):
        captured["argv"] = argv
        captured["env"] = session_env
        return 0
    monkeypatch.setattr(launcher_cli, "_dispatch", fake_dispatch)
    rc = launcher_cli.main(["--model", "qwen3.6:35b-a3b", "analisa", "isto"])
    assert rc == 0
    assert captured["argv"] == ["analisa", "isto"]
    assert captured["env"]["AI_MODEL_GENERAL"] == "qwen3.6:35b-a3b"


def test_n1_context_filtra_e_abre_picker(monkeypatch):
    from agent import launcher_cli
    monkeypatch.setattr(launcher_cli, "installed_ids",
                        lambda: _fake_installed("cy4k:latest"))
    visto = {}

    def fake_pick(items, title=None):
        visto["ids"] = [it.id for it in items]
        visto["title"] = title
        return next(it for it in items if it.id == "cy4k:latest")
    monkeypatch.setattr(launcher_cli, "pick", fake_pick)
    monkeypatch.setattr(launcher_cli, "pick_context",
                        _proibir("--context não passa pelo pick_context"))
    monkeypatch.setattr(launcher_cli, "_session_loop", lambda env: 0)
    rc = launcher_cli.main(["--context", "SECURITY"])
    assert rc == 0
    assert "cy4k:latest" in visto["ids"]
    assert "SECURITY" in visto["title"]
