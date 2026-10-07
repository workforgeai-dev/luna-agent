"""Resource Governor (agent/governor.py): admissão central entre processos.

Cobre a lista §12: uma/duas/três operações pesadas, pesada + reranker (baseline
externa), pesada + vários workers, libertação, timeout, cancelamento, fila,
prioridade, starvation, falha depois da reserva, crash depois da reserva,
recuperação, e o invariante central: caminhos paralelos (processos reais a
competir pelo mesmo flock) não excedem o orçamento em silêncio.
"""
import json
import multiprocessing as mp
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from agent import governor as gv
from agent.config import AgentConfig
from agent.llm import LLM, LLMError, RECOVERABLE_KINDS

TOTAL = 58.5
REAL_FOR_CONFIG = gv.for_config     # capturado antes do patch autouse do conftest


def _led(holds=(), waiters=()):
    return {"holds": list(holds), "waiters": list(waiters), "observed": {}}


def _req(model, gib, prio="interactive", t=1000.0, rid="r", ctx=8192):
    return {"id": rid, "model": model, "gib": gib, "prio": prio, "t": t, "ctx": ctx}


def _decide(led, req, *, avail=43.0, resident=None, budget=None, slots=1,
            now=1000.0, **kw):
    return gv.decide(led, req, avail_gib=avail, total_gib=TOTAL, resident=resident,
                     budget_gib=budget if budget is not None else TOTAL - 4,
                     reserve_gib=4.0, slots=slots, now=now, **kw)


