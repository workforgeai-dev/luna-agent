# P1-C Fase 2 - Root mínima e isolamento de filesystem

**Data:** 2026-11-04
**Estado geral:** a root mínima do `RuntimeExecutor` está **VERIFIED** no âmbito desta
missão. A Fase 2 do roadmap, tal como está desenhada (workspace privado com
write-back, Landlock, `openat2` e quota lógica), fica **PARTIALLY VERIFIED**.
**Branch:** `p1-c/phase2-minimal-runtime-root`
**Base:** `8ff4a5be0ca6cb8e149ada9260fff6bd56a682a2`
**Main/consolidação:** `96adc57` / `9edfde9`, inalteradas.

## 1. Causa raiz e âmbito

Antes desta missão, o `run`/validação/sectools usavam `tools._confine`, que
fazia `ro-bind` da root do host. O MCP já tinha uma root mínima, mas media,
docling, duckdb, jobs e as ferramentas normais não a partilhavam. O processo
podia ler caminhos arbitrários do host (por exemplo `/etc/shadow`, `$HOME` e
`/sys`) desde que a policy o permitisse, e a classificação `READ_ONLY` era uma
decisão de policy, não uma garantia de filesystem.

Esta fase aplica uma root mínima construída por `agent.mcp.sandbox.build_argv`
a todos os caminhos que criam processos não confiáveis. Não altera a
autoridade central (`PolicyEngine`, `ExecutionLease`, `JobSupervisor`,
`TaskState`) nem o modelo de egress P1-B. Não implementa Landlock, seccomp,
cópia privada/write-back nem contabilidade de cgroups; essas peças continuam
nas fases seguintes.

## 2. Arquitetura implementada

`agent/runtime_exec.py::_sandbox` deixou de chamar `tools._confine` para o
perfil normal. Constrói mounts explícitos e chama:

```python
build_argv(
    argv, cwd=cwd,
    workspace_mode="ro" if read_only_workspace else "rw",
    mounts=readonly_mounts + writable_mounts,
    protected=protected,
    die_with_parent=not detached,
    auto_mount_args=False,
    isolate_net=(network != "loopback"),
)
```

O `argv` directo é reescrito por `_map_workspace_args`: caminhos absolutos que
estão sob o `cwd` passam a `/workspace/...`. Sem esta tradução, uma tool que
recebe o caminho do host (media, docling, grep, sectools) não o encontraria
dentro da root mínima.

`agent/mcp/sandbox.py` passou a suportar:

- mounts `ro`/`rw` explícitos, com `Mount` interno (os pedidos de runtime são
  construídos pelo executor, não pelo modelo);
- `protected`: `ro-bind` do filho de topo do estado interno, depois do bind do
  workspace, para impedir escrita e renomeação de ancestrais;
- `die_with_parent` configurável, para o worker de jobs;
- `auto_mount_args=False` no runtime. Só o executável em `argv[0]` pode ser
  auto-montado; argumentos não montam ficheiros arbitrários do host;
- `isolate_net=False` apenas no perfil loopback explícito do `run`.

O fallback é fechado: qualquer excepção ao construir a root devolve
`SANDBOX_REFUSED` e não executa nada. O teste força essa excepção e verifica
que o canário não é criado.

## 3. Root e mounts por perfil

Root base comum:

- runtime RO: `/usr`, `/bin`, `/lib`, `/lib64`, `/sbin`, `/usr/local`;
- `/etc` mínimo: `ssl`, `ca-certificates`, `hosts`, `nsswitch.conf`, `passwd`,
  `group`, `ld.so.cache`, `localtime`;
- `/proc` próprio (PID namespace), `/dev` mínimo do bwrap;
- `/tmp` e `/run` são tmpfs privados; `/home` do host não é montado;
- `/home/luna` é um tmpfs privado; `HOME` aponta para lá;
- `/sys` está ausente; não há `/sys/fs/cgroup` nem sockets do host;
- `/workspace` é o único ponto de montagem do workspace, RO ou RW conforme o
  pedido.

