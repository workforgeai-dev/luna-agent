# LUNA L6: checkpoints selados e resume verificado (runbook)

Estado: L6 commitado em `951301d`, hardening desta auditoria por cima (ver
`.claude/NOTAS.md`, secção «L6 Long-Horizon» e subsecção «L6 hardening»).
Este ficheiro é operacional: o que existe no disco, o que cada veredicto
significa e o que fazer quando um comando recusa.

## O que há em `<AI_STATE>/tasks/`

| Ficheiro | Dono | Função |
|---|---|---|
| `<id>.json` | `TaskStore.save` | estado da task + bloco `checkpoint` {revision, digest sha256 do JSON canónico, mac HMAC(task_id|revision|digest)} |
| `<id>.head` | `TaskStore.save` (escrito DEPOIS do rename do json, com fsync) | âncora anti-replay: revisão + MAC; `<id>.json` com revisão inferior é STALE |
| `.checkpoint.key` | criada no primeiro `save` (0600, 32 bytes, atómica) | chave do HMAC; leituras nunca a criam |
| `.save.lock` | `TaskStore.save` | `flock` entre processos à volta do ciclo revisão+escrita |
| `<id>.run.lock` | `TaskManager.run`/`resume` | `flock LOCK_EX|LOCK_NB`: uma execução por task em toda a máquina; libertado pelo kernel se o processo morrer; **nunca apagar** |
| `<id>.worker` | `jobs.run_worker` | marcador do worker de job (não substitui o `.run.lock`) |

Permissões: tudo 0600. O lock de execução não precisa de PID nem de limpeza:
depois de um SIGKILL o `resume` seguinte entra sem intervenção.

## Veredictos de `TaskStore.load_checked`

| Veredicto | Significado | Acção |
|---|---|---|
| `OK` | selo, identidade e cabeça batem | nada |
| `LEGACY` | ficheiro sem selo E sem cabeça (anterior ao L6) | aceite; sela-se no primeiro save |
| `MISSING` | não existe | `get`/`list` devolvem None/omitem, sem evento |
| `CORRUPT` | JSON ilegível, profundo demais, selo malformado, `from_dict` rebenta | rejeitado |
| `TAMPERED` | MAC ou digest não batem, selo removido com cabeça presente, sem chave, chave ≠ 32 bytes | rejeitado |
| `IDENTITY_MISMATCH` | `task.id` do conteúdo ≠ nome do ficheiro | rejeitado |
| `STALE` | revisão do json < revisão da cabeça (ficheiro reposto) | rejeitado |

Rejeitado ≠ inexistente: `resume` levanta `CheckpointRejected` (exit 1 nas
CLIs), `get`/`list` omitem a task e registam `checkpoint.rejected` no log da
task (`ai task events <id>`), com `on` = `archive`, `list` ou `resume` consoante
o caminho. Um checkpoint rejeitado nunca é executado nem reescrito: o estado em
disco fica intacto para análise.

## Mensagens e o que fazer

**`task <id> já está a ser executada por outro processo`** (`TaskBusy`, exit 1).
Outro `ai task resume`, `ai --resume`, `ai agent` ou worker de job tem o
`.run.lock`. Nada foi escrito. Confirmar com `ai job show <id>` / `ps`; se o
detentor morreu o lock já foi libertado pelo kernel e o comando seguinte entra.
Não apagar `<id>.run.lock`.

**`task <id> mudou para <estado> desde a leitura; relê antes de correr`**
(`TaskBusy`, exit 1). O chamador passou a `run()` um objecto lido antes do lock
e, entretanto, outro executor correu a task. Reler (`ai task show <id>`) e
decidir; nunca se executa por cima de um estado mais novo.

**`checkpoint da task <id> rejeitado: <veredicto>`** (`CheckpointRejected`,
exit 1). Ver tabela. Para `STALE`/`TAMPERED` o ficheiro não é de confiança:
inspeccionar `<id>.json`/`<id>.head` à mão antes de qualquer decisão. Para
`LEGACY` não há recusa.

