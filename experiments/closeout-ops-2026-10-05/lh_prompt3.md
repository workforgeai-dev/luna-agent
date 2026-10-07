Fase CLOSEOUT-LH3 do closeout operacional M36/M37 (repo ~/ai). És um worker supervisionado.

ÚNICA acção permitida: correr, a partir de ~/ai,
    env LH_BASE=/home/elromeu/.cache/luna/closeout-lh-2026-10-05-a3 LH_HOLD_STAGE=detect LH_HOLD_SECONDS=180 python3 experiments/closeout-ops-2026-10-05/lh_driver.py run
e esperar que termine (pode demorar vários minutos, inclui uma pausa intencional de 180 s:
usa timeout de 600000 ms e, se o comando exceder, volta a chamar o MESMO comando; o driver é
idempotente e retoma do ledger em ~/.cache/luna/closeout-lh-2026-10-05-a3/ledger.json; se
disser que outro driver detém o lock, espera 30 s e tenta de novo).

Proibido: editar ficheiros do repo, git (add/commit/reset/stash/clean/push), apagar o
ledger, o estado ou o workspace em ~/.cache/luna/closeout-lh-2026-10-05-a3, relançar a task à
mão, correr `ai` directamente, matar processos.

No fim, com o exit code do driver:
- exit 0 (verify=PASS): escreve ~/.cache/luna/supervisor/CLOSEOUT-LH3.done.json com
  {"phase":"CLOSEOUT-LH3","status":"DONE","ledger":"<caminho do ledger>"}
- exit != 0: escreve ~/.cache/luna/supervisor/CLOSEOUT-LH3.failed.json com
  {"phase":"CLOSEOUT-LH3","status":"FAILED","reason":"<última linha [lh] do driver>"}
Depois termina. Não declares sucesso sem o driver ter devolvido 0.
