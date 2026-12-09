"""Cenários adversariais do gate Qdrant (`qualification/run_qdrant_gate.sh`).

O gate corre contra `podman`, `ss`, `curl` e `sleep` FALSOS (num PATH temporário) e um
worktree falso com um `.venv/bin/python` que simula o pytest. Nada toca em Qdrant real,
no porto 6333 ou em contentores reais: o que se prova é que cada cenário negativo
termina com o exit code certo, sem falso PASS e com o cleanup tentado/confirmado.
"""
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "qualification" / "run_qdrant_gate.sh"
QUAL = GATE.with_name("run_qualification.sh")
PORT = "28333"
TESTS = ("tests/_env.py tests/test_document_publication_5b5.py "
         "tests/test_publication_5b5_task2_qdrant.py tests/test_publication_5b5_task3.py "
         "tests/test_knowledge_plane_5b_reliability.py").split()

FAKE_PODMAN = r"""#!/usr/bin/env bash
S="$FAKE_STATE"; echo "podman $*" >> "$S/calls"
# flags globais opcionais antes do subcomando (storage isolado do gate)
while [ $# -gt 0 ]; do
  case "$1" in
    --root|--runroot|--storage-driver) shift 2;;
    *) break;;
  esac
done
case "$1" in
  --version) echo "podman version fake";;
  image)
    if [ "${FAKE_IMAGE:-1}" != 1 ]; then echo "${FAKE_IMAGE_ERR:-imagem ausente}" >&2; exit 1; fi
    [ "$2" = inspect ] && echo "sha256:fakeimage"; exit 0;;
  run) [ -z "${FAKE_RUN_FAIL:-}" ] || exit 125
       echo "$*" > "$S/run.args"; touch "$S/running" "$S/started"; echo fakeid;;
  port) [ -n "${FAKE_PORT_WRONG:-}" ] && echo "0.0.0.0:${FAKE_PORT_WRONG}" || echo "127.0.0.1:$FAKE_PORT";;
  ps) [ -z "${FAKE_PS_LEFT:-}" ] || echo "luna-qdrant-gate-residual";;
  inspect) [ -e "$S/running" ] && echo true || echo false;;
  rm) [ -n "${FAKE_RM_FAIL:-}" ] && exit 125; rm -f "$S/running"; exit 0;;
  container) [ -n "${FAKE_RM_FAIL:-}" ] && [ -e "$S/started" ] && exit 0
             [ -e "$S/running" ] && exit 0; exit 1;;
esac
"""
FAKE_SS = r"""#!/usr/bin/env bash
echo "ss $*" >> "$FAKE_STATE/calls"
[ -z "${FAKE_SS_FAIL:-}" ] || exit 1
if [ -n "${FAKE_PORT_BUSY:-}" ] || { [ -n "${FAKE_PORT_STUCK:-}" ] && [ -e "$FAKE_STATE/started" ]; }; then
  echo "LISTEN 0 4096 127.0.0.1:$FAKE_PORT 0.0.0.0:*"; fi
exit 0
"""
FAKE_CURL = r"""#!/usr/bin/env bash
url="${@: -1}"; echo "curl $url" >> "$FAKE_STATE/calls"
[ -e "$FAKE_STATE/running" ] || exit 7
case "$url" in
  */readyz) [ -z "${FAKE_NOT_READY:-}" ] || exit 22; echo ok;;
  */collections) if [ -n "${FAKE_COLL_BEFORE:-}" ] && [ ! -e "$FAKE_STATE/pytest_ran" ]; then
                   echo '{"result":{"collections":[{"name":"alheio"}]},"status":"ok"}'
                 else echo '{"result":{"collections":[]},"status":"ok"}'; fi;;
esac
"""
FAKE_PY = r"""#!/usr/bin/env bash
S="$FAKE_STATE"
if [ "$1" = -V ]; then echo "Python fake"; exit 0; fi
if [ "$2" = pytest ] && [ "$3" = --version ]; then echo "pytest fake"; exit 0; fi
if [ "$2" = pytest ] && [ "$3" = --collect-only ]; then
  printf '%s' "${FAKE_COLLECT-t.py::a
t.py::b
t.py::c
}"; exit "${FAKE_COLLECT_RC:-0}"; fi
if [ -z "${AI_QDRANT_URL:-}" ]; then printf '%s\n' "${FAKE_S1OUT-3 passed in 1.0s}"; exit "${FAKE_S1RC:-0}"; fi
env | grep -E '^(AI_QDRANT_URL|PYTEST_ADDOPTS|PYTEST_PLUGINS|PYTHONPATH|LUNA_REQUIRE_SERVICES)=' > "$S/pytest.env"
touch "$S/pytest_ran"
[ -z "${FAKE_KILL_DURING:-}" ] || rm -f "$S/running"
[ -z "${FAKE_PY_SLEEP:-}" ] || /bin/sleep "$FAKE_PY_SLEEP"
printf '%s\n' "${FAKE_PYOUT-...
3 passed in 0.10s}"
exit "${FAKE_PYRC:-0}"
"""