**`ai task list` sem a task, com `checkpoint.rejected on=list` nos eventos**:
o ficheiro existe mas foi rejeitado. Mesmo tratamento.

**`job.worker_failed busy=True`** no log do job: o worker encontrou o
`.run.lock` tido por outro executor (resume manual em simultâneo) e saiu sem
tocar no estado. Não é `worker_lost`.

## Crash e recuperação (o que está provado)

- SIGKILL em qualquer ponto do ciclo: o passo em voo fica `UNKNOWN`
  (`worker_lost`) e nunca é reexecutado nem promovido a DONE; budget, scope,
  provenance de modelo, `plan_version` e replans sobrevivem; a task termina
  `INCOMPLETE` se a verificação não prova o objectivo
  (`tests/test_l6_long_horizon.py` crash A-J, `tests/test_l6_hardening.py`,
  E2E `experiments/l6_long_horizon/run_e2e.py` e `run_e2e_delegation.py`).
- Crash entre o rename do json e o da cabeça: json à frente da cabeça é `OK`
  e a revisão seguinte continua monótona.
- Falha de fsync (json ou cabeça): o save propaga `OSError`, sem `.tmp`
  órfão e com a versão anterior intacta.

## Limitações (não corrigidas, assumidas)

- Quem escreve em `tasks_dir` (mesmo uid) forja tudo: pode ler a chave, ou
  apagar `.head` (cabeça 0 torna OK qualquer checkpoint selado antigo). O
  anti-replay só apanha um json reposto SEM a sua cabeça (`STALE`): repor json e
  `.head` juntos (backup de `tasks_dir`) é `OK` e ressuscita uma task terminal,
  e `--resume --yes` volta a executar os efeitos. O mesmo com o arquivo e a
  cabeça antiga. Fechar isto exige uma âncora fora de `tasks_dir`.
- Apagar `.checkpoint.key` não falha logo: o próximo save cria chave nova e
  todas as tasks anteriores ficam `TAMPERED` para sempre (disponibilidade, não
  execução). Chave com tamanho errado rebenta com `ValueError`, sem executar.
- `--resume --budget` transporta o consumo com `TaskBudget.from_dict` sem
  verificar a assinatura; ledger ilegível dá consumo zero. Exige escrita em
  `tasks_dir` (mesmo uid).
- `--yes` no resume aprova também acções NOVAS (o `ai job approve` aprova só a
  acção exacta pendente); `human_only` continua a perguntar.
- `archive()` não exige estado terminal e deixa `.head` órfão (também após
  delete).
- `pause`/`cancel`/reconcile `worker_lost` gravam sem o `.run.lock` (lost
  update possível; nunca promove UNKNOWN). Medido: um cancel no arranque do
  resume perde-se (o resume limpa o sinal e o `INCOMPLETE` final grava por
  cima do `CANCELLED`); `job list` com `.worker` antigo marca `FAILED
  worker_lost` uma task viva de resume manual, que depois é sobrescrita.
- Excepção no worker com outro processo a segurar o `.run.lock`: o worker não
  grava (o estado é do outro) e a task pode ficar `RUNNING` sem `.worker`; só
  `ai --resume <id>` a tira daí. Sem perda de passos nem reexecução.
- `list_ids` não filtra nomes inválidos: um `a.b.json` em `tasks_dir` faz
  `list` rebentar com `ValueError`.
- Resume manual com worker vivo depende do `.run.lock`, não do `.worker`.

## Reproduzir

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_l6_long_horizon.py tests/test_l6_hardening.py tests/test_ce4_durable_save.py
# E2E real (Ollama local, HOME/AI_STATE isolados em /tmp, sem rede externa)
PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e.py < /dev/null
PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e_delegation.py < /dev/null
# L6_ONLY=DEL|REPLAN filtra cenários mas SOBRESCREVE o JSON de evidência só com esses
```