class TestDecide(unittest.TestCase):
    """Valores reais medidos 2026-10-07: 35b-a3b 20.53, cy4k 19.81, 4b 3.61."""

    def test_uma_pesada_cabe(self):
        ok, why, needs = _decide(_led(), _req("qwen3.6:35b-a3b", 20.53))
        self.assertTrue(ok)
        self.assertTrue(needs)

    def test_duas_pesadas_segunda_espera_load_pendente(self):
        # o 35b foi admitido mas ainda não aparece em /api/ps (a carregar):
        # MemAvailable ainda não o reflecte -> conta como pendente
        held = {"id": "a", "model": "qwen3.6:35b-a3b", "gib": 20.53, "prio": "interactive", "t": 1}
        ok, why, _ = _decide(_led([held]), _req("cy4k:latest", 19.81), resident={})
        self.assertFalse(ok)
        self.assertEqual(why, "insufficient_memory")

    def test_duas_pesadas_residente_ocioso_e_recuperavel(self):
        # 35b residente mas NÃO reservado: o Ollama despeja-o (medido)
        ok, why, _ = _decide(_led(), _req("cy4k:latest", 19.81), avail=23.0,
                             resident={"qwen3.6:35b-a3b": (20.53, 8192)})
        self.assertTrue(ok, why)

    def test_residente_em_uso_nao_e_recuperavel(self):
        held = {"id": "a", "model": "qwen3.6:35b-a3b", "gib": 20.53, "prio": "interactive", "t": 1}
        ok, why, _ = _decide(_led([held]), _req("cy4k:latest", 19.81), avail=23.0,
                             resident={"qwen3.6:35b-a3b": (20.53, 8192)})
        self.assertFalse(ok)
        self.assertEqual(why, "insufficient_memory")

    def test_tres_pesadas_orcamento(self):
        holds = [{"id": "a", "model": "m1", "gib": 20.0, "prio": "interactive", "t": 1},
                 {"id": "b", "model": "m2", "gib": 19.0, "prio": "interactive", "t": 1}]
        ok, why, _ = _decide(_led(holds), _req("m3", 14.0), avail=60.0,
                             resident={"m1": (20.0, 8192), "m2": (19.0, 8192)}, budget=50.0)
        self.assertFalse(ok)
        self.assertEqual(why, "budget_exceeded")

    def test_pesada_mais_reranker_baseline_externa(self):
        # o reranker local (rag_server, ~3.6 GiB RSS) não é da LUNA: entra pela
        # leitura viva de MemAvailable, não pelo ledger
        ok, _, _ = _decide(_led(), _req("qwen3.6:35b-a3b", 20.53), avail=24.0)
        self.assertFalse(ok)
        ok, _, _ = _decide(_led(), _req("qwen3.6:35b-a3b", 20.53), avail=24.6)
        self.assertTrue(ok)

    def test_pesada_mais_varios_workers_mesmo_modelo(self):
        held = {"id": "a", "model": "qwen3.6:35b-a3b", "gib": 20.53, "prio": "interactive", "t": 1}
        ok, why, needs = _decide(_led([held]), _req("qwen3.6:35b-a3b", 20.53), avail=1.0)
        self.assertEqual((ok, why), (False, "model_slots_busy"))
        ok, why, needs = _decide(_led([held]), _req("qwen3.6:35b-a3b", 20.53),
                                 avail=1.0, slots=2)
        self.assertEqual((ok, why, needs), (True, "shared_or_resident", False))

    def test_nunca_cabe_e_negado(self):
        ok, why, _ = _decide(_led(), _req("qwen3-next:80b", 60.0))
        self.assertEqual((ok, why), (False, "never_fits"))

    def test_residente_partilhado_mesmo_com_ctx_servido_diferente(self):
        # Ollama 0.35 ignora options.num_ctx em /v1: pede-se 8192, serve-se 32768.
        # O residente é o que o pedido vai usar, portanto não precisa de memória.
        ok, why, needs = _decide(_led(), _req("qwen3:4b", 3.61, ctx=8192),
                                 resident={"qwen3:4b": (7.03, 32768)})
        self.assertEqual((ok, why, needs), (True, "shared_or_resident", False))

    def test_prioridade_interactive_passa_background(self):
        w = dict(_req("m1", 30.0, prio="background", t=990.0, rid="w"), needs_mem=True)
        ok, why, _ = _decide(_led(waiters=[w]), _req("m2", 3.0, t=999.0))
        self.assertTrue(ok, why)

    def test_fila_fifo_mesma_prioridade_memoria(self):
        w = dict(_req("m1", 30.0, t=990.0, rid="w"), needs_mem=True)
        ok, why, _ = _decide(_led(waiters=[w]), _req("m2", 3.0, t=999.0))
        self.assertEqual((ok, why), (False, "queued_behind_memory"))

    def test_sem_starvation_aging(self):
        # background à espera há 61 s sobe 2 níveis: passa à frente de um
        # interactive acabado de chegar
        w = dict(_req("m1", 30.0, prio="background", t=939.0, rid="w"), needs_mem=True)
        ok, why, _ = _decide(_led(waiters=[w]), _req("m2", 3.0, t=1000.0))
        self.assertEqual((ok, why), (False, "queued_behind_memory"))

    def test_aging_nunca_ultrapassa_critical(self):
        # background à espera há 10 min continua atrás de um critical acabado de chegar
        w = dict(_req("m1", 30.0, prio="background", t=400.0, rid="w"), needs_mem=True)
        ok, why, _ = _decide(_led(waiters=[w]), _req("m2", 3.0, prio="critical", t=1000.0))
        self.assertEqual((ok, why), (True, "fits"))

    def test_fila_nao_bloqueia_quem_nao_precisa_de_memoria(self):
        w = dict(_req("m1", 30.0, t=990.0, rid="w"), needs_mem=True)
        ok, why, _ = _decide(_led(waiters=[w]), _req("m2", 3.0, t=999.0),
                             resident={"m2": (3.0, 8192)})
        self.assertTrue(ok, why)

    def test_pressao_de_memoria_e_safe_mode(self):
        ok, why, _ = _decide(_led(), _req("m", 3.0), pressure=True)
        self.assertEqual(why, "memory_pressure")
        held = {"id": "a", "model": "x", "gib": 1.0, "prio": "interactive", "t": 1}
        ok, why, _ = _decide(_led([held]), _req("m", 3.0), safe_mode=True)
        self.assertEqual(why, "safe_mode_serial")


def _gov(root, **kw):
    kw.setdefault("meminfo", lambda: {"MemTotal": TOTAL, "MemAvailable": 43.0})
    kw.setdefault("resident", lambda: {})
    kw.setdefault("pressure", lambda: False)
    kw.setdefault("reserve_gib", 4.0)
    kw.setdefault("wait_s", 2.0)
    return gv.Governor(root, endpoint="http://127.0.0.1:1/v1/chat/completions", **kw)


