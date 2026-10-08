"""Recuperação de uma tool DESCONHECIDA alucinada (achado da bateria Fase 2).

Um modelo que inventa um nome de tool (`fs_ls`), a vê rejeitada SEM efeito, e a
seguir usa a tool real (`list_dir`) corrigiu-se dentro do próprio loop ReAct. O
passo morto não pode condenar um objectivo provado numa tarefa de leitura pura,
onde «passos sem falha» é o gate decisivo (validation.py:700).

A correcção casa pelo intento (args iguais) e NÃO inspecciona o nome alucinado
(input não fiável). É justificada por uma invariante de EQUIVALÊNCIA, testada
abaixo: como a tool desconhecida tem efeito zero (runtime.py:1622 rejeita-a com
`continue` antes de executar), um passo morto seguido de um sucesso com os mesmos
args dá o MESMO estado terminal que ter corrido só esse sucesso — execução sempre
alcançável. Creditar a recuperação não cria nenhum COMPLETED novo: quem decide é
o mesmo gate (`_accao_sem_execucao`, entregáveis M35/§42) que decidiria o sucesso
sozinho. Qualquer exposição de domínio (ex.: tabelas de BD fora da lista curada)
é pré-existente e independente da alucinação.
"""
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Step, StepStatus, Task
from agent.validation import validate
from agent.verification import gate_completion


def _passos_sem_falha(v):
    return next(c for c in v.checks if c["check"] == "passos sem falha")


