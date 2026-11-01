# P1-A / P1-B — threat model: filesystem confinement + egress control (MCP)

## Estado

Documento de desenho anterior à implementação. Base: `5a24639939907d70037840ad62e6d15c737bc8aa`
(P0-B.1). Branch: `p1-ab/filesystem-egress-20261030`.

## Arquitetura atual (P0-B.1)

- Cada servidor MCP arranca com `unshare --user --map-root-user --mount --pid
  --fork --kill-child [--net] -- <wrapper> <server>`.
- `--net`: netns sem rotas; `lo` em baixo.
- Wrapper monta tmpfs sobre `/run` e sockets conhecidos de `/tmp`, depois
  `setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all`.
- Opt-in de rede por servidor no overlay; `network=false` por omissão.
- `unshare --mount` **não** constrói uma root mínima: o servidor continua a
  ver o filesystem do host (excepto os caminhos mascarados).
- `network=true` usa o netns do host (sem proxy/allowlist): egress total.
- `_probe_rede_negada()` verifica `/proc/net/route` vazio e `/proc/net/dev`
  só com `lo`.

## Fronteiras de confiança

| Entidade | Confiança | Nota |
|---|---|---|
| Operador / overlay `ai/mcp/registry.json` | trusted | define command, network, mounts, egress |
| Código do servidor MCP | untrusted após arranque | pode ser comprometido |
| Ferramentas MCP que invoca | untrusted | argumentos controlados pelo modelo |
| Processo pai LUNA | trusted | não deve ser alcançável |
| Host (home, sockets, rede) | não autorizado por omissão | negar |

## Superfícies de fuga atuais

1. **Filesystem:** root do host inteiro visível; leitura de `~/.ssh`,
   `~/.aws`, `~/.codex`, tokens, histórico, código de outros projetos.
2. **Sockets de ficheiro:** `/run/user/$UID/*` (systemd/D-Bus) e sockets
   arbitrários em `/tmp`; `mount` mask cobre só caminhos conhecidos.
3. **Sockets abstractos:** o netns isola-os; só são expostos com
   `network=true` (host net).
4. **Rede:** `network=true` = host net, sem allowlist; DNS direto, IP
   literal, IPv6, UDP/QUIC, metadata endpoints, proxies arbitrários.
5. **Capabilities:** P0-B.1 já larga todas as caps antes do exec; o mount mask
   não é removível.
6. **Subprocessos:** herdam netns/mount ns; não podem receber mais do que o
   servidor, mas herdam o filesystem visível.

## Controlos propostos

### P1-A — root mínima com bwrap

- Substituir `unshare` por `bwrap` para o sandbox MCP.
- Root vazia; montar apenas:
  - runtime read-only: `/usr`, `/bin`, `/lib`, `/lib64`, `/sbin` (se
    existirem), `/usr/local` (se necessário), `/etc/ssl`,
    `/etc/ca-certificates`, `/etc/hosts`, `/etc/nsswitch.conf`,
    `/etc/passwd`, `/etc/group`, `/etc/ld.so.cache`, `/etc/localtime`.
  - `/proc` próprio; `/dev` mínimo; `/tmp` e `/run` tmpfs privados.
  - `/home/luna` privado (HOME); sem `/home` do host.
  - workspace explícito em `/workspace` (ro/rw conforme `workspace_mode`).
  - mounts explícitos `{source,dest,mode}` do overlay.
  - comando/argumentos absolutos que sejam ficheiros: bind read-only no
    caminho original, para compatibilidade com scripts Python e binários
    privados; nunca bind de diretórios do host por inferência.
- `--unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-net
  --die-with-parent --new-session`.
- Sem caps; `setpriv` não é necessário no bwrap (cap-drop nativo), mas o
  wrapper continua a não recuperar capabilities.
- Falha de qualquer mount/root/runtime => recusa antes do servidor.

### P1-B — egress proxy com allowlist

