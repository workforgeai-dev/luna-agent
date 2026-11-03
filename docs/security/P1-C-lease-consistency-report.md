# P1-C — Consistência da ExecutionLease, MCP e fronteira de confiança

**Data:** 2026-11-03
**Estado:** PARTIALLY VERIFIED no modelo process-local; VERIFIED para os critérios concretos de consumo/atomicidade/fallback.
**Branch:** `p1-c/phase1-lease-consistency`
**Base:** `2d72f1373e7f4d007af8c82868fe854ad3579ce0`
**Commit de código:** `ad4b0c74576a9113c3aec4cc29607e566adbf168`

## 1. Causa raiz

A Missão 5.9 deixou duas inconsistências:

- `MCP` validava a lease mas não consumia `uses_left`, permitindo reutilização;
- o fallback de teste era ativado apenas por `"pytest" in sys.modules`, uma
  condição implícita e sem separação explícita entre produção e teste.

Também faltava uma verificação atómica de task/tool no consumo MCP e uma
descrição formal do modelo de ameaça process-local.

## 2. Consumo MCP e atomicidade

Novo `runtime_exec.consume_current_lease`:

- lê a lease ambiente;
- verifica existência, expiração, revogação, perfil de rede, task, tool,
  workspace, `args_hash` e `uses_left`;
- decrementa `uses_left` **sob o mesmo lock** que valida;
- só depois o MCP faz o spawn.

Semântica escolhida: **consumo antes do spawn**. Uma falha de spawn consome a
utilização e não há refund silencioso; um retry exige nova decisão/lease.

`lease_context` propaga lease + task_id + tool; o MCP valida a task/tool
quando o contexto os fornece.

O `RuntimeExecutor` continua a consumir a lease no ponto efetivo. Testes
concorrentes reais (12 threads, `max_uses=1`) confirmam que apenas uma
utilização passa. O `max_uses` não pode ser ultrapassado porque validação e
decremento estão no mesmo lock.

## 3. Fallback de testes

`runtime_exec` passa a ter:

- `_enable_test_leases()` / `_disable_test_leases()`;
- `_test_lease_mode()`.

O fallback só é ativado pelo fixture autouse de `tests/conftest.py`; não é
ativado apenas por `pytest` estar em `sys.modules`. `ToolContext`, validation,
documents e MCP consultam este modo.

Em produção, sem lease emitida pelo runtime, o comportamento é deny-by-default:
`ToolContext` sem lease não executa e o MCP não arranca.

O modo de teste é privado por convenção; um código Python comprometido dentro
do processo pode chamá-lo. Isso é explicitamente parte da fronteira process-local,
não uma fronteira de segurança contra compromisso do processo.

## 4. Modelo de ameaça e fronteira

O modelo aprovado para esta missão é **processo LUNA confiável**:

- o registry `_LEASES` é memória do processo;
- podem emitir leases: runtime, team e job supervisor (e validation/MCP em
  contexto de teste); `issue_lease` é uma função Python;
- pode revogar: qualquer componente com acesso ao módulo; a revogação é
  consultada no ponto de execução;
- um subprocesso do bwrap/MCP não tem acesso direto ao registry (memória do
  processo pai), mas um compromisso do processo LUNA pode importar
  `issue_lease`;
- não há assinatura criptográfica porque não existe autoridade de emissão
  isolada;
- um daemon/assinatura só é necessário se o modelo de ameaça incluir
  compromisso do processo LUNA ou execução de código arbitrário na mesma
  memória.

A fronteira é efetiva contra: pedidos sem lease, leases expiradas/revogadas,
task/tool/workspace/args errados, replay e concorrência de `max_uses`.
Não é efetiva contra código arbitrário já em execução no processo.

## 5. Testes adversariais

`tests/test_execution_lease.py` (13):

- execução local sem lease;
- expirada/revogada;
- task/tool/workspace/args errados;
- escalada de rede;
- replay `max_uses=1`;
- lease forjada;
- media sem lease;
- consumo concorrente: 12 threads, 1 sucesso;
- MCP sem lease;
- MCP com lease consumida/replay;
- binding task/tool no consumo;
- fallback de teste desativado.

Resultados:

| Execução | Resultado |
|---|---|
| `tests/test_execution_lease.py` | **13 passed** |
| MCP/lease/runtime/validation targeted | **51 passed** |
| Suite completa | **8283 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 762,14 s |

Log: `/tmp/opencode/m510-full-2.txt`, SHA-256
`e269055fdcb7a38676fdd18cf3688f640406344f5971a7ace21f32f99d69d0fa`.

## 6. Critérios

| Critério | Estado |
|---|---|
| MCP consome lease consistentemente | **VERIFIED** |
| `max_uses` não ultrapassado em concorrência | **VERIFIED** (teste 12 threads) |
| Sem bypass pelo fallback de testes | **VERIFIED** no código revisto; modo explícito |
| Produção deny-by-default | **VERIFIED** |
| Falha de validação não faz spawn | **VERIFIED** |
| Revogação/expiração consistentes | **VERIFIED** no consumo atómico |
| Fronteira process-local documentada | **VERIFIED**; não é fronteira contra processo comprometido |
| Testes negativos/positivos reais | **VERIFIED** |
| Suite relevante e completa | **VERIFIED** |
| Revisão sem enfraquecimento de gates | **VERIFIED** |

**A5 global: PARTIALLY VERIFIED.** Está resolvido no modelo process-local;
permanece aberto se o modelo incluir compromisso do processo LUNA, caso em que
é necessário um daemon de autorização isolado.

## 7. Ficheiros alterados

- `agent/runtime_exec.py`
- `agent/mcp/client.py`
- `agent/runtime.py`
- `agent/team.py`
- `agent/tools.py`
- `agent/validation.py`
- `agent/documents.py`
- `tests/conftest.py`
- `tests/test_execution_lease.py`
- `docs/security/P1-C-lease-consistency-report.md`
- `.claude/NOTAS.md`

## 8. Git e worktrees

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `2d72f13` |
| Branch | `p1-c/phase1-lease-consistency` |
| Commit de código | `ad4b0c7` |

Não houve push, merge, rebase, cherry-pick, reset ou limpeza de worktrees.
As worktrees anteriores mantêm-se intactas.

## 9. Riscos residuais

- `issue_lease` é uma função Python acessível no processo; um compromisso do
  processo pode emitir leases.
- O fallback de teste é privado, mas continua a ser código no mesmo processo.
- MCP consome antes do spawn; uma falha de spawn queima a utilização.
- O registry não é partilhado entre processos; não há assinatura/daemon.
- A8/P1-B/Fases 2/5/6 continuam abertos.

## 10. Próximo passo

Se o modelo de ameaça incluir compromisso do processo LUNA, preparar/propor
um daemon de autorização com identidade de cliente, protocolo tipado,
revogação, auditoria e falha segura. Caso contrário, avançar para P1-B e
Fases 2/5.
