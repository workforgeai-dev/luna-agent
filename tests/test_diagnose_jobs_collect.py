"""Regressões do diagnóstico de Jobs: recolha no caminho real (m512-job-*),
sem misturar execuções antigas, sem symlinks e sem alterar o exit do pytest."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COLLECTOR = REPO / "qualification" / "collect_job_artifacts.py"
SCRIPT = REPO / "qualification" / "diagnose_jobs.sh"


def _job(root: Path, name: str, files: dict[str, str]) -> Path:
    logs = root / name / "state" / "logs"
    logs.mkdir(parents=True)
    for fn, content in files.items():
        (logs / fn).write_text(content, encoding="utf-8")
    return root / name


def _collect(tmp_root: Path, out: Path, before: list[str], since: float = 0) -> subprocess.CompletedProcess:
    bf = out.parent / "before.txt"
    bf.write_text("\n".join(before) + ("\n" if before else ""))
    return subprocess.run([sys.executable, str(COLLECTOR), "--tmp-root", str(tmp_root),
                           "--out", str(out / "jobs"), "--before-file", str(bf),
                           "--since", str(since)],
                          capture_output=True, text=True, timeout=60)


def test_recolhe_apenas_directorios_desta_execucao(tmp_path):
    root, out = tmp_path / "tmp", tmp_path / "out"
    root.mkdir()
    new = _job(root, "m512-job-new-1", {"task.jsonl": '{"e":1}\n',
                                        "task.supervisor.log": "sup\n",
                                        "ruido.txt": "não copiar"})
    old = _job(root, "m512-job-old-1", {"task.jsonl": "antigo\n"})
    r = _collect(root, out, before=["m512-job-old-1"])
    assert r.returncode == 0, r.stderr
    assert "artefactos=2" in r.stdout
    jobs = out / "jobs"
    assert (jobs / new.name / "task.jsonl").read_text() == '{"e":1}\n'
    assert (jobs / new.name / "task.supervisor.log").read_text() == "sup\n"
    assert not (jobs / new.name / "ruido.txt").exists()
    assert not (jobs / old.name).exists()          # antigo não se mistura
    assert new.is_dir() and old.is_dir()           # originais preservados


def test_ausencia_de_artefactos_nao_e_falha(tmp_path):
    root, out = tmp_path / "tmp", tmp_path / "out"
    root.mkdir()
    r = _collect(root, out, before=[])
    assert r.returncode == 0, r.stderr
    assert "artefactos=0" in r.stdout
    assert (out / "jobs").is_dir()


def test_symlink_nao_e_seguido(tmp_path):
    root, out = tmp_path / "tmp", tmp_path / "out"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("segredo")
    d = _job(root, "m512-job-sym", {"real.jsonl": "ok\n"})
    os.symlink(secret, d / "state" / "logs" / "link.jsonl")
    os.symlink(d, root / "m512-job-dirlink")
    r = _collect(root, out, before=[])
    assert r.returncode == 0, r.stderr
    assert "artefactos=1" in r.stdout
    assert (out / "jobs" / d.name / "real.jsonl").exists()
    assert not (out / "jobs" / d.name / "link.jsonl").exists()
    assert not (out / "jobs" / "m512-job-dirlink").exists()


def test_script_preserva_exit_do_pytest_e_recolhe_logs(tmp_path):
    tmp_root = tmp_path / "tmp"
    tmp_root.mkdir()
    out = tmp_path / "out"
    wt = tmp_path / "wt"
    (wt / ".venv" / "bin").mkdir(parents=True)
    fake = wt / ".venv" / "bin" / "python"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        'd="$LUNA_DIAG_TMPDIR/m512-job-fake-$$"\n'
        'mkdir -p "$d/state/logs"\n'
        'printf \'{"event":"job.worker_started"}\\n\' > "$d/state/logs/task.jsonl"\n'
        'printf "supervisor\\n" > "$d/state/logs/task.supervisor.log"\n'
        "exit 7\n")
    fake.chmod(0o755)
    # artefacto antigo já presente antes da corrida
    _job(tmp_root, "m512-job-antigo", {"task.jsonl": "antigo\n"})
    env = dict(os.environ,
               LUNA_DIAG_TMPDIR=str(tmp_root), LUNA_DIAG_SKIP_PREFLIGHT="1",
               LUNA_DIAG_PYTEST_BIN=str(fake), LUNA_DIAG_COLLECTOR_PY=sys.executable)
    r = subprocess.run(["bash", str(SCRIPT), str(wt), str(out)], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 7, (r.returncode, r.stdout, r.stderr)
    assert "pytest_rc=7" in (out / "pytest.log").read_text()
    assert "artefactos=2" in r.stdout
    jobs = out / "jobs"
    fake_dirs = list(jobs.glob("m512-job-fake-*"))
    assert len(fake_dirs) == 1
    assert (fake_dirs[0] / "task.jsonl").exists()
    assert (fake_dirs[0] / "task.supervisor.log").exists()
    assert not (jobs / "m512-job-antigo").exists()


def test_state_symlink_nao_escapa_do_tmp_root(tmp_path):
    """`state` symlink para fora não pode ser seguido; logs resolvidos fora do
    tmp-root são recusados."""
    root, out = tmp_path / "tmp", tmp_path / "out"
    root.mkdir()
    outside = tmp_path / "outside"
    (outside / "logs").mkdir(parents=True)
    (outside / "logs" / "segredo.jsonl").write_text("segredo\n")
    d = root / "m512-job-escape"
    d.mkdir()
    os.symlink(outside, d / "state")
    r = _collect(root, out, before=[])
    assert r.returncode == 0, r.stderr
    assert "artefactos=0" in r.stdout
    assert not (out / "jobs" / d.name / "segredo.jsonl").exists()


def test_limite_de_bytes_impede_copia_parcial(tmp_path):
    root, out = tmp_path / "tmp", tmp_path / "out"
    root.mkdir()
    d = _job(root, "m512-job-grande", {"a.jsonl": "x" * 64, "b.jsonl": "y" * 64})
    bf = out.parent / "before.txt"
    bf.write_text("")
    r = subprocess.run([sys.executable, str(COLLECTOR), "--tmp-root", str(root),
                        "--out", str(out / "jobs"), "--before-file", str(bf),
                        "--max-bytes", "100"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "LIMITE" in r.stdout
    copied = list((out / "jobs" / d.name).glob("*.jsonl"))
    assert len(copied) == 1                     # o primeiro cabe; o segundo excede
    assert sum(p.stat().st_size for p in copied) == 64


def test_tmp_root_inexistente_devolve_2(tmp_path):
    out = tmp_path / "out"
    bf = tmp_path / "before.txt"
    bf.write_text("")
    r = subprocess.run([sys.executable, str(COLLECTOR), "--tmp-root", str(tmp_path / "nao"),
                        "--out", str(out / "jobs"), "--before-file", str(bf)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "tmp-root invalido" in r.stderr


def test_exit_tipo_sinal_tambem_e_preservado(tmp_path):
    tmp_root = tmp_path / "tmp"
    tmp_root.mkdir()
    out = tmp_path / "out"
    wt = tmp_path / "wt"
    (wt / ".venv" / "bin").mkdir(parents=True)
    fake = wt / ".venv" / "bin" / "python"
    fake.write_text("#!/usr/bin/env bash\nexit 143\n")
    fake.chmod(0o755)
    env = dict(os.environ, LUNA_DIAG_TMPDIR=str(tmp_root),
               LUNA_DIAG_SKIP_PREFLIGHT="1", LUNA_DIAG_PYTEST_BIN=str(fake),
               LUNA_DIAG_COLLECTOR_PY=sys.executable)
    r = subprocess.run(["bash", str(SCRIPT), str(wt), str(out)], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 143
    assert "pytest_rc=143" in (out / "pytest.log").read_text()


def test_falha_do_collector_nao_mascara_o_exit_do_pytest(tmp_path):
    tmp_root = tmp_path / "tmp"
    tmp_root.mkdir()
    out = tmp_path / "out"
    wt = tmp_path / "wt"
    (wt / ".venv" / "bin").mkdir(parents=True)
    fake = wt / ".venv" / "bin" / "python"
    fake.write_text("#!/usr/bin/env bash\nexit 5\n")
    fake.chmod(0o755)
    env = dict(os.environ,
               LUNA_DIAG_TMPDIR=str(tmp_root), LUNA_DIAG_SKIP_PREFLIGHT="1",
               LUNA_DIAG_PYTEST_BIN=str(fake), LUNA_DIAG_COLLECTOR_PY="/bin/false")
    r = subprocess.run(["bash", str(SCRIPT), str(wt), str(out)], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 5, (r.returncode, r.stdout, r.stderr)
    txt = (out / "pytest.log").read_text()
    assert "pytest_rc=5" in txt and "collector_rc=1" in txt and "artefactos=unknown" in txt
