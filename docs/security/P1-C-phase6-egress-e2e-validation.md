# P1-C Fase 6 — Validação E2E de Jobs, LLM e egress P1-B

**Data:** 2026-11-04
**Estado:** PARTIALLY VERIFIED. Fluxo Job → P1-B → HTTP provado; inferência LLM real BLOCKED; allow_loopback verificado nos casos testados.
**Branch:** `p1-c/phase6-egress-e2e-validation`
**Base:** `914c933388a3c13cabe505a841697052403a22a0`
**Commit de código:** `2e7b6f6cdfd00f3e8ed6eb857746ed938c2e28d5`

## 1. Resultado do E2E

Foi executado um Job real através de:

```text
JobManager
 -> JobSupervisor host
 -> scope systemd/cgroup
 -> RuntimeExecutor
 -> bwrap
 -> relay TCP->Unix
 -> EgressProxy P1-B
 -> LLM simulado local
 -> resposta
 -> Task COMPLETED
```

Resultado observado:

- `TaskState.COMPLETED`;
- resultado `"ok"`;
- pedidos reais em `/v1/chat/completions` no servidor de teste;
- lock do worker removido;
- eventos `job.supervisor_started`, `job.worker_started`;
- scope/cgroup já não ativo no fim;
- nenhum worker/processo órfão.

O endpoint foi um **LLM simulado local**, compatível com o contrato OpenAI usado
pelo cliente. Isto prova transporte, proxy, allowlist, bwrap, cgroup e ciclo de
vida; **não prova inferência de um modelo real**.

## 2. Inferência LLM real

**BLOCKED.** O ambiente tem `qwen3.8:27b-opencode` instalado, mas não estava
carregado. Carregar um modelo local violaria a restrição da missão e o aviso de
GPU partilhada. Não foi feita chamada a um endpoint externo porque não há
autorização/orçamento explícitos nesta missão.

A evidência disponível é de **transporte HTTP e contrato**, não de qualidade ou
disponibilidade de inferência real.

## 3. allow_loopback

Testado:

- `127.0.0.1` na porta autorizada: permitido;
- outra porta em `127.0.0.1`: recusada;
- outro serviço loopback: recusado;
- `localhost` com `allow_loopback`: permitido;
- IP privado `10.0.0.1`: recusado;
- lease com allowlist mutada: recusada;
- lease noutra task: recusada;
- lease revogada: recusada;
- proxy com destino não listado: 403, sem fallback.

Não foi executado um caso IPv6 `::1` real; o proxy e a lease suportam o perfil,
mas fica **não verificado** neste E2E.

## 4. Robustez

- proxy indisponível no arranque: execução recusada, canário não criado;
- destino não listado: proxy recusa;
- P1-B HTTP/CONNECT/framing: testes existentes verdes;
- cancelamento/cgroup: testes da Missão 5.8 verdes;
- lock e scope limpos no E2E;
- relay P1-B ganhou uma espera curta de prontidão para evitar corrida
  relay→comando.

Não foram executados testes de exaustão de conexões/bytes para além dos P1-B
existentes.

## 5. Correções necessárias encontradas

O E2E expôs defeitos reais:

1. `AI_STATE` era herdado via `setdefault` em vez de forçado para o state do
   Job; sob suite completa, o supervisor podia ler o state errado.
2. O worker de Job recebia `LUNA_RUN`, fazendo o `agent.cli` recusar-se como
   agente-filho; foi introduzido `no_run_mark` para workers supervisionados.
3. O repo não era montado no sandbox proxy do worker; foi adicionado como
   readonly mount.
4. O relay podia não estar pronto quando o `curl` arrancava; foi adicionada
   espera de 0,2 s.
5. O reaper podia marcar FAILED depois de o worker já ter começado; agora não
   sobrepõe um `job.worker_started`.

## 6. Testes

| Execução | Resultado |
|---|---|
| E2E Job/P1-B (`test_p1c_job_egress_e2e`) | **1 passed** |
| Egress/allowlist (`test_p1c_egress`) | **8 passed** |
| Suite completa | **8292 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 792,35 s |

Log: `/tmp/opencode/m512-full-5.txt`, SHA-256
`645611b136142bc116cb769f124f635ae0aff6ff24b5df8452f0db2e045988e9`.

As suites anteriores tiveram falhas reais/ambientais no E2E; foram
reproduzidas e corrigidas as causas acima. A suite final passou integralmente.

## 7. Critérios

| Critério | Estado |
|---|---|
| Fluxo completo de Job | **VERIFIED** (com LLM simulado) |
| Resposta HTTP pelo P1-B | **VERIFIED** |
| Inferência LLM real | **BLOCKED** |
| Allowlist loopback | **PARTIALLY VERIFIED** (IPv6 não testado) |
| Acesso não autorizado recusado | **VERIFIED** |
| Falha de proxy sem fallback | **VERIFIED** |
| Cancelamento/cleanup | **VERIFIED** |
| Testes de rede reais | **VERIFIED** |
| Suite completa | **VERIFIED** |
| Revisão sem bypass material no âmbito | **PARTIALLY VERIFIED** |

## 8. Ficheiros alterados

- `agent/jobs.py`
- `agent/job_supervisor.py`
- `agent/runtime_exec.py`
- `agent/mcp/sandbox.py`
- `tests/test_p1c_egress.py`
- `tests/test_p1c_job_egress_e2e.py`
- `docs/security/P1-C-phase6-egress-e2e-validation.md`

## 9. Riscos residuais

- Inferência LLM real não demonstrada.
- IPv6 loopback não testado no E2E.
- TLS é CONNECT opaco; UDP/QUIC/raw fora.
- Relay usa espera fixa de 0,2 s; não é prova de prontidão universal.
- Sem testes de exaustão de conexões/bytes adicionais.
- `allow_loopback` continua uma exceção local explícita.

## 10. Git

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `914c933` |
| HEAD | `2e7b6f6` |

Sem push, merge, rebase, cherry-pick ou alteração das worktrees anteriores.

## 11. Próximo passo

Executar o mesmo E2E contra um endpoint LLM real autorizado, quando existir
orçamento e sem carregar modelos locais desnecessários; testar IPv6 loopback;
e manter UDP/QUIC/raw explicitamente fora de cobertura.
