# P1-C Fase 2 - Remediação dos findings AUD-01 a AUD-07

**Data:** 2026-11-04
**Branch:** `p1-c/phase2-root-remediation`
**Base:** `51d06f7de985d371f16b545fceeffaede2280c86`
**Estado:** remediação 5.16 e correções 5.19 implementadas. F1, R1 e R3 têm testes reais; a suite integral tem 2 falhas temporais de `test_sqli_qa`, não atribuídas ao diff. A **Fase 2 oficial continua NÃO APROVADA** para integração até a suite fechar e nova revisão independente da branch integrada.

## 1. Resumo executivo

A remediação substitui o bind directo do workspace por uma allowlist central de
workspaces e por uma cópia privada P1-A2 (`WorkspaceSandbox`) com baseline
SHA-256, deteção de hardlinks/inodes, write-back selectivo e preservação de
conflitos. Removeu o perfil `loopback` com a netns do host e passou o `run`
local a usar P1-B com allowlist explícita. O ambiente normal passa a ter
`HOME=/home/luna`, `TMPDIR=/tmp` e PATH coerente com a root. A sonda de
isolamento passou a executar o mesmo `build_argv` da root mínima.

## 2. AUD-01 - CWD sensível

**Causa raiz:** `cwd` era montado como `/workspace` sem validação; `/etc`,
`$HOME/.ssh`, `/proc`, `/sys`, `/run` e outros podiam tornar-se o workspace.

**Correção:**
- novo `agent/workspace_guard.py` com `validate_workspace` e allowlist
  `AI_WORKSPACE_ROOTS` (default `~/ai`);
- `TaskManager.create` valida o working directory antes de criar a task;
- `RuntimeExecutor._validate` e `_sandbox` repetem a validação;
- `_create_workspace` usa o caminho resolvido, não o nome original;
- `WorkspaceSandbox.create` também aplica a allowlist;
- caminhos com symlink para `/etc`, `$HOME/.ssh`, `/proc`, `/sys`, `/run`,
  `/var`, `/tmp`, credenciais e `..` são recusados;
- o state root configurado (`AI_STATE`) e o default `~/ai/state` são recusados;
  `state/projects/<id>` continua elegível como workspace de projecto P1-B;
- roots de mounts têm allowlist separada (`AUD-04`);
- o `cwd` do processo é a cópia privada, e o processo vê `/workspace`.

**Teste:** `tests/test_p1c_phase2_remediation.py::test_cwd_sensivel_e_recusado_sem_execucao`,
`test_cwd_symlink_para_etc_e_recusado`, `test_cwd_com_traversal_resolve_para_etc`,
`test_taskmanager_recusa_cwd_sensivel`,
`test_state_root_e_recusado_mas_projects_permitidos`.

**Residual:** a validação e a cópia usam pathnames; TOCTOU entre a última
validação e a abertura da cópia não tem garantia por dirfd. O workspace de
execução é uma cópia privada, mas a captura inicial ainda é pathname-based.
Não é declarada protecção TOCTOU total.

## 3. AUD-02 - Workspace privado e protected

**Causa raiz:** bind directo permitia hardlinks para inodes protegidos; um
`ro-bind` de `state` não torna o inode imutável quando existe outro hardlink
num caminho RW.

**Correção:**
- `WorkspaceSandbox` P1-A2 integrado no `RuntimeExecutor`;
- cópia física privada por execução, com `st_nlink>1` recusado;
- `protected` excluído da cópia e montado RO no caminho `/workspace/...`;
- baseline SHA-256 e inodes, write-back selectivo com `openat2`/`safefs`;
- deteção de ficheiro externo removido/substituído, hardlink e conflito de
  conteúdo;
- `sync` é aplicado em `OK` e `EXIT_NONZERO` nos caminhos normal e proxy (um rc != 0 de uma tool é um
  efeito observável, não uma falha do executor); `TIMEOUT`, `SPAWN_ERROR` e
  `SANDBOX_REFUSED` descartam a cópia e preservam o original;
- diretórios vazios, symlinks internos e FIFOs criados pela execução entram no
  write-back de forma validada; symlinks externos/absolutos são recusados;
- os markers internos `MARKER`/`LOCK` nunca são copiados nem sincronizados
  para o workspace de origem (regressão que contaminava a validação);
