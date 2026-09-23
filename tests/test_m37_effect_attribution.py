"""M37.1 — atribuição de efeito de um `write_file` em voo (CE-1, CE-2).

CE-1: a pós-condição de `write_file` só testa existência. Com dois
escritores do mesmo alvo (dois papéis da equipa, ou um processo externo), o
passo A interrompido antes de executar era classificado APPLIED porque o
conteúdo de B diferia do anterior e o ficheiro existia. A escrita de A
perdia-se em silêncio.

CE-2: sobre um ficheiro anterior grande ou binário não havia hash
(`previous_content_hash` só existe para texto ≤ COMPENSATION_MAX_CHARS) e a
reconciliação caía na existência: APPLIED sem escrita nenhuma.

Contrato novo: a transacção de `write_file` guarda o sha256 dos bytes que o
passo ia escrever e, para alvo pré-existente, o sha256 em bytes do anterior.
Só o conteúdo pretendido atribui APPLIED; só o anterior intacto atribui
NOT_APPLIED; o resto é UNKNOWN (ou PARTIAL se o alvo desapareceu).
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agent import simulation as sim
from agent.contracts import Step, StepStatus, Task
from agent.tools import ToolContext, build_registry

from tests.test_m36_3a_recovery import _TeamBase


class _Unit(unittest.TestCase):

    def setUp(self):
        self.wd = Path(tempfile.mkdtemp())
        self.ctx = ToolContext(self.wd, 10)
        self.wf = build_registry().get("write_file")

    def _preparar(self, path, content):
        args = {"path": path, "content": content}
        s = Step(n=1, description="", tool="write_file", args=args, status=StepStatus.RUNNING)
        cls = sim.classify_transaction(self.wf, args, self.ctx)
        s.transaction = sim.prepare_transaction(s, sim.SimulationResult(operation="write_file"), cls,
                                                spec=self.wf, args=args, ctx=self.ctx)
        return s

    def _efeito(self, s):
        return sim.classify_inflight_effect(s, self.wf, self.ctx)


class TestCE1OutroEscritor(_Unit):

    def test_preexistente_reescrito_por_outro_nao_e_atribuido_a_este_passo(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "conteudo de A")
        (self.wd / "a.txt").write_text("conteudo de B")     # B escreve; A nunca corre
        v = self._efeito(a)
        self.assertNotEqual(v["effect"], sim.EFFECT_APPLIED,
                            "a escrita de B não pode ser atribuída ao passo A")
        self.assertNotEqual(v["effect"], sim.EFFECT_NOT_APPLIED,
                            "nem o estado prova que A não correu (podia ter corrido antes de B)")
        self.assertEqual(v["effect"], sim.EFFECT_UNKNOWN)

    def test_alvo_novo_criado_por_outro_nao_e_atribuido_a_este_passo(self):
        a = self._preparar("novo.txt", "de A")
        self.assertEqual(a.transaction["class"], sim.TransactionClass.REVERSIBLE.value)
        (self.wd / "novo.txt").write_text("de B")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)

    def test_conteudo_pretendido_presente_e_applied(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "conteudo de A")
        ok, _, err = self.wf.run(a.args, self.ctx)
        self.assertTrue(ok, err)
        v = self._efeito(a)
        self.assertEqual(v["effect"], sim.EFFECT_APPLIED)
        self.assertEqual(v["verified_by"], "transaction:intended_sha256")

    def test_paridade_de_encoding_com_a_tool_real(self):
        """O hash pretendido é dos bytes que `Path.write_text` produz, não de
        uma codificação escolhida à parte."""
        a = self._preparar("acentos.md", "Relatório: ação, coração — ✓\nlinha 2\n")
        self.wf.run(a.args, self.ctx)
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_APPLIED)

    def test_anterior_intacto_continua_not_applied(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "novo")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)

    def test_escrita_igual_ao_anterior_e_applied(self):
        """Estado == pretendido == anterior: o efeito está presente e repeti-lo
        é nulo. Nunca NOT_APPLIED, que convidaria a repetir."""
        (self.wd / "a.txt").write_text("igual")
        a = self._preparar("a.txt", "igual")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_APPLIED)

    def test_outro_escritor_com_os_bytes_pretendidos_e_applied_nao_causal(self):
        """APPLIED é afirmação de efeito PRESENTE, não de causa: se outro
        escritor deixou exactamente os bytes deste passo, o estado não
        distingue as duas histórias e repetir seria nulo. Nunca NOT_APPLIED."""
        a = self._preparar("novo.txt", "mesmo conteudo")
        (self.wd / "novo.txt").write_text("mesmo conteudo")
        v = self._efeito(a)
        self.assertEqual(v["effect"], sim.EFFECT_APPLIED)
        self.assertEqual(v["verified_by"], "transaction:intended_sha256")

    def test_escrita_truncada_nao_e_applied(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "0123456789" * 50)
        (self.wd / "a.txt").write_text("0123456789" * 7)     # morreu a meio
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)

    def test_alvo_preexistente_desaparecido_e_partial(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "novo")
        (self.wd / "a.txt").unlink()
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_PARTIAL)

    def test_alvo_novo_ausente_continua_not_applied(self):
        a = self._preparar("novo.txt", "x")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)


class TestCE2GrandeOuBinario(_Unit):

    def test_texto_grande_preexistente_sem_escrita_e_not_applied(self):
        grande = "linha de texto\n" * (sim.COMPENSATION_MAX_CHARS // 5)
        (self.wd / "g.txt").write_text(grande)
        a = self._preparar("g.txt", "curto")
        self.assertEqual(a.transaction["previous_content_hash"], "",
                         "pré-condição do defeito: sem hash de texto acima do limite")
        self.assertNotIn(grande[:100], str(a.transaction),
                         "o conteúdo anterior grande nunca é copiado para o estado")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)
        self.wf.run(a.args, self.ctx)
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_APPLIED)

    def test_binario_preexistente_sem_escrita_e_not_applied(self):
        (self.wd / "b.bin").write_bytes(bytes(range(256)) * 4)
        a = self._preparar("b.bin", "texto")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)

    def test_binario_substituido_por_terceiro_e_unknown(self):
        (self.wd / "b.bin").write_bytes(bytes(range(256)) * 4)
        a = self._preparar("b.bin", "texto")
        (self.wd / "b.bin").write_bytes(b"\x00\x01outro")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)

    def test_acima_do_limite_de_hash_nunca_e_applied_por_existencia(self):
        orig = sim.PREVIOUS_HASH_MAX_BYTES
        sim.PREVIOUS_HASH_MAX_BYTES = 16
        try:
            (self.wd / "g.bin").write_bytes(b"\x00\xff" * 32)
            a = self._preparar("g.bin", "outro")
            self.assertNotIn("previous_sha256", a.transaction)
            v = self._efeito(a)
            self.assertEqual(v["effect"], sim.EFFECT_UNKNOWN,
                             "sem hash anterior, o anterior intacto não prova nada — nunca APPLIED")
            self.wf.run(a.args, self.ctx)
            self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_APPLIED,
                             "o conteúdo pretendido atribui mesmo sem hash anterior")
        finally:
            sim.PREVIOUS_HASH_MAX_BYTES = orig

    def test_segredo_para_la_do_primeiro_mega_nao_deixa_hash(self):
        """Scan e hash são dos MESMOS bytes, e não há hash sem scan: um
        segredo no fim de um ficheiro grande nunca chega ao estado."""
        orig = sim.PREVIOUS_HASH_MAX_BYTES
        sim.PREVIOUS_HASH_MAX_BYTES = 4096
        try:
            (self.wd / "cfg").write_text("x" * 5000 + "\nDB_PASSWORD=Sup3rSecr3tValue\n")
            a = self._preparar("cfg", "novo")
        finally:
            sim.PREVIOUS_HASH_MAX_BYTES = orig
        self.assertNotIn("previous_sha256", a.transaction)

    def test_anterior_com_segredo_nao_deixa_hash_persistido(self):
        segredo = "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
        (self.wd / ".env").write_text(segredo)
        a = self._preparar(".env", "X=1\n")
        self.assertNotIn("previous_sha256", a.transaction)
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN,
                         "sem hash do anterior não há NOT_APPLIED por falta de prova")

    def test_conteudo_pretendido_com_segredo_nao_deixa_hash(self):
        a = self._preparar("x.txt", "password = 'hunter2hunter2hunter2'\ntoken=ghp_" + "a" * 36)
        self.assertNotIn("intended_sha256", a.transaction)

    def test_pretendido_com_segredo_e_outro_escritor_nunca_e_applied(self):
        """Sem hash pretendido a transacção continua marcada como M37.1: não
        cai na leitura antiga, que atribuiria APPLIED por existência."""
        (self.wd / "x.txt").write_text("h0")
        a = self._preparar("x.txt", "password = 'hunter2hunter2hunter2'")
        self.assertEqual(a.transaction["effect_identity"], sim.EFFECT_IDENTITY_VERSION)
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)
        (self.wd / "x.txt").write_text("de B")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)

    def test_pretendido_com_segredo_sobre_alvo_novo_criado_por_outro_e_unknown(self):
        a = self._preparar("novo.txt", "password = 'hunter2hunter2hunter2'")
        (self.wd / "novo.txt").write_text("de B")
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)

    def test_sem_nenhum_hash_nunca_e_applied_por_existencia(self):
        segredo = "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
        (self.wd / ".env").write_text(segredo)
        a = self._preparar(".env", "password = 'hunter2hunter2hunter2'")
        self.assertNotIn("intended_sha256", a.transaction)
        self.assertNotIn("previous_sha256", a.transaction)
        self.assertNotIn("hunter2", str(a.transaction))
        self.assertNotIn("wJalrXUtnFEMI", str(a.transaction))
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_UNKNOWN)


class TestCheckpointAntigo(_Unit):

    def test_transaccao_sem_identidade_mantem_a_leitura_de_m36_3a(self):
        """Checkpoints de antes de M37.1 não têm `intended_sha256`: a leitura
        antiga mantém-se para eles (a fronteira fica visível, não escondida)."""
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "novo")
        for k in ("effect_identity", "intended_sha256", "intended_size", "previous_sha256"):
            a.transaction.pop(k)
        self.assertEqual(self._efeito(a)["effect"], sim.EFFECT_NOT_APPLIED)
        (self.wd / "a.txt").write_text("novo")
        self.assertEqual(self._efeito(a)["verified_by"], "transaction+postcondition")

    def test_identidade_sobrevive_ao_round_trip_do_checkpoint(self):
        (self.wd / "a.txt").write_text("h0")
        a = self._preparar("a.txt", "novo")
        t = Task(request="x", working_directory=str(self.wd))
        t.steps.append(a)
        lido = Task.from_dict(t.to_dict()).steps[0]
        self.assertEqual(lido.transaction["intended_sha256"], a.transaction["intended_sha256"])
        (self.wd / "a.txt").write_text("de B")
        self.assertEqual(self._efeito(lido)["effect"], sim.EFFECT_UNKNOWN)


class TestCE1CaminhoDeEquipa(_TeamBase):
    """Pelo caminho real: o papel prepara e persiste a transacção dentro do
    lock (M36.3a), morre antes de escrever, outro escritor muda o alvo, e o
    resume reconcilia."""

    def test_crash_antes_da_escrita_com_outro_escritor_nao_e_applied(self):
        morto, runtime = self._crash(aplicar_efeito=False, pre="h0")
        (self.wd / "a.txt").write_text("escrito por outro papel")
        t = self._retomar(runtime, Task.from_dict(morto["estado"]).id)
        passo = t.steps[0]
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertEqual(passo.recovery["effect"], sim.EFFECT_UNKNOWN)
        self.assertIn("RECOVERY:UNKNOWN", passo.error)
        self.assertEqual((self.wd / "a.txt").read_text(), "escrito por outro papel",
                         "a recuperação não toca no alvo")

    def test_crash_depois_da_escrita_continua_applied(self):
        morto, runtime = self._crash(aplicar_efeito=True, pre="h0")
        t = self._retomar(runtime, Task.from_dict(morto["estado"]).id)
        self.assertEqual(t.steps[0].recovery["effect"], sim.EFFECT_APPLIED)
        self.assertEqual(t.steps[0].recovery["verified_by"], "transaction:intended_sha256")

    def test_crash_sobre_binario_preexistente_sem_escrita_e_not_applied(self):
        (self.wd / "a.txt").write_bytes(os.urandom(8192))
        morto, runtime = self._crash(aplicar_efeito=False)
        t = self._retomar(runtime, Task.from_dict(morto["estado"]).id)
        self.assertEqual(t.steps[0].recovery["effect"], sim.EFFECT_NOT_APPLIED)


if __name__ == "__main__":
    unittest.main()
