# P1-B.1b — HTTP/1.1 framing, hop-by-hop e request smuggling (2026-11-01)

## Estado

Implementação concluída para o subconjunto HTTP/1.1 suportado. P1-B global
continua **não fechado**: CONNECT, TLS, respostas e protocolos adicionais
ficam fora desta fase.

- Base: `d384a8ba2cb284b3599a8ab6f7ee3a5e46122e79`.
- Branch: `p1-b1b/http-framing`.
- Worktree: `/home/elromeu/ai-worktrees/p1-b1b-http-framing-20261101`.

## Causa raiz

O caminho anterior fazia:

```python
head, rest = buf.split(b"\r\n\r\n", 1)
...
out = request_line + b"\r\n".join(lines[1:]) + b"\r\n\r\n" + rest
```

Não havia parsing de `Content-Length` nem `Transfer-Encoding`; o corpo e
quaisquer bytes seguintes eram reenviados cegamente. Headers hop-by-hop e
`Connection` atravessavam o proxy. Assim, proxy e destino podiam interpretar
fronteiras de pedido/corpo diferentes.

Reprodução antes da correção: **23 failed, 3 passed** dos 26 testes P1-B.1b
contra a base `d384a8b`; os testes usam proxy Unix real e servidor HTTP real.

## Contrato HTTP final

### Subconjunto suportado

- HTTP/1.1 **absolute-form** apenas; `GET http://host:port/path`.
- Uma única interpretação de pedido por ligação.
- `CONNECT` mantém o comportamento anterior e não usa este parser.
- Origin-form, HTTP/1.0, pipelining e `Expect: 100-continue` são rejeitados.

### Request line e headers

- Exatamente três campos separados por um espaço; versão `HTTP/1.1`.
- Método token ASCII; sem tabs, CR/LF ou controlos.
- Header names token ASCII, case-insensitive; sem obs-fold.
- Headers duplicados são rejeitados, mesmo com valores iguais.
- Valores sem controlos; limites: 8 KiB por linha, 100 headers, 64 KiB
  total de headers, `max_body` (8 MiB por default) e `request_timeout`
  (30 s por default).
- `Host` único, canonicalizado e igual à autoridade do URL (P1-B.1a).
- `Expect` é rejeitado antes de ler o corpo.

### Framing

- `Content-Length`: no máximo um header, apenas dígitos (OWS externo
  permitido), <= `max_body`.
- `Transfer-Encoding`: no máximo um header e apenas `chunked`; outras
  codificações, duplicados e `Transfer-Encoding` + `Content-Length` são
  rejeitados.
- Corpo com `Content-Length`: lidos exatamente os bytes anunciados; EOF
  antes, corpo excedente ou bytes depois do corpo => 403 sem abrir destino.
- Chunked: parser estrito de tamanho hexadecimal, dados e CRLF; extensões de
  chunk e trailers **não são suportados** e são rejeitados.
- Chunked é desfeito e reenviado como `Content-Length: len(body)`; o corpo
  encaminhado é exatamente o corpo validado.
- Sem `Content-Length`/`Transfer-Encoding`, qualquer byte após headers é
  rejeitado.
- O proxy adiciona `Connection: close`; não aceita um segundo pedido na
  mesma ligação e fecha depois da resposta.

### Hop-by-hop

São removidos antes do encaminhamento:

`Connection`, `Proxy-Connection`, `Keep-Alive`, `TE`, `Trailer`,
`Transfer-Encoding`, `Upgrade` e todos os headers nomeados pelo cliente em
`Connection`. `Connection: close` é substituído por `Connection: close`
canónico. Nomes protegidos (`Host`, `Content-Length`, `Transfer-Encoding`,
`Connection`) em `Connection` são rejeitados. `TE: trailers` é removido;
trailers reais de chunked são rejeitados.

## Ficheiros e funções

- `agent/mcp/egress.py`
  - `_read_head`, `_parse_headers`, `_parse_content_length`, `_read_exact`,
    `_read_line`, `_read_chunked`, `_parse_body`, `_connection_tokens`;
  - `EgressProxy._handle` e `_relay_response`;
  - novos limites `max_body`, `max_header`, `max_headers`,
    `max_header_line`, `request_timeout`.
- `tests/test_p1b1b_http_framing.py` — 26 testes novos.
- `tests/test_p1b1a_host_authority.py` — correção do helper de teste que
  acrescentava um CRLF extra (que a P1-B.1a tolerava por acidente).
- `docs/consolidation/P1-B1b-http-framing.md`.
- `.claude/NOTAS.md`.

## Resultados

- `tests/test_p1b1b_http_framing.py`: 26 passed.
- `tests/test_p1b1a_host_authority.py`: 14 passed.
- `tests/test_p1ab_sandbox.py`: 35 passed.
- `test_p0b1_mcp_network.py` + `test_p0b_isolation.py`: 43 passed.
- Total relevante: 118 passed.
- `full-1`: 8203 passed, 31 skipped, 3473 subtests, exit 0, 713,58 s.
- `full-2`: 8203 passed, 31 skipped, 3473 subtests, exit 0, 683,26 s.
- O teste live Ollama passou em ambas; não se assume que esteja
  definitivamente resolvido (histórico de flakiness).

## Riscos residuais

- **Respostas não são parseadas**: o proxy reencaminha a resposta do upstream
  até ao fecho; framing de resposta e response smuggling não são garantidos.
- CONNECT, TLS, túneis e protocolos de upgrade não são abrangidos.
- Extensões de chunk, trailers válidos e `Transfer-Encoding` não-chunked são
  rejeitados por desenho (subconjunto estrito), não normalizados.
- `TE`/`Trailer`/`Connection` são removidos; clientes que dependam de
  `Connection` para opções próprias perdem-nas.
- Um único pedido por ligação: clientes que façam pipelining perdem a ligação.
- `Expect: 100-continue` é rejeitado.
- O parser é artesanal, mas pequeno e coberto por testes; não foi introduzida
  dependência HTTP externa.
- Corpo máximo é aplicado em memória; não há streaming de corpos grandes.
- A allowlist/DNS/`_ip_ok` e CONNECT não foram alterados; a autoridade Host
  da P1-B.1a mantém-se.

## Limitações de teste

- IPv6/IDNA já eram exercitados na P1-B.1a com stub de DNS; esta fase não
  altera esse caminho.
- Não foram usados destinos externos reais.
- Timeouts são testados com valores pequenos, não com 30 s.
