"""M28 — Planeamento hierárquico, grafos de objectivos e dependências.

Alvos com tolerância zero, todos determinísticos:
    FALSO PRONTO / FALSO COMPLETO / CICLO ACEITE /
    ESCALADA DE SCOPE / TRABALHO VERIFICADO PERDIDO

Nada aqui depende de um modelo se portar bem: validação, DAG, prontidão,
invalidação e nível de replaneamento são aritmética, não julgamento.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

from agent import hierarchy as H
from agent.knowledge import Scope


class _Task:
    """Superfície mínima que `hierarchy` usa de uma Task real: os mesmos
    nomes de campo de agent/contracts.py::Task."""

    def __init__(self, project="luna"):
        self.project = project
        self.context = {}
        self.artifact_ids = []
        self.validation = None
        self.steps = []
        self.id = "t1"


def prop(nid, obj, *, type="TASK", parent="", deps=(), crit=(), entity=""):
    return {"id": nid, "type": type, "objective": obj, "parent": parent,
            "depends_on": list(deps), "success_criteria": list(crit), "entity_ref": entity}


ARVORE = [
    prop("sg", "recolher e comparar duas fontes", type="SUBGOAL",
         crit=["as duas fontes foram comparadas"]),
    prop("a", "obter a fonte primária do fornecedor", parent="sg"),
    prop("b", "obter a fonte secundária do arquivo", parent="sg"),
    prop("c", "comparar as duas fontes obtidas", parent="sg",
         deps=[{"kind": "REQUIRES_COMPLETION", "ref": "a"},
               {"kind": "REQUIRES_COMPLETION", "ref": "b"}]),
]


class _Base(unittest.TestCase):
    def setUp(self):
        self.t = _Task()

    def build(self, proposal=None, **kw):
        kw.setdefault("project_id", "luna")
        return H.build(self.t, proposal or [dict(p) for p in ARVORE], **kw)

    def verificar(self, nid, ref="art1"):
        """Verifica um nó com evidência REAL (um artefacto registado)."""
        if ref not in self.t.artifact_ids:
            self.t.artifact_ids.append(ref)
        return H.verify_node(self.t, nid, evidence=[ref], verifier="validation")


# ---------------------------------------------------------------------------
# A. Modelo de hierarquia
# ---------------------------------------------------------------------------
class TestModelo(_Base):
    def test_hierarquia_instala_com_ordem_topologica(self):
        r = self.build()
        self.assertTrue(r["installed"])
        st = H.state_if_any(self.t)
        self.assertEqual(len(st["order"]), 4)
        # a ordem é consequência das DEPENDÊNCIAS, não da ordem da proposta:
        # `c` vem depois de `a` e `b` porque depende dos dois
        self.assertLess(st["order"].index("a"), st["order"].index("c"))
        self.assertLess(st["order"].index("b"), st["order"].index("c"))

    def test_task_sem_hierarquia_nao_cria_estado(self):
        self.assertEqual(H.state_if_any(self.t), {})
        self.assertEqual(H.nodes(self.t), {})
        self.assertIsNone(H.next_ready(self.t))
        self.assertNotIn("hierarchy", self.t.context)

    def test_dois_niveis_apenas(self):
        self.assertEqual(set(H.NODE_TYPE), {"SUBGOAL", "TASK"})
        self.assertEqual(H.MAX_DEPTH, 2)

    def test_no_so_tem_campos_com_consumidor(self):
        self.build()
        no = H.get(self.t, "a")
        for campo in ("node_id", "type", "objective", "parent", "depends_on",
                      "success_criteria", "status", "verified", "plan_version", "evidence"):
            self.assertIn(campo, no)

    def test_filhos_e_descendentes(self):
        self.build()
        self.assertEqual({c["node_id"] for c in H.children(self.t, "sg")}, {"a", "b", "c"})
        self.assertEqual(set(H.descendants(self.t, "sg")), {"a", "b", "c"})
        self.assertEqual(H.descendants(self.t, "a"), [])

    def test_estado_persiste_no_contexto_da_task(self):
        self.build()
        # mesma persistência de sempre: TaskStore.save(task) serializa context
        import json
        json.dumps(self.t.context)
        self.assertIn("hierarchy", self.t.context)


# ---------------------------------------------------------------------------
# B. Validação determinística
# ---------------------------------------------------------------------------
class TestValidacao(_Base):
    def test_proposta_vazia_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([])

    def test_objectivo_curto_ou_longo_rejeitado(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "x")])
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "x" * 300)])

    def test_id_invalido_rejeitado(self):
        for nid in ("", "a b", "../x", "a" * 40, "a;rm"):
            with self.assertRaises(H.HierarchyError, msg=nid):
                H.validate_proposal([prop(nid, "fazer alguma coisa concreta")])

    def test_id_repetido_rejeitado(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer a primeira coisa"),
                                 prop("a", "fazer a segunda coisa")])

    def test_parent_inexistente_rejeitado(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer alguma coisa", parent="fantasma")])

    def test_auto_parentalidade_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer alguma coisa", parent="a")])

    def test_profundidade_excessiva_rejeitada(self):
        p = [prop("s1", "nivel um do trabalho", type="SUBGOAL", crit=["c"]),
             prop("s2", "nivel dois do trabalho", type="SUBGOAL", parent="s1", crit=["c"]),
             prop("s3", "nivel tres do trabalho", type="SUBGOAL", parent="s2", crit=["c"]),
             prop("x", "fazer a coisa final", parent="s3")]
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal(p)

    def test_demasiados_nos_rejeitado(self):
        p = [prop(f"n{i}", f"fazer a coisa numero {i}") for i in range(H.MAX_NODES + 1)]
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal(p)

    def test_demasiados_filhos_rejeitado(self):
        p = [prop("sg", "o subobjectivo grande", type="SUBGOAL", crit=["c"])]
        p += [prop(f"n{i}", f"fazer a coisa numero {i}", parent="sg")
              for i in range(H.MAX_CHILDREN + 1)]
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal(p)

    def test_subgoal_sem_criterio_proprio_rejeitado(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("sg", "um subobjectivo qualquer", type="SUBGOAL"),
                                 prop("a", "fazer alguma coisa", parent="sg")])

    def test_task_com_filhos_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "uma tarefa folha qualquer"),
                                 prop("b", "outra tarefa qualquer", parent="a")])

    def test_dependencia_desconhecida_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer a primeira coisa"),
                                 prop("b", "fazer a segunda coisa",
                                      deps=[{"kind": "REQUIRES_MAGIC", "ref": "a"}])])

    def test_dependencia_sem_referencia_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer a primeira coisa",
                                      deps=[{"kind": "REQUIRES_COMPLETION", "ref": ""}])])

    def test_dependencia_de_no_inexistente_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer a primeira coisa", deps=["fantasma"])])

    def test_auto_dependencia_rejeitada(self):
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal([prop("a", "fazer a primeira coisa", deps=["a"])])

    def test_dependencia_em_string_e_normalizada(self):
        out = H.validate_proposal([prop("a", "fazer a primeira coisa"),
                                   prop("b", "fazer a segunda coisa", deps=["a"])])
        d = [n for n in out if n["id"] == "b"][0]["depends_on"][0]
        self.assertEqual(d, {"kind": "REQUIRES_COMPLETION", "ref": "a", "detail": ""})

    def test_poucos_tipos_de_dependencia(self):
        self.assertEqual(len(H.DEPENDENCY), 4)


# ---------------------------------------------------------------------------
# C. DAG
# ---------------------------------------------------------------------------
class TestDAG(_Base):
    def test_ciclo_simples_detectado(self):
        self.assertEqual(H.detect_cycle({"a": ["b"], "b": ["a"]}), ["a", "b"])

    def test_ciclo_de_tres_detectado(self):
        self.assertEqual(H.detect_cycle({"a": ["b"], "b": ["c"], "c": ["a"]}),
                         ["a", "b", "c"])

    def test_dag_nao_reporta_ciclo(self):
        self.assertEqual(H.detect_cycle({"a": [], "b": ["a"], "c": ["a", "b"]}), [])

    def test_ciclo_rejeitado_antes_de_executar(self):
        p = [prop("a", "fazer a primeira coisa", deps=["c"]),
             prop("b", "fazer a segunda coisa", deps=["a"]),
             prop("c", "fazer a terceira coisa", deps=["b"])]
        with self.assertRaises(H.CycleError):
            H.validate_proposal(p)
        r = H.build(self.t, p, project_id="luna")
        self.assertFalse(r["installed"])
        self.assertIn("ciclo", r["reason"])
        self.assertEqual(H.state_if_any(self.t), {})

    def test_ciclo_de_parentalidade_rejeitado(self):
        p = [prop("s1", "primeiro subobjectivo", type="SUBGOAL", parent="s2", crit=["c"]),
             prop("s2", "segundo subobjectivo", type="SUBGOAL", parent="s1", crit=["c"])]
        with self.assertRaises(H.HierarchyError):
            H.validate_proposal(p)

    def test_ordem_topologica_e_estavel(self):
        deps = {"a": [], "b": [], "c": ["a", "b"], "d": ["c"]}
        self.assertEqual(H.topological_order(deps), ["a", "b", "c", "d"])
        self.assertEqual({H.topological_order(deps)[-1] for _ in range(20)}, {"d"})

    def test_deteccao_de_ciclo_e_pura(self):
        import ast
        import inspect
        # nenhuma chamada a nada fora de builtins: não há como consultar um
        # modelo, ler estado ou tocar no disco a partir daqui
        arvore = ast.parse(inspect.getsource(H.detect_cycle).strip())
        chamadas = {n.func.id for n in ast.walk(arvore)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertTrue(chamadas <= {"sorted", "set", "len", "list"}, chamadas)
        self.assertFalse([n for n in ast.walk(arvore) if isinstance(n, (ast.Import,
                                                                       ast.ImportFrom))])


# ---------------------------------------------------------------------------
# D. Prontidão — UNKNOWN nunca vira READY
# ---------------------------------------------------------------------------
class TestProntidao(_Base):
    def test_folhas_sem_dependencia_estao_prontas(self):
        self.build()
        self.assertEqual({r["node_id"] for r in H.ready_set(self.t)}, {"a", "b"})

    def test_dependencia_por_satisfazer_bloqueia(self):
        self.build()
        self.assertEqual(H.readiness(self.t, "c")["readiness"], "BLOCKED")

    def test_executado_sem_verificacao_nao_desbloqueia(self):
        self.build()
        H.verify_node(self.t, "a", evidence=[], verifier="validation")
        H.verify_node(self.t, "b", evidence=[], verifier="validation")
        self.assertEqual(H.get(self.t, "a")["status"], "DONE")
        self.assertFalse(H.get(self.t, "a")["verified"])
        r = H.readiness(self.t, "c")
        self.assertEqual(r["readiness"], "BLOCKED")
        self.assertIn("não verificado", r["blocking"][0]["reason"])

    def test_dependencias_verificadas_desbloqueiam(self):
        self.build()
        self.verificar("a", "art-a")
        self.verificar("b", "art-b")
        self.assertEqual(H.readiness(self.t, "c")["readiness"], "READY")

    def test_dependencia_do_subgoal_bloqueia_folha_filha(self):
        p = [prop("sg1", "produzir as duas fontes", type="SUBGOAL",
                  crit=["as duas fontes existem"]),
             prop("a", "obter a fonte primária", parent="sg1"),
             prop("b", "obter a fonte secundária", parent="sg1"),
             prop("sg2", "agregar as fontes", type="SUBGOAL",
                  deps=[{"kind": "REQUIRES_COMPLETION", "ref": "a"},
                        {"kind": "REQUIRES_COMPLETION", "ref": "b"}],
                  crit=["as duas fontes foram agregadas"]),
             prop("c", "escrever a agregação", parent="sg2")]
        self.build(p)
        self.assertEqual({r["node_id"] for r in H.ready_set(self.t)}, {"a", "b"})
        self.assertEqual(H.readiness(self.t, "c")["readiness"], "BLOCKED")
        self.verificar("a", "art-a")
        self.verificar("b", "art-b")
        self.assertEqual(H.readiness(self.t, "c")["readiness"], "READY")

    def test_dependencia_de_estado_desconhecido_da_unknown_nunca_ready(self):
        p = [prop("sg", "por o servico a funcionar", type="SUBGOAL", crit=["servico responde"]),
             prop("a", "preparar a configuracao", parent="sg"),
             prop("b", "usar o servico remoto", parent="sg",
                  deps=[{"kind": "REQUIRES_STATE", "ref": "QDRANT", "detail": "UP"}])]
        self.build(p)
        r = H.readiness(self.t, "b")          # sem World Model => desconhecido
        self.assertEqual(r["readiness"], "UNKNOWN")
        self.assertNotIn("b", {x["node_id"] for x in H.ready_set(self.t)})

    def test_dependencia_de_artefacto(self):
        p = [prop("sg", "produzir e validar o relatorio", type="SUBGOAL",
                  crit=["relatorio validado"]),
             prop("a", "escrever o relatorio inicial", parent="sg"),
             prop("b", "validar o ficheiro produzido", parent="sg",
                  deps=[{"kind": "REQUIRES_ARTIFACT", "ref": "art-99"}])]
        self.build(p)
        self.assertEqual(H.readiness(self.t, "b")["readiness"], "BLOCKED")
        self.t.artifact_ids.append("art-99")
        self.assertEqual(H.readiness(self.t, "b")["readiness"], "READY")

    def test_dependencia_de_evidencia_sem_claim_da_unknown(self):
        p = [prop("sg", "confirmar antes de agir", type="SUBGOAL", crit=["confirmado"]),
             prop("a", "recolher os indicios iniciais", parent="sg"),
             prop("b", "agir sobre o que foi confirmado", parent="sg",
                  deps=[{"kind": "REQUIRES_EVIDENCE", "ref": "o servico esta activo"}])]
        self.build(p)
        self.assertEqual(H.readiness(self.t, "b")["readiness"], "UNKNOWN")

    def test_dependencia_de_evidencia_com_claim_forte_fica_ready(self):
        from agent import epistemic
        p = [prop("sg", "confirmar antes de agir", type="SUBGOAL", crit=["confirmado"]),
             prop("a", "recolher os indicios iniciais", parent="sg"),
             prop("b", "agir sobre o que foi confirmado", parent="sg",
                  deps=[{"kind": "REQUIRES_EVIDENCE", "ref": "o servico esta activo"}])]
        self.build(p)
        ev = epistemic.register_evidence(self.t, type="DETERMINISTIC_CHECK", source="probe",
                                         source_quality="DIRECT_OBSERVATION")
        epistemic.register_claim(self.t, subject="o servico esta activo", value="SIM",
                                 evidence_ids=[ev["id"]])
        self.assertEqual(H.readiness(self.t, "b")["readiness"], "READY")

    def test_pior_dependencia_manda(self):
        p = [prop("sg", "trabalho com duas condicoes", type="SUBGOAL", crit=["feito"]),
             prop("a", "primeira condicao concreta", parent="sg"),
             prop("b", "trabalho que depende de tudo", parent="sg",
                  deps=[{"kind": "REQUIRES_COMPLETION", "ref": "a"},
                        {"kind": "REQUIRES_STATE", "ref": "QDRANT"}])]
        self.build(p)
        self.verificar("a", "art-a")
        # completion satisfeita, estado desconhecido -> UNKNOWN, nunca READY
        self.assertEqual(H.readiness(self.t, "b")["readiness"], "UNKNOWN")

    def test_no_inexistente_e_unknown_nao_ready(self):
        self.assertEqual(H.readiness(self.t, "fantasma")["readiness"], "UNKNOWN")

    def test_next_ready_e_deterministico(self):
        self.build()
        self.assertEqual({H.next_ready(self.t)["node_id"] for _ in range(20)}, {"a"})

    def test_subgoals_nao_entram_no_conjunto_pronto(self):
        self.build()
        self.assertNotIn("sg", {r["node_id"] for r in H.ready_set(self.t)})


# ---------------------------------------------------------------------------
# E. Verificação e fecho
# ---------------------------------------------------------------------------
class TestFecho(_Base):
    def test_modelo_nao_verifica_um_no(self):
        self.build()
        self.t.artifact_ids.append("art-a")
        r = H.verify_node(self.t, "a", evidence=["art-a"], verifier="model")
        self.assertFalse(r["verified"])
        self.assertIn("modelo", r["reason"])

    def test_evidencia_inventada_nao_verifica(self):
        self.build()
        r = H.verify_node(self.t, "a", evidence=["art-que-nao-existe"], verifier="validation")
        self.assertFalse(r["verified"])

    def test_artefacto_real_verifica(self):
        self.build()
        r = self.verificar("a", "art-a")
        self.assertTrue(r["verified"])
        self.assertEqual(r["evidence"][0]["kind"], "ARTIFACT")

    def test_claim_fraco_nao_verifica(self):
        from agent import epistemic
        self.build()
        ev = epistemic.register_evidence(self.t, type="MODEL_INFERENCE", source="llm",
                                         source_quality="UNVERIFIED")
        cl = epistemic.register_claim(self.t, subject="acho que esta feito",
                                      evidence_ids=[ev["id"]])
        r = H.verify_node(self.t, "a", evidence=[cl["id"]], verifier="validation")
        self.assertFalse(r["verified"])

    def test_filhos_completos_nao_chega_para_fechar_o_pai(self):
        self.build()
        for nid in ("a", "b", "c"):
            H.verify_node(self.t, nid, evidence=[], verifier="validation")
        H.close_parents(self.t)
        sg = H.get(self.t, "sg")
        self.assertNotEqual(sg["status"], "DONE")
        self.assertEqual(sg["status"], "BLOCKED")
        self.assertIn("sem verificação", sg["reason"])

    def test_filhos_verificados_mas_criterio_proprio_por_satisfazer(self):
        self.build()
        for i, nid in enumerate(("a", "b", "c")):
            self.verificar(nid, f"art-{i}")
        # cada filho tem evidência própria e o critério do pai é a conjunção
        H.close_parents(self.t)
        self.assertEqual(H.get(self.t, "sg")["status"], "DONE")

    def test_criterio_proprio_com_varias_condicoes_exige_validacao(self):
        p = [prop("sg", "recolher e comparar duas fontes", type="SUBGOAL",
                  crit=["as fontes foram comparadas", "o relatorio foi escrito"]),
             prop("a", "obter a fonte primaria", parent="sg"),
             prop("b", "obter a fonte secundaria", parent="sg")]
        self.build(p)
        self.verificar("a", "art-a")
        self.verificar("b", "art-b")
        H.close_parents(self.t)
        # dois critérios e nenhuma verificação de conteúdo: não fecha
        self.assertEqual(H.get(self.t, "sg")["status"], "BLOCKED")
        # M29: um `pytest` a passar NÃO prova "as fontes foram comparadas".
        # Até M29 provava — qualquer check de conteúdo satisfazia qualquer
        # critério — e era falso. Evidência irrelevante mantém o pai fechado.
        self.t.validation = {"checks": [{"check": "pytest", "level": "content", "ok": True}]}
        H.close_parents(self.t)
        self.assertEqual(H.get(self.t, "sg")["status"], "BLOCKED")

    def test_filho_falhado_falha_o_pai(self):
        self.build()
        H.mark_failed(self.t, "a", reason="impossivel")
        H.close_parents(self.t)
        self.assertEqual(H.get(self.t, "sg")["status"], "FAILED")

    def test_subgoal_sem_criterio_avaliavel_nao_fecha(self):
        no = {"node_id": "x", "success_criteria": []}
        self.assertFalse(H._own_criteria_met(self.t, no)["met"])


# ---------------------------------------------------------------------------
# F. Anti-bloat
# ---------------------------------------------------------------------------
class TestAntiBloat(_Base):
    def test_duplicado_por_reordenacao_e_fundido(self):
        p = [prop("sg", "produzir o relatorio final", type="SUBGOAL", crit=["relatorio existe"]),
             prop("a", "escrever o relatorio final", parent="sg"),
             prop("b", "relatorio final escrever o", parent="sg"),
             prop("c", "validar o relatorio escrito", parent="sg", deps=["a"])]
        r = self.build(p)
        self.assertTrue(r["installed"])
        self.assertNotIn("b", H.nodes(self.t))
        self.assertTrue(any("duplicado" in x for x in r["flattened"]))

    def test_nomes_parecidos_mas_distintos_nao_fundem(self):
        # "fonte A" vs "fonte B" difere num carácter: fundir apagaria trabalho
        r = self.build()
        self.assertIn("a", H.nodes(self.t))
        self.assertIn("b", H.nodes(self.t))
        self.assertFalse([x for x in r["flattened"] if "duplicado" in x])

    def test_dependencia_transitiva_redundante_removida(self):
        p = [prop("sg", "cadeia de tres passos", type="SUBGOAL", crit=["cadeia completa"]),
             prop("a", "primeiro passo da cadeia", parent="sg"),
             prop("b", "segundo passo da cadeia", parent="sg", deps=["a"]),
             prop("c", "terceiro passo da cadeia", parent="sg", deps=["a", "b"])]
        r = self.build(p)
        deps = [d["ref"] for d in H.get(self.t, "c")["depends_on"]]
        self.assertEqual(deps, ["b"])
        self.assertTrue(any("transitiva" in x for x in r["flattened"]))

    def test_dependencia_repetida_removida(self):
        p = [prop("sg", "duas etapas do trabalho", type="SUBGOAL", crit=["etapas feitas"]),
             prop("a", "primeira etapa do trabalho", parent="sg"),
             prop("b", "segunda etapa do trabalho", parent="sg", deps=["a", "a"])]
        r = self.build(p)
        self.assertEqual(len(H.get(self.t, "b")["depends_on"]), 1)
        self.assertTrue(any("repetida" in x for x in r["flattened"]))

    def test_subgoal_de_filho_unico_e_colapsado(self):
        p = [prop("s1", "o contentor inutil", type="SUBGOAL", crit=["feito"]),
             prop("x", "a unica tarefa real", parent="s1"),
             prop("s2", "o outro contentor", type="SUBGOAL", crit=["tambem feito"]),
             prop("y", "outra tarefa real", parent="s2"),
             prop("z", "tarefa que depende das outras", deps=["x", "y"])]
        r = self.build(p)
        self.assertNotIn("s1", H.nodes(self.t))
        self.assertNotIn("s2", H.nodes(self.t))
        self.assertTrue(any("colapsado" in m for m in r["flattened"]))

    def test_dependencia_para_subgoal_colapsado_re_aponta(self):
        p = [prop("s1", "o contentor a colapsar", type="SUBGOAL", crit=["feito"]),
             prop("x", "a unica tarefa dentro dele", parent="s1"),
             prop("z", "tarefa que dependia do contentor", deps=["s1"])]
        self.build(p)
        self.assertEqual([d["ref"] for d in H.get(self.t, "z")["depends_on"]], ["x"])

    def test_subgoal_vazio_removido(self):
        p = [prop("s1", "um contentor sem filhos", type="SUBGOAL", crit=["feito"]),
             prop("x", "primeira tarefa independente"),
             prop("y", "segunda tarefa independente", deps=["x"])]
        r = self.build(p)
        self.assertNotIn("s1", H.nodes(self.t))
        self.assertTrue(any("sem filhos" in m for m in r["flattened"]))

    def test_trabalho_plano_nao_ganha_hierarquia(self):
        p = [prop("a", "fazer a primeira coisa"), prop("b", "fazer a segunda coisa")]
        r = self.build(p)
        self.assertFalse(r["installed"])
        self.assertIn("sem valor", r["reason"])
        self.assertEqual(H.state_if_any(self.t), {})

    def test_uma_so_tarefa_nao_vale_hierarquia(self):
        vale, _ = H.worth_decomposing([{"id": "a", "type": "TASK", "depends_on": []}])
        self.assertFalse(vale)


# ---------------------------------------------------------------------------
# G. Invalidação parcial — o valor todo de M28
# ---------------------------------------------------------------------------
class TestInvalidacaoParcial(_Base):
    def setUp(self):
        super().setUp()
        # A1 -> A2 -> B1 ; C1 independente
        p = [prop("sga", "primeiro subobjectivo do trabalho", type="SUBGOAL",
                  crit=["primeira parte concluida"]),
             prop("a1", "preparar o material inicial", parent="sga"),
             prop("a2", "transformar o material preparado", parent="sga", deps=["a1"]),
             prop("sgb", "segundo subobjectivo do trabalho", type="SUBGOAL",
                  crit=["segunda parte concluida"]),
             prop("b1", "publicar o material transformado", parent="sgb", deps=["a2"]),
             prop("c1", "tarefa completamente independente", parent="sgb")]
        self.build(p)
        for i, nid in enumerate(("a1", "a2", "c1")):
            self.verificar(nid, f"art-{nid}")

    def test_invalida_so_o_que_depende(self):
        r = H.invalidate(self.t, "a2", reason="fonte mudou")
        self.assertIn("a2", r["invalidated"])
        self.assertIn("b1", r["invalidated"])
        self.assertNotIn("c1", r["invalidated"])
        self.assertNotIn("a1", r["invalidated"])

    def test_trabalho_nao_afectado_e_preservado(self):
        r = H.invalidate(self.t, "a2", reason="fonte mudou")
        self.assertIn("a1", r["preserved"])
        self.assertIn("c1", r["preserved"])
        self.assertTrue(H.get(self.t, "a1")["verified"])
        self.assertTrue(H.get(self.t, "c1")["verified"])

    def test_no_invalidado_perde_a_verificacao(self):
        H.invalidate(self.t, "a2", reason="fonte mudou")
        self.assertFalse(H.get(self.t, "a2")["verified"])
        self.assertEqual(H.get(self.t, "a2")["status"], "STALE")

    def test_dependentes_transitivos(self):
        self.assertEqual(H.dependents_of(self.t, "a1"), ["a2", "b1"])
        self.assertEqual(H.dependents_of(self.t, "c1"), [])

    def test_invalidacao_por_entidade_do_world_model(self):
        p = [prop("sg", "trabalho que depende de um servico", type="SUBGOAL",
                  crit=["trabalho concluido"]),
             prop("x", "preparar localmente o material", parent="sg"),
             prop("y", "enviar para o servico remoto", parent="sg", entity="QDRANT"),
             prop("z", "confirmar o envio feito", parent="sg", deps=["y"])]
        t2 = _Task()
        H.build(t2, p, project_id="luna")
        t2.artifact_ids.extend(["a-x", "a-y"])
        H.verify_node(t2, "x", evidence=["a-x"], verifier="validation")
        H.verify_node(t2, "y", evidence=["a-y"], verifier="validation")
        r = H.invalidate_by_entity(t2, "QDRANT", reason="serviço caiu")
        self.assertIn("y", r["invalidated"])
        self.assertIn("z", r["invalidated"])
        self.assertIn("x", r["preserved"])

    def test_entidade_sem_nos_dependentes_nao_invalida_nada(self):
        r = H.invalidate_by_entity(self.t, "NADA", reason="x")
        self.assertEqual(r["invalidated"], [])
        self.assertIn("a1", r["preserved"])

    def test_invalidacao_fica_no_historico(self):
        H.invalidate(self.t, "a2", reason="fonte mudou")
        h = H.state_if_any(self.t)["history"][-1]
        self.assertEqual(h["kind"], "INVALIDATION")
        self.assertEqual(h["node_id"], "a2")
        self.assertIn("b1", h["invalidated"])


# ---------------------------------------------------------------------------
# H. Localização de falha e nível de replaneamento
# ---------------------------------------------------------------------------
class TestLocalizacao(_Base):
    def setUp(self):
        super().setUp()
        self.build()

    def test_argumento_errado_repara_no_passo(self):
        loc = H.localise_failure(self.t, failure_class="ARGUMENT", node_id="a", attempts=1)
        self.assertEqual(loc["level"], "STEP")

    def test_falha_repetida_sobe_para_o_no(self):
        loc = H.localise_failure(self.t, failure_class="ARGUMENT", node_id="a", attempts=3)
        self.assertEqual(loc["level"], "NODE")

    def test_falha_de_precondicao_e_do_no(self):
        loc = H.localise_failure(self.t, failure_class="PRECONDITION", node_id="a")
        self.assertEqual(loc["level"], "NODE")

    def test_estado_externo_sobe_para_a_subarvore(self):
        loc = H.localise_failure(self.t, failure_class="STALE_STATE", node_id="a")
        self.assertEqual(loc["level"], "SUBTREE")
        self.assertEqual(loc["node_id"], "sg")

    def test_no_ja_replaneado_sobe_de_nivel(self):
        H.get(self.t, "a")["plan_version"] = 2
        loc = H.localise_failure(self.t, failure_class="PRECONDITION", node_id="a")
        self.assertEqual(loc["level"], "SUBTREE")

    def test_no_raiz_sem_pai_escala_para_goal(self):
        p = [prop("a", "primeira tarefa de topo"),
             prop("b", "segunda tarefa de topo", deps=["a"]),
             prop("c", "terceira tarefa de topo", deps=["b"])]
        t2 = _Task()
        H.build(t2, p, project_id="luna")
        loc = H.localise_failure(t2, failure_class="STALE_STATE", node_id="b")
        self.assertEqual(loc["level"], "GOAL")

    def test_autorizacao_nunca_gera_replaneamento(self):
        for classe in ("AUTHORIZATION", "CONFIRMATION"):
            loc = H.localise_failure(self.t, failure_class=classe, node_id="a")
            self.assertEqual(loc["level"], "NONE")

    def test_task_sem_hierarquia_continua_a_funcionar(self):
        loc = H.localise_failure(_Task(), failure_class="ARGUMENT", attempts=1)
        self.assertEqual(loc["level"], "STEP")
        loc = H.localise_failure(_Task(), failure_class="PLAN", attempts=1)
        self.assertEqual(loc["level"], "GOAL")

    def test_falha_fora_de_qualquer_no_escala(self):
        loc = H.localise_failure(self.t, failure_class="TOOL", node_id="")
        self.assertEqual(loc["level"], "GOAL")


class TestReplaneamento(_Base):
    def setUp(self):
        super().setUp()
        self.build()
        self.verificar("a", "art-a")

    def test_replan_de_no_preserva_o_resto(self):
        r = H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou")
        self.assertIn("a", r["preserved"])
        self.assertNotIn("a", r["affected"])
        self.assertTrue(H.get(self.t, "a")["verified"])

    def test_replan_marca_afectados_como_obsoletos(self):
        H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou")
        self.assertEqual(H.get(self.t, "b")["status"], "OBSOLETE")

    def test_replan_de_goal_nao_apaga_trabalho_verificado(self):
        r = H.replan_subtree(self.t, "", level="GOAL", trigger="world", reason="mundo mudou")
        self.assertIn("a", r["preserved"])
        self.assertTrue(H.get(self.t, "a")["verified"])
        self.assertEqual(H.get(self.t, "a")["status"], "DONE")

    def test_replan_instala_estrutura_nova_validada(self):
        nova = [prop("nb", "obter a fonte por outra via")]
        r = H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou",
                             proposal=nova, project_id="luna")
        self.assertTrue(r["replanned"])
        self.assertIn("nb", H.nodes(self.t))
        self.assertEqual(H.get(self.t, "nb")["parent"], "sg")

    def test_proposta_nova_malformada_e_rejeitada(self):
        r = H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="x",
                             proposal=[prop("nb", "curto")], project_id="luna")
        self.assertFalse(r["replanned"])
        self.assertIn("rejeitada", r["reason"])

    def test_versao_incrementa_e_fica_no_historico(self):
        v0 = H.state_if_any(self.t)["version"]
        H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou")
        self.assertEqual(H.state_if_any(self.t)["version"], v0 + 1)
        h = [x for x in H.state_if_any(self.t)["history"] if x["kind"] == "REPLAN"][-1]
        self.assertEqual(h["level"], "NODE")
        self.assertIn("previous", h)
        self.assertIn("preserved", h)

    def test_estende_o_versionamento_existente_em_vez_de_duplicar(self):
        self.t.context["planning"] = {"plan_version": 1, "history": []}
        H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou")
        self.assertIn("hierarchical_replans", self.t.context["planning"])
        self.assertEqual(self.t.context["planning"]["hierarchical_replans"][0]["level"], "NODE")

    def test_escopo_calculado_antes_de_mexer(self):
        e = H.replan_scope(self.t, "b", level="NODE")
        self.assertIn("a", e["preserved"])
        self.assertEqual(H.get(self.t, "b")["status"], "PENDING")   # nada mudou ainda

    def test_step_e_none_nao_afectam_nada(self):
        for nivel in ("STEP", "NONE"):
            e = H.replan_scope(self.t, "b", level=nivel)
            self.assertEqual(e["affected"], [])


# ---------------------------------------------------------------------------
# I. Paralelismo
# ---------------------------------------------------------------------------
class TestParalelismo(_Base):
    def test_ramos_independentes_identificados(self):
        self.build()
        pc = H.parallel_candidates(self.t)
        self.assertEqual({s["node_id"] for s in pc["safe"]}, {"a", "b"})
        self.assertEqual(pc["unsafe"], [])

    def test_nada_e_executado_em_paralelo(self):
        self.build()
        self.assertFalse(H.parallel_candidates(self.t)["executed_in_parallel"])

    def test_ficheiro_partilhado_torna_o_ramo_inseguro(self):
        p = [prop("sg", "dois lados do mesmo ficheiro", type="SUBGOAL", crit=["feito"]),
             prop("a", "actualizar o cabecalho de notas.md", parent="sg"),
             prop("b", "actualizar o rodape de notas.md", parent="sg")]
        self.build(p)
        pc = H.parallel_candidates(self.t)
        self.assertEqual(pc["safe"], [])
        self.assertEqual(len(pc["unsafe"]), 2)
        self.assertIn("path:notas.md", pc["unsafe"][0]["conflicts"][0]["shared"])

    def test_entidade_partilhada_torna_o_ramo_inseguro(self):
        p = [prop("sg", "dois trabalhos no mesmo servico", type="SUBGOAL", crit=["feito"]),
             prop("a", "reiniciar o servico principal", parent="sg", entity="QDRANT"),
             prop("b", "reconfigurar o servico principal", parent="sg", entity="QDRANT")]
        self.build(p)
        self.assertEqual(H.parallel_candidates(self.t)["safe"], [])

    def test_classificacao_e_pessimista(self):
        import inspect
        self.assertIn("PESSIMISTA", inspect.getdoc(H.parallel_candidates))


# ---------------------------------------------------------------------------
# J. Contexto
# ---------------------------------------------------------------------------
class TestContexto(_Base):
    def test_contexto_e_do_no_actual_nao_do_grafo(self):
        self.build()
        blocos = H.context_blocks(self.t)
        self.assertEqual(blocos[0]["tier"], "HOT")
        self.assertIn("a", blocos[0]["text"])
        self.assertNotIn("comparar as duas fontes", blocos[0]["text"])

    def test_objectivo_do_pai_entra_no_hot(self):
        self.build()
        self.assertIn("recolher e comparar", H.context_blocks(self.t)[0]["text"])

    def test_dependencias_por_satisfazer_sao_explicitas(self):
        self.build()
        blocos = H.context_blocks(self.t, node_id="c")
        self.assertIn("por satisfazer", blocos[0]["text"])

    def test_irmaos_verificados_entram_em_warm(self):
        self.build()
        self.verificar("a", "art-a")
        H.get(self.t, "a")["result"] = "fonte primária obtida"
        blocos = H.context_blocks(self.t, node_id="b")
        warm = [b for b in blocos if b["tier"] == "WARM"]
        self.assertEqual(len(warm), 1)
        self.assertIn("fonte primária obtida", warm[0]["text"])

    def test_contexto_de_hierarquia_grande_continua_pequeno(self):
        p = [prop("sg", "trabalho com muitas etapas", type="SUBGOAL", crit=["tudo feito"])]
        p += [prop(f"n{i}", f"executar a etapa numero {i} do trabalho", parent="sg",
                   deps=([f"n{i-1}"] if i else [])) for i in range(H.MAX_CHILDREN)]
        self.build(p)
        blocos = H.context_blocks(self.t)
        total = sum(len(b["text"]) for b in blocos)
        self.assertLess(total, 1200)

    def test_task_sem_hierarquia_nao_produz_contexto(self):
        self.assertEqual(H.context_blocks(_Task()), [])

    def test_tiers_sao_os_do_context_compiler(self):
        from agent.context_compiler import TIERS
        self.build()
        self.verificar("a", "art-a")
        H.get(self.t, "a")["result"] = "feito"
        for b in H.context_blocks(self.t, node_id="b"):
            self.assertIn(b["tier"], TIERS)


# ---------------------------------------------------------------------------
# K. Checkpoint e resume
# ---------------------------------------------------------------------------
class TestResume(_Base):
    def test_checkpoint_resume_tudo_o_que_interessa(self):
        self.build()
        self.verificar("a", "art-a")
        c = H.checkpoint(self.t)
        self.assertTrue(c["hierarchical"])
        self.assertEqual(c["verified"], 1)

    def test_resume_preserva_trabalho_valido(self):
        self.build()
        self.verificar("a", "art-a")
        r = H.resume_check(self.t)
        self.assertIn("a", r["preserved"])
        self.assertEqual(r["stale"], [])
        self.assertEqual(r["next"], "b")

    def test_resume_marca_stale_o_que_deixou_de_se_verificar(self):
        p = [prop("sg", "trabalho dependente de estado", type="SUBGOAL", crit=["feito"]),
             prop("x", "preparar o material inicial", parent="sg"),
             prop("y", "usar o servico remoto agora", parent="sg",
                  deps=[{"kind": "REQUIRES_STATE", "ref": "QDRANT", "detail": "UP"}])]
        self.build(p)
        self.verificar("x", "art-x")
        H.verify_node(self.t, "y", evidence=["art-x"], verifier="validation")
        r = H.resume_check(self.t)
        self.assertIn("y", r["stale"])
        self.assertIn("x", r["preserved"])

    def test_resume_de_task_plana_nao_faz_nada(self):
        r = H.resume_check(_Task())
        self.assertFalse(r["hierarchical"])

    def test_checkpoint_e_serializavel(self):
        import json
        self.build()
        json.dumps(H.checkpoint(self.t))


# ---------------------------------------------------------------------------
# L. Skills, plano derivado, M20
# ---------------------------------------------------------------------------
class TestSkill(_Base):
    SKILL = {"name": "deploy", "procedure": ["fazer o build do projecto",
                                             "criar a copia de seguranca",
                                             "publicar a nova versao",
                                             "verificar que responde"],
             "validation": "o servico responde na porta configurada"}

    def test_skill_vira_proposta_estruturada_sem_llm(self):
        p = H.from_skill(self.SKILL)
        self.assertEqual(p[0]["type"], "SUBGOAL")
        self.assertEqual(len(p), 5)
        self.assertEqual(p[0]["success_criteria"], [self.SKILL["validation"]])

    def test_procedimento_e_sequencial(self):
        p = H.from_skill(self.SKILL)
        self.assertEqual(p[2]["depends_on"][0]["ref"], p[1]["id"])

    def test_skill_instala_como_hierarquia(self):
        r = H.build(self.t, H.from_skill(self.SKILL), source="SKILL", project_id="luna")
        self.assertTrue(r["installed"])
        self.assertEqual(H.get(self.t, "sk1")["source"], "SKILL")

    def test_skill_curta_nao_gera_hierarquia(self):
        self.assertEqual(H.from_skill({"name": "x", "procedure": ["um passo so"]}), [])

    def test_texto_do_procedimento_nunca_e_executado(self):
        p = H.from_skill({"name": "x", "procedure": ["correr os testes do projecto",
                                                     "gerar o relatorio final"],
                          "validation": "testes passam"})
        for n in p:
            self.assertNotIn("tool", n)
            self.assertNotIn("args", n)


class TestPlanoDerivado(_Base):
    def test_plano_segue_a_ordem_das_dependencias(self):
        self.build()
        linhas = H.plan_lines(self.t)
        self.assertLess(linhas.index("obter a fonte primária do fornecedor"),
                        linhas.index("comparar as duas fontes obtidas [BLOCKED]"))

    def test_nos_concluidos_saem_do_plano(self):
        self.build()
        self.verificar("a", "art-a")
        self.assertNotIn("obter a fonte primária do fornecedor", H.plan_lines(self.t))

    def test_nos_bloqueados_entram_marcados(self):
        # esconder trabalho bloqueado daria ao executor um plano truncado e
        # ele daria a task por terminada cedo de mais
        p = [prop("sg", "trabalho com pre requisito", type="SUBGOAL", crit=["feito"]),
             prop("x", "preparar o material inicial", parent="sg"),
             prop("y", "usar o artefacto inexistente", parent="sg",
                  deps=[{"kind": "REQUIRES_ARTIFACT", "ref": "nao-existe"}])]
        self.build(p)
        self.assertEqual(H.plan_lines(self.t),
                         ["preparar o material inicial",
                          "usar o artefacto inexistente [BLOCKED]"])

    def test_nos_falhados_saem_do_plano(self):
        self.build()
        H.mark_failed(self.t, "a", reason="impossivel")
        self.assertNotIn("obter a fonte primária do fornecedor", H.plan_lines(self.t))

    def test_estado_desconhecido_e_marcado_no_plano(self):
        p = [prop("sg", "trabalho dependente do mundo", type="SUBGOAL", crit=["feito"]),
             prop("x", "preparar o material inicial", parent="sg"),
             prop("y", "usar o servico remoto agora", parent="sg",
                  deps=[{"kind": "REQUIRES_STATE", "ref": "QDRANT"}])]
        self.build(p)
        self.assertIn("usar o servico remoto agora [UNKNOWN]", H.plan_lines(self.t))


class TestOutcomeLearning(_Base):
    def test_campos_para_m20(self):
        self.build()
        self.verificar("a", "art-a")
        H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="falhou")
        f = H.outcome_fields(self.t)
        self.assertTrue(f["hierarchical"])
        self.assertEqual(f["hierarchy_replan_levels"], ["NODE"])
        self.assertEqual(f["hierarchy_verified"], 1)
        self.assertGreaterEqual(f["hierarchy_preserved"], 1)

    def test_task_plana_diz_que_e_plana(self):
        self.assertEqual(H.outcome_fields(_Task()), {"hierarchical": False})

    def test_nao_e_um_segundo_sistema_de_aprendizagem(self):
        import inspect
        fonte = inspect.getsource(H.outcome_fields)
        for proibido in ("wilson", "success_rate", "score", "predict"):
            self.assertNotIn(proibido, fonte.lower())


class TestProgresso(_Base):
    def test_progresso_nao_duplica_o_executive(self):
        self.build()
        p = H.goal_progress(self.t)
        for proibido in ("goal_confidence", "completion_state", "uncertainty",
                         "success_criteria"):
            self.assertNotIn(proibido, p)

    def test_progresso_conta_o_que_existe(self):
        self.build()
        self.verificar("a", "art-a")
        p = H.goal_progress(self.t)
        self.assertEqual((p["nodes"], p["leaves"], p["verified"], p["depth"]), (4, 3, 1, 1))

    def test_task_plana_nao_e_hierarquica(self):
        self.assertFalse(H.goal_progress(_Task())["hierarchical"])


class TestFechoDeSubgoalComConteudo(_Base):
    def _task_com_ficheiros(self, valores):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t.working_directory = tmp.name
        for name, value in valores.items():
            (Path(tmp.name) / name).write_text(value, encoding="utf-8")
        self.t.artifact_ids = ["art-a", "art-b", "art-c"]
        p = [
            prop("sg", "agregar os três relatórios", type="SUBGOAL",
                 crit=["O ficheiro a.txt existe",
                       "O conteúdo de a.txt é exatamente 'alpha=11'",
                       "O conteúdo de b.txt é exatamente 'beta=22'",
                       "O conteúdo de c.txt é exatamente 'gamma=33'"]),
            prop("ta", "escrever a.txt", parent="sg"),
            prop("tb", "escrever b.txt", parent="sg"),
            prop("tc", "escrever c.txt", parent="sg"),
        ]
        self.build(p)
        H.verify_node(self.t, "ta", evidence=["art-a"], verifier="validation")
        H.verify_node(self.t, "tb", evidence=["art-b"], verifier="validation")
        H.verify_node(self.t, "tc", evidence=["art-c"], verifier="validation")

    def test_tres_filhos_verificados_com_conteudo_correto_fecham_subgoal(self):
        self._task_com_ficheiros({"a.txt": "alpha=11", "b.txt": "beta=22", "c.txt": "gamma=33"})
        fechos = H.close_parents(self.t)
        self.assertTrue(any(f["node_id"] == "sg" and f["closed"] for f in fechos), fechos)
        self.assertEqual(H.get(self.t, "sg")["status"], "DONE")

    def test_conteudo_incorreto_nao_fecha_subgoal(self):
        self._task_com_ficheiros({"a.txt": "alpha=99", "b.txt": "beta=22", "c.txt": "gamma=33"})
        H.close_parents(self.t)
        self.assertNotEqual(H.get(self.t, "sg")["status"], "DONE")
        self.assertEqual(H.get(self.t, "sg")["status"], "BLOCKED")

    def test_ficheiro_ausente_nao_fecha_subgoal(self):
        self._task_com_ficheiros({"a.txt": "alpha=11", "b.txt": "beta=22"})
        H.close_parents(self.t)
        self.assertNotEqual(H.get(self.t, "sg")["status"], "DONE")
        self.assertEqual(H.get(self.t, "sg")["status"], "BLOCKED")


class TestCriteriosDeFicheiroDoPlanner(_Base):
    """Critérios que o planner emite por folha são decididos por leitura real do
    workspace: "X existe e contém ...", "X existe e contém exatamente '...'" e
    "X contém os nomes literais ...". Sem isto, um SUBGOAL com um critério por
    folha ficava BLOCKED e o agregador dependente nunca corria (live-1 de
    2026-12-09). Não há fecho por semelhança de texto entre pai e filhos."""

    def _ws(self, ficheiros):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t.working_directory = tmp.name
        for name, value in ficheiros.items():
            (Path(tmp.name) / name).write_text(value, encoding="utf-8")

    def _montar(self, criterios_pai, filhos=("ta", "tb", "tc"), crit_filho=()):
        self._ws({"report_a.md": "alpha=11", "report_b.md": "beta=22",
                  "report_c.md": "gamma=33", "summary.md":
                  "total=66 proof=independent refs: report_a.md, report_b.md, report_c.md"})
        p = [prop("sg", "agregar os três relatórios finais", type="SUBGOAL", crit=criterios_pai)]
        for i, nid in enumerate(filhos):
            if crit_filho:
                crit = list(crit_filho)
            elif len(criterios_pai) == len(filhos):
                crit = [criterios_pai[i]]
            else:
                crit = list(criterios_pai)
            p.append(prop(nid, f"escrever o ficheiro {nid}", parent="sg", crit=crit))
        self.build(p)
        for i, nid in enumerate(filhos):
            self.verificar(nid, f"art-{i}")
        H.close_parents(self.t)
        return H.get(self.t, "sg")

    def test_um_criterio_por_folha_com_conteudo_real_fecha(self):
        sg = self._montar(['report_a.md existe e contém exatamente "alpha=11"',
                           'report_b.md existe e contém exatamente "beta=22"',
                           'report_c.md existe e contém exatamente "gamma=33"'])
        self.assertEqual(sg["status"], "DONE", sg)

    def test_conteudo_errado_nao_fecha(self):
        sg = self._montar(['report_a.md existe e contém exatamente "alpha=99"',
                           'report_b.md existe e contém exatamente "beta=22"',
                           'report_c.md existe e contém exatamente "gamma=33"'])
        self.assertEqual(sg["status"], "BLOCKED", sg)
        self.assertFalse(sg["verified"])

    def test_ficheiro_em_falta_nao_fecha(self):
        sg = self._montar(['nao_existe.md existe e contém exatamente "x"',
                           'report_b.md existe e contém exatamente "beta=22"',
                           'report_c.md existe e contém exatamente "gamma=33"'])
        self.assertEqual(sg["status"], "BLOCKED", sg)

    def test_contem_literal_sem_aspas_de_exatidao(self):
        sg = self._montar(['report_a.md existe e contém "alpha=11"',
                           'report_b.md existe e contém "beta=22"',
                           'report_c.md existe e contém "gamma=33"'])
        self.assertEqual(sg["status"], "DONE", sg)

    def test_nomes_literais_todos_presentes_fecha(self):
        sg = self._montar(["summary.md contém os nomes literais "
                           "report_a.md, report_b.md e report_c.md"])
        self.assertEqual(sg["status"], "DONE", sg)

    def test_nomes_literais_em_falta_nao_fecha(self):
        sg = self._montar(["summary.md contém os nomes literais "
                           "report_a.md, report_b.md e report_z.md"])
        self.assertEqual(sg["status"], "BLOCKED", sg)

    def test_mencao_de_ficheiro_nao_satisfaz_conteudo(self):
        """Um token `.json` dentro do texto do critério não é uma lista de nomes:
        o requisito é o conteúdo literal, não a mera menção."""
        from agent import validation as V
        self._ws({"relatorio.md": "ver data.json para detalhes"})
        crit = "relatorio.md existe e contém os dados de data.json"
        self.assertIs(V.deterministic_criterion_value(self.t, crit), False)

    def test_exactamente_com_texto_a_mais_nao_desce_para_inclusao(self):
        from agent import validation as V
        self._ws({"relatorio.md": 'ver data.json; nota: "x"'})
        crit = 'relatorio.md existe e contém exatamente "ver data.json", ver também nota'
        self.assertIs(V.deterministic_criterion_value(self.t, crit), False)

    def test_dois_criterios_indecidiveis_com_texto_copiado_nao_fecham(self):
        """Regressão: os filhos declaram os mesmos critérios do pai e estão
        verificados, mas "as fontes foram comparadas" não é decidível por
        conteúdo. (O fallback legado de UM critério mantém-se, documentado.)"""
        criterios = ["as fontes foram comparadas", "o relatório foi revisto"]
        sg = self._montar(criterios, filhos=("ta", "tb"), crit_filho=tuple(criterios))
        self.assertNotEqual(sg["status"], "DONE")
        self.assertFalse(sg["verified"])


if __name__ == "__main__":
    unittest.main()
