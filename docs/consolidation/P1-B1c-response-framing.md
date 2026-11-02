# P1-B.1c — HTTP response framing e response smuggling (2026-11-01)

## Estado

Implementação e testes concluídos para o subconjunto HTTP de resposta suportado.
P1-B global continua **não fechado**: CONNECT, TLS, túneis e protocolos
adicionais ficam para P1-B.1d.

- Base: `a30a36bf017106288fdaaed1d47de726abe3ef3f`.
- Branch: `p1-b1c/response-framing`.
- Worktree: `/home/elromeu/ai-worktrees/p1-b1c-response-framing-20261101`.

## Auditoria de `_relay_response`

A P1-B.1b introduziu `_relay_response` para substituir o relay bidirecional
depois do primeiro pedido. A função apenas fazia:

```python
while True:
    data = up.recv(65536)
    if not data:
        break
    client.sendall(data)
```

Não interpretava status, headers, `Content-Length`, `Transfer-Encoding`,
HEAD/204/304 nem hop-by-hop. O cliente recebia cegamente eventuais bytes
adicionais, respostas truncadas e headers do upstream. Os testes P1-B.1b
usavam respostas válidas com `Content-Length`, pelo que uma suite verde não
provava framing de resposta.

## Causa raiz e reprodução

O proxy tratava a resposta como um túnel de bytes, apesar de já validar
estritamente o pedido. Uma resposta podia ter:

- corpo menor/maior do que o anunciado;
- `Content-Length` e `Transfer-Encoding` simultâneos;
- chunks inválidos, extensões ou trailers;
- bytes excedentes ou uma segunda resposta concatenada;
- headers hop-by-hop;
- `HEAD`/204/304 com corpo acidental;
- status/resposta sem framing.

Reprodução antes da correção: **15 failed, 4 passed** dos 19 testes
P1-B.1c contra a base `a30a36b`; os testes usam proxy Unix real, upstream TCP
real e cliente que lê os bytes efetivamente recebidos.

## Contrato final

- Uma resposta canónica por ligação; o proxy envia `Connection: close`.
- Status-line `HTTP/1.0` ou `HTTP/1.1`, código de 3 dígitos 100–599; reason
  phrase validada.
- Headers validados com os mesmos limites do pedido: 8 KiB/linha, 100
  headers, 64 KiB total; sem obs-fold/controlos/nomes inválidos.
- Headers duplicados são rejeitados, exceto **`Set-Cookie`**, que pode
  aparecer múltiplas vezes e é encaminhado tal como recebido.
- `1xx`, incluindo 100 e 103, e `101 Switching Protocols`: rejeitados com
  502; não há túnel nem promoção de protocolo.
- `HEAD`, `204` e `304`: sem corpo; framing headers de corpo são removidos;
  quaisquer bytes de corpo recebidos no buffer são rejeitados.
- Respostas normais exigem **um** `Content-Length` válido ou **um**
  `Transfer-Encoding: chunked`. Sem framing não há suporte: 502.
- `Content-Length` duplicado, inválido, overflow ou acima de `max_body`:
  502.
- `Transfer-Encoding` duplicado, adicional ou combinado com
  `Content-Length`: 502.
- Chunked é desfeito e reenviado com `Content-Length: len(body)`; chunks
  inválidos/incompletos, extensões e trailers: 502.
- Corpo lido exatamente; corpo incompleto, timeout, EOF prematuro ou bytes
  excedentes: 502. O proxy faz buffer antes de enviar, pelo que não apresenta
  uma resposta parcial como completa.
- Hop-by-hop removidos: `Connection`, `Proxy-Connection`, `Keep-Alive`, `TE`,
  `Trailer`, `Transfer-Encoding`, `Upgrade` e headers nomeados em
  `Connection`; nomes protegidos em `Connection` são rejeitados.
- Limites: `max_body` 8 MiB por default, `response_timeout` 30 s por default.
- Se o cliente desaparecer durante o envio, não é escrito um 502 sobre bytes
  parciais; a ligação é simplesmente fechada.

## Ficheiros e funções

- `agent/mcp/egress.py`
  - `_read_response_head`
  - `_read_response_body`
  - `_response_out`
  - `EgressProxy._relay_response`
  - `_parse_headers(..., require_host=..., allow_duplicates=...)`
- `tests/test_p1b1c_response_framing.py` — 19 testes novos.
- `docs/consolidation/P1-B1c-response-framing.md`
- `docs/consolidation/P1-B1c-evidence.json`
- `.claude/NOTAS.md`

## Testes

- `tests/test_p1b1c_response_framing.py`: 19 passed.
- `tests/test_p1b1b_http_framing.py`: 26 passed.
- `tests/test_p1b1a_host_authority.py`: 14 passed.
- `tests/test_p1ab_sandbox.py`: 35 passed.
- `test_p0b1_mcp_network.py` + `test_p0b_isolation.py`: 43 passed.
- Total relevante: 137 passed.

### Suites completas

- `full-1`: **8222 passed**, 31 skipped, 3473 subtests, exit 0, 687,19 s.
- `full-2`: **8218 passed, 4 failed**, 31 skipped, 3473 subtests, exit 1,
  805,22 s.

Falhas de `full-2`:

1. `test_team.py::TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`
   (`messages == []`), live Ollama; reproduzida na base `a30a36b` em 1,99 s.
2. `test_redteam_catalog.py::TestRecursionAndExhaustion::test_fork_ceiling`:
   passou isoladamente; falha sob carga.
3. `test_sqli_qa.py::Ronda4Revisao3::test_custo_por_profundidade`.
4. `test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares`
   (2,27 s > limite 2 s).

Os dois SQLi falham também na base `a30a36b` isoladamente; são falhas
temporais/ambientais pré-existentes. Nenhuma falha foi excluída.

## Riscos residuais

- `Set-Cookie` é a única exceção a duplicados; outros headers multi-valor
  comuns (`Cache-Control`, `Warning`, etc.) são rejeitados.
- `1xx`/`101` são rejeitados, não reencaminhados.
- Respostas delimitadas por fecho (sem CL/TE) são rejeitadas.
- Extensões de chunk e trailers são rejeitadas.
- Respostas são bufferizadas até `max_body`; não há streaming.
- CONNECT, TLS, túneis e upgrade não são abrangidos.
- O parser de resposta não autentica o upstream; apenas garante framing e
  limites.
- Headers de resposta duplicados que não `Set-Cookie` podem reduzir
  compatibilidade, por desenho fail-closed.
- O contrato de pedidos P1-B.1b e a autoridade Host P1-B.1a mantêm-se.

## Classificação

- Framing de resposta e resistência a response smuggling no subconjunto
  suportado: **VERIFIED**.
- P1-B global: **PARTIALLY VERIFIED**; CONNECT/TLS/túneis e protocolos
  adicionais ficam pendentes.
- Compatibilidade alargada, streaming e headers multi-valor: **NOT VERIFIED**
  / fora do âmbito.
