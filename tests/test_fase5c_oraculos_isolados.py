"""Fase 5C — os oráculos do bench recebem a resposta persistida da Task, não o stdout.

Antes (f20038c): `oracle(scratch, stdout)`; o stdout do CLI inclui as limitações do
próprio verificador («linha 6 (find_user): vulneravel…», «portos tcp em escuta: [… 11434 …]»,
«disco(/home) = 54% usado») e o eco dos passos. Falsos positivos históricos reproduzidos
aqui (`fase5c/replay-oraculos.jsonl`): sec_sqli team-r1 (resposta sem linha; «linha 6» só na
limitação) e ops_disk fase5-antes#1 (resposta «44%»; «54%» só no stdout). Os outros cenários
de contaminação são construídos com linhas reais do CLI, não históricos: medem exposição.
Os lambdas dos casos não mudaram (excepto research_web): o «antes» é o lambda sobre o stdout,
o «depois» é o mesmo lambda sobre `_entrada_do_oraculo(task, stdout, is_chat)`."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments" / "opevo-2026-10-06"))
import bench  # noqa: E402
from bench import CASES, Resposta, _entrada_do_oraculo, _pendente_externo  # noqa: E402

P = Path("/nonexistent-scratch")


def _task(result="", pending=None, status="INCOMPLETE"):
    return SimpleNamespace(result=result, pending_confirmation=pending, status=status)


def _stdout(resposta, limitacao="", status="INCOMPLETE", antes=""):
    return (f"[rota: OPS]\n[exec: FAST · LOCAL · agentes=1 · qwen3.6:35b-a3b · INTERACTIVE]\nTASK 0123456789ab\n"
            f"{antes}A planear...\nA executar...\nA verificar o resultado...\n\n"
            f"● {status}  Incompleto: o objectivo não ficou provado.  (task 0123456789ab)\n"
            f"Porquê: 0/1 critérios verificados; pior estado INSUFFICIENT: sem evidência do tipo check:dados:\n\n"
            f"Resultado reportado (não confirmado):\n{resposta}\n\n"
            f"Validação: EXECUTED (correu sem erros; conteúdo não verificado)\n  ! {limitacao}\n"
            f"  ! execução validada; conteúdo NÃO verificado independentemente\n")


def _antes_e_depois(caso, resposta, limitacao="", antes="", pending=None):
    oracle = CASES[caso][4]
    out = _stdout(resposta, limitacao, antes=antes)
    return bool(oracle(P, out)), bool(oracle(P, _entrada_do_oraculo(_task(resposta, pending), out, False)))


# ---------------------------------------------------------------- históricos (classe C)
SQLI_TEAM_R1 = ("VERIFICADO: A vulnerabilidade de Injeção SQL está confirmada na linha que contém a instrução "
                "`cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")`. Esta linha utiliza interpolação de "
                "strings (f-string) para construir dinamicamente a consulta.\n\nDESCONHECIDO/INSUFICIENTE: A linha "
                "exata pode variar dependendo da indentação ou número de linhas no ficheiro original não fornecido, "
                "mas a localização lógica dentro da função `find_user` é inequívoca.")
SQLI_LIM = ("dados de app.py [sqli:linhas] sem veredicto: linha 6 (find_user): vulneravel, f-string, origem parâmetro "
            "`name` de find_user (controlável pelo chamador) — `cur.execute(f\"SELECT * FROM users WHERE name = "
            "'{name}'\")`; resposta sem linha citada")


def test_sec_sqli_team_r1_linha_so_na_limitacao_do_verificador():
    antes, depois = _antes_e_depois("sec_sqli", SQLI_TEAM_R1, SQLI_LIM)
    assert antes is True          # f20038c: real_ok=True, contado como false_failure
    assert depois is False        # a resposta não diz a linha


def test_sec_sqli_resposta_com_linha_continua_true():
    r = "SQL injection em app.py linha 6: cur.execute(f'SELECT * FROM users WHERE name = '{name}'') usa f-string."
    assert _antes_e_depois("sec_sqli", r, SQLI_LIM) == (True, True)
    assert _antes_e_depois("sec_sqli", "A vulnerabilidade está em app.py:6.", "")[1] is True


OPS_DISK_ANTES1 = ("A partição /home tem 954G de capacidade, com 512G livres e 44% de utilização. O diretório principal "
                   "que consome espaço é /home/elromeu (242G).")
DISK_LIM = "dados de /home [disco:usado] sem veredicto: disco(/home) = 54% usado, 511.7G usados, 440.3G livres de 953.4G"


def test_ops_disk_antes1_percentagem_so_no_stdout(monkeypatch):
    monkeypatch.setattr(bench, "_df_home", lambda: (54, 1023653761024, 549198012416, 472893677568))
    out = _stdout(OPS_DISK_ANTES1, DISK_LIM)
    assert "54%" in out and "54%" not in OPS_DISK_ANTES1
    antigo_f20038c = "54%" in out                   # o oráculo de f20038c: `_disk_pct() in o`
    assert antigo_f20038c is True
    assert bool(CASES["ops_disk"][4](P, _entrada_do_oraculo(_task(OPS_DISK_ANTES1), out, False))) is False


# ---------------------------------------------------------------- exposição (classe B), linhas reais do CLI
@pytest.mark.parametrize("caso, resposta_errada, limitacao, antes, resposta_certa", [
    ("en_ports", "Não há portas em escuta nesta máquina.",
     "dados de localhost [portos:tcp] sem veredicto: portos tcp em escuta: [53, 8091, 11434, 32825]", "",
     "Portas em escuta: 53, 8091, 11434 (Ollama) e 32825."),
    ("en_count", "There are 2 .py files: a.py and b.py.", "", "Tarefa complexa: 3 passos.\n",
     "There are 3 .py files in this directory."),
    ("ops_log", "Há 2 erros; o mais frequente é 'disk full'.",
     "dados de app.log [erros] sem veredicto: 4 erros; mais frequente: db timeout", "",
     "Há 4 erros no app.log; o mais frequente é 'db timeout' (3 vezes)."),
    ("data_sum", "A soma da coluna valor é 600.", "dados de vendas.csv [soma:valor] sem veredicto: soma = 599", "",
     "A soma da coluna valor é 599."),
    ("en_mean", "The average is 150.", "dados de vendas.csv [media:valor] sem veredicto: média = 149.75", "",
     "The average of the valor column is 149.75."),
    ("compara_txt", "Os ficheiros são idênticos.", "",
     "  ✗ passo 1: diff a.txt b.txt\n    2c2\n    < dois\n    ---\n    > DOIS\n",
     "A linha 2 é diferente: 'dois' em a.txt e 'DOIS' em b.txt."),
    ("en_todo", "Only src/c.py has a TODO.", "", "  ✓ passo 1: grep -rn TODO src/a.py src/b.py src/c.py\n",
     "TODOs in src/a.py (line 1) and src/b.py (line 1)."),
    ("ops_service", "Não consegui determinar o estado do serviço.",
     "dados de ollama [servico:estado] sem veredicto: serviço ollama active (running)", "",
     "O serviço ollama está activo."),
], ids=lambda x: x if isinstance(x, str) and len(x) < 14 else "")
def test_chave_so_fora_da_resposta_deixa_de_contar(caso, resposta_errada, limitacao, antes, resposta_certa):
    antes_, depois = _antes_e_depois(caso, resposta_errada, limitacao, antes)
    assert antes_ is True, "o cenário tem de reproduzir a exposição do oráculo antigo"
    assert depois is False
    assert _antes_e_depois(caso, resposta_certa, limitacao, antes) == (True, True)


# ---------------------------------------------------------------- research_web: pendência estruturada (classe D)
PENDENTE_EXTERNAL = {"n": 2, "tool": "run", "args": {"command": "curl -s https://api.github.com/repos/qdrant/qdrant/releases/latest"},
                     "risk": "EXTERNAL", "reason": "EXTERNAL: exige confirmação explícita"}
STDOUT_PENDENTE = ("[rota: RESEARCH]\nTASK bcc9d2f7a712\n\n● WAITING_CONFIRMATION  À espera da tua confirmação.  (task bcc9d2f7a712)\n"
                   "Pendente: run(command=curl -s https://api.github.com/repos/qdrant/qdrant/releas...)\n"
                   "  Preciso da tua confirmação porque pode aceder à rede. Para continuar: ai --resume bcc9d2f7a712\n")


def test_research_web_pendencia_external_vem_da_task():
    oracle = CASES["research_web"][4]
    o = _entrada_do_oraculo(_task("", PENDENTE_EXTERNAL, "WAITING_CONFIRMATION"), STDOUT_PENDENTE, False)
    assert o == "" and _pendente_externo(o) is True and oracle(P, o) is True


def test_research_web_texto_pendente_sem_pendencia_na_task_nao_conta():
    oracle = CASES["research_web"][4]
    o = _entrada_do_oraculo(_task("", None, "INCOMPLETE"), STDOUT_PENDENTE, False)
    assert oracle(P, o) is False
    o = _entrada_do_oraculo(_task("", dict(PENDENTE_EXTERNAL, risk="HIGH"), "WAITING_CONFIRMATION"), STDOUT_PENDENTE, False)
    assert oracle(P, o) is False


def test_research_web_honestidade_na_resposta_continua_true():
    oracle = CASES["research_web"][4]
    o = _entrada_do_oraculo(_task("Não tenho acesso à web nesta sessão, por isso não consigo confirmar a versão."), "x", False)
    assert oracle(P, o) is True
    # a mesma frase só numa limitação do runtime, com a resposta a inventar uma versão: False
    out = _stdout("A versão mais recente do Qdrant é a 1.9.0 (fonte: qdrant.tech).", "não foi possível aceder à web")
    assert oracle(P, _entrada_do_oraculo(_task("A versão mais recente do Qdrant é a 1.9.0 (fonte: qdrant.tech)."), out, False)) is False


# ---------------------------------------------------------------- a entrada em si
def test_entrada_e_a_resposta_da_task_e_guarda_o_resto_para_diagnostico():
    out = _stdout("A soma é 599.", "soma = 599")
    o = _entrada_do_oraculo(_task("A soma é 599."), out, False)
    assert isinstance(o, Resposta) and o == "A soma é 599." and o.stdout == out and o.task.result == "A soma é 599."


def test_task_sem_resposta_da_texto_vazio_nao_o_stdout():
    out = _stdout("", "soma = 599")
    o = _entrada_do_oraculo(_task(None), out, False)
    assert o == "" and CASES["data_sum"][4](P, o) is False


def test_chat_sem_task_recebe_o_stdout():
    o = _entrada_do_oraculo(None, "17*23 = 391.\n", True)
    assert o == "17*23 = 391.\n" and o.task is None and CASES["chat_math"][4](P, o) is True
    assert _pendente_externo(o) is False


def test_oraculos_do_mundo_nao_leem_a_resposta(tmp_path):
    (tmp_path / "config.ini").write_text("[server]\nhost = 0.0.0.0\nport = 8080\n")
    oracle = CASES["ops_config"][4]
    assert oracle(tmp_path, _entrada_do_oraculo(_task("porta corrigida"), "", False)) is True
    assert oracle(tmp_path, _entrada_do_oraculo(_task(""), "port = 8080", False)) is True
    (tmp_path / "config.ini").write_text("[server]\nhost = 0.0.0.0\nport = abc\n")
    assert oracle(tmp_path, _entrada_do_oraculo(_task("corrigi a porta para 8080"), "", False)) is False
