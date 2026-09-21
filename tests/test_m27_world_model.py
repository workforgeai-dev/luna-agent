"""M27 — Personal World Model & Entity Relationship Intelligence.

Alvos com tolerância zero, todos determinísticos:
    FALSA FUSÃO DE ENTIDADE / FALSA RELAÇÃO / FALSO ESTADO CORRENTE /
    FALSA PROVENIÊNCIA.

Nenhum teste aqui depende de um modelo: as regras de identidade, autoridade,
tempo e scope são determinísticas por construção, e é exactamente por isso que
podem ser testadas com esta dureza.
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from agent import entities as E
from agent import epistemic
from agent.knowledge import Scope


def det(source="probe", ref="", quality="DIRECT_OBSERVATION", **kw):
    return E.provenance(type="DETERMINISTIC_CHECK", source=source, reference=ref,
                        source_quality=quality, **kw)


def modelo(source="llm", **kw):
    return E.provenance(type="MODEL_INFERENCE", source=source,
                        source_quality="UNVERIFIED", authority="MODEL", **kw)


def utilizador(source="user:statement", **kw):
    return E.provenance(type="USER_STATEMENT", source=source,
                        source_quality="RELIABLE_SECONDARY", authority="USER", **kw)


def mundo(source="world:service:QDRANT", observed_at=None, **kw):
    return E.provenance(type="WORLD_OBSERVATION", source=source,
                        source_quality="DIRECT_OBSERVATION",
                        observed_at=observed_at, **kw)


_OMITIDO = object()


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="m27-"))
        self.store = E.WorldModelStore(self.dir / "world" / "entities.json")
        self.glob = E.make_scope(Scope.GLOBAL)
        self.proj = E.make_scope(Scope.PROJECT, "luna")
        self.outro = E.make_scope(Scope.PROJECT, "cliente-x")

    def ent(self, type, name, scope=None, prov=_OMITIDO, **kw):
        # sentinela, não `prov or [det()]`: uma lista vazia tem de CHEGAR ao
        # store, senão o teste de "sem proveniência" nunca testava nada
        return self.store.upsert_entity(type=type, canonical_name=name,
                                        scope=scope or self.glob,
                                        provenance=[det()] if prov is _OMITIDO else prov, **kw)


# ---------------------------------------------------------------------------
# A. Modelo mínimo de entidade
# ---------------------------------------------------------------------------
class TestEntidade(_Base):
    def test_entidade_tem_identidade_proveniencia_tempo_e_scope(self):
        e = self.ent("SERVICE", "QDRANT")
        for campo in ("entity_id", "type", "canonical_name", "scope", "status",
                      "provenance", "first_seen", "last_seen", "valid_from", "valid_until"):
            self.assertIn(campo, e)
        self.assertEqual(e["status"], "ACTIVE")
        self.assertTrue(e["provenance"])

    def test_upsert_e_idempotente(self):
        a = self.ent("SERVICE", "QDRANT")
        b = self.ent("SERVICE", "QDRANT")
        self.assertEqual(a["entity_id"], b["entity_id"])
        self.assertEqual(len(self.store.entities), 1)

    def test_reobservar_a_mesma_fonte_nao_infla_corroboracao(self):
        self.ent("SERVICE", "QDRANT", prov=[det(source="world", ref="doctor")])
        e = self.ent("SERVICE", "QDRANT", prov=[det(source="world", ref="doctor")])
        self.assertEqual(len(e["provenance"]), 1)

    def test_fontes_diferentes_corroboram_mesmo(self):
        self.ent("SERVICE", "QDRANT", prov=[det(source="world")])
        e = self.ent("SERVICE", "QDRANT", prov=[det(source="doctor")])
        self.assertEqual(len(e["provenance"]), 2)

    def test_entidade_sem_proveniencia_nao_e_persistida(self):
        with self.assertRaises(ValueError):
            self.ent("SERVICE", "QDRANT", prov=[])

    def test_tipo_desconhecido_recusado(self):
        with self.assertRaises(ValueError):
            self.ent("DRAGAO", "smaug")

    def test_so_tipos_com_produtor_real(self):
        # o vocabulário é pequeno de propósito: sem ontologia especulativa
        self.assertEqual(len(E.ENTITY_TYPE), 9)
        self.assertNotIn("EVENT", E.ENTITY_TYPE)
        self.assertNotIn("CONCEPT", E.ENTITY_TYPE)

    def test_segredo_no_nome_e_redigido(self):
        e = self.ent("SERVICE", "token sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        self.assertNotIn("sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", e["canonical_name"])

    def test_segredo_na_proveniencia_e_redigido(self):
        e = self.ent("SERVICE", "Q",
                     prov=[det(source="conn", ref="sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")])
        self.assertNotIn("sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
                         json.dumps(e["provenance"]))


# ---------------------------------------------------------------------------
# B. Identidade e fusão conservadora
# ---------------------------------------------------------------------------
class TestIdentidade(_Base):
    def _probe(self, type, name, scope=None, aliases=(), ref=""):
        return {"type": type, "canonical_name": name, "scope": scope or self.glob,
                "aliases": list(aliases), "external_ref": ref}

    def test_nome_igual_mesmo_scope_e_a_mesma_entidade(self):
        self.assertEqual(E.match(self._probe("SERVICE", "QDRANT"),
                                 self._probe("SERVICE", "qdrant")), "SAME_ENTITY")

    def test_nome_parecido_nunca_e_a_mesma_entidade(self):
        v = E.match(self._probe("SERVICE", "qdrant"), self._probe("SERVICE", "qdrant-2"))
        self.assertEqual(v, "POSSIBLE_MATCH")
        self.assertNotEqual(v, "SAME_ENTITY")

    def test_nome_igual_noutro_projeto_e_distinto(self):
        self.assertEqual(E.match(self._probe("PROJECT", "backend", self.proj),
                                 self._probe("PROJECT", "backend", self.outro)), "DISTINCT")

    def test_alias_so_propoe_nunca_conclui(self):
        self.assertEqual(E.match(self._probe("SERVICE", "qdrant"),
                                 self._probe("SERVICE", "vetores", aliases=["qdrant"])),
                         "POSSIBLE_MATCH")

    def test_referencia_externa_decide(self):
        self.assertEqual(E.match(self._probe("ARTIFACT", "a.png", ref="art1"),
                                 self._probe("ARTIFACT", "outro.png", ref="art1")), "SAME_ENTITY")
        self.assertEqual(E.match(self._probe("ARTIFACT", "a.png", ref="art1"),
                                 self._probe("ARTIFACT", "a.png", ref="art2")), "DISTINCT")

    def test_mesma_referencia_com_tipos_diferentes_e_conflito(self):
        self.assertEqual(E.match(self._probe("ARTIFACT", "x", ref="r1"),
                                 self._probe("DOCUMENT", "x", ref="r1")), "CONFLICT")

    def test_tipos_diferentes_nunca_fundem(self):
        self.assertEqual(E.match(self._probe("SERVICE", "qdrant"),
                                 self._probe("TOOL", "qdrant")), "DISTINCT")

    def test_candidatos_so_percorrem_o_indice_do_tipo(self):
        self.ent("SERVICE", "qdrant")
        self.ent("TOOL", "qdrant")
        self.ent("SERVICE", "qdrant-2")
        cands = self.store.candidates(self._probe("SERVICE", "qdrant"))
        self.assertEqual({c[0]["type"] for c in cands}, {"SERVICE"})
        self.assertEqual(dict((c[0]["canonical_name"], c[1]) for c in cands),
                         {"qdrant": "SAME_ENTITY", "qdrant-2": "POSSIBLE_MATCH"})


class TestFusao(_Base):
    def test_fusao_preserva_historia_e_proveniencia(self):
        a = self.ent("SERVICE", "qdrant", prov=[det(source="world")])
        b = self.ent("SERVICE", "qdrant-db", prov=[det(source="config")])
        w = self.store.merge(a["entity_id"], b["entity_id"], authority="USER", reason="o mesmo")
        self.assertIn("qdrant-db", w["aliases"])
        self.assertEqual(len(w["provenance"]), 2)
        self.assertEqual(w["merge_history"][0]["absorbed"], b["entity_id"])
        perdedor = self.store.get(b["entity_id"], follow=False)
        self.assertEqual(perdedor["status"], "MERGED")
        self.assertEqual(perdedor["merged_into"], w["entity_id"])

    def test_perdedor_resolve_para_vencedor(self):
        a = self.ent("SERVICE", "qdrant")
        b = self.ent("SERVICE", "qdrant-db")
        self.store.merge(a["entity_id"], b["entity_id"], authority="USER")
        self.assertEqual(self.store.get(b["entity_id"])["entity_id"], a["entity_id"])

    def test_relacoes_antigas_do_perdedor_continuam_a_responder(self):
        m = self.ent("MACHINE", "UM790")
        b = self.ent("SERVICE", "qdrant-db")
        self.store.upsert_relation(subject=b["entity_id"], predicate="RUNS_ON",
                                   object=m["entity_id"], provenance=[det()])
        a = self.ent("SERVICE", "qdrant")
        self.store.merge(a["entity_id"], b["entity_id"], authority="USER")
        viz = self.store.neighbours(a["entity_id"], predicate="RUNS_ON")
        self.assertEqual(len(viz), 1)
        # a aresta original NÃO foi reescrita: a história fica intacta
        self.assertEqual(viz[0]["subject"], b["entity_id"])

    def test_modelo_nao_funde(self):
        a = self.ent("SERVICE", "qdrant")
        b = self.ent("SERVICE", "qdrant-db")
        with self.assertRaises(E.AuthorityError):
            self.store.merge(a["entity_id"], b["entity_id"], authority="MODEL")

    def test_entidades_distintas_so_fundem_por_decisao_do_utilizador(self):
        a = self.ent("PROJECT", "backend", scope=self.proj)
        b = self.ent("PROJECT", "backend", scope=self.outro)
        with self.assertRaises(E.AuthorityError):
            self.store.merge(a["entity_id"], b["entity_id"], authority="DETERMINISTIC")
        w = self.store.merge(a["entity_id"], b["entity_id"], authority="USER",
                             reason="confirmado pelo utilizador")
        self.assertEqual(w["merge_history"][0]["verdict"], "DISTINCT")

    def test_conflito_de_dados_nunca_funde(self):
        a = self.ent("ARTIFACT", "x", external_ref="r1")
        b = self.ent("DOCUMENT", "x", external_ref="r1")
        with self.assertRaises(ValueError):
            self.store.merge(a["entity_id"], b["entity_id"], authority="USER")

    def test_possible_match_sozinho_nao_funde_nada(self):
        self.ent("SERVICE", "qdrant")
        self.ent("SERVICE", "qdrant-2")
        self.assertEqual(len([e for e in self.store.entities.values()
                              if e["status"] == "ACTIVE"]), 2)


# ---------------------------------------------------------------------------
# C. Relações
# ---------------------------------------------------------------------------
class TestRelacao(_Base):
    def setUp(self):
        super().setUp()
        self.p = self.ent("PROJECT", "luna", scope=self.proj, external_ref="luna")
        self.s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        self.m = self.ent("MACHINE", "UM790", external_ref="machine:UM790")

    def test_relacao_minima_tem_tudo_o_que_e_preciso(self):
        r = self.store.upsert_relation(subject=self.p["entity_id"], predicate="DEPENDS_ON",
                                       object=self.s["entity_id"], provenance=[utilizador()],
                                       authority="USER")
        for campo in ("relation_id", "subject", "predicate", "object", "scope",
                      "provenance", "valid_from", "valid_until", "status"):
            self.assertIn(campo, r)

    def test_predicado_desconhecido_recusado(self):
        with self.assertRaises(E.RelationError):
            self.store.upsert_relation(subject=self.p["entity_id"], predicate="MENTIONS",
                                       object=self.s["entity_id"], provenance=[det()])

    def test_poucos_predicados_e_todos_com_consumidor(self):
        self.assertEqual(set(E.PREDICATE), {"RUNS_ON", "DEPENDS_ON", "USES"})

    def test_tipos_errados_recusados(self):
        with self.assertRaises(E.RelationError):
            self.store.upsert_relation(subject=self.m["entity_id"], predicate="RUNS_ON",
                                       object=self.s["entity_id"], provenance=[det()])

    def test_relacao_sem_proveniencia_nunca_e_persistida(self):
        with self.assertRaises(E.RelationError):
            self.store.upsert_relation(subject=self.s["entity_id"], predicate="RUNS_ON",
                                       object=self.m["entity_id"], provenance=[])
        self.assertEqual(self.store.relations, {})

    def test_relacao_exige_duas_entidades_existentes(self):
        with self.assertRaises(E.RelationError):
            self.store.upsert_relation(subject=self.p["entity_id"], predicate="DEPENDS_ON",
                                       object="en_inexistente", provenance=[det()])

    def test_relacao_nao_aponta_para_scope_mais_restrito(self):
        priv = self.ent("SKILL", "interna", scope=E.make_scope(Scope.PRIVATE, "luna"))
        glob = self.ent("PROJECT", "publico", scope=self.glob, external_ref="publico")
        with self.assertRaises(E.ScopeError):
            self.store.upsert_relation(subject=glob["entity_id"], predicate="DEPENDS_ON",
                                       object=priv["entity_id"], provenance=[det()])

    def test_modelo_nao_cria_relacoes(self):
        with self.assertRaises(E.AuthorityError):
            self.store.upsert_relation(subject=self.p["entity_id"], predicate="DEPENDS_ON",
                                       object=self.s["entity_id"], provenance=[modelo()],
                                       authority="MODEL")

    def test_vizinhos_por_direccao(self):
        self.store.upsert_relation(subject=self.s["entity_id"], predicate="RUNS_ON",
                                   object=self.m["entity_id"], provenance=[det()])
        self.assertEqual(len(self.store.neighbours(self.s["entity_id"], direction="out")), 1)
        self.assertEqual(len(self.store.neighbours(self.s["entity_id"], direction="in")), 0)
        self.assertEqual(len(self.store.neighbours(self.m["entity_id"], direction="in")), 1)


# ---------------------------------------------------------------------------
# D. Tempo — o alvo "falso estado corrente"
# ---------------------------------------------------------------------------
class TestTempo(_Base):
    def test_relacao_terminada_nao_e_corrente(self):
        s = self.ent("SERVICE", "QDRANT")
        m = self.ent("MACHINE", "UM790")
        r = self.store.upsert_relation(subject=s["entity_id"], predicate="RUNS_ON",
                                       object=m["entity_id"], provenance=[det()])
        self.store.close_relation(r["relation_id"], authority="USER", reason="migrado")
        self.assertEqual(E.temporal_state(self.store.get_relation(r["relation_id"])), "ENDED")
        self.assertEqual(self.store.neighbours(s["entity_id"], only_current=True), [])

    def test_fechar_relacao_nao_a_apaga(self):
        s = self.ent("SERVICE", "QDRANT")
        m = self.ent("MACHINE", "UM790")
        r = self.store.upsert_relation(subject=s["entity_id"], predicate="RUNS_ON",
                                       object=m["entity_id"], provenance=[det()])
        self.store.close_relation(r["relation_id"], authority="USER")
        self.assertIn(r["relation_id"], self.store.relations)
        self.assertEqual(len(self.store.neighbours(s["entity_id"], only_current=False)), 1)

    def test_observacao_velha_nao_e_estado_corrente(self):
        antigo = time.time() - 3 * 86400
        s = self.ent("SERVICE", "QDRANT", prov=[mundo(observed_at=antigo)])
        self.assertEqual(E.temporal_state(s), "UNKNOWN")
        self.assertFalse(E.is_current(s))

    def test_observacao_fresca_e_corrente(self):
        s = self.ent("SERVICE", "QDRANT", prov=[mundo(observed_at=time.time())])
        self.assertEqual(E.temporal_state(s), "CURRENT")

    def test_ttl_e_por_tipo_de_evidencia_nunca_universal(self):
        agora = time.time()
        velho = agora - 600
        # WORLD_OBSERVATION (TTL 30s) já está STALE aos 600s...
        mundo_st = epistemic.freshness_of(mundo(observed_at=velho), now=agora)
        # ...e USER_STATEMENT (TTL 7 dias) continua FRESH
        user_st = epistemic.freshness_of(utilizador(observed_at=velho), now=agora)
        self.assertEqual(mundo_st, "STALE")
        self.assertEqual(user_st, "FRESH")

    def test_valid_from_desconhecido_fica_desconhecido(self):
        e = self.ent("SERVICE", "QDRANT")
        self.assertIsNone(e["valid_from"])      # nunca preenchido com "agora"
        self.assertGreater(e["first_seen"], 0)  # quando se SOUBE, isso sim

    def test_quando_se_soube_nao_e_quando_passou_a_ser_verdade(self):
        nascimento = time.time() - 365 * 86400
        e = self.ent("PROJECT", "antigo", scope=self.proj, external_ref="antigo",
                     valid_from=nascimento)
        self.assertEqual(e["valid_from"], nascimento)
        self.assertGreater(e["first_seen"], nascimento)


class TestAtributos(_Base):
    def setUp(self):
        super().setUp()
        self.s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")

    def test_valor_novo_fecha_o_anterior_sem_apagar(self):
        self.store.set_attribute(self.s["entity_id"], "state", "UP", provenance=[det()])
        time.sleep(0.01)
        self.store.set_attribute(self.s["entity_id"], "state", "DOWN", provenance=[det(source="b")])
        hist = self.store.history(self.s["entity_id"])["attributes"]
        self.assertEqual(len(hist), 2)
        antigo = [a for a in hist if a["value"] == "UP"][0]
        self.assertIsNotNone(antigo["valid_until"])
        self.assertEqual(self.store.current_attributes(self.s["entity_id"])["state"]["value"],
                         "DOWN")

    def test_valor_igual_so_corrobora(self):
        self.store.set_attribute(self.s["entity_id"], "state", "UP", provenance=[det(source="a")])
        self.store.set_attribute(self.s["entity_id"], "state", "UP", provenance=[det(source="b")])
        hist = self.store.history(self.s["entity_id"])["attributes"]
        self.assertEqual(len(hist), 1)
        self.assertEqual(len(hist[0]["provenance"]), 2)

    def test_atributo_sem_proveniencia_recusado(self):
        with self.assertRaises(ValueError):
            self.store.set_attribute(self.s["entity_id"], "state", "UP", provenance=[])

    def test_atributos_sensiveis_recusados(self):
        for nome in ("health", "religiao", "biometric", "password"):
            with self.assertRaises(ValueError):
                self.store.set_attribute(self.s["entity_id"], nome, "x", provenance=[det()])

    def test_modelo_nao_escreve_atributos(self):
        with self.assertRaises(E.AuthorityError):
            self.store.set_attribute(self.s["entity_id"], "state", "UP",
                                     provenance=[modelo()], authority="MODEL")


# ---------------------------------------------------------------------------
# E. Scope
# ---------------------------------------------------------------------------
class TestScope(_Base):
    def test_escalar_scope_exige_utilizador(self):
        e = self.ent("SKILL", "deploy", scope=self.proj)
        with self.assertRaises(E.ScopeError):
            self.store.set_scope(e["entity_id"], self.glob, authority="DETERMINISTIC")

    def test_utilizador_pode_escalar_e_fica_registado(self):
        e = self.ent("SKILL", "deploy", scope=self.proj)
        e = self.store.set_scope(e["entity_id"], self.glob, authority="USER", reason="reutilizável")
        self.assertEqual(e["scope"]["level"], Scope.GLOBAL)
        self.assertEqual(e["scope_history"][0]["from"]["level"], Scope.PROJECT)
        self.assertEqual(e["scope_history"][0]["authority"], "USER")

    def test_restringir_scope_nao_precisa_do_utilizador(self):
        e = self.ent("SKILL", "deploy", scope=self.glob)
        e = self.store.set_scope(e["entity_id"], E.make_scope(Scope.PRIVATE, "luna"),
                                 authority="DETERMINISTIC")
        self.assertEqual(e["scope"]["level"], Scope.PRIVATE)

    def test_modelo_nunca_muda_scope(self):
        e = self.ent("SKILL", "deploy", scope=self.proj)
        with self.assertRaises(E.AuthorityError):
            self.store.set_scope(e["entity_id"], self.glob, authority="MODEL")

    def test_scope_project_exige_project_id(self):
        with self.assertRaises(ValueError):
            E.make_scope(Scope.PROJECT, "")

    def test_mesmo_nome_em_dois_projetos_sao_duas_entidades(self):
        a = self.ent("PROJECT", "backend", scope=self.proj, external_ref="p-luna")
        b = self.ent("PROJECT", "backend", scope=self.outro, external_ref="p-cliente")
        self.assertNotEqual(a["entity_id"], b["entity_id"])


# ---------------------------------------------------------------------------
# F. Autoridade e propostas — o alvo "output de modelo nunca é facto"
# ---------------------------------------------------------------------------
class TestAutoridade(_Base):
    def test_modelo_nao_cria_entidades(self):
        with self.assertRaises(E.AuthorityError):
            self.ent("SERVICE", "inventado", prov=[modelo()], authority="MODEL")

    def test_proposta_nao_persiste_nada(self):
        p = E.propose_entity(type="SERVICE", canonical_name="inventado", scope=self.glob,
                             source="llm", reason="o modelo mencionou")
        self.assertEqual(p.kind, "ENTITY")
        self.assertEqual(self.store.entities, {})

    def test_proposta_nao_se_aceita_a_si_propria(self):
        p = E.propose_entity(type="SERVICE", canonical_name="x", scope=self.glob, source="llm")
        with self.assertRaises(E.AuthorityError):
            E.accept(self.store, p, authority="MODEL")

    def test_proposta_aceite_nao_vira_facto(self):
        p = E.propose_entity(type="SERVICE", canonical_name="x", scope=self.glob, source="llm")
        e = E.accept(self.store, p, authority="USER")
        st = E.epistemic_status(e)
        self.assertNotEqual(st["status"], "FACT")
        self.assertEqual(e["provenance"][0]["type"], "MODEL_INFERENCE")

    def test_so_modelo_a_apoiar_nunca_chega_a_facto_por_repeticao(self):
        p1 = E.propose_relation(subject="a", predicate="DEPENDS_ON", object="b", source="llm-1")
        p2 = E.propose_relation(subject="a", predicate="DEPENDS_ON", object="b", source="llm-2")
        st = E.epistemic_status({"provenance": [p1.provenance, p2.provenance], "basis": "INFERRED"})
        self.assertEqual(st["status"], "INFERENCE")

    def test_proposta_de_fusao_devolve_veredicto_e_nao_funde(self):
        a = self.ent("SERVICE", "qdrant")
        b = self.ent("SERVICE", "qdrant-2")
        p = E.propose_merge(self.store, a["entity_id"], b["entity_id"])
        self.assertEqual(p.payload["verdict"], "POSSIBLE_MATCH")
        self.assertEqual(self.store.get(b["entity_id"])["entity_id"], b["entity_id"])

    def test_pessoa_so_por_declaracao_do_utilizador(self):
        with self.assertRaises(E.AuthorityError):
            self.ent("PERSON", "João", scope=self.proj, prov=[det()])
        e = E.person_from_user(self.store, "João", project_id="luna")
        self.assertEqual(e["type"], "PERSON")
        self.assertEqual(e["provenance"][0]["type"], "USER_STATEMENT")

    def test_declaracao_do_utilizador_nao_e_facto_verificado(self):
        p = self.ent("PROJECT", "luna", scope=self.proj, external_ref="luna")
        s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        r = E.relation_from_user(self.store, subject=p["entity_id"], predicate="DEPENDS_ON",
                                 object=s["entity_id"])
        self.assertEqual(E.epistemic_status(r)["status"], "EVIDENCE_SUPPORTED")
        self.assertNotEqual(E.epistemic_status(r)["status"], "FACT")


# ---------------------------------------------------------------------------
# G. Conflito
# ---------------------------------------------------------------------------
class TestConflito(_Base):
    def test_nunca_por_votacao(self):
        fraco = {"provenance": [modelo(source=f"llm-{i}") for i in range(9)], "basis": "INFERRED"}
        forte = {"provenance": [det(source="probe")], "basis": "OBSERVED"}
        d = E.resolve_conflict([fraco, forte])
        self.assertIs(d["winner"], forte)

    def test_determinismo_ganha_a_declaracao(self):
        d = E.resolve_conflict([{"provenance": [utilizador()], "basis": "OBSERVED"},
                                {"provenance": [det()], "basis": "OBSERVED"}])
        self.assertEqual(d["winner"]["provenance"][0]["type"], "DETERMINISTIC_CHECK")

    def test_empate_verdadeiro_pede_input_em_vez_de_inventar(self):
        agora = time.time()
        a = {"provenance": [det(source="a", observed_at=agora)], "basis": "OBSERVED"}
        b = {"provenance": [det(source="b", observed_at=agora)], "basis": "OBSERVED"}
        d = E.resolve_conflict([a, b])
        self.assertIsNone(d["winner"])
        self.assertEqual(d["status"], "CONFLICTING")
        self.assertEqual(d["needs"], "USER_INPUT")

    def test_mais_recente_desempata_a_mesma_qualidade(self):
        agora = time.time()
        velho = {"provenance": [det(source="a", observed_at=agora - 100)], "basis": "OBSERVED"}
        novo = {"provenance": [det(source="b", observed_at=agora)], "basis": "OBSERVED"}
        self.assertIs(E.resolve_conflict([velho, novo])["winner"], novo)

    def test_atributo_em_conflito_e_visivel_como_tal(self):
        agora = time.time()
        s = self.ent("SERVICE", "QDRANT")
        self.store.set_attribute(s["entity_id"], "state", "UP",
                                 provenance=[det(source="a", observed_at=agora)])
        # segundo registo com o MESMO nome e validade aberta, por via da história
        e = self.store.get(s["entity_id"])
        e["attributes"].append({"name": "state", "value": "DOWN",
                                "provenance": [det(source="b", observed_at=agora)],
                                "valid_from": None, "valid_until": None,
                                "basis": "OBSERVED", "recorded_at": agora})
        atual = self.store.current_attributes(s["entity_id"])
        self.assertEqual(atual["state"]["status"], "CONFLICTING")
        self.assertEqual(atual["state"]["needs"], "USER_INPUT")

    def test_sem_score_generico_de_confianca(self):
        s = self.ent("SERVICE", "QDRANT")
        ex = self.store.explain(s["entity_id"])
        self.assertNotIn("score", ex)
        self.assertIn("epistemic_status", ex)
        # confiança é um rótulo explicado, o mesmo de agent/epistemic.py —
        # nunca um número agregado do qual já não se sabe o que é feito
        self.assertIsInstance(ex["confidence"], dict)
        self.assertEqual(set(ex["confidence"]), {"label", "why"})
        self.assertNotIsInstance(ex["confidence"]["label"], (int, float))


# ---------------------------------------------------------------------------
# H. Esquecimento governado
# ---------------------------------------------------------------------------
class TestEsquecimento(_Base):
    def test_depreciar_mantem_tudo(self):
        e = self.ent("SERVICE", "antigo")
        e = self.store.deprecate(e["entity_id"], authority="USER", reason="desligado")
        self.assertEqual(e["status"], "DEPRECATED")
        self.assertEqual(e["canonical_name"], "antigo")
        self.assertTrue(e["provenance"])
        self.assertEqual(e["tombstone"]["reason"], "desligado")

    def test_esquecer_apaga_conteudo_mas_guarda_auditoria(self):
        e = self.ent("PERSON", "João Silva", scope=self.proj, prov=[utilizador()],
                     authority="USER")
        self.store.set_attribute(e["entity_id"], "papel", "responsável",
                                 provenance=[utilizador()], authority="USER")
        e = self.store.forget(e["entity_id"], authority="USER", reason="pedido do utilizador")
        self.assertEqual(e["status"], "FORGOTTEN")
        self.assertEqual(e["canonical_name"], "[FORGOTTEN]")
        self.assertEqual(e["attributes"], [])
        self.assertNotIn("João", json.dumps(e))
        # o rasto de auditoria SOBREVIVE: quantos apoios havia, de que tipo e quando
        self.assertEqual(e["tombstone"]["provenance_kept"], 1)
        self.assertEqual(e["tombstone"]["attributes_removed"], 1)
        self.assertEqual(e["provenance"][0]["type"], "USER_STATEMENT")
        self.assertEqual(e["provenance"][0]["source"], "[FORGOTTEN]")

    def test_esquecer_fecha_as_relacoes(self):
        p = self.ent("PROJECT", "luna", scope=self.proj, external_ref="luna")
        s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        self.store.upsert_relation(subject=p["entity_id"], predicate="DEPENDS_ON",
                                   object=s["entity_id"], provenance=[det()])
        self.store.forget(s["entity_id"], authority="USER")
        self.assertEqual(self.store.neighbours(p["entity_id"], only_current=True), [])

    def test_entidade_esquecida_nao_e_recriada_em_silencio(self):
        e = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        self.store.forget(e["entity_id"], authority="USER")
        with self.assertRaises(E.AuthorityError):
            self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")

    def test_modelo_nao_esquece_nem_deprecia(self):
        e = self.ent("SERVICE", "QDRANT")
        with self.assertRaises(E.AuthorityError):
            self.store.forget(e["entity_id"], authority="MODEL")
        with self.assertRaises(E.AuthorityError):
            self.store.deprecate(e["entity_id"], authority="MODEL")


# ---------------------------------------------------------------------------
# I. Explicação
# ---------------------------------------------------------------------------
class TestExplicacao(_Base):
    def test_explicacao_e_estruturada_e_ancorada_na_evidencia(self):
        s = self.ent("SERVICE", "QDRANT", prov=[det(source="world:probe", ref="doctor")])
        ex = self.store.explain(s["entity_id"])
        self.assertTrue(ex["known"])
        self.assertEqual(ex["provenance"][0]["source"], "world:probe")
        self.assertIn("freshness", ex["provenance"][0])
        for campo in ("epistemic_status", "temporal", "scope", "merge_history",
                      "scope_history", "attributes", "relations"):
            self.assertIn(campo, ex)

    def test_explicacao_de_entidade_desconhecida_nao_inventa(self):
        ex = self.store.explain("en_nao_existe")
        self.assertFalse(ex["known"])

    def test_explicacao_de_relacao_nomeia_as_duas_pontas(self):
        p = self.ent("PROJECT", "luna", scope=self.proj, external_ref="luna")
        s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        r = self.store.upsert_relation(subject=p["entity_id"], predicate="DEPENDS_ON",
                                       object=s["entity_id"], provenance=[utilizador()],
                                       authority="USER")
        ex = self.store.explain_relation(r["relation_id"])
        self.assertEqual(ex["subject_name"], "luna")
        self.assertEqual(ex["object_name"], "QDRANT")
        self.assertEqual(ex["provenance"][0]["type"], "USER_STATEMENT")

    def test_explicacao_nao_traz_prosa_de_modelo(self):
        s = self.ent("SERVICE", "QDRANT")
        ex = self.store.explain(s["entity_id"])
        for chave in ("reasoning", "thought", "explanation_text", "narrative"):
            self.assertNotIn(chave, ex)


# ---------------------------------------------------------------------------
# J. Persistência e concorrência
# ---------------------------------------------------------------------------
class TestPersistencia(_Base):
    def test_sobrevive_a_restart(self):
        p = self.ent("PROJECT", "luna", scope=self.proj, external_ref="luna")
        s = self.ent("SERVICE", "QDRANT", external_ref="service:QDRANT")
        self.store.upsert_relation(subject=p["entity_id"], predicate="DEPENDS_ON",
                                   object=s["entity_id"], provenance=[utilizador()],
                                   authority="USER")
        outro = E.WorldModelStore(self.dir / "world" / "entities.json")
        self.assertEqual(len(outro.entities), 2)
        self.assertEqual(len(outro.relations), 1)
        self.assertEqual(len(outro.neighbours(p["entity_id"])), 1)

    def test_escrita_e_atomica(self):
        self.ent("SERVICE", "QDRANT")
        self.assertFalse((self.dir / "world" / "entities.tmp").exists())
        json.loads((self.dir / "world" / "entities.json").read_text())

    def test_dois_stores_em_paralelo_nao_se_perdem(self):
        caminho = self.dir / "world" / "entities.json"
        a = E.WorldModelStore(caminho)
        b = E.WorldModelStore(caminho)
        a.upsert_entity(type="SERVICE", canonical_name="A", scope=self.glob,
                        provenance=[det()])
        b.upsert_entity(type="SERVICE", canonical_name="B", scope=self.glob,
                        provenance=[det()])
        final = E.WorldModelStore(caminho)
        nomes = {e["canonical_name"] for e in final.entities.values()}
        self.assertEqual(nomes, {"A", "B"})

    def test_ficheiro_corrompido_nao_rebenta(self):
        caminho = self.dir / "world" / "entities.json"
        caminho.write_text("{ lixo")
        s = E.WorldModelStore(caminho)
        self.assertEqual(s.entities, {})


# ---------------------------------------------------------------------------
# K. Produtores
# ---------------------------------------------------------------------------
class _FakeService:
    def __init__(self, id, state="UP", source="doctor", observed_at=None):
        self.id, self.state, self.source = id, state, source
        self.observed_at = observed_at or time.time()
        self.detail = ""


class _FakeMachine:
    def __init__(self, id, availability="AVAILABLE", source="doctor"):
        self.id, self.availability, self.source = id, availability, source
        self.observed_at = time.time()


class _FakeSnapshot:
    def __init__(self, services, machines):
        self.services, self.machines = services, machines


class _FakeArtifact:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def to_dict(self):
        return dict(self.__dict__)


class TestProdutores(_Base):
    def test_projeto(self):
        from agent.project import ProjectIdentity
        e = E.entity_from_project(self.store, ProjectIdentity(project_id="luna", root="/x"))
        self.assertEqual(e["type"], "PROJECT")
        self.assertEqual(e["external_ref"], "luna")
        self.assertEqual(e["scope"]["project_id"], "luna")

    def test_world_produz_maquinas_servicos_e_runs_on(self):
        snap = _FakeSnapshot({"QDRANT": _FakeService("QDRANT")},
                             {"UM790": _FakeMachine("UM790")})
        out = E.entities_from_world(self.store, snap)
        self.assertEqual(len(out["machines"]), 1)
        self.assertEqual(len(out["services"]), 1)
        self.assertEqual(out["relations"][0]["predicate"], "RUNS_ON")
        estado = self.store.current_attributes(out["services"][0]["entity_id"])
        self.assertEqual(estado["state"]["value"], "UP")

    def test_world_nao_persiste_disponibilidade_como_verdade_eterna(self):
        antigo = time.time() - 86400
        snap = _FakeSnapshot({"QDRANT": _FakeService("QDRANT", observed_at=antigo)}, {})
        out = E.entities_from_world(self.store, snap)
        estado = self.store.current_attributes(out["services"][0]["entity_id"])
        self.assertEqual(estado["state"]["temporal"], "UNKNOWN")

    def test_artefacto_referencia_e_nao_copia_linhagem(self):
        art = _FakeArtifact(id="a1", task_id="t1", project_id="luna", type="IMAGE",
                            name="frame.png", rel_path="frames/frame.png", sha256="ab",
                            derived_from="v1", derivation="frame:12@1.5s", created_at=time.time())
        e = E.entity_from_artifact(self.store, art)
        self.assertEqual(e["external_ref"], "a1")
        # a linhagem NÃO é copiada para o World Model
        self.assertNotIn("derived_from", json.dumps(e["attributes"]))
        self.assertEqual(self.store.relations, {})

    def test_linhagem_e_lida_do_artifact_store(self):
        class _Store:
            def __init__(self):
                self.arts = {"a1": _FakeArtifact(id="a1", name="frame.png", derived_from="v1",
                                                 derivation="frame:12"),
                             "v1": _FakeArtifact(id="v1", name="v.mp4", derived_from="",
                                                 derivation="")}

            def get(self, aid):
                return self.arts.get(aid)

        art = _FakeArtifact(id="a1", task_id="t", project_id="luna", type="IMAGE",
                            name="frame.png", rel_path="f.png", sha256="ab",
                            derived_from="v1", derivation="frame:12", created_at=time.time())
        e = E.entity_from_artifact(self.store, art)
        cadeia = E.lineage_of(self.store, e["entity_id"], _Store())
        self.assertEqual([c["artifact_id"] for c in cadeia], ["a1", "v1"])

    def test_documento_e_fonte_nao_autoridade(self):
        e = E.entity_from_document(self.store, document_id="d1", path="/x/r.pdf",
                                   project_id="luna")
        self.assertEqual(e["provenance"][0]["type"], "DOCUMENT")
        self.assertEqual(e["provenance"][0]["source_quality"], "SECONDARY")
        self.assertNotEqual(E.epistemic_status(e)["status"], "FACT")

    def test_fonte_de_investigacao_usa_primacy_e_data_de_publicacao(self):
        pub = time.time() - 5 * 365 * 86400
        src = {"source_id": "s1", "canonical": "https://x/y", "raw_location": "https://x/y",
               "type": "WEB", "publisher": "x", "title": "T", "primacy": "PRIMARY",
               "published_at": pub, "retrieved_at": time.time()}
        e = E.entity_from_source(self.store, src)
        self.assertEqual(e["provenance"][0]["source_quality"], "PRIMARY_SOURCE")
        # página de 2021 lida hoje continua a ser de 2021
        self.assertEqual(epistemic.freshness_of(e["provenance"][0]), "STALE")

    def test_skill_e_tool(self):
        skill = {"name": "deploy", "skill_id": "sk1", "project_id": "luna",
                 "scope": Scope.PROJECT, "status": "ACTIVE"}
        e = E.entity_from_skill(self.store, skill)
        self.assertEqual(e["type"], "SKILL")
        t = E.entity_from_tool(self.store, "read_file", {"risk": "LOW", "source": "local"})
        self.assertEqual(t["external_ref"], "tool:read_file")

    def test_outcome_so_produz_uses_com_desfecho_fiavel(self):
        E.entity_from_project(self.store, type("I", (), {"project_id": "luna", "root": "/x"})())
        E.entity_from_tool(self.store, "read_file", {})
        mau = {"trust": "UNVERIFIED", "task_status": "COMPLETED"}
        self.assertEqual(E.relations_from_outcome(self.store, mau, project_id="luna",
                                                  tools=["read_file"]), [])
        bom = {"trust": "VERIFIED_SUCCESS", "task_status": "COMPLETED"}
        rels = E.relations_from_outcome(self.store, bom, project_id="luna", tools=["read_file"])
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["predicate"], "USES")

    def test_falha_de_infraestrutura_marca_o_servico(self):
        snap = _FakeSnapshot({"QDRANT": _FakeService("QDRANT")}, {})
        E.entities_from_world(self.store, snap)
        a = E.attribute_from_failure(self.store, service_id="QDRANT", failure_class="INFRASTRUCTURE")
        self.assertEqual(a["value"], "DOWN")
        self.assertIsNone(E.attribute_from_failure(self.store, service_id="NAO_EXISTE",
                                                   failure_class="INFRASTRUCTURE"))


# ---------------------------------------------------------------------------
# L. Consumidores
# ---------------------------------------------------------------------------
class TestConsumidores(_Base):
    def setUp(self):
        super().setUp()
        self.p = E.entity_from_project(
            self.store, type("I", (), {"project_id": "luna", "root": "/x"})())
        snap = _FakeSnapshot({"QDRANT": _FakeService("QDRANT")},
                             {"UM790": _FakeMachine("UM790")})
        self.w = E.entities_from_world(self.store, snap)
        self.s = self.w["services"][0]
        E.relation_from_user(self.store, subject=self.p["entity_id"],
                             predicate="DEPENDS_ON", object=self.s["entity_id"])

    def test_contexto_e_limitado_e_do_scope_certo(self):
        alheio = E.entity_from_project(
            self.store, type("I", (), {"project_id": "cliente-x", "root": "/y"})())
        self.store.set_attribute(alheio["entity_id"], "nota", "x", provenance=[det()])
        entradas = E.context_entries(self.store, project_id="luna")
        ids = {e["entity_id"] for e in entradas}
        self.assertIn(self.p["entity_id"], ids)
        self.assertNotIn(alheio["entity_id"], ids)

    def test_contexto_respeita_o_limite(self):
        for i in range(30):
            e = self.ent("TOOL", f"t{i}")
            self.store.set_attribute(e["entity_id"], "risk", "LOW", provenance=[det()])
        self.assertLessEqual(len(E.context_entries(self.store, project_id="luna", limit=5)), 5)

    def test_contexto_nao_traz_entidades_sem_informacao(self):
        vazia = self.ent("TOOL", "sem-nada")
        entradas = E.context_entries(self.store, project_id="luna")
        self.assertNotIn(vazia["entity_id"], {e["entity_id"] for e in entradas})

    def test_bloco_de_contexto_e_warm_e_um_so(self):
        blocos = E.context_blocks(self.store, project_id="luna")
        self.assertEqual(len(blocos), 1)
        self.assertEqual(blocos[0]["tier"], "WARM")
        self.assertEqual(blocos[0]["label"], "WORLD_MODEL")

    def test_bloco_vazio_quando_nao_ha_nada_a_dizer(self):
        vazio = E.WorldModelStore(self.dir / "w2" / "e.json")
        self.assertEqual(E.context_blocks(vazio, project_id="luna"), [])

    def test_planning_facts_lista_dependencias(self):
        f = E.planning_facts(self.store, project_id="luna")
        self.assertTrue(f["known"])
        self.assertEqual([d["name"] for d in f["dependencies"]], ["QDRANT"])
        self.assertEqual(f["blocked"], [])

    def test_planning_facts_ve_o_servico_em_baixo(self):
        E.attribute_from_failure(self.store, service_id="QDRANT", failure_class="INFRASTRUCTURE")
        f = E.planning_facts(self.store, project_id="luna")
        self.assertEqual([d["name"] for d in f["blocked"]], ["QDRANT"])

    def test_desconhecido_nao_conta_como_disponivel(self):
        antigo = time.time() - 86400
        # estado observado há um dia: não é "em baixo", mas também não é
        # "disponível" — é desconhecido, e o planeamento tem de o ver assim
        self.store.set_attribute(self.s["entity_id"], "state", "DEGRADED",
                                 provenance=[mundo(observed_at=antigo)])
        f = E.planning_facts(self.store, project_id="luna")
        self.assertEqual([d["name"] for d in f["unknown"]], ["QDRANT"])
        self.assertEqual(f["blocked"], [])

    def test_projeto_desconhecido_nao_inventa(self):
        f = E.planning_facts(self.store, project_id="nao-existe")
        self.assertFalse(f["known"])
        self.assertEqual(f["dependencies"], [])

    def test_dependencia_terminada_desaparece_do_planeamento(self):
        r = self.store.neighbours(self.p["entity_id"], only_current=False)[0]
        self.store.close_relation(r["relation_id"], authority="USER", reason="removido")
        f = E.planning_facts(self.store, project_id="luna")
        self.assertEqual(f["dependencies"], [])


# ---------------------------------------------------------------------------
# M. Separação de posse com a memória (M14)
# ---------------------------------------------------------------------------
class TestPosseDaMemoria(_Base):
    def test_estrutura_ja_representada_nao_vai_para_a_memoria(self):
        self.ent("SERVICE", "QDRANT", scope=self.proj)
        dono = E.duplicate_of_world_model(self.store, subject="QDRANT", project_id="luna")
        self.assertIsNotNone(dono)
        self.assertEqual(dono["type"], "SERVICE")

    def test_texto_episodico_continua_a_ser_da_memoria(self):
        self.ent("SERVICE", "QDRANT", scope=self.proj)
        self.assertIsNone(E.duplicate_of_world_model(
            self.store, subject="QDRANT", project_id="luna", type="LESSON"))

    def test_assunto_desconhecido_nao_bloqueia_memoria(self):
        self.assertIsNone(E.duplicate_of_world_model(
            self.store, subject="qualquer coisa", project_id="luna"))


# ---------------------------------------------------------------------------
# N. Eficiência — nunca O(todas as entidades)
# ---------------------------------------------------------------------------
class TestEficiencia(_Base):
    def test_vizinhos_nao_percorrem_todas_as_relacoes(self):
        m = self.ent("MACHINE", "UM790")
        alvo = self.ent("SERVICE", "alvo")
        self.store.upsert_relation(subject=alvo["entity_id"], predicate="RUNS_ON",
                                   object=m["entity_id"], provenance=[det()])
        for i in range(200):
            s = self.ent("SERVICE", f"s{i}")
            self.store.upsert_relation(subject=s["entity_id"], predicate="RUNS_ON",
                                       object=m["entity_id"], provenance=[det()])
        lidas = {"n": 0}
        real = self.store.relations

        class _Contador(dict):
            def __getitem__(self, k):
                lidas["n"] += 1
                return real[k]

        self.store.relations = _Contador(real)
        try:
            self.store.neighbours(alvo["entity_id"], direction="out")
        finally:
            self.store.relations = real
        self.assertLessEqual(lidas["n"], 5)

    def test_procura_por_referencia_externa_e_directa(self):
        for i in range(300):
            self.ent("TOOL", f"t{i}", external_ref=f"tool:t{i}")
        achado = self.store.find(type="TOOL", external_ref="tool:t250")
        self.assertEqual(achado[0]["canonical_name"], "t250")

    def test_contexto_nao_consulta_outros_projetos(self):
        for i in range(100):
            e = self.ent("TOOL", f"x{i}", scope=E.make_scope(Scope.PROJECT, f"p{i}"))
            self.store.set_attribute(e["entity_id"], "risk", "LOW", provenance=[det()])
        entradas = E.context_entries(self.store, project_id="luna")
        self.assertEqual(entradas, [])


# ---------------------------------------------------------------------------
# O. Decisão arquitectural registada
# ---------------------------------------------------------------------------
class TestArquitectura(_Base):
    def test_nao_ha_base_de_dados_de_grafos(self):
        import ast
        arvore = ast.parse(Path("agent/entities.py").read_text())
        modulos = set()
        for no in ast.walk(arvore):
            if isinstance(no, ast.Import):
                modulos |= {a.name.split(".")[0] for a in no.names}
            elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
                modulos.add(no.module.split(".")[0])
        for proibido in ("neo4j", "kuzu", "networkx", "rdflib", "gremlin", "igraph", "rustworkx"):
            self.assertNotIn(proibido, modulos)
        # stdlib-only + módulos do próprio agente (imports relativos, level>0)
        self.assertTrue(modulos <= {"difflib", "fcntl", "hashlib", "json", "os", "re",
                                    "time", "contextlib", "dataclasses", "pathlib",
                                    "typing", "__future__"}, modulos)

    def test_persistencia_e_o_mesmo_padrao_do_resto_do_repositorio(self):
        fonte = Path("agent/entities.py").read_text()
        self.assertIn("os.replace", fonte)

    def test_nao_ha_segunda_taxonomia_de_confianca(self):
        # o estado epistémico vem SEMPRE de agent/epistemic.py
        s = self.ent("SERVICE", "QDRANT")
        self.assertIn(E.epistemic_status(s)["status"], epistemic.EPISTEMIC_STATUS)

    def test_config_expoe_o_caminho_do_store(self):
        from agent.config import AgentConfig
        c = AgentConfig(state_root=self.dir / "st")
        self.assertEqual(c.world_model_path.name, "entities.json")
        self.assertTrue(str(c.world_model_path).startswith(str(self.dir / "st")))


if __name__ == "__main__":
    unittest.main()