class TestGovernor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_libertacao(self):
        g = _gov(self.root, catalog_gib={"m": 30.0})
        with g.admit("m", ctx=8192):
            self.assertEqual(len(g.snapshot()["holds"]), 1)
        self.assertEqual(g.snapshot()["holds"], [])

    def test_falha_depois_da_reserva_liberta(self):
        g = _gov(self.root, catalog_gib={"m": 30.0})
        with self.assertRaises(ValueError):
            with g.admit("m", ctx=8192):
                raise ValueError("HTTP rebentou")
        self.assertEqual(g.snapshot()["holds"], [])

    def test_timeout_e_waiter_removido(self):
        g = _gov(self.root, catalog_gib={"a": 30.0, "b": 30.0}, wait_s=0.6)
        with g.admit("a", ctx=8192):
            t0 = time.time()
            with self.assertRaises(gv.AdmissionError) as cm:
                with g.admit("b", ctx=8192):
                    pass
            self.assertEqual(cm.exception.kind, "timeout")
            self.assertGreaterEqual(time.time() - t0, 0.6)
            self.assertEqual(g.snapshot()["waiters"], [])

    def test_cancelamento(self):
        g = _gov(self.root, catalog_gib={"a": 30.0, "b": 30.0}, wait_s=30)
        with g.admit("a", ctx=8192):
            with self.assertRaises(gv.AdmissionError) as cm:
                with g.admit("b", ctx=8192, cancel=lambda: True):
                    pass
            self.assertEqual(cm.exception.kind, "cancelled")

    def test_negado_imediato(self):
        g = _gov(self.root, catalog_gib={"big": 80.0}, wait_s=30)
        t0 = time.time()
        with self.assertRaises(gv.AdmissionError) as cm:
            with g.admit("big", ctx=8192):
                pass
        self.assertEqual(cm.exception.kind, "denied")
        self.assertLess(time.time() - t0, 1.0)

    def test_espera_e_entra_quando_libertado(self):
        g = _gov(self.root, catalog_gib={"a": 30.0, "b": 30.0}, wait_s=5)
        out = {}

        def segundo():
            with g.admit("b", ctx=8192) as info:
                out["waited"] = info["waited_s"]
        with g.admit("a", ctx=8192):
            th = threading.Thread(target=segundo)
            th.start()
            time.sleep(0.6)
            self.assertNotIn("waited", out)
        th.join(5)
        self.assertGreaterEqual(out["waited"], 0.5)

    def test_crash_depois_da_reserva_e_recuperacao(self):
        g = _gov(self.root, catalog_gib={"a": 30.0, "b": 30.0})
        ctx = mp.get_context("fork")
        p = ctx.Process(target=_hold_and_die, args=(str(self.root),))
        p.start()
        p.join(10)
        led = json.loads((self.root / "governor" / "ledger.json").read_text())
        self.assertEqual(len(led["holds"]), 1)       # reserva órfã ficou escrita
        with g.admit("b", ctx=8192) as info:         # e é recuperada (PID morto)
            self.assertLess(info["waited_s"], 1.0)

    def test_ledger_corrupto_recupera_vazio(self):
        (self.root / "governor").mkdir()
        (self.root / "governor" / "ledger.json").write_text("{lixo")
        g = _gov(self.root, catalog_gib={"a": 3.0})
        with g.admit("a", ctx=8192):
            pass

    def test_ledger_adulterado_nao_bloqueia_nem_rebenta(self):
        # sec-review 2026-10-07: tipos errados, hold imortal (start None, pid
        # inexistente), gib negativo, waiter com seen no futuro, observed envenenado
        d = self.root / "governor"
        d.mkdir()
        now = time.time()
        bad = {"holds": [{"id": "x"}, {"id": "h", "pid": 2**31, "start": None, "model": "z",
                                       "gib": 1e9, "prio": "critical", "t": 0},
                         {"id": "n", "pid": os.getpid(), "start": gv._proc_start(os.getpid()),
                          "model": "y", "gib": -100.0, "prio": "critical", "t": 0}],
               "waiters": [{"id": "w", "pid": os.getpid(), "start": gv._proc_start(os.getpid()),
                            "model": "q", "gib": 30.0, "prio": "critical", "t": 0,
                            "needs_mem": True, "seen": now + 1e6}],
               "observed": {"a@32768": "x", "b@1": -5}}
        for payload in ([], bad):
            (d / "ledger.json").write_text(json.dumps(payload))
            g = _gov(self.root, catalog_gib={"a": 30.0})
            with g.admit("a", ctx=8192) as info:
                self.assertEqual(info["reason"], "fits")
            snap = g.snapshot()
            self.assertEqual((snap["holds"], snap["waiters"]), ([], []))
            self.assertNotIn("b@1", snap["observed"])

    def test_symlink_plantado_nao_e_seguido(self):
        d = self.root / "governor"
        d.mkdir()
        alvo = self.root / "alvo.txt"
        alvo.write_text("intacto")
        (d / "ledger.tmp").symlink_to(alvo)
        g = _gov(self.root, catalog_gib={"a": 3.0})
        with g.admit("a", ctx=8192):
            pass
        self.assertEqual(alvo.read_text(), "intacto")
        (d / "ledger.lock").unlink()
        (d / "ledger.lock").symlink_to(self.root / "criado.txt")
        with self.assertRaises(OSError):
            g.snapshot()
        self.assertFalse((self.root / "criado.txt").exists())

    def test_leituras_de_rede_fora_do_flock(self):
        # verifier 2026-10-07: /api/ps (HTTP) dentro do flock serializava todos
        # os processos atrás de uma chamada de rede
        import fcntl
        lockf = self.root / "governor" / "ledger.lock"
        seen = []

        def resident():
            if lockf.exists():
                with open(lockf) as f:
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        seen.append("livre")
                    except BlockingIOError:
                        seen.append("preso")
            return {}
        g = _gov(self.root, catalog_gib={"a": 3.0}, resident=resident)
        with g.admit("a", ctx=8192):
            pass
        with g.admit("a", ctx=8192):
            pass
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"livre"})

    def test_observado_acima_de_memtotal_ignorado(self):
        res = {"a": (1e6, 32768)}
        g = _gov(self.root, catalog_gib={"a": 3.0}, resident=lambda: res)
        with g.admit("a", ctx=8192):
            pass
        self.assertEqual(g.snapshot()["observed"], {})

    def test_pid_reutilizado_nao_segura_reserva(self):
        g = _gov(self.root, catalog_gib={"a": 30.0, "b": 30.0})
        with g._ledger() as led:
            led["holds"].append({"id": "x", "pid": os.getpid(), "start": "0",
                                 "model": "a", "ctx": 8192, "gib": 30.0,
                                 "prio": "interactive", "t": time.time()})
        self.assertEqual(g.snapshot()["holds"], [])

    def test_safe_mode_por_ficheiro(self):
        g = _gov(self.root, catalog_gib={"a": 1.0, "b": 1.0}, wait_s=0.5)
        (self.root / "governor" / "SAFE_MODE").touch()
        with g.admit("a", ctx=8192):
            with self.assertRaises(gv.AdmissionError) as cm:
                with g.admit("b", ctx=8192):
                    pass
            self.assertEqual(cm.exception.reason, "safe_mode_serial")

    def test_tamanho_observado_vence_catalogo(self):
        # cy4k: catálogo 29, medido 19.81 @8k
        res = {"cy4k:latest": (19.81, 8192)}
        g = _gov(self.root, catalog_gib={"cy4k:latest": 29.0}, resident=lambda: res)
        with g.admit("cy4k", ctx=8192):
            pass
        obs = g.snapshot()["observed"]
        self.assertEqual(obs["cy4k:latest@8192"], 19.81)
        self.assertEqual(g.estimate("cy4k:latest", 8192, obs), 19.81)
        self.assertEqual(g.estimate("cy4k:latest", 32768, obs), 19.81)
        self.assertEqual(g.estimate("qwen3:4b", 8192, obs), gv.DEFAULT_GIB)

    def test_observado_regista_ctx_servido_nao_o_pedido(self):
        res = {"qwen3:4b": (7.03, 32768)}
        g = _gov(self.root, resident=lambda: res)
        with g.admit("qwen3:4b", ctx=8192):
            pass
        obs = g.snapshot()["observed"]
        self.assertEqual(obs, {"qwen3:4b@32768": 7.03})
        # pedido a 8192 estima pelo maior medido (o servidor serve 32768)
        self.assertEqual(g.estimate("qwen3:4b", 8192, obs), 7.03)