- `network=false`: `--unshare-net`; sem proxy; sem rotas.
- `network=true`: `--unshare-net` + relay TCP loopback dentro do netns e
  proxy HTTP/CONNECT no host via **Unix socket** montado no sandbox.
  - O servidor recebe `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY` a apontar para
    127.0.0.1:18080; `NO_PROXY=""`.
  - O relay só encaminha bytes para o Unix socket; o proxy no host aplica a
    allowlist e resolve/valida os IPs.
  - Não há rota direta para o host/Internet dentro do netns.
- Allowlist por servidor: `egress: {"hosts": [...], "ports": [...]}`.
  - FQDNs exatos ou `*.sufixo`; sem IP literal na allowlist.
  - Portas inteiras 1..65535.
  - `network=true` sem allowlist => `config_error` (recusa).
  - `network=false` com `egress` => configuração ambígua (recusa).
- Proxy:
  - HTTP absolute-form e CONNECT; apenas HTTP/HTTPS.
  - Resolve com `getaddrinfo`, valida **todos** os IPs; rejeita private,
    loopback, link-local, multicast, unspecified, reserved e metadata
    (`169.254.169.254`).
  - Conecta ao IP validado (sem segunda resolução); DNS rebinding não
    muda o destino depois da validação.
  - Redirects são pedidos novos: o cliente passa outra vez pelo proxy; o
    proxy não os segue.
  - Sem credenciais de proxy; Unix socket 0600, diretório 0700.
  - Log: `mcp.egress_allowed/denied` com servidor, host, porta, motivo;
    nunca headers, tokens ou corpos.
- Fail-closed: sem proxy/allowlist/relay/mount => o servidor não arranca;
  não há fallback para host net.

## Invariantes

1. Servidor MCP não vê `/home` do host, credential stores, `/run` do host
   nem sockets de controlo.
2. Workspace só nos caminhos explicitamente configurados; `mounts` inválidos
   recusam.
3. Subprocessos herdam root/mount/net ns e não recuperam capabilities.
4. `network=false` não tem egress IPv4/IPv6/UDP/DNS.
5. `network=true` só chega a hosts/portas da allowlist, via proxy; IP
   privado/loopback/link-local/metadata é recusado.
6. Uma falha de mount/proxy/relay/namespace é recusa, nunca host.
7. O ledger regista a política efetiva e as recusas sem segredos.
8. Config inválida/ambígua é recusada antes do spawn.

## Critérios de aceitação

- Root mount table real inspecionável e testes de leitura/escrita.
- Canários de `.ssh/.aws/.gnupg`, sockets Docker/systemd e `/etc/shadow`
  inacessíveis.
- `network=false`: IPv4/IPv6/DNS/UDP falham no namespace real.
- `network=true`: domínio/porta autorizados passam; não autorizados, IP
  direto, private/loopback/metadata, UDP/QUIC e portas erradas falham.
- Subprocesso herda as restrições.
- Falha de proxy/mount => servidor não arranca.
- Teste combinado: canário fora do workspace + exfiltração para destino não
  autorizado falham; destino autorizado vê apenas dados autorizados.
- Compatibilidade com o `echo` MCP real.
- Sem regressões P0-B/P0-B.1.

## Limitações do host

- bwrap 0.13.1, unshare/setpriv 2.42.4, Python 3.14.8; userns/mount/net
  disponíveis (verificado).
- Sem root no host: não se cria veth/firewall global; o proxy Unix+relay é a
  alternativa verificável.
- Sem seccomp/cgroups nesta fase (P1-C).
- Servidores que precisem de venv/interpretadores em `/home` exigem mounts
  explícitos; não se expõe `/home` por conveniência.

## P1-C / P1-D

- P1-C: seccomp, cgroups/limites agregados, quotas de workspace.
- P1-D: lifecycle/revogação dinâmica de servidores e políticas sem restart.
