# P1-C Fase 6 — Hardening: relay readiness, IPv6 e robustez egress

**Data:** 2026-11-04
**Estado:** PARTIALLY VERIFIED. Readiness determinística, IPv6 e falhas fechadas provados; inferência LLM real BLOCKED.
**Branch:** `p1-c/phase6-egress-hardening`
**Base:** `bb526ec45962a9eab84279c484be946924171615`
**Commit de código:** `620021a40502be5c815d20c48c5af1a9e519d105`

## 1. Causa raiz da corrida

O relay P1-B era lançado em background e o wrapper fazia `sleep 0.2` antes
de executar o worker. Sob carga, o `bind`/`listen` podia não estar pronto em
200 ms; o worker arrancava, tentava ligar-se ao relay e falhava com `curl exit 7`.
A espera era temporal, não observável.

## 2. Solução de readiness

`agent/mcp/sandbox.py`:

- o relay escreve `/run/luna-egress-relay.ready` **depois** de `bind` +
  `listen`;
- o wrapper espera pelo ficheiro, com limite de 100 ticks (5 s);
- timeout, falha de bind, relay que não arranca ou encerramento prematuro
  resultam em `exit 72`, sem executar o worker;
- o `/run` é tmpfs próprio do sandbox; não há marcador stale do host;
- não há polling ilimitado, busy loop nem fallback para rede direta.

O marcador prova que o socket TCP do relay está em `listen`; uma morte
posterior continua a resultar em falha de ligação do worker, nunca em rede
direta.

## 3. Matriz IPv4/IPv6

| Caso | Resultado |
|---|---|
| `127.0.0.1` porta autorizada | permitido |
| `127.0.0.1` outra porta | recusado |
| `localhost` com allow_loopback | permitido |
| `10.0.0.1` privado | recusado |
| `::1` porta autorizada | **permitido e testado** |
| `::1` outra porta | recusado |
| IPv4-mapped `::ffff:10.0.0.1` | recusado |
| IPv6 inválido/ambíguo | recusado |
| lease allowlist/task/revogação diferentes | recusado |

Os testes IPv6 usaram um servidor AF_INET6 real em `::1`; não são simulação
de parsing. A ligação do proxy é ao endereço resolvido/validado e o relay
continua a ser o único caminho.

## 4. Robustez

Testado no percurso real:

- atraso de arranque do relay (0,4 s) → worker espera e sucesso;
- relay que falha no arranque → recusa, sem worker;
- relay que morre depois de readiness → ligação falha, sem fallback;
- timeout do executor → processo terminado, sem estado de sucesso;
- proxy indisponível no arranque → recusa, canário não criado;
- cancelamento/cgroup e lock/scope cleanup continuam cobertos pela Missão 5.8.

Limites de conexões/bytes/timeout continuam nos testes P1-B existentes; não
foram alterados nem enfraquecidos.

## 5. Inferência LLM real

**BLOCKED.** O modelo local existe mas não foi carregado, por restrição de GPU.
Não foi usado endpoint externo sem autorização. O E2E de Job da Missão 5.12
continua a provar apenas transporte/servidor compatível com a API, não
inferência real.

## 6. Testes

| Execução | Resultado |
|---|---|
| `tests/test_relay_readiness.py` | **5 passed** |
| `tests/test_p1c_egress.py` | **11 passed** |
| E2E Job/P1-B | **1 passed** |
| cgroup supervision | **4 passed** |
| Suite completa | **8300 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 777,03 s |

Log: `/tmp/opencode/m513-full-1.txt`, SHA-256
`89449400f0d8837b43a2db548a96075411e9301943841185d798710b69b9c718`.

## 7. Critérios

| Critério | Estado |
|---|---|
| Readiness explícita substitui espera fixa | **VERIFIED** |
| Testes de regressão da corrida | **VERIFIED** |
| IPv4/IPv6 cobertos ou limitação explícita | **VERIFIED** (IPv6 real) |
| Limites/cleanup testados | **PARTIALLY VERIFIED** (limites P1-B; sem exaustão nova) |
| Falha de readiness falha fechada | **VERIFIED** |
| Sem fallback direto | **VERIFIED** |
| Suite relevante/completa | **VERIFIED** |
| Inferência LLM real | **BLOCKED** |
| Revisão adversarial do âmbito | **PARTIALLY VERIFIED** |

## 8. Riscos residuais

- Marker de readiness prova `listen`, não um handshake através do relay; a
  primeira ligação pode falhar e é reportada, sem fallback.
- TLS continua CONNECT opaco; UDP/QUIC/raw fora.
- Limites de conexões/bytes são os do P1-B; não foi feita nova exaustão.
- Inferência LLM real não demonstrada.
- O relay usa um timeout fixo interno de 5 s (não escolhido pelo agente).
- Fase 2/5 (Landlock/seccomp) permanece aberta.

## 9. Git

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `bb526ec` |
| Código | `620021a` |
| HEAD docs | `12bf30d` |

Sem push, merge, rebase, cherry-pick ou alteração das worktrees anteriores.

## 10. Próximo passo

Executar o E2E contra um LLM real autorizado sem carregar modelos locais
desnecessários; decidir formalmente o âmbito UDP/QUIC/raw; avançar para
Fase 2/5 (Landlock/seccomp) antes de qualquer integração.