def _hold_and_die(root):
    g = _gov(Path(root), catalog_gib={"a": 30.0})
    cm = g.admit("a", ctx=8192)
    cm.__enter__()
    os._exit(0)          # crash: nunca liberta


def _worker(root, model, q):
    g = _gov(Path(root), catalog_gib={"m0": 15.0, "m1": 15.0, "m2": 15.0, "m3": 15.0},
             wait_s=30)
    with g.admit(model, ctx=8192):
        snap = g.snapshot()
        q.put(sum(h["gib"] for h in snap["holds"]))
        time.sleep(0.4)


class TestParalelo(unittest.TestCase):
    def test_processos_paralelos_nao_excedem_orcamento(self):
        # 4 processos, 4 modelos de 15 GiB, 43 GiB livres - 4 reserva = 39:
        # cabem no máximo 2 em simultâneo; nenhum caminho paralelo fura isto
        with tempfile.TemporaryDirectory() as tmp:
            ctx = mp.get_context("fork")
            q = ctx.Queue()
            ps = [ctx.Process(target=_worker, args=(tmp, f"m{i}", q)) for i in range(4)]
            for p in ps:
                p.start()
            for p in ps:
                p.join(30)
            self.assertTrue(all(p.exitcode == 0 for p in ps))
            sums = [q.get(timeout=1) for _ in ps]
            self.assertLessEqual(max(sums), 39.0)
            self.assertEqual(max(sums), 30.0)


