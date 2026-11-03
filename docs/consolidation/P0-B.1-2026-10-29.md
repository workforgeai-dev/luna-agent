# P0-B.1 — rede MCP por servidor e prova ponta a ponta do modo equipa (2026-10-29)

## Estado

Implementação e testes concluídos; a suite completa foi executada duas vezes
(`full-final-4` e `full-final-5`) com apenas falhas temporais/live que passam
isoladas. A revisão independente encontrou um bypass de sockets do host, que
foi fechado com mount namespace. Evidência em `P0-B.1-evidence.json`.

- Base: `8b7ed240cae1642566919c4ee2cce35e34b1a0f6` (fecho P0-B).
- Branch: `p0-b1/mcp-network-isolation`.
- Worktree: `/home/elromeu/ai-worktrees/p0-b1-mcp-network-20261029`.
- Não integra `main`, não faz push/merge/rebase/cherry-pick.

## Causa-raiz / lacuna P0-B

O `StdioClient` MCP usava `unshare --user --pid` sem `--net`: um servidor MCP
via a rede do host. `network` não existia no `McpServerSpec`, o overlay não o
podia autorizar e o ledger não registava a política. O modo equipa já usava
`tools.network_para_passo`, mas não havia teste de integração que provasse a
decisão até ao `spec.run` real.

## Política de rede MCP

1. **Default negado.** Todo o servidor MCP corre em `unshare --mount --net`;
   o netns tem apenas `lo` em baixo e `/proc/net/route` vazio. O mount
   namespace monta tmpfs sobre `/run` e sobre os diretórios de socket
   conhecidos de `/tmp` (X11/ICE/XIM/font), para que sockets do host como
   `/run/user/$UID/systemd/private` não permitam lançar uma unit fora do
   netns. `/tmp` inteiro **não** é mascarado (fixtures/scratch continuam
   legíveis).
2. **Opt-in explícito e por servidor.** `McpServerSpec.network` é `False` por
   omissão e só o overlay do operador (`ai/mcp/registry.json`) o pode pôr
   `true`. Configs descobertas (OpenCode/Claude) não o definem.
3. **Config inválida/ambígua recusa.** `network`, `enabled`, `path_confined`,
   `env_names` e `tool_overrides` são validados estritamente; um valor não
   booleano (ex.: `"true"`, `1`, `"yes"`) ou de tipo errado põe
   `config_error` e o servidor não arranca.
4. **Sem fallback.** Se `unshare` faltar, a sonda de netns falhar ou o
   servidor morrer no arranque, `McpManager`/`StdioClient` levantam
   `McpProcessDied`/`McpError`; não há spawn no host. `AI_MCP_ISOLATE=0` é
   recusado pelo manager de produção.
5. **Autorização isolada.** `network=true` num servidor não altera o
   `network` dos restantes; cada `_client` lê o seu `McpServerSpec`.
6. **Não alargável por dados.** O valor não vem de argumentos de tools,
   respostas MCP, memória ou conteúdo; `McpServerSpec.network` é metadata do
   registry protegido.
7. **Proveniência.** O ledger regista `mcp.policy`
   (`network`, `isolation`, `isolate`), `mcp.started`/`mcp.initialized`
   (com os mesmos campos), `mcp.start_failed` e `mcp.policy_refused`.
8. **Sonda real.** Antes de arrancar um servidor com rede negada,
   `_probe_rede_negada()` executa o mesmo `unshare --net` e verifica no kernel
   `/proc/net/route` vazio e `/proc/net/dev` só com `lo`; imprime um sentinela
   que o pai exige. Um `unshare` falso (`/bin/true`) não passa.
9. **Reinício/recuperação.** `_drop` remove o cliente; o próximo `_client`
   reavalia a mesma política. Um cliente **vivo** em cache não reavalia o
   overlay enquanto não for dropped/reiniciado — a direcção perigosa (conceder
   rede a um cliente já vivo) não existe; para revogar, é preciso reiniciar o
   processo/manager.
10. **Subprocessos.** O netns/mount ns é herdado; o teste `child` do servidor
    MCP prova que um subprocesso também não alcança a rede quando negada, e o
    teste `unix` prova que o socket do `systemd --user` fica inalcançável.
