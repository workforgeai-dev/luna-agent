# P1-B.1a — Host header e integridade da autoridade HTTP (2026-11-01)

## Estado

Correção implementada e testada; P1-B global **não** está fechado. Esta fase
trata apenas da autoridade HTTP em pedidos absolute-form.

- Base: `d2ef4265396397c7945a5d5d3a56a9402dfe3d8f`.
- Branch: `p1-b1a/host-authority`.
- Worktree: `/home/elromeu/ai-worktrees/p1-b1a-host-authority-20261101`.

## Vulnerabilidade

O proxy validava a allowlist e resolvia DNS a partir de `urlsplit(target).hostname`,
mas reenviava ao servidor de destino os headers originais, incluindo o `Host`
do cliente. Um pedido:

```http
GET http://localhost:PORT/ HTTP/1.1
Host: internal.invalid
```

passava a validação do URL permitido e chegava ao servidor com
`Host: internal.invalid`, permitindo seleccionar outro virtual host/reverse
proxy. A autoridade validada e a autoridade encaminhada eram independentes.

Reprodução antes da correção: 11 dos 14 testes P1-B.1a falhavam; o servidor
local recebia o pedido com o Host divergente. A suite antiga também usava
`Host: localhost` sem a porta não-default, o que era uma autoridade diferente
do URL; o teste foi corrigido para `Host: localhost:PORT`.

## Contrato final

**Opção B — reescrever Host após validação, rejeitando ambiguidades.**

- Pedidos HTTP suportados: **absolute-form** (`GET http://host:port/path`).
- Origin-form (`GET /path`) e outros formatos não são suportados; falham com
  403, como antes.
- CONNECT permanece funcionalmente inalterado.
- O URL é a única fonte de autorização. O `Host` do cliente nunca é usado
  para escolher destino.
- `Host` é obrigatório e único. Ausente, duplicado, com listas, portas
  inválidas, IPv6 sem brackets, espaços, controlos ou nome inválido => 403.
- Host e URL são canonicalizados antes da comparação:
  - minúsculas;
  - um trailing dot removido; múltiplos pontos finais rejeitados;
  - IDNA convertido para ASCII (`bücher.test` ↔ `xn--bcher-kva.test`);
  - IPv4/IPv6 normalizados por `ipaddress` (`::1` ↔ representação expandida);
  - porta efectiva: default do esquema quando omitida.
- Portas explícitas e implícitas são comparadas pela porta efectiva. Um
  `Host` sem a porta de um URL não-default é rejeitado.
- Userinfo (`user:pass@`) e fragmento no URL são rejeitados.
- Após validação, o `Host` encaminhado é sempre reescrito para a autoridade
  canónica (`host` ou `[IPv6]`, com porta apenas se não-default).
- A allowlist e a resolução DNS usam o host canónico validado; não há
  permissões novas.

`CONNECT` continua a validar host/porta do request-target e não foi alterado.
Problemas adicionais de CONNECT, hop-by-hop, request smuggling ou TLS ficam
para P1-B.1b.

## Ficheiros e funções

- `agent/mcp/egress.py`
  - `_canonical_host`, `_parse_host_header`, `_authority`, `_parse_headers`;
  - ramo HTTP absolute-form de `EgressProxy._handle`.
- `tests/test_p1b1a_host_authority.py` — 14 testes novos.
- `tests/test_p1ab_sandbox.py` — correção de um pedido de teste que usava
  `Host` sem a porta não-default (comportamento anteriormente aceite de forma
  insegura).
- `docs/consolidation/P1-B1a-host-authority.md`.

## Limitações

- Testes IPv6 e IDNA usam stub de `_resolve` para chegar ao servidor local;
  a canonicalização URL↔Host é real, mas o caminho DNS real para esses nomes
  não é exercitado. `_ip_ok` existente recusa `::1` mesmo com
  `allow_private=True`; não foi alterado nesta fase.
- `parse_egress` continua a normalizar allowlist sem IDNA; uma entrada Unicode
  na allowlist pode originar falso bloqueio, nunca bypass.
- Headers hop-by-hop/`Connection`, smuggling de pedidos, redirects e TLS não
  foram alterados.
- HTTP/1.0 sem `Host` é rejeitado (fail-closed).
- A autoridade não resolve credenciais, certificados ou revogação.


## Validação

- `tests/test_p1b1a_host_authority.py`: 14 passed.
- `tests/test_p1ab_sandbox.py`: 35 passed; `test_p0b1_mcp_network.py` e
  `test_p0b_isolation.py`: 43 passed; total relevante: 92 passed.
- `full-1`: 8176 passed, 1 failed (live Ollama), 31 skipped, 3473 subtests,
  exit 1, 591,21 s.
- `full-2`: 8177 passed, 31 skipped, 3473 subtests, exit 0, 613,42 s.
- A falha de `full-1` foi
  `test_team.py::TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`
  (`messages == []`), reproduzida na base em 1,26 s; não foi excluída.