def _git(wt, *a):
    subprocess.run(["git", "-C", str(wt), *a], check=True, capture_output=True)


@pytest.fixture
def env(tmp_path):
    bins = tmp_path / "bin"
    bins.mkdir()
    for nome, src in (("podman", FAKE_PODMAN), ("ss", FAKE_SS), ("curl", FAKE_CURL),
                      ("sleep", "#!/usr/bin/env bash\nexit 0\n")):
        (bins / nome).write_text(src)
        (bins / nome).chmod(0o755)
    wt = tmp_path / "wt"
    (wt / ".venv" / "bin").mkdir(parents=True)
    (wt / ".venv" / "bin" / "python").write_text(FAKE_PY)
    (wt / ".venv" / "bin" / "python").chmod(0o755)
    (wt / "tests").mkdir()
    for f in TESTS:
        (wt / f).write_text("# stub\n")
    (wt / ".gitignore").write_text(".venv/\n")
    _git(wt, "init", "-q")
    _git(wt, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
    state = tmp_path / "state"
    state.mkdir()
    e = {k: v for k, v in os.environ.items() if not k.startswith(("FAKE_", "QDRANT_GATE", "AI_QDRANT", "LUNA_"))}
    e.update(PATH=f"{bins}:{e['PATH']}", FAKE_STATE=str(state), FAKE_PORT=PORT,
             QDRANT_GATE_PORT=PORT, XDG_RUNTIME_DIR=str(tmp_path))
    return type("E", (), dict(wt=wt, state=state, env=e, tmp=tmp_path))


def run_gate(env, *, log="g.log", extra=None, port=None):
    e = dict(env.env, **(extra or {}))
    if port is not None:
        e["QDRANT_GATE_PORT"] = port
    log_path = env.tmp / log
    r = subprocess.run(["bash", str(GATE), str(env.wt), str(log_path)], env=e,
                       capture_output=True, text=True, timeout=60)
    text = log_path.read_text() if log_path.exists() else ""
    res = {}
    rp = Path(str(log_path) + ".result")
    if rp.exists():
        res = dict(l.split("=", 1) for l in rp.read_text().splitlines() if "=" in l)
    return r.returncode, text, res


def calls(env):
    p = env.state / "calls"
    return p.read_text() if p.exists() else ""


def test_caminho_feliz_e_proveniencia(env):
    rc, log, res = run_gate(env)
    assert rc == 0, log
    assert res["status"] == "QUALIFICADO" and res["exit"] == "0" and res["passed"] == res["collected"] == "3"
    head = subprocess.run(["git", "-C", str(env.wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert f"HEAD={head}" in log and res["head"] == head
    import hashlib
    assert res["script_sha256"] == hashlib.sha256(GATE.read_bytes()).hexdigest()
    assert "contentor removido" in log and "exit=0" in log
    run_args = (env.state / "run.args").read_text()
    assert "--pull=never" in run_args and f"127.0.0.1:{PORT}:6333" in run_args
    assert "-v " not in run_args and "--volume" not in run_args     # sem volumes
    assert not (env.state / "running").exists()


def test_pytest_recebe_o_efemero_e_o_modo_estrito_mesmo_com_ambiente_hostil(env):
    rc, log, _ = run_gate(env, extra={"AI_QDRANT_URL": "http://127.0.0.1:6333", "LUNA_REQUIRE_SERVICES": "0"})
    assert rc == 0, log
    assert (env.state / "pytest.env").read_text().split() == [
        f"AI_QDRANT_URL=http://127.0.0.1:{PORT}", "LUNA_REQUIRE_SERVICES=1"]


def test_pytest_nao_herda_opcoes_que_reduzem_a_coleta(env):
    rc, log, _ = run_gate(env, extra={"PYTEST_ADDOPTS": "-k nada", "PYTEST_PLUGINS": "x", "PYTHONPATH": "/x"})
    assert rc == 0, log
    assert (env.state / "pytest.env").read_text().split() == [
        f"AI_QDRANT_URL=http://127.0.0.1:{PORT}", "LUNA_REQUIRE_SERVICES=1"]


def test_corre_a_imagem_por_id_e_com_limites(env):
    assert run_gate(env)[0] == 0
    a = (env.state / "run.args").read_text()
    assert a.split()[-1] == "sha256:fakeimage" and "--pids-limit=512" in a and "--cap-drop=ALL" in a


def test_ficheiro_novo_nao_rastreado_suja_a_proveniencia(env):
    (env.wt / "tests" / "conftest.py").write_text("raise SystemExit\n")
    rc, log, _ = run_gate(env)
    assert rc == 3 and "ARVORE SUJA" in log and "podman run" not in calls(env)


def test_evidence_nao_suja_a_arvore(env):
    (env.wt / "evidence").mkdir()
    (env.wt / "evidence" / "x.log").write_text("x")
    assert run_gate(env)[0] == 0


def test_cleanup_falhado_com_dirty_permitido_e_6(env):
    (env.wt / "tests" / "_env.py").write_text("# alterado\n")
    rc, log, _ = run_gate(env, extra={"QDRANT_GATE_ALLOW_DIRTY": "1", "FAKE_RM_FAIL": "1"})
    assert rc == 6 and "RESIDUAL" in log


def test_uso_incorreto_e_2(env):
    r = subprocess.run(["bash", str(GATE), str(env.wt)], env=env.env, capture_output=True, text=True)
    assert r.returncode == 2


def test_nunca_contacta_o_porto_persistente(env):
    rc, log, _ = run_gate(env)
    assert rc == 0
    assert "6333/collections" not in calls(env).replace("127.0.0.1:6333:", "")
    assert "sport = :6333" not in calls(env) and ":6333/" not in calls(env)


@pytest.mark.parametrize("porto", ["6333", "06333", "006334", "6334", "abc", "80", "99999", "-1", "26333; id"])
def test_porto_invalido_ou_persistente_recusado_sem_tocar_no_podman(env, porto):
    rc, log, _ = run_gate(env, port=porto)
    assert rc == 2, log
    assert "podman run" not in calls(env) and not (env.state / "started").exists()


def test_porto_ocupado_bloqueia_sem_arrancar(env):
    rc, log, res = run_gate(env, extra={"FAKE_PORT_BUSY": "1"})
    assert rc == 3 and "ocupado" in log and res["status"] == "BLOQUEADO"
    assert "podman run" not in calls(env)


def test_falha_a_sondar_o_porto_bloqueia(env):
    rc, log, _ = run_gate(env, extra={"FAKE_SS_FAIL": "1"})
    assert rc == 3 and "podman run" not in calls(env)


def test_imagem_ausente_bloqueia_sem_pull(env):
    rc, log, _ = run_gate(env, extra={"FAKE_IMAGE": "0"})
    assert rc == 3 and "podman run" not in calls(env) and "pull" not in calls(env).replace("--pull=never", "")


def test_container_indisponivel(env):
    rc, log, _ = run_gate(env, extra={"FAKE_RUN_FAIL": "1"})
    assert rc == 3 and "podman run falhou" in log
    assert not (env.state / "running").exists()


def test_porto_publicado_errado_bloqueia_e_remove(env):
    rc, log, _ = run_gate(env, extra={"FAKE_PORT_WRONG": PORT})
    assert rc == 3 and "porto publicado" in log
    assert "podman rm -f" in calls(env) and not (env.state / "running").exists()


def test_qdrant_que_nao_fica_pronto(env):
    rc, log, _ = run_gate(env, extra={"FAKE_NOT_READY": "1"})
    assert rc == 3 and "nao ficou pronto" in log
    assert (env.state / "pytest_ran").exists() is False and not (env.state / "running").exists()


def test_instancia_nao_vazia_nao_e_efemera(env):
    rc, log, _ = run_gate(env, extra={"FAKE_COLL_BEFORE": "1"})
    assert rc == 3 and "nao esta vazia" in log and not (env.state / "pytest_ran").exists()


def test_pytest_a_falhar_nunca_e_pass(env):
    rc, log, res = run_gate(env, extra={"FAKE_PYRC": "1", "FAKE_PYOUT": "1 failed, 2 passed in 1s"})
    assert rc == 1 and res["status"] == "FALHOU" and "contentor removido" in log


@pytest.mark.parametrize("saida", ["3 passed, 2 skipped in 1.0s",
                                   "SKIPPED [1] t.py:3: NOT AVAILABLE\n3 passed in 1.0s",
                                   "3 passed, 1 deselected in 1.0s",
                                   "3 passed, 1 error in 1.0s"])
def test_skips_e_afins_com_pytest_rc_zero_bloqueiam(env, saida):
    rc, log, res = run_gate(env, extra={"FAKE_PYOUT": saida})
    assert rc == 4, log
    assert res["status"] != "QUALIFICADO"


def test_passed_diferente_de_coletados_bloqueia(env):
    rc, log, _ = run_gate(env, extra={"FAKE_PYOUT": "2 passed in 1.0s"})
    assert rc == 4 and "passed=2 != coletados=3" in log


def test_zero_testes_coletados_bloqueia(env):
    rc, log, _ = run_gate(env, extra={"FAKE_COLLECT": "", "FAKE_PYOUT": "0 passed in 0.1s"})
    assert rc == 4 and "coleta" in log


def test_servico_encerrado_durante_a_execucao(env):
    rc, log, res = run_gate(env, extra={"FAKE_KILL_DURING": "1"})
    assert rc == 5 and "indisponivel apos a corrida" in log and res["status"] != "QUALIFICADO"


def test_falha_de_cleanup_nao_e_sucesso(env):
    rc, log, res = run_gate(env, extra={"FAKE_RM_FAIL": "1"})
    assert rc == 6 and "RESIDUAL" in log and res["status"] == "CLEANUP_FALHOU"
    assert "contentor removido" not in log


def test_porto_nao_libertado_depois_do_cleanup(env):
    rc, log, _ = run_gate(env, extra={"FAKE_PORT_STUCK": "1"})
    assert rc == 6 and "RESIDUAL" in log


def test_falha_de_cleanup_nao_esconde_falha_do_pytest(env):
    rc, log, _ = run_gate(env, extra={"FAKE_RM_FAIL": "1", "FAKE_PYRC": "1", "FAKE_PYOUT": "1 failed in 1s"})
    assert rc == 1 and "RESIDUAL" in log


def test_arvore_suja_bloqueia_a_proveniencia(env):
    (env.wt / "tests" / "_env.py").write_text("# alterado\n")
    rc, log, _ = run_gate(env)
    assert rc == 3 and "ARVORE SUJA" in log and "podman run" not in calls(env)


def test_notas_estrategicas_nao_sujam_mas_outro_ficheiro_sim(env):
    (env.wt / ".claude").mkdir()
    (env.wt / ".claude" / "NOTAS.md").write_text("a\n")
    _git(env.wt, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(env.wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "n")
    (env.wt / ".claude" / "NOTAS.md").write_text("a\nb\n")
    rc, _, _ = run_gate(env)
    assert rc == 0


def test_dirty_permitido_nunca_qualifica(env):
    (env.wt / "tests" / "_env.py").write_text("# alterado\n")
    rc, log, res = run_gate(env, extra={"QDRANT_GATE_ALLOW_DIRTY": "1"})
    assert rc == 7 and res["status"] == "NAO_QUALIFICANTE"


def test_repeticao_do_gate_e_reproduzivel_e_sem_residuos(env):
    r1 = run_gate(env, log="a.log")
    for f in ("running", "started", "pytest_ran"):
        (env.state / f).unlink(missing_ok=True)
    r2 = run_gate(env, log="b.log")
    assert r1[0] == r2[0] == 0
    assert r1[2]["head"] == r2[2]["head"] and r1[2]["script_sha256"] == r2[2]["script_sha256"]
    assert r1[2]["container"] != r2[2]["container"]


def test_execucao_concorrente_no_mesmo_porto_bloqueia(env):
    import fcntl
    lock = env.tmp / f"luna-qdrant-gate-{PORT}.lock"
    with open(lock, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, log, _ = run_gate(env)
    assert rc == 3 and "outra execucao" in log and "podman run" not in calls(env)


def test_sigterm_durante_a_corrida_faz_cleanup(env):
    e = dict(env.env, FAKE_PY_SLEEP="3")
    log_path = env.tmp / "t.log"
    p = subprocess.Popen(["bash", str(GATE), str(env.wt), str(log_path)], env=e,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if (env.state / "pytest_ran").exists():
            break
        time.sleep(0.05)
    p.send_signal(signal.SIGTERM)
    p.wait(timeout=30)
    assert p.returncode == 143
    assert not (env.state / "running").exists() and "contentor removido" in log_path.read_text()


def test_dependencia_em_falta_bloqueia(env):
    e = dict(env.env, PATH=str(env.tmp / "vazio"))
    (env.tmp / "vazio").mkdir()
    r = subprocess.run(["/usr/bin/bash", str(GATE), str(env.wt), str(env.tmp / "d.log")], env=e,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode in (2, 3)


# --- wrapper de qualificação (suite canónica + gate Qdrant + manifest) ---------------------

def run_qual(env, out="ev", extra=None):
    e = dict(env.env, **(extra or {}))
    r = subprocess.run(["bash", str(QUAL), str(env.wt), str(env.tmp / out)], env=e,
                       capture_output=True, text=True, timeout=120)
    p = env.tmp / out / "QUALIFICATION.txt"
    return r.returncode, (p.read_text() if p.exists() else r.stdout + r.stderr)


def manifest_ok(d):
    return subprocess.run(["sha256sum", "--quiet", "-c", "MANIFEST.sha256"], cwd=d,
                          capture_output=True).returncode == 0


def test_qualificacao_completa_gera_e_verifica_o_manifest(env):
    rc, txt = run_qual(env)
    assert rc == 0 and "QUALIFICATION: PASS (exit=0;" in txt, txt
    d = env.tmp / "ev"
    assert manifest_ok(d)
    assert (d / "provenance" / "run_qdrant_gate.sh").read_bytes() == GATE.read_bytes()
    assert (d / "provenance" / "run_qualification.sh").read_bytes() == QUAL.read_bytes()
    assert "ETAPA 1" in txt and "ETAPA 2" in txt
    assert (d / "provenance" / "git-index.txt").stat().st_size > 0
    head_tree = subprocess.run(["git", "-C", str(env.wt), "rev-parse", "HEAD^{tree}"],
                               capture_output=True, text=True).stdout
    assert (d / "provenance" / "head-tree.txt").read_text() == head_tree


def test_manifest_detecta_adulteracao_dos_logs(env):
    assert run_qual(env)[0] == 0
    d = env.tmp / "ev"
    (d / "stage2-qdrant-gate.log").write_text("adulterado\n")
    assert not manifest_ok(d)


def test_suite_canonica_a_falhar_nao_qualifica_mas_o_gate_qdrant_corre(env):
    rc, txt = run_qual(env, extra={"FAKE_S1RC": "1", "FAKE_S1OUT": "1 failed, 2 passed in 1s"})
    assert rc == 1 and "QUALIFICATION: FAIL" in txt
    assert (env.tmp / "ev" / "stage2-qdrant-gate.log").exists()


def test_skip_no_gate_qdrant_nao_qualifica(env):
    rc, txt = run_qual(env, extra={"FAKE_PYOUT": "3 passed, 1 skipped in 1s"})
    assert rc == 4 and "QUALIFICATION: FAIL" in txt


def test_qdrant_indisponivel_nao_qualifica(env):
    rc, txt = run_qual(env, extra={"FAKE_RUN_FAIL": "1"})
    assert rc == 4 and "QUALIFICATION: PASS" not in txt


def test_residuo_de_contentor_depois_da_corrida_nao_qualifica(env):
    rc, txt = run_qual(env, extra={"FAKE_PS_LEFT": "1"})
    assert rc == 5 and "contentores residuais" in txt


def test_arvore_suja_bloqueia_a_qualificacao(env):
    (env.wt / "tests" / "_env.py").write_text("# alterado\n")
    rc, txt = run_qual(env)
    assert rc == 3 and "BLOCKED" in txt and not (env.tmp / "ev" / "stage1-suite.log").exists()


def test_dirty_permitido_e_nao_qualificante(env):
    (env.wt / "tests" / "_env.py").write_text("# alterado\n")
    rc, txt = run_qual(env, extra={"QDRANT_GATE_ALLOW_DIRTY": "1"})
    assert rc == 7 and "NON-QUALIFYING" in txt


def test_diretorio_de_evidencia_nao_vazio_e_recusado(env):
    (env.tmp / "ev").mkdir()
    (env.tmp / "ev" / "x").write_text("x")
    rc, _ = run_qual(env)
    assert rc == 2


def test_storage_isolado_opcional_passa_flags_ao_podman(env):
    """Root/runroot/driver proprios para um store vfs, sem tocar na configuracao
    global do Podman. As flags tem de ir em TODAS as chamadas."""
    root = env.tmp / "podman-vfs"
    rc, log, res = run_gate(env, extra={
        "LUNA_QDRANT_GATE_PODMAN_ROOT": str(root),
        "LUNA_QDRANT_GATE_STORAGE_DRIVER": "vfs"})
    assert rc == 0, log
    assert res["storage_driver"] == "vfs" and res["podman_root"] == str(root)
    text = calls(env)
    assert f"podman --storage-driver vfs --root {root} --runroot {root}-run --version" in text
    assert f"--storage-driver vfs --root {root} --runroot {root}-run run" in text
    assert f"--storage-driver vfs --root {root} --runroot {root}-run image inspect" in text
    assert f"--storage-driver vfs --root {root} --runroot {root}-run rm" in text


def test_storage_driver_sem_root_e_recusado(env):
    """Sem root isolado o driver seria aplicado ao store GLOBAL do Podman."""
    rc, _log, _ = run_gate(env, extra={"LUNA_QDRANT_GATE_STORAGE_DRIVER": "vfs"})
    assert rc == 2


def test_storage_driver_invalido_e_recusado(env):
    rc, _log, _ = run_gate(env, extra={
        "LUNA_QDRANT_GATE_STORAGE_DRIVER": "vfs; id",
        "LUNA_QDRANT_GATE_PODMAN_ROOT": str(env.tmp / "r")})
    assert rc == 2


def test_falha_do_storage_nao_e_reportada_como_imagem_ausente(env):
    rc, log, res = run_gate(env, extra={
        "FAKE_IMAGE": "0",
        "FAKE_IMAGE_ERR": "Error: 'overlay' is not supported over btrfs"})
    assert rc == 3
    assert "storage do podman indisponivel ou imagem" in log
    assert "'overlay' is not supported over btrfs" in log
    assert res["status"] == "BLOQUEADO"


def test_qualificacao_verifica_residuos_no_mesmo_store_isolado(env):
    """A verificação `podman ps -a` tem de usar o root/driver do gate; no store
    global não veria contentores do store isolado."""
    root = env.tmp / "podman-vfs"
    rc, txt = run_qual(env, extra={
        "LUNA_QDRANT_GATE_PODMAN_ROOT": str(root),
        "LUNA_QDRANT_GATE_STORAGE_DRIVER": "vfs"})
    assert rc == 0, txt
    assert f"--storage-driver vfs --root {root} --runroot {root}-run ps -a" in calls(env)
    assert "podman_storage=vfs" in txt