| Perfil | Root/RO | RW | Rede | Notas |
|---|---|---|---|---|
| `run` normal | root base + cwd em `/workspace` | `/workspace` | `--unshare-net` | `protected` vira RO; sem mounts implícitos |
| `run` READ_ONLY | root base + cwd RO | nenhum | `--unshare-net` | escrita no workspace falha no kernel |
| `run` loopback | root base | `/workspace` | netns do host, sem relay | excepção P0-B explícita; ver secção 8 |
| validação | root base + cwd | `/workspace` | `--unshare-net` | testes/py_compile vêem o repositório pelo cwd |
| sectools | root base + cwd | `/workspace` | `none` ou relay P1-B | ferramentas raw/DNS continuam recusadas |
| jobs worker | root base + repo RO | state e workspace autorizados | `none` ou relay P1-B | `--die-with-parent` mantido; cgroup é a autoridade |
| media | root base + cwd | `/workspace` ou RO | nenhuma | venv RO quando o executável está num venv |
| docling | root base + cwd RO/RW | `/tmp/luna-docling-*` | nenhuma | tool root e `~/.cache/huggingface/hub` RO; `HF_HUB_OFFLINE=1` |
| duckdb | root base + cwd RO | nenhum | nenhuma | venv RO, workspace RO |
| MCP | root mínima já existente | workspace/mounts validados | conforme servidor | reutiliza a mesma construção |

`/etc/shadow`, `/etc/sudoers`, chaves SSH, `.aws`, `.gnupg`, `.config`,
`.codex`, `.claude`, `.kube`, `.docker` e `.password-store` não são montados.
Os testes de leitura absoluta usam `/etc/passwd`, que já faz parte do `/etc`
mínimo; o nome do host não é lido do ficheiro do host (o UTS é
`luna-sandbox`).
Roots RO/RW pedidos pelo executor também são recusados se caírem nesses
prefixos, em `/etc`, `/proc`, `/sys`, `/dev` ou `/run`.

## 4. Invariantes verificáveis

| # | Invariante | Evidência |
|---|---|---|
| I1 | Não lê ficheiros arbitrários do host | `test_nao_le_etc_shadow`, `test_nao_le_credenciais_home_nem_ficheiro_fora_do_workspace`, `test_nao_le_diretorios_do_host` |
| I2 | Não escreve fora das raízes autorizadas | `test_tmp_e_privado_e_home_root_etc_nao_sao_gravaveis`, `test_workspace_read_only_recusa_escrita` |
| I3 | Workspace só é RW quando o perfil permite | `test_escrita_no_workspace_e_no_estado_autorizado`, `test_workspace_read_only_recusa_escrita` |
| I4 | READ_ONLY é RO no kernel, não só classificação | `ExecutionRequest(read_only_workspace=True)` monta o workspace com `--ro-bind`; `run` deriva o modo de `classify_command`; escrita falha e não cria ficheiro no host |
| I5 | `/tmp` privado e limitado | `test_tmp_e_privado_e_home_root_etc_nao_sao_gravaveis` (tmpfs privado; host não vê a marca) |
| I6 | Sem mounts RW implícitos | `auto_mount_args=False`; o teste de argumento absoluto confirma que não há auto-mount |
| I7 | Falha da root recusa execução | `test_falha_do_construtor_da_root_recusa_sem_fallback`; canário inexistente |
| I8 | Sem fallback para o host | `SANDBOX_REFUSED` antes do spawn; teste do construtor e testes fail-closed existentes |

Testes adicionais: socket Unix do host não é visível; symlink e hardlink para
fora falham; estado protegido é RO e não pode ser renomeado; `/proc` existe,
`/sys` não; `argv` com ficheiro do host não é auto-montado; env arbitrário não
passa; credenciais como `readonly_roots` são recusadas; loopback mantém a root
mínima.

## 5. Compatibilidade

- `run`, validação, sectools, media, docling, duckdb, jobs e MCP continuam a
  executar nos testes existentes e nos testes novos.
- Jobs: o supervisor host e o worker mantêm o cgroup e o `--die-with-parent`;
  o repo é RO e o state é RW explícito.
- P1-B: o relay e o proxy continuam a ser o único caminho HTTP/HTTPS/CONNECT
  para Jobs/Sectools; os testes IPv4/IPv6 e o E2E Job/LLM simulado passam.
- Docling: o `tool dir` e `~/.cache/huggingface/hub` são mounts RO explícitos;
  o token HF (no pai do `hub`) não é montado. O output vai para um temporário
  RW privado. O caso `read_only=True` e o caso normal foram exercitados com um
  PDF real.
- Duckdb e faster-whisper: o Python do venv e o respectivo site-packages são
  mounts RO; o cache do whisper é RO e offline.