- o write-back compara SHA-256 **e ctime**: escrever conteúdo igual (por
  exemplo `uname -r > k.txt` sobre um ficheiro já correcto) continua a ser
  registado como escrita, sem alterar ficheiros apenas lidos;
- conflitos preservam a cópia privada em `workspace_conflict_root`, com
  marcador `.luna-conflict` que o GC respeita;
- `WorkspaceSandbox.close` ganhou `preserve_on_conflict`.

**Testes:** `test_hardlink_para_state_faz_falhar_fechado`,
`test_hardlink_interno_do_workspace_e_recusado`,
`test_workspace_original_so_muda_no_writeback`,
`test_efeito_de_comando_com_exit_nonzero_e_preservado`,
`test_timeout_nao_faz_writeback`,
`test_conflito_externo_preserva_original_e_copia`,
`test_inode_substituido_por_mesmo_conteudo_e_conflito`,
`test_symlink_para_protected_nao_escreve`,
`test_diretorios_vazios_entram_no_writeback`,
`test_workspace_nao_recebe_metadados_do_sandbox`.
Os testes de compatibilidade `test_kernel_qa`, `test_s42_auxiliar` e
`test_obrigacoes_ignoradas` confirmam ctime, symlinks internos e FIFOs.

**Residual:** a cópia inicial do workspace é pathname-based. O write-back é
por FD e CAS, mas não se declara ausência total de TOCTOU na captura. O
workspace é uma cópia, não um overlay transacional completo.

## 4. AUD-03 - Rede directa do host

**Causa raiz:** `run` loopback omitia `--unshare-net` e acedia à netns do host.

**Correção:**
- `network="loopback"` deixa de ser um perfil válido; `_ALLOWED_NETWORK` é
  `none|proxy`;
- `_sandbox` usa sempre `isolate_net=True`; o construtor legado
  `tools._bwrap_base` também passou a incluir `--unshare-net` em todos os
  caminhos, mesmo com o argumento histórico `network=True`;
- `run` local só é executado se `egress_para_passo` produzir allowlist P1-B;
  `curl`/`wget` HTTP(S) loopback passam por proxy, socket raw/Python directo
  é recusado;
- allowlist ligada à lease (host, porta, `allow_loopback`);
- P1-B continua a ser o caminho de Jobs/Sectools;
- sem proxy disponível, a execução é recusada;
- `_run_proxy` também valida `protected`, usa ambiente mínimo e só readiciona
  as variáveis internas do relay geradas pelo executor.

**Testes:** `test_run_local_autorizado_passa_por_p1b`,
`test_run_outra_porta_local_falha`,
`test_udp_direto_nao_alcanca_servidor_host`,
`test_dns_privado_externo_raw_falham_sem_rede`,
`test_socket_unix_abstract_do_host_nao_e_alcancavel`,
`test_perfil_loopback_direto_ja_nao_existe`; `test_p0b_isolation` actualizado
para exigir recusa de rede directa.

**Residual:** P1-B é HTTP/HTTPS/CONNECT e o TLS continua opaco; UDP/QUIC/raw
não são um transporte disponível. Endpoints locais só existem através do
proxy; não há fallback directo.

## 5. AUD-04 - Allowlist de roots

**Causa raiz:** roots RO/RW eram validadas por uma denylist incompleta e
`Mount` directo contornava a validação de mounts do MCP.

**Correção:**
- `_allowed_read_roots`/`_allowed_write_roots` no executor;
- RO: repo, venv, tool dir do docling, cache HF `hub` e runtime dirs;
- RW: workspace autorizado/state e o temporário `luna-docling-*`;
- `/tmp`, `/var`, `.cache`, `.cache/huggingface`, `.local`,
  `.local/share/keyrings` e `.azure` são recusados como roots;
- `/tmp` só é aceite como **workspace temporário de teste** quando está na
  allowlist `AI_WORKSPACE_ROOTS`; nunca como mount root explícito.

**Testes:** `test_roots_fora_da_allowlist_sao_recusadas`,
`test_readonly_root_autorizada_para_venv`, `test_readonly_de_credenciais_e_recusado`,
`test_writable_em_etc_ou_run_e_recusado`.