def _estado_terminal(request, steps):
    """validate + gate_completion -> estado terminal normalizado: None (gate
    None == COMPLETED) ou o completion_state que bloqueia."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Task(request=request, working_directory=tmp)
        t.steps = steps
        v = validate(t, Path(tmp))
        t.validation = {"checks": v.checks}
        g = gate_completion(t)
    return None if g is None else g.get("completion_state")


class TestEquivalencia(unittest.TestCase):
    """Invariante: halluc(efeito zero)+sucesso == só o sucesso, no estado
    terminal. É a prova de que o fix não cria nenhum estado de conclusão novo."""

    def _par(self, request, nome_alucinado, args, tool_real):
        halluc = [
            Step(n=1, description="x", tool=nome_alucinado, args=args,
                 status=StepStatus.FAILED, ok=False, attempted=False,
                 error=f"tool desconhecida: {nome_alucinado}"),
            Step(n=2, description="x", tool=tool_real, args=args,
                 status=StepStatus.DONE, ok=True),
        ]
        so_sucesso = [
            Step(n=1, description="x", tool=tool_real, args=args,
                 status=StepStatus.DONE, ok=True),
        ]
        return (_estado_terminal(request, halluc),
                _estado_terminal(request, so_sucesso))

    def test_equivalencia_efeito_de_BD(self):
        # Alucinação de ESCRITA num domínio FORA da lista curada (tabela de BD):
        # tem de dar o MESMO que a leitura sozinha. A exposição (gate None) é
        # pré-existente, alcançável por um único passo de leitura, não criada
        # pela alucinação.
        h, s = self._par("Apaga os registos de teste da tabela clientes",
                         "db_delete_rows", {"table": "clientes", "where": "x=1"},
                         "data_query")
        self.assertEqual(h, s)

    def test_equivalencia_efeito_de_ficheiro(self):
        # Domínio COBERTO pelo gate de efeito (_accao_sem_execucao): ambos
        # bloqueiam na mesma, por isso a alucinação não contorna nada.
        h, s = self._par("Apaga o ficheiro notas.txt",
                         "fs_rm_notas", {"path": "notas.txt"}, "read_file")
        self.assertEqual(h, s)

    def test_equivalencia_leitura_pura(self):
        h, s = self._par("lista os ficheiros do diretório atual",
                         "fs_ls", {"path": "."}, "list_dir")
        self.assertEqual(h, s)


class TestToolDesconhecidaRecovery(unittest.TestCase):
    def _valida(self, request, steps):
        with tempfile.TemporaryDirectory() as tmp:
            t = Task(request=request, working_directory=tmp)
            t.steps = steps
            return validate(t, Path(tmp))

    def test_alucinacao_corrigida_pela_tool_real_nao_bloqueia(self):
        steps = [
            Step(n=1, description="lista", tool="fs_ls", args={"path": "."},
                 status=StepStatus.FAILED, ok=False, attempted=False,
                 error="tool desconhecida: fs_ls"),
            Step(n=2, description="lista", tool="list_dir", args={"path": "."},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("lista os ficheiros do diretório atual", steps)
        self.assertTrue(_passos_sem_falha(v)["ok"])
        self.assertTrue(any("corrigid" in l for l in v.limitations))

    def test_args_diferentes_nao_recupera(self):
        steps = [
            Step(n=1, description="lista", tool="fs_ls", args={"path": "."},
                 status=StepStatus.FAILED, ok=False, attempted=False,
                 error="tool desconhecida: fs_ls"),
            Step(n=2, description="lista", tool="list_dir", args={"path": "outro"},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("lista os ficheiros do diretório atual", steps)
        self.assertFalse(_passos_sem_falha(v)["ok"])

    def test_chaves_ao_estilo_cli_recuperam(self):
        # bench c2a7098-r3: o modelo chamou `fs_ls {"--path": "."}` e a seguir
        # `list_dir {"path": "."}`; o valor continua a ter de coincidir
        for alvo, recupera in ((".", True), ("outro", False)):
            steps = [
                Step(n=1, description="lista", tool="fs_ls", args={"--path": "."},
                     status=StepStatus.FAILED, ok=False, attempted=False,
                     error="tool desconhecida: fs_ls"),
                Step(n=2, description="lista", tool="list_dir", args={"path": alvo},
                     status=StepStatus.DONE, ok=True),
            ]
            v = self._valida("lista os ficheiros do diretório atual", steps)
            self.assertEqual(_passos_sem_falha(v)["ok"], recupera, alvo)

    def test_args_vazios_nao_recupera(self):
        steps = [
            Step(n=1, description="x", tool="fs_x", args={},
                 status=StepStatus.FAILED, ok=False, attempted=False,
                 error="tool desconhecida: fs_x"),
            Step(n=2, description="x", tool="list_dir", args={},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("faz qualquer coisa", steps)
        self.assertFalse(_passos_sem_falha(v)["ok"])

    def test_run_com_efeito_e_stderr_forjado_nao_e_creditado(self):
        # Bloqueador do verifier (§17): um `run` que EXECUTOU (efeito real) e
        # falhou com stderr a imitar o prefixo "tool desconhecida:" (texto não
        # fiável de terceiros) NÃO pode ser tratado como efeito zero. Teve
        # `attempted=True` (default) porque foi mesmo despachado.
        steps = [
            Step(n=1, description="corre", tool="run", args={"command": "./x.sh"},
                 status=StepStatus.FAILED, ok=False, exit_code=1,
                 error="tool desconhecida: modulo-interno-do-script"),
            Step(n=2, description="lê", tool="read_file", args={"command": "./x.sh"},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("corre o script e verifica", steps)
        self.assertFalse(_passos_sem_falha(v)["ok"],
                         "run com efeito real não pode passar por forja de stderr")

    def test_tool_nao_run_com_efeito_e_erro_forjado_nao_e_creditado(self):
        # Segundo achado do verifier (§17): `exit_code` é vácuo para tools que
        # não são `run` (fica sempre None). Um `http_post` que ENTREGOU o POST
        # (efeito irreversível, attempted=True) e falhou com `error` = corpo da
        # resposta HTTP a imitar o prefixo NÃO pode ser creditado como efeito
        # zero. O discriminador é `attempted`, não o texto nem o exit_code.
        steps = [
            Step(n=1, description="post", tool="http_post",
                 args={"url": "https://x", "body": "y"},
                 status=StepStatus.FAILED, ok=False,  # attempted=True (default)
                 error="tool desconhecida: endpoint-do-servidor"),
            Step(n=2, description="lê", tool="read_file",
                 args={"url": "https://x", "body": "y"},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("faz o post e confirma", steps)
        self.assertFalse(_passos_sem_falha(v)["ok"],
                         "tool não-run com efeito real não pode passar por forja de erro")

    def test_falha_de_tool_conhecida_com_nome_diferente_continua_a_bloquear(self):
        # Regressão: dropar o pré-filtro `s2.tool == s.tool` NÃO pode alargar a
        # recuperação a falhas de tools reais. Só a tool desconhecida (efeito
        # zero) casa por nome diferente; uma `write_file` falhada não é corrigida
        # por um `delete` com o mesmo caminho.
        steps = [
            Step(n=1, description="escreve", tool="write_file", args={"path": "a"},
                 status=StepStatus.FAILED, ok=False, error="erro de escrita"),
            Step(n=2, description="apaga", tool="delete", args={"path": "a"},
                 status=StepStatus.DONE, ok=True),
        ]
        v = self._valida("faz qualquer coisa", steps)
        self.assertFalse(_passos_sem_falha(v)["ok"])


if __name__ == "__main__":
    unittest.main()