11. **Coerência de perfil.** `network=true` com `risk_profile=TRUSTED_LOCAL`
    é configuração inválida (recusa); um servidor com rede deve declarar um
    perfil compatível.

## Alterações por ficheiro

- `agent/mcp/registry.py`: `McpServerSpec.network` (default `False`),
  `config_error`, validação estrita de tipos, `public()` com `network` e
  `config_error`.
- `agent/mcp/client.py`: `network` no `StdioClient`; `_UNSHARE` com
  `--mount`; `--net` por omissão; `_probe_rede_negada`; wrapper que mascara
  `/run` e sockets conhecidos de `/tmp` e larga **todas as capabilities**
  (`setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all`) antes
  do `exec`; `self.isolation`; sem fallback.
- `agent/mcp/manager.py`: política antes do spawn; recusa de
  `isolate=False` e de `config_error`; `network`/`isolation` no ledger;
  `health` coerente.
- `agent/config.py`: `AI_MCP_ISOLATE=0` documentado como recusa, não como
  desligar.
- `agent/mcp_cli.py`: `inspect` mostra rede e erro de configuração.
- `tests/test_p0b1_mcp_network.py`: **18 testes MCP** (default, opt-in,
  per-server, ledger, config inválida, `TRUSTED_LOCAL`, sem isolamento,
  restart, subprocesso, socket systemd, ambiente, sonda real, chamada da
  sonda, health, start_failed).
- `tests/test_team.py`: `TestRedeNoModoEquipa` — passo local sem rede,
  `curl localhost` EXTERNAL com rede, argumento `network=true` ignorado,
  ledger com `[False, True, False]`, servidor local só recebe o passo externo.
- `tests/test_p0b_isolation.py`: expectativa do teste MCP ajustada à sonda
  de netns (mais estrita).

## Evidência

- `python3 -m pytest tests/test_p0b1_mcp_network.py -q` — **15 passed**.
- `python3 -m pytest tests/test_mcp.py -q` — **28 passed**.
- `python3 -m pytest tests/test_team.py::TestRedeNoModoEquipa -q` — **1 passed**.
- `python3 -m pytest tests/test_mcp.py tests/test_p0b1_mcp_network.py
  tests/test_p0b_isolation.py tests/test_team.py::TestRedeNoModoEquipa -q`
  — **69 passed**.
- `full-final-4` (suite completa): **1 failed, 8074 passed, 31 skipped,
  3473 subtests passed in 639.00 s**. A falha foi o teste temporal
  `tests/test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares`
  (4.55 s > limite 4 s), que passa isolado. Não toca em MCP nem no modo equipa.
- `full-final-5` (repetição): **2 failed, 8073 passed, 31 skipped, 3473
  subtests passed in 581.57 s**. Falhas: o teste temporal
  `tests/test_sqli_qa.py::Ronda4Revisao3::test_custo_por_profundidade`
  (4.03 s > 4 s) e o teste live
  `tests/test_team.py::TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`
  (mensagens vazias). Ambas passam isoladas — o live é flaky e falha também
  na base `8b7ed24`; o sqli é limite temporal sob carga. Nenhuma é funcional
  do P0-B.1.
- `full-final-6` (após mount namespace, antes do cap-drop): **4 failed, 8076
  passed, 31 skipped, 3473 subtests passed in 721.61 s**. Falhas: três testes
  temporais de `test_sqli_qa` e o teste live de equipa; os sqli passam quando
  a carga baixa e o live é flaky/pré-existente. Levou à revisão que encontrou
  o bypass por CAP_SYS_ADMIN e ao cap-drop.
- `full-final-7` (final, após cap-drop e cleanup de initialize): **3 failed,
  8080 passed, 31 skipped, 3473 subtests passed in 619.00 s**. Falhas:
  `test_sqli_qa` Ronda4Revisao3 e Ronda4Revisao6 (limites temporais) e o teste
  live de equipa. Os dois sqli falham também na worktree P0-B `8b7ed24` sem
  qualquer alteração P0-B.1 (5.75 s > 4 s), pelo que são ambientais
  (CPU/llama-server/qemu), não regressões; o live é flaky e falha na base.
  Nenhum teste MCP/equipa falhou.