**Residual:** a allowlist RO inclui o repo e o venv como superfícies de leitura
explícitas. O `build_argv` do MCP mantém a sua própria validação de mounts;
não foi unificado num único objecto comum para todos os perfis. A allowlist
writable aceita o state root para Jobs internos (não é escolhida pelo modelo);
esta assimetria está documentada e não é considerada um bypass de AUD-04.

## 6. AUD-05 - HOME, TMPDIR e ambiente

**Causa raiz:** o executor normal herdava `HOME`/`TMPDIR` do host e
`TMPDIR` apontava para o cwd host, invisível na root.

**Correção:** `execute` define `HOME=/home/luna`, `TMPDIR=/tmp` e PATH
mínimo; `env_for_sandbox` continua a ser usado no proxy/MCP. O docling
mantém o seu output explícito em `luna-docling-*`.

**Teste:** `test_home_tmpdir_e_mktemp_dentro_da_root`.

**Residual:** `PYTHONPATH` pode continuar a conter caminhos do host quando
necessário para um worker; é uma superfície de leitura explícita, não
execução no host.

## 7. AUD-06 - Probe real

**Causa raiz:** `tools._sandbox_disponivel()` provava `_bwrap_base` com
`--ro-bind / /`, não a root mínima do executor.

**Correção:** `_probe_isolation` usa `mcp.sandbox.build_argv` com workspace
temporário e verifica shadow/home/sys/run, `/workspace`, HOME/TMPDIR, escrita
RO no workspace e ausência de rotas. Distingue `SANDBOX_REFUSED` de
`PROPRIEDADE_VIOLADA` e de sucesso `LUNA_P2_ROOT_OK`.

**Teste:** `test_probe_usa_a_root_minima_real`.

**Residual:** a sonda usa a mesma configuração do perfil normal; não executa
uma sonda específica para cada combinação de mounts de todos os perfis.

## 8. AUD-07 - Qualidade dos testes

- testes negativos passaram de `state != OK` para `EXIT_NONZERO` onde há
  execução efectiva;
- adicionados controlos positivos e canários;
- `test_leitura_absoluta_fora_continua_permitida` foi substituído por
  `test_leitura_absoluta_fora_e_recusada` com leitura positiva de
  `/etc/passwd`;
- `test_remocao_por_variavel_nao_apaga_fora` mantém a verificação de
  integridade do ficheiro, mas uma remoção `-f` de caminho inexistente pode
  devolver 0; a propriedade testada é a não-modificação, não o rc;
- `test_p1c_minimal_root` cobre cwd, hardlink, symlink, FDs, ambiente, timeout
  e fail-closed;
- a suite de regressão nova cobre write-back, conflitos, inode, UDP/DNS/raw,
  socket abstract, roots, probe, cwd `/etc` sem leitura de `/etc/shadow`,
  hardlink interno, PATH/XDG e metadados do sandbox;
- `test_kernel_qa`, `test_s42_auxiliar` e `test_obrigacoes_ignoradas` foram
  usados como controlos de compatibilidade (não foram enfraquecidos).

**Limitação:** a suite completa foi executada com `-k 'not
TestTranscricaoConteudo'` para não carregar o modelo local de faster-whisper.
Ver a secção de testes para o resultado exacto.

## 8.1. Diagnóstico das 192 falhas da suite WIP

A suite WIP inicial (`8245 passed, 192 failed`) não era uma regressão de
segurança do modelo de ameaças; era dominada por três efeitos do sandbox de
workspace:

1. **Marker/lock sincronizados como output** — `WorkspaceSandbox.sync()`
   tratava `.luna-workspace.json` e `.luna-workspace.lock` como ficheiros
   novos e escrevia-os no workspace original. A validação passou a vê-los como
   artefactos derivados e muitos testes de conclusão mudaram de COMPLETED para
   INCOMPLETE. Corrigido com exclusão explícita no copy e no sync.
2. **Probe de comportamento com workspace RO** — o probe lê e apaga o seu
   ficheiro de segredo; em `ro` o `unlink` falhava e o probe reportava
   «segredo ilegível». Corrigido mantendo cópia RW para `validation`, mas com
   write-back desligado (`writeback=False`).
