# P1-C — ExecutionLease universal e obrigatória

**Data:** 2026-11-03
**Estado:** VERIFIED para A5 nos caminhos de execução revistos; Fase 1 global continua NOT VERIFIED.
**Branch:** `p1-c/phase1-universal-execution-lease`
**Base:** `b6ca24cb81ff04290035aea9534f54457fbacdf1`
**Commit de código:** `aa575d835c8f73cc10564c45dc263aa2de62abb5`

## 1. Causa raiz

A implementação anterior validava a lease apenas quando
`network != none` ou `mode in (worker, sectool)`. O `runtime_exec.execute`
executava pedidos locais sem lease, a `ToolContext` criava uma lease interna
sem decisão de policy e `validation`/MCP não tinham uma lease explícita.
Também não estavam ligados `args_hash`, workspace, task/tool, `uses_left` nem
revogação no ponto efetivo.

## 2. Contrato

`ExecutionLease`:

- `lease_id` opaco e aleatório, registry process-local;
- `task_id`, `tool`;
- `network` (`none`/`loopback`);
- `privileged`;
- `args_hash`;
- `workspace`;
- `expires_at`;
- `revoked`;
- `uses_left`/`used`;
- emissão apenas por runtime/team/job supervisor/validation controlada.

`runtime_exec.execute`:

1. valida o pedido;
2. exige lease **em todos os casos**, incluindo execução local;
3. verifica identidade, task, tool, rede, workspace, hash, expiração e revogação;
4. consome `uses_left` sob lock;
5. só depois prepara o sandbox e arranca o processo.

Uma lease ausente/inválida/expirada/revogada/reutilizada devolve
`SANDBOX_REFUSED` e não produz sucesso.

## 3. Emissão e propagação

Fluxo real:

```text
PolicyEngine/ScopeGate/MissionGate/Budget
  -> runtime/team decide
  -> issue_lease(task, tool, network, args_hash, workspace, ttl, max_uses)
  -> lease_context (ContextVar por thread)
  -> ToolContext.lease_id / ExecutionRequest.lease_id
  -> RuntimeExecutor verification
  -> bwrap / systemd scope
  -> revoke no finally
```

- `runtime` e `team` emitem a lease depois da decisão e antes de `spec.run`.
- `validation` usa a lease ambiente; runtime/team envolvem `validate` num
  contexto de lease.
- `MCP` valida a lease ambiente antes do spawn de um servidor.
- `JobSupervisor` emite a lease do worker.
- Media, documents, sectools, grep, find, duckdb e `run` transportam
  `lease_id`, `args_hash`, `task_id` e workspace.
- `ToolContext` só gera uma lease de teste sob `pytest`; em produção, sem
  lease atribuída pelo runtime, a tool não executa.

O `args_hash` é calculado sobre os argumentos autorizados; workspace e task
são comparados no executor. `max_uses` limita replay. A revogação é consultada
no registry antes de cada execução.

## 4. Execução fail-closed

Sem lease válida:

- nenhum `Popen`/bwrap/systemd-run;
- nenhuma saída de sucesso;
- `ExecutionResult.state == "SANDBOX_REFUSED"`;
- motivo explícito (`lease ausente`, `expirada`, `revogada`, `reutilizada`,
  `outra task/tool`, `workspace`, `args`).

O sandbox/systemd da Missão 5.8 continua a ser validado depois da lease. A
lease não substitui o isolamento; ambos são obrigatórios.

## 5. Testes adversariais

Novo ficheiro `tests/test_execution_lease.py` (9):

- execução local sem lease;
- lease expirada;
- lease revogada;
- task/tool/workspace errados;
- `args_hash` diferente;
- escalada de rede;
- replay com `max_uses=1`;
- lease forjada;
- caminho media sem lease.

Resultados:

| Execução | Resultado |
|---|---|
| `tests/test_execution_lease.py` | **9 passed** |
| Lease/runtime/jobs/media/docs/MCP targeted | **99 passed** |
| Suite completa | **8279 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 803,31 s |

Log: `/tmp/opencode/m59-full-2.txt`, SHA-256
`040b64d09531ce7283ac12fd17c67a3fcb22bba6420548657739c8cc04736187`.

A suite anterior teve uma falha real de nome de tool (`find_files` vs `find`)
e foi corrigida; depois a suite passou integralmente.

## 6. Cobertura de caminhos

| Caminho | Lease | Prova |
|---|---|---|
| `run` | obrigatória | `_run` + executor |
| media | obrigatória | `_exec_media` |
| documents/docling | obrigatória | `_doc_read`/parser |
| validation | contexto | `_run`/`_ffprobe` |
| sectools | obrigatória | `_run_sectool` |
| grep/find/duckdb | obrigatória | tools |
| Jobs | worker lease | supervisor |
| MCP | `check_current_lease` antes do start | client |
| RuntimeExecutor local | obrigatória | `execute` |
| systemd supervisor | control plane, sem worker | 5.8 |

Excepções de control plane (probe de isolamento, launcher/CLI) não são
execução de código da task; estão documentadas.

## 7. Critérios A5

| Critério | Estado |
|---|---|
| Todos os caminhos reais exigem lease | **VERIFIED** nos caminhos revistos |
| Execução local exige lease | **VERIFIED** |
| Task/tool/perfil/capacidades ligados | **VERIFIED** |
| Expiração/revogação no ponto de execução | **VERIFIED** |
| Sem fallback de execução sem autorização | **VERIFIED** |
| Testes negativos demonstram recusa | **VERIFIED** |
| Testes positivos demonstram autorização | **VERIFIED** |
| Replay/escalada/concorrência | **PARTIALLY VERIFIED** (max_uses; registry in-process) |
| Suite relevante e completa | **VERIFIED** |
| Diff sem enfraquecimento de gates | **VERIFIED** |

**A5 global: PARTIALLY VERIFIED.** A fronteira é efetiva dentro do processo
LUNA, mas o registry não é assinado nem atravessa uma fronteira de processos.
`ToolContext` tem um fallback de teste sob pytest; MCP valida sem consumir
`uses_left`; o supervisor `systemd-run` é control plane sem lease de worker.

## 8. Git

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `b6ca24c` |
| Branch | `p1-c/phase1-universal-execution-lease` |
| Commit de código | `aa575d8` |

Sem push, merge, rebase, cherry-pick ou alteração à Fase 3/consolidação.

## 9. Riscos residuais

- Registry process-local: um compromisso do processo pode importar
  `issue_lease`; não é uma fronteira criptográfica.
- Lease de teste criada sob pytest; não existe em produção.
- `MCP` valida a lease mas não consome `uses_left`.
- `systemd-run` do supervisor é control plane; a lease cobre o worker.
- A8/Fases 2/5/6 e P1-B continuam abertos.
- `max_uses=64` é um compromisso para tools com múltiplos subprocessos.

## 10. Próximo passo

Fase 6/P1-B para jobs/sectools; Fase 2/5 para Landlock/seccomp; e uma fronteira
de lease entre processos (assinatura/daemon) se o modelo de ameaça incluir
compromisso do processo LUNA. Repetir auditoria independente antes de integrar.