- Logs/XML: `/tmp/p0b1-evidence/full-final-{4,5,6,7}.{log,xml,rc}`.
- Evidência estruturada: `docs/consolidation/P0-B.1-evidence.json` (hashes,
  HEAD, status e JUnit).

## Revisão independente

Revisão adversarial sem acesso às conclusões do implementador. Achados e
correções:

- **ALTO (fechado):** um servidor MCP com `network=false` alcançava
  `/run/user/$UID/systemd/private` porque só havia netns, e podia
  `umount2("/run")` por manter CAP_SYS_ADMIN no userns. Corrigido com
  `unshare --mount`, tmpfs sobre `/run`/sockets conhecidos de `/tmp` e
  `setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all` antes do
  `exec`. Testes `test_sockets_de_runtime...` e
  `test_servidor_nao_consegue_remover_mask...` falham se o mask/cap-drop
  desaparecer.
- **MÉDIO (fechado):** a sonda podia desaparecer sem teste; adicionado
  `test_start_chama_sonda_antes_do_spawn`. `health()` com `config_error` e
  `isolate=False`, ledger `started`/`initialized`/`start_failed` e restart
  passaram a ter asserções; `initialize()` falhado faz `stop()` e regista
  `mcp.initialize_failed`, sem deixar órfão.
- **MÉDIO (documentado):** a suite final não é determinística sob carga
  (llama-server/qemu): testes temporais de sqli e o teste live de Ollama
  falham intermitentemente; passam isolados e não são P0-B.1. Timeouts não
  foram alterados.
- **BAIXO (fechado):** overlay `servers` malformado (`null`/string) já não
  derruba o registry; `TRUSTED_LOCAL+network=true` é recusado; o passo local
  do E2E passou a assertar `ok`; restart verifica dois `mcp.policy`/`started`.

## Limitações residuais

- O opt-in `network=true` concede a rede do **host inteira** ao servidor; não
  existe allowlist de destinos/proxy por servidor.
- O `unshare --mount` mascara `/run` e diretórios de socket conhecidos de
  `/tmp`, mas **não** confina o filesystem: o servidor MCP vê o filesystem do
  host (o `path_confined` das tools MCP é uma guarda de argumentos, não uma
  mount namespace de dados). Sockets em diretórios não listados sob `/tmp`
  (ex.: `SingletonSocket` de apps) continuam alcançáveis; sockets abstractos
  ficam no netns (`--net`) e foram observados como inalcançáveis, mas sockets
  de ficheiro fora do mask não. Sem seccomp não há uma garantia absoluta de
  "sem rede".
- Sem seccomp/cgroup por servidor; limites de recursos não são impostos ao
  processo MCP.
- `StdioClient(isolate=False)` continua a existir como cliente de baixo nível
  para testes de transporte; o `McpManager` de produção recusa-o.
- O servidor MCP é código configurado pelo operador; a política de rede não
  substitui a revisão do binário/comando.
- **Migração:** servidores `EXTERNAL_CAPABLE` já configurados mas com
  `network` omitido passam a ter rede negada até o operador acrescentar
  `"network": true` (e um `risk_profile` compatível; `TRUSTED_LOCAL` +
  `network=true` é recusado). Hoje só o `echo` (`TRUSTED_LOCAL`) está enabled,
  logo não há regressão imediata.
- Um cliente MCP já vivo em cache não reavalia o overlay; revogar/conceder
  exige `_drop`/restart do manager. A direcção perigosa (conceder a um cliente
  já vivo) não está exposta.
- A suite completa pode incluir testes live de Ollama e limites temporais
  apertados; flakiness externa é registada como tal, não mascarada.

## Próximo passo

1. Fechar a suite completa e a revisão independente.
2. P1: allowlist de egress por servidor (proxy) + mount namespace/FS
   confinement + seccomp/cgroup; teste de restart do processo e de
   cancelamento com netns.
