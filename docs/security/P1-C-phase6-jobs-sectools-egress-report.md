# P1-C Fase 6 — Egress P1-B para Jobs e Sectools

**Data:** 2026-11-03
**Estado:** PARTIALLY VERIFIED (HTTP/HTTPS/CONNECT mediado; protocolos raw/UDP e jobs LLM real não integralmente testados).
**Branch:** `p1-c/phase6-jobs-sectools-egress`
**Base:** `ce3d9f0276771a158d601d1088d68703431b900a`
**Commit de código:** `e2cc517e08a521609a72a0e67bd32f44894c3be9`

## 1. Causa raiz

Jobs e sectools não tinham um caminho de rede mediado:

- Jobs corriam com `network=none`, sem forma de chegar ao endpoint LLM;
- sectools de rede eram recusadas;
- o RuntimeExecutor só suportava `network=none`/`loopback`;
- o P1-B existia apenas para MCP.

Faltava propagar uma allowlist concreta na ExecutionLease e executar dentro do
netns com o relay P1-B, sem rede do host.

## 2. Arquitetura

Foi reutilizado o P1-B existente, sem segundo proxy.

### RuntimeExecutor

Novo perfil `network="proxy"`:

- a lease inclui `egress_hosts`, `egress_ports` e `allow_loopback`;
- o executor inicia `EgressProxy` P1-B no host;
- cria bwrap com a root mínima de `agent/mcp/sandbox`, netns sem rotas,
  relay TCP→Unix socket e `HTTP(S)_PROXY=127.0.0.1:18080`;
- o worker só alcança o relay; não tem rota direta;
- a allowlist é validada no proxy e na lease;
- falha de proxy/isolamento → `SANDBOX_REFUSED`/`SPAWN_ERROR`, sem fallback.

### Jobs

`JobSupervisor` deriva a allowlist do endpoint LLM:

- endpoint loopback: `allow_loopback=True`;
- endpoint externo: só com `allow_external=True`;
- sem autorização: `network=none`;
- a lease e o pedido levam a mesma allowlist;
- o worker corre no scope cgroup/systemd da Missão 5.8;
- repo ro e state rw são mounts explícitos.

### Sectools

`egress_para_passo` autoriza apenas sectools HTTP capazes de usar
`HTTP(S)_PROXY` (`web_probe`, `web_tech`, `web_nikto`, `wpscan`, `sqli_test`,
`dir_bruteforce`, `ffuf`, `ferox`, `vuln_scan`).

- target/URL → host:porta;
- `localhost`/`127.0.0.1`/`::1` exigem `allow_loopback`;
- ferramentas raw/DNS (nmap, masscan, subfinder, etc.) continuam recusadas;
- o Sectool não escolhe a allowlist; recebe-a da lease/contexto.

## 3. Lease e autorização

`ExecutionLease` passa a ligar:

- task_id, tool, workspace, args_hash;
- network (`none`/`loopback`/`proxy`);
- egress_hosts/ports;
- allow_loopback;
- expiração, revogação, `uses_left`.

O RuntimeExecutor exige que a allowlist do pedido seja exatamente a da lease.
O consumo de `uses_left` continua atómico. `network=proxy` sem lease ou com
allowlist diferente é recusado.

A PolicyEngine/Scope continuam a decidir; nenhum Job/Sectool emite a sua
própria lease.

## 4. Ficheiros alterados

- `agent/runtime_exec.py`
- `agent/job_supervisor.py`
- `agent/sectools.py`
- `agent/tools.py`
- `agent/runtime.py`
- `agent/team.py`
- `agent/mcp/egress.py`
- `tests/test_p1c_egress.py`
- `docs/security/P1-C-phase6-jobs-sectools-egress-report.md`
- `.claude/NOTAS.md`

## 5. Testes

| Execução | Resultado |
|---|---|
| `tests/test_p1c_egress.py` | **3 passed** |
| P1-B/jobs/sectools/lease/cgroup/MCP targeted | **221 passed** |
| Suite completa | **8286 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 798,33 s |

Log: `/tmp/opencode/m511-full-1.txt`, SHA-256
`89035bcb74d5817708a9594240d565112fc8d0b8f3fae7e0bd2142f4e9099b75`.

Testes de rede reais:

- servidor HTTP local + `curl` dentro do sandbox proxy: `OK`, corpo recebido;
- sectool `curl` com allowlist loopback: sucesso;
- sectool sem allowlist: recusa;
- destino não listado: proxy 403, sem fallback;
- P1-B tests HTTP/CONNECT/framing continuam verdes.

## 6. Critérios

| Critério | Estado |
|---|---|
| Jobs sem acesso direto ao host | **VERIFIED** |
| Sectools sem acesso direto ao host | **VERIFIED** (raw recusadas) |
| Toda a rede autorizada via P1-B | **VERIFIED** para HTTP/HTTPS/CONNECT |
| DNS direto bloqueado | **VERIFIED** no netns; DNS só no proxy |
| Lease controla a rede | **VERIFIED** (host/port/loopback) |
| PolicyEngine continua autoridade | **VERIFIED** |
| Falha do proxy recusa | **VERIFIED** |
| Sem fallback de rede direta | **VERIFIED** |
| Cancelamento/cgroup preservados | **VERIFIED** (5.8) |
| Testes adversariais de bypass | **PARTIALLY VERIFIED** |
| Suite completa verde | **VERIFIED** |
| Revisão sem falhas materiais no âmbito | **PARTIALLY VERIFIED** |

**A2/A9 mantêm-se VERIFIED.** A integração P1-B é **PARTIALLY VERIFIED**:
só HTTP/HTTPS/CONNECT são mediados; UDP/QUIC/raw continuam fora; jobs LLM
real não foi exercitado end-to-end nesta máquina.

## 7. Riscos residuais

- Sectools raw/DNS permanecem recusadas; não há proxy transparente.
- `allow_loopback` é uma exceção explícita para endpoint local; não alarga
  para IPs privados.
- Jobs usam a allowlist do endpoint LLM; tools dentro do worker continuam
  sujeitas ao mesmo proxy e ao mesmo netns.
- Sem teste LLM real ponta-a-ponta; o worker terminal e o proxy foram testados.
- TLS é CONNECT opaco; UDP/QUIC/raw não controlados.
- `EgressProxy` continua a ter os limites/residual risks documentados em P1-B.

## 8. Git

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `ce3d9f0` |
| HEAD de código | `e2cc517` |

Sem push, merge, rebase, cherry-pick ou alteração das worktrees anteriores.

## 9. Próximo passo

- Teste end-to-end de Job com LLM real via proxy (quando o endpoint estiver
  autorizado e estável), sem usar a GPU local sem necessidade.
- Fase 2/5: Landlock/seccomp.
- Documentar/decidir UDP/QUIC/raw como fora de cobertura.
