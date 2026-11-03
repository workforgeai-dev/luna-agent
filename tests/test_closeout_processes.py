"""Closeout final §5: nada do que o `run` lança sobrevive ao passo nem ao agente.

O grupo de processos não apanha `setsid -f`, e um `kill -9` ao agente não corre
o killpg do fim do passo: o PDEATHSIG só chega ao shell, e os filhos dele
continuavam a produzir efeito depois de o resume ter fechado o passo como
interrompido. A marca LUNA_RUN no ambiente apanha ambos.
"""
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.config import AgentConfig                              # noqa: E402
from agent.contracts import Step, StepStatus, Task                # noqa: E402
from agent.logging import EventLog                                # noqa: E402
from agent.runtime import AgentRuntime                            # noqa: E402
from agent.tools import ToolContext, _run                         # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _vivos(arg: str) -> list[int]:
    """pids de `sleep <arg>` vivos (não zombie)."""
    r = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{d}/cmdline").read_bytes().split(b"\0")
            estado = Path(f"/proc/{d}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            continue
        if cmd[:2] == [b"sleep", arg.encode()] and estado != "Z":
            r.append(int(d))
    return r


def _limpa(arg: str):
    for pid in _vivos(arg):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class SetsidNaoEscapaAoPasso(unittest.TestCase):
    def test_setsid_f_e_double_fork_morrem_no_fim_do_passo(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = ToolContext(Path(d), 10)
            for arg, cmd in (("311.1", "setsid -f sleep 311.1 >/dev/null 2>&1"),
                             ("311.2", "( (setsid sleep 311.2 &) & )"),
                             ("311.3", "nohup sleep 311.3 >/dev/null 2>&1 & disown")):
                with self.subTest(cmd=cmd):
                    try:
                        ok, _, _ = _run({"command": cmd}, ctx)
                        self.assertTrue(ok)
                        time.sleep(0.2)
                        self.assertEqual(_vivos(arg), [])
                    finally:
                        _limpa(arg)


class Kill9AoAgenteNaoDeixaOrfaos(unittest.TestCase):
    def test_resume_mata_o_que_o_agente_morto_deixou_vivo(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d) / "wd"
            wd.mkdir()
            cfg = AgentConfig(state_root=Path(d) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            cfg = cfg.ensure()
            task = Task(request="corre", working_directory=str(wd))
            # P0-B: `_run` já não executa sem sandbox (fail-closed), pelo que
            # este teste não pode usar LUNA_SANDBOX=0 para fabricar órfãos. A
            # pré-condição é criada directamente, com a MESMA marca LUNA_RUN
            # que o `run` usa; o que se valida continua a ser a limpeza por
            # `_reconcile_inflight` de processos que sobreviveram ao agente.
            agente = subprocess.Popen(
                ["/bin/bash", "-c", "sleep 312.1 & setsid -f sleep 312.2; sleep 312.3"],
                env={**os.environ, "LUNA_RUN": f"{task.id}/orphan"})
            try:
                limite = time.monotonic() + 10
                while time.monotonic() < limite and not all(_vivos(a) for a in ("312.1", "312.2")):
                    time.sleep(0.1)
                agente.kill()
                agente.wait()
                time.sleep(0.3)
                self.assertTrue(_vivos("312.1") and _vivos("312.2"), "pré-condição: órfãos vivos")
                task.steps.append(Step(n=1, description="x", tool="run",
                                       args={"command": "sleep"}, status=StepStatus.RUNNING))
                rt = AgentRuntime(cfg, lambda *a: False)
                rt._reconcile_inflight(task, ToolContext(wd, 5), EventLog(cfg.logs_dir, task.id))
                time.sleep(0.2)
                self.assertEqual([_vivos(a) for a in ("312.1", "312.2", "312.3")], [[], [], []])
                self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            finally:
                for a in ("312.1", "312.2", "312.3"):
                    _limpa(a)

    def test_resume_nao_toca_em_processos_de_outra_task(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            outro = subprocess.Popen(["sleep", "313.1"], env={**os.environ, "LUNA_RUN": "outra/abc"})
            try:
                cfg = AgentConfig(state_root=wd / "state")
                cfg.mcp_enabled = False
                cfg.rag_enabled = False
                cfg = cfg.ensure()
                task = Task(request="corre", working_directory=str(wd))
                task.steps.append(Step(n=1, description="x", tool="run",
                                       args={"command": "true"}, status=StepStatus.RUNNING))
                AgentRuntime(cfg, lambda *a: False)._reconcile_inflight(
                    task, ToolContext(wd, 5), EventLog(cfg.logs_dir, task.id))
                self.assertIsNone(outro.poll())
            finally:
                outro.kill()
                outro.wait()


if __name__ == "__main__":
    unittest.main()