Não foram concedidos mounts adicionais só para fazer testes verdes. As
excepções de compatibilidade são mounts RO de ferramentas/caches e o
temporário de output do docling, todos explícitos e fora do workspace.

## 6. Revisão adversarial

1. **Auto-mount de argumentos:** a primeira versão ainda podia montar um
   ficheiro passado como argumento. Corrigido: runtime usa
   `auto_mount_args=False`; o teste `test_argv_nao_auto_monta_ficheiro_do_host`
   prova que `/bin/cat <segredo-do-host>` falha.
2. **`/tmp` confundido com mount explícito:** o auto-mount podia ser saltado
   porque `/tmp` é um tmpfs base. Corrigido separando `explicit` de `created`;
   o teste de binário privado em `/tmp` passou.
3. **Estado renomeável:** montar apenas a folha protegida permitia renomear um
   ancestral. Corrigido com `ro-bind` do filho de topo; o teste de `mv state`
   falha e o conteúdo fica intacto. **Nota 5.19/F1:** o `ro-bind` do caminho
   real sobre uma cópia privada reexpunha o state em leitura; foi removido.
   O CWD ancestral passa a ser recusado e a cópia exclui o filho de topo
   (ver `P1-C-phase2-f1-remediation.md`).
4. **Venv resolvido para `/usr/bin`:** o `build_argv` resolvia symlinks e
   perdia `pyvenv.cfg`. Corrigido para preservar o path quando o executável
   está dentro de um mount explícito.
5. **Root mínima no loopback:** o `run` loopback ainda usava a root do host.
   Passou a usar a root mínima, mantendo a netns do host apenas como excepção
   P0-B explícita.
6. **Saída de `grep`/`find`:** os caminhos saíam como `/workspace/...` e o
   chamador no host não os conseguia reutilizar. A saída é traduzida de volta
   para o cwd host, só no prefixo de cada linha; o teste de reparação por
   evidência passou.
7. **CLI dentro do sandbox:** o teste de red team corre a partir do próprio
   repositório como workspace, com `PYTHONPATH=/workspace`; não foi criada uma
   API de mounts extra só para o teste.
8. **Roots de leitura perigosas:** `.ssh`, `.aws`, `.gnupg`, `.config`,
   `.codex`, `.claude`, `.kube`, `.docker`, `.password-store`, `/etc`, `/proc`,
   `/sys`, `/dev` e `/run` são recusadas como RO/RW do executor.
9. **Fallback:** uma excepção no construtor da root é convertida em
   `SANDBOX_REFUSED`; não há execução no host.
10. **FDs e ambiente:** `close_fds=True` continua; o ambiente minimal continua a
   filtrar segredos por nome, agora com `HF_HOME`/offline permitidos apenas
   para as ferramentas que os precisam.

## 7. Fronteira de rede

- HTTP/HTTPS/CONNECT de Jobs e Sectools: apenas pelo `EgressProxy` P1-B, com
  allowlist explícita na lease; o relay corre dentro do netns do sandbox.
- UDP, QUIC, raw sockets e DNS directo: **DENY** no perfil P1-B; não foram
  implementados nesta missão.
- Acesso directo à rede do host: **DENY** nos perfis P1-B e no perfil normal.
- Excepção residual: o `run` loopback pré-existente (P0-B) mantinha a netns do
  host quando a policy autorizava loopback. **Nota 5.16/5.19:** esse perfil
  directo foi removido; esta secção descreve o estado histórico da 5.14. O
  estado actual usa P1-B e `--unshare-net` sempre.

## 8. Testes

Comandos e resultados desta missão:

| Execução | Resultado |
|---|---|
| `pytest tests/test_p1c_minimal_root.py -q` | **17 passed** |
| `pytest tests/test_runtime_exec.py tests/test_p0b_isolation.py tests/test_state_boundary.py tests/test_p1c_remediation.py tests/test_validation_sandbox.py tests/test_p1c_egress.py tests/test_p1c_job_egress_e2e.py tests/test_job_lifecycle.py tests/test_cgroup_supervision.py -q` | **112 passed, 2 subtests passed** |
| `pytest tests/test_documents.py tests/test_doc_summary.py tests/test_quality_gates.py tests/test_sectools.py tests/test_sqli_qa.py -q` | **287 passed, 11 skipped, 401 subtests passed** |
| `pytest tests/test_mcp.py tests/test_p1ab_sandbox.py tests/test_secrets_hardening.py -q` | **93 passed** |
| `pytest tests/test_b2_argument_recovery.py tests/test_l2_interaction.py tests/test_redteam_catalog.py tests/test_run_fs_confinement.py tests/test_run_sandbox.py tests/test_secrets_hardening.py tests/test_p1c_minimal_root.py -q` | **171 passed, 3 subtests passed** |
| Suite completa | **8317 passed, 31 skipped, 5 warnings, 3473 subtests passed**, exit 0, 781,89 s |