3. **Compatibilidade de artefactos** — o copy/sync perdia efeitos com conteúdo
   igual (ctime), symlinks internos e FIFOs, e `data_query.read_text` de um
   caminho ausente devolvia sucesso vazio. Corrigido com baseline de ctime,
   sync validado de symlinks/FIFOs e falha explícita para `read_text` sem
   linhas.

Falhas adicionais classificadas: `test_l2_interaction` usava um monkeypatch
com a assinatura antiga de `_sandbox` (corrigido no teste, sem baixar a
asserção); `test_team` é dependente do modelo real e falhou uma vez,
passando na repetição e na base (`51d06f7`) — classificado como flaky de
modelo, não como correção de segurança.

A suite final é registada abaixo; nenhuma asserção de segurança foi
relaxada para obter verde.

## 9. Ficheiros alterados

Código:
- `agent/workspace_guard.py` (novo)
- `agent/config.py`
- `agent/taskmanager.py`
- `agent/runtime_exec.py`
- `agent/mcp/sandbox.py`
- `agent/mcp/workspace.py`
- `agent/mcp/safefs.py`
- `agent/tools.py`
- `agent/mcp/safefs.py`

Testes:
- `tests/test_p1c_phase2_remediation.py` (novo)
- `tests/test_p1c_minimal_root.py`
- `tests/test_runtime_exec.py`
- `tests/test_run_fs_confinement.py`
- `tests/test_p0b_isolation.py`
- `tests/test_p1c_remediation.py`
- `tests/test_execution_lease.py`
- `tests/test_l2_interaction.py` (assinatura do construtor real)
- `tests/conftest.py` (allowlist de testes explícita)

Documentação:
- este relatório
- `.claude/NOTAS.md`
- `docs/plans/P1-C-implementation-roadmap.md`
- `docs/architecture/P1-C-runtime-isolation-design.md`

## 10. Testes e evidência

Resultados direccionados:

| Execução | Resultado |
|---|---|
| `pytest tests/test_p1c_phase2_remediation.py -q` | **49 passed** |
| `pytest tests/test_p1c_minimal_root.py tests/test_runtime_exec.py tests/test_state_boundary.py tests/test_run_sandbox.py tests/test_run_fs_confinement.py tests/test_secrets_hardening.py tests/test_p1c_phase2_remediation.py tests/test_p1c_egress.py tests/test_p1c_job_egress_e2e.py tests/test_job_lifecycle.py tests/test_cgroup_supervision.py tests/test_validation_sandbox.py tests/test_p1c_remediation.py tests/test_execution_lease.py -q` | **227 passed, 5 subtests** |
| `pytest tests/test_p0b_isolation.py tests/test_loopback_exception.py tests/test_runtime_exec.py -q` | **66 passed, 88 subtests** |
| `pytest tests/test_p1ab_sandbox.py tests/test_mcp.py -q` | **63 passed** |
| `pytest tests/test_documents.py tests/test_doc_summary.py tests/test_sectools.py -q` | **78 passed, 11 skipped, 141 subtests** |
| `pytest tests/test_p1c_egress.py tests/test_relay_readiness.py tests/test_p1b1c_response_framing.py tests/test_p1b1d_connect_tunnels.py -q` | **55 passed** |
| `pytest` completo, `-k 'not TestTranscricaoConteudo'` | ver secção 10.1 |

O teste de transcrição local foi excluído da suite para cumprir a restrição de
não carregar modelos. A suite completa sem essa exclusão fica BLOCKED para esta
missão.

## 10.1. Suite completa final

```text
8346 passed, 31 skipped, 5 deselected, 5 warnings, 3473 subtests passed
in 841.66s (0:14:01)
EXIT:0
```

Log: `/tmp/opencode/m517-full-4.txt`. A execução usa `-k 'not
TestTranscricaoConteudo'` para não carregar faster-whisper; a suite integral
com esse modelo não foi executada e continua BLOCKED nesta missão.

## 10.2. Revisão adversarial independente

A revisão read-only encontrou um gap real: `validate_workspace` aceitava o
state root (o comentário dizia o contrário). O gap foi fechado, com teste
negativo para o state root e controlo positivo para `state/projects`; o proxy
foi alinhado com o caminho normal (write-back, `protected`, ambiente mínimo).
Numa segunda passagem, o revisor confirmou o state root fechado, o proxy
corrigido e o job e2e verde; AUD-01 e AUD-02 passaram a **VERIFIED**. AUD-03 a
AUD-07 continuam VERIFIED. A revisão não editou ficheiros nem alterou refs.