class _Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        data = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send_response(404)
        self.end_headers()


class TestIntegracaoLLM(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(
            state_root=Path(self.tmp.name),
            llm_endpoint=f"http://127.0.0.1:{self.srv.server_port}/v1/chat/completions")
        self.cfg.governor_enabled = True
        gv._GOVERNORS.clear()
        p = mock.patch.object(gv, "for_config", REAL_FOR_CONFIG)
        p.start()
        self.addCleanup(p.stop)
        g = gv.for_config(self.cfg)
        g.meminfo = lambda: {"MemTotal": TOTAL, "MemAvailable": 43.0}
        g.resident = lambda: {}
        g.pressure = lambda: False

    def tearDown(self):
        self.srv.shutdown()
        self.tmp.cleanup()
        gv._GOVERNORS.clear()

    def test_complete_passa_pelo_governor_e_liberta(self):
        llm = LLM(self.cfg)
        self.assertEqual(llm.complete([{"role": "user", "content": "x"}]), "ok")
        g = gv.for_config(self.cfg)
        self.assertIsNotNone(g)
        self.assertEqual(g.snapshot()["holds"], [])

    def test_recusa_vira_llmerror_recuperavel(self):
        self.assertIn("resource_unavailable", RECOVERABLE_KINDS)
        llm = LLM(self.cfg)
        g = gv.for_config(self.cfg)
        g.catalog_gib[gv.norm(llm.model_for("general"))] = 500.0
        with self.assertRaises(LLMError) as cm:
            llm.complete([{"role": "user", "content": "x"}])
        self.assertEqual(cm.exception.kind, "resource_unavailable")

    def test_endpoint_remoto_ou_desligado_nao_governa(self):
        self.cfg.llm_endpoint = "http://10.0.0.5:11434/v1/chat/completions"
        self.assertIsNone(gv.for_config(self.cfg))
        self.cfg.llm_endpoint = "http://127.0.0.1:11434/v1/chat/completions"
        self.cfg.governor_enabled = False
        self.assertIsNone(gv.for_config(self.cfg))


if __name__ == "__main__":
    unittest.main()
