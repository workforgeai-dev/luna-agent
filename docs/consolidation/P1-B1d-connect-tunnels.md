# P1-B.1d — CONNECT, túneis TCP e ciclo de vida do egress (2026-11-02)

## Estado

P1-B.1d **VERIFIED** no âmbito CONNECT/túneis; P1-B global **PARTIALLY
VERIFIED** até à revisão integrada e às suites finais.

- Base: `fbecd5d1c6c4b1e45a65ea798d036b360995488e`.
- Branch: `p1-b1d/connect-tunnels`.
- Worktree: `/home/elromeu/ai-worktrees/p1-b1d-connect-tunnels-20261102`.

## Arquitetura encontrada

O CONNECT anterior:

1. aceitava a request-line com `split()`;
2. usava `_split_host_port(target, 443)` e aceitava porta omitida;
3. não canonicalizava o host nem validava headers;
4. aceitava `Content-Length`/`Transfer-Encoding`/`Expect` sem os interpretar;
5. descartava os bytes já lidos depois dos headers;
6. enviava `200` após `_connect`, mas usava `socket.create_connection`;
7. fazia relay bidirecional com dois threads e timeouts por `recv`;
8. não tinha limite de duração, inatividade ou bytes do túnel;
9. `stop()` fechava apenas o listener, não os túneis activos;
10. não expunha o resultado de validação DNS/IP ao `connect` de forma
    explicitamente verificável.

Este contrato era insuficiente para um túnel opaco: havia perda de bytes
iniciais, destinos CONNECT sem porta explícita, validação de Host
inconsistente e ausência de limites de recursos.

## Threat model e invariantes

- A autoridade CONNECT é **host:porta explícitos**; a porta não é inferida.
- O host é canonicalizado (lowercase, IDNA, trailing dot, IPv4/IPv6).
- O `Host`, se presente, tem de coincidir com a autoridade; ausente é aceite.
- Headers duplicados, `Content-Length`, `Transfer-Encoding` e `Expect` são
  rejeitados.
- O DNS é resolvido uma vez; todos os IPs devolvidos são validados; o connect
  usa exatamente um dos `sockaddr` validados, sem nova resolução.
- Se qualquer IP resolvido for proibido, a resolução inteira falha.
- O `200` só é enviado depois de a ligação upstream estar estabelecida.
- Bytes enviados antes do `200` são preservados e encaminhados depois.
- Depois do `200` não há parsing HTTP: o túnel é opaco, incluindo TLS.
- O relay tem limite total (300 s), inatividade (30 s) e bytes (64 MiB), todos
  configuráveis.
- `stop()` fecha os sockets activos e libertas as threads/slots.
- O relay preserva bytes, half-close e backpressure.

## Causas raiz e reprodução

Contra a base `fbecd5d`, os testes finais P1-B.1d deram:

```text
8 failed, 12 passed
```

Falhas relevantes:

- CONNECT IPv6 loopback não era aceite com `allow_private=True`;
- bytes enviados antes do `200` eram perdidos;
- headers Host/CL/TE/Expect ambíguos não eram rejeitados;
- sem timeout de túnel/inatividade;
- `stop()` não cancelava túneis activos;
- sem `_active`, sem limite de bytes e sem garantia de cleanup.

Os testes actuais exercitam proxy Unix real, servidor TCP real, sockets reais,
relay bidirecional, TLS binário opaco, DNS sintético e limites pequenos.

## Contrato CONNECT

- `CONNECT host:port HTTP/1.1` (ou HTTP/1.0) com autoridade explícita.
- Porta `1..65535`; zero, fora do intervalo, omissa ou não autorizada: 403.
- IPv6 exige brackets: `[::1]:443`; IPv6 sem brackets é rejeitado.
- Userinfo, espaços, controlos, autoridades malformadas: 403.
- Host header ausente é aceite; se presente, tem de coincidir com a
  autoridade canónica; duplicado/divergente/malformado: 403.
- `Content-Length`, `Transfer-Encoding` e `Expect`: 403.
- Bytes após os headers são dados iniciais do túnel, não HTTP; são preservados.
- `200 Connection Established` só após `_connect` confirmado; falhas antes
  devolvem 403 e nunca 200.
- Depois do 200, apenas relay opaco; nenhum parser HTTP ou TLS.

## Alterações

- `agent/mcp/egress.py`
  - `_parse_connect_authority`;
  - ramo CONNECT estrito em `_handle`;
  - `_connect` usa `socket.socket(...).connect(sa)` com o `sockaddr`
    previamente validado, sem nova resolução;
  - `_ip_ok` permite loopback IPv6 apenas com `allow_private=True` (testes),
    mantendo a política de produção inalterada;
  - `_relay_tunnel` com `selectors`, half-close, backpressure, idle/total/byte
    limits e cancelamento;
  - `stop()` fecha sockets activos; `_active`/`_track`/`_untrack`;
  - `_relay_response` também regista o upstream activo.
- `tests/test_p1b1d_connect_tunnels.py` — 20 testes novos.
- `docs/consolidation/P1-B1d-connect-tunnels.md`.
- `docs/consolidation/P1-B1d-evidence.json`.
- `docs/consolidation/P1-B-final-security-review.md`.
- `.claude/NOTAS.md`.

## Testes

- P1-B.1d: 20 passed.
- P1-B.1c: 19 passed.
- P1-B.1b: 26 passed.
- P1-B.1a: 14 passed.
- P1-A/P1-B sandbox: 35 passed.
- P0-B.1/P0-B: 43 passed.
- Total relevante: 157 passed.

### Suites completas

- `full-1`: **8239 passed, 3 failed**, 31 skipped, 3473 subtests, exit 1,
  902,60 s.
- `full-2`: **8240 passed, 2 failed**, 31 skipped, 3473 subtests, exit 1,
  924,37 s.

Falhas:

1. `test_team.py::TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`
   em `full-1`; passou em `full-2` e isolado. Flaky live Ollama; base
   `fbecd5d` passa isolado (16,66 s).
2. `test_sqli_qa.py::Ronda4Revisao3::test_custo_por_profundidade`.
3. `test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares`
   (`4,22 s > 4 s` em `full-2`).

Os dois SQLi falham também na base `fbecd5d` isoladamente (`4,25 s > 4 s`),
logo são falhas temporais/ambientais pré-existentes. Nenhuma foi excluída.

## Riscos residuais

- `allow_private=True` é apenas um caminho de teste; produção usa false.
- O limite de bytes impede buffers acima do teto, mas o relay é em memória,
  não streaming para disco.
- CONNECT só suporta o subconjunto host:porta; não há proxy authentication.
- `101`/Upgrade não é suportado; não há WebSocket.
- DNS é resolvido uma vez; um resolver comprometido pode devolver um IP
  público permitido, mas não é possível fazer rebinding entre validação e
  connect.
- O túnel é opaco: não há inspeção TLS/conteúdo.
- Limites de conexões continuam a ser o `max_conns` global; não há quotas por
  agente/tarefa.
- `parse_egress` mantém a limitação de rejeitar IPs literais IPv6 na
  configuração; é fail-closed e não é um bypass.
- P1-B global depende da revisão integrada e da evidência final.