## 11. Riscos residuais

- a captura inicial foi alterada na 5.19 para `open_root_beneath`/FD e
  revalidação do inode aberto; o fallback sem `openat2` é por componentes
  NOFOLLOW, não o caminho principal;
- `WorkspaceSandbox` copia a árvore inteira e tem limite de 512 MiB; um
  workspace maior é recusado;
- write-back não é um overlay transacional; conflitos preservam a cópia, mas
  operações não atómicas de terceiros podem ser perdidas;
- P1-B é HTTP/HTTPS/CONNECT; TLS é opaco; UDP/QUIC/raw não são suportados;
- `AI_WORKSPACE_ROOTS` tem default `~/ai`; projectos fora dessa raiz exigem
  configuração explícita;
- a lease continua process-local;
- Landlock/seccomp não são implementados nesta missão, por decisão;
- a suite completa sem o teste de transcrição não substitui a suite integral
  com modelos; essa parte fica BLOCKED;
- a exceção `state/projects/<id>` é deliberada para o workspace de projecto
  P1-B; o state root e as restantes entradas continuam recusados;
- o caminho proxy re-adiciona variáveis internas só para `worker`/`sectool`
  (`AI_STATE`, `AI_LLM_ENDPOINT`, etc.); não são aceites do modelo.

## 12. Git

| Item | Valor |
|---|---|
| Base | `51d06f7de985d371f16b545fceeffaede2280c86` |
| Branch | `p1-c/phase2-root-remediation` |
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Commits | ver `git log` da branch; commits pequenos após validação |

Sem push, merge, rebase, cherry-pick ou reset.

## 13. Próximo passo

Repetir a auditoria adversarial independente sobre esta branch, reproduzir
AUD-01 a AUD-07, confirmar a suite integral numa janela autorizada para o
modelo de transcrição, e só então decidir integração. Não avançar para a
Fase 5 nesta missão.


## 14. Missão 5.19 - F1, R1, R3 e testes

- **F1:** `build_argv` deixou de remontar `protected` a partir do `cwd` real
  quando há `workspace_source`; sem cópia distinta, um cwd ancestral de
  protected é recusado. `workspace_guard` e `TaskManager` recusam ancestrais
  do state root; `state/projects` continua permitido. Teste real do executor e
  teste da cópia privada.
- **R1:** `WorkspaceSandbox.create` abre o root com `open_root_beneath`
  (`openat2 RESOLVE_BENEATH|RESOLVE_NO_SYMLINKS`; fallback por componentes
  NOFOLLOW), valida `/proc/self/fd/<fd>` depois da abertura e copia com
  `os.scandir`/`_copy_file_at` relativos a FD. Testes de troca de ancestral
  antes e depois da abertura e de cópia de conteúdo/identidade.
- **R3:** `JobSupervisor` usa state root RO e RW apenas nos subdiretórios do
  lifecycle; lease vinculada a task/tool/workspace/args_hash, `max_uses=1` e
  revogada no `finally`. Testes de lease divergente, args/revogação e job e2e.
- **AUD-07:** o teste TCP direto usa servidor ativo no host e confirma que o
  sandbox não entrega a ligação; deixou de aceitar apenas `connect_ex != 0`.
- **Suite 5.19:** `8364 passed, 2 failed, 31 skipped, 3473 subtests,
  888.42s, EXIT 1`. As duas falhas são temporais em `test_sqli_qa`
  (`test_custo_por_profundidade` e `test_chamadas_a_funcao_local_lineares`),
  ficheiro não alterado pelo diff; repetições isoladas alternam entre pass e
  fail (4,0 s vs limite 4 s). Transcrição: 5 passed em 8,75 s.
- **Limitação operacional:** com os defaults, `~/ai` é ancestral de
  `~/ai/state` e passa a ser recusado como cwd; o operador deve trabalhar num
  subdiretório do projecto ou configurar o state fora da raiz do workspace.
- **Nota:** o state root RO continua visível para o processo de controlo do
  worker; a task não o recebe nos testes de `run`/`write_file`.