Log da suite completa: `/tmp/opencode/m514-full-3.txt`.
SHA-256 do log: `70b4713cccdcf799c60ff668d1bf9128b75b890f258e1829e21f34b4cb71b797`.

Nota de ambiente: a suite existente inclui testes de transcrição com
`faster-whisper` em CPU, com modelos já em cache local. Não foi usada
inferência via Ollama nem qualquer endpoint LLM externo. O E2E de Job/P1-B
usa um servidor LLM simulado, não um modelo real.

A primeira execução completa sobre o código intermédio terminou com
**8304 passed, 31 skipped, 3473 subtests, 10 failed** (766,11 s). A análise das
10 falhas foi: 7 testes antigos ainda exigiam leitura arbitrária de `/etc` ou
de um ficheiro fora do workspace, 1 esperava que o hook legado
`tools._sandbox_argv` fosse chamado, 1 esperava `/workspace/...` na saída de
`find_files` e 1 precisava do repositório como `PYTHONPATH` dentro do sandbox.
Os testes obsoletos foram atualizados para afirmar a nova fronteira; os três
problemas de integração foram corrigidos (tradução de saída, hook do teste e
workspace do repositório no teste de CLI). Nenhuma asserção de segurança foi
removida ou enfraquecida para obter verde.

As contagens de testes não foram obtidas por weakening de asserções. Testes
antigos que exigiam leitura arbitrária do host (`cp` de fora do workspace)
foram alterados para afirmar a recusa, porque essa capacidade é precisamente
o que a Fase 2 remove.

## 9. Riscos residuais e limitações

- **PARTIALLY VERIFIED:** workspace privado por execução e write-back selectivo
  com hash/conflitos não estão implementados. O workspace é bind directo.
- **NOT VERIFIED:** Landlock, seccomp e `openat2(RESOLVE_BENEATH)` continuam
  pendentes; a root mínima não os substitui.
- **NOT VERIFIED:** quota lógica de workspace e contabilidade agregada de
  cgroups; `RLIMIT_FSIZE` já existia.
- O `run` loopback mantém a netns do host, embora com root mínima e lease
  privilegiada. UDP/QUIC/raw/DNS directo continuam fora de cobertura.
- `/proc` é o proc do PID namespace, não uma negação total de informação do
  kernel; `/sys` ausente pode quebrar ferramentas que o exijam, por desenho.
- A root mínima depende de bwrap e do probe de isolamento. Sem eles, a execução
  é recusada; não há fallback.
- Mounts RO de venv/cache do docling são uma superfície de leitura; são
  explícitos e limitados, mas não são uma garantia de integridade do conteúdo.
- A fronteira de lease continua process-local; um processo LUNA comprometido
  pode emitir leases. Isso é o modelo de ameaça aceite da Fase 1/5.

## 10. Git

| Item | Valor |
|---|---|
| Main | `96adc57849d6366e22a46db4aec4c23eab5dfc61`, inalterada |
| Consolidação | `9edfde98f67cbb6e686a639f7646a3e19a53994b`, inalterada |
| Base | `8ff4a5be0ca6cb8e149ada9260fff6bd56a682a2` |
| Branch | `p1-c/phase2-minimal-runtime-root` |
| Commits | ver `git log` da branch; código/testes/documentação em commits locais |

Sem push, merge, rebase, cherry-pick ou alteração de outras worktrees.

## 11. Recomendação para a Fase 5

Antes de integrar, implementar e testar, por esta ordem:

1. seccomp allowlist por perfil, com testes de compatibilidade reais;
2. Landlock como segunda barreira de filesystem;
3. workspace privado + write-back com `openat2` e testes TOCTOU;
4. quota lógica e contabilidade de cgroups;
5. revisão adversarial independente e repetição da suite completa.

A Fase 2 desta missão pode ser considerada concluída no seu âmbito de root
mínima, mas não deve ser apresentada como isolamento de filesystem completo
enquanto os pontos acima estiverem pendentes.
