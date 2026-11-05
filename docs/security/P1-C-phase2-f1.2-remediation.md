# P1-C Fase 2.5 - F1.2 Non-bypassable State Boundary

**Data:** 2026-11-04
**Branch:** `p1-c/phase2-f12`
**HEAD base:** `aec844aba839c28b201dbba27fae4a498ccec25a`
**Base:** `51d06f7de985d371f16b545fceeffaede2280c86`

## 1. Contrato de segurança

1. Roots centrais são sempre aplicados.
2. `state_roots` explícito é aditivo, nunca substituto.
3. `protected=()` e `state_roots=()` não desligam a fronteira.
4. Roots não declarados não são descobertos por heurística.
5. `AgentConfig.state_root` fica imutável após inicialização.
6. Mounts explícitos são validados antes do argv/processo.
7. `StdioClient(isolate=False)` exige uma API explícita de teste.
8. Projetos `state/projects/<id>` continuam permitidos; o parent
   `state/projects` é recusado.

## 2. Arquitetura

- `agent/state_boundary.py`: roots centrais, canonicalização, validação de
  state root, ascendentes e descendentes; `state/projects/<id>` é a exceção.
- `AgentConfig.__post_init__` regista o root efetivo e bloqueia mutação
  posterior de `state_root`.
- `workspace_guard._state_roots` compõe sempre roots centrais + explícitos.
- `validate_workspace` consulta sempre `denial_reason`; já não existe o ramo
  `if state_roots is None`.
- `RuntimeExecutor` exclui roots centrais e explícitos da cópia privada.
- `build_argv` exige `workspace_source` privado, valida CWD/source e valida
  todos os mounts explícitos contra a fronteira central.
- `StdioClient` recusa `isolate=False` sem `allow_host_spawn=True` explícito;
  `McpManager` continua a recusar isolamento desligado.

## 3. Evidência dos oito achados

1. **`state_roots=()`**: `validate_workspace(state, state_roots=())` recusa o
   state root central. Teste em `test_p1c_f12_state_boundary.py`.
2. **`state_roots=(state1,)` e state2 central**: recusado; roots centrais são
   sempre unidos. Teste presente.
3. **TaskManager A/B**: `TaskManager(cfgA)` recusa CWD no state root B.
4. **Root registado omitido de `protected`**: `RuntimeExecutor` recusa CWD
   ancestral/igual ao state registado; teste presente.
5. **Mount explícito**: `Mount(state, "/state", "ro")` levanta `SandboxError`
   antes de criar processo.
6. **Mutação de `AgentConfig.state_root`**: levanta `AttributeError` após a
   inicialização.
7. **Contaminação entre instâncias**: roots de A e B são ambos centrais;
   `validate_workspace`/TaskManager recusam CWD num root de outra
   configuração. Não há acesso cruzado; a política é central e conservadora.
8. **MCP sem isolamento**: `StdioClient(isolate=False)` levanta `McpError`;
   só `allow_host_spawn=True` (API de teste explícita) permite o teste directo.

## 4. Testes

Executados com `-p no:cacheprovider` e pycache em `/tmp/opencode`:

- `tests/test_p1c_f12_state_boundary.py`: **8 passed**
- F1.1/F1/state/sandbox/runtime/MCP/sectools: **337 passed, 5 subtests**
- Jobs/egress/tools + execution lease: **101 passed**
- Testes F1.2 contra `0207bbf`: **8 failed** (o código anterior não tinha
  `state_roots`, imutabilidade nem `allow_host_spawn`; o objectivo era falhar
  no estado vulnerável).

Não foi executada a suite completa; o ambiente partilha processos e recursos.

## 5. Qualidade estática

- `ruff check agent/state_boundary.py tests/test_p1c_f12_state_boundary.py`:
  passou.
- `ruff format --check` desses dois ficheiros: passou.
- `mypy agent/state_boundary.py`: passou.
- `ruff check` dos restantes ficheiros envolvidos: 105 erros de baseline;
  `ruff format --check`: 8 ficheiros antigos seriam reformatados. Não fiz
  reformatação indiscriminada.

## 6. WIP preservado

- R1/TOCTOU: `agent/mcp/safefs.py`, captura por FD e testes existentes.
- R3/leases: `job_supervisor.py`, `jobs.py`, `runtime.py`, `team.py` e testes
  de execution lease.
- Documentação anterior: `docs/security/P1-C-phase2-f1.1-remediation.md`.

Não misturei alterações R1/R3 na lógica F1.2.

## 7. Limitações e riscos residuais

- O registo central é global e acumulativo. Roots de configurações diferentes
  são unidos; isto evita exposição cruzada, mas não oferece isolamento de
  política por tenant/instância.
- Um state root personalizado que não seja declarado por `AgentConfig`,
  `AI_STATE` ou default não é descoberto; não se usa heurística pelo nome.
  O contrato exige que a configuração efectiva seja registada.
- `ExecutionRequest.state_roots` explícito é aditivo, mas não substitui a
  fronteira central; chamadores que nem sequer constroem `AgentConfig` ficam
  limitados ao root default.
- Mounts explícitos legítimos de R3/operador podem ser recusados por serem
  state roots; a excepção R3 fica para uma alteração estreita e auditável.
- `allow_host_spawn=True` é uma API de teste explícita; não é usada pelo
  manager de produção.
- `ruff format` global e mypy global continuam com baseline antigo.

## 8. Git

- Branch: `p1-c/phase2-residuals`
- HEAD base: `aec844aba839c28b201dbba27fae4a498ccec25a`
- Base: `51d06f7de985d371f16b545fceeffaede2280c86`
- Sem commit, push, merge, rebase ou cherry-pick nesta fase.
- Worktree contém F1.2 e testes novos, com WIP anterior preservado.

## 9. Veredicto

**PARTIAL.** Os oito achados operacionais da auditoria F1.1 estão corrigidos
nos caminhos testados, mas a política central ainda é global e um root não
declarado não pode ser descoberto. Isto impede declarar
`READY_FOR_INDEPENDENT_AUDIT` nos termos estritos do pedido.

A Fase 2 global continua **BLOCKED**; R1/R3 e a auditoria independente não
estão aprovados.

## 10. Estado final após integração

Após integrar F1.2 com o request binding, MCP por invoke e validação por comando, a suite integral foi executada sem exclusões:

`8394 passed, 32 skipped, 3473 subtests, 814.87s, EXIT 0`.

F1.2: 8 passed; F1.1: 11 passed; P1-C phase2: 59 passed; MCP: 81 passed.

## 11. Evidência final do HEAD

- full-14 (`66fd44e`): `8394 passed, 32 skipped, 3473 subtests, 814.87s, EXIT 0`.
- full-15 (`455e728`/`d387aba`): `8394 passed, 1 failed, 31 skipped, 3473 subtests, 819.63s, EXIT 1`.
- A única falha é o teste real de equipa (`TestRealMultiAgentEndToEnd`) por `LLM indisponível em 127.0.0.1:11434`; não é uma falha de F1.2/MCP/leases. O teste tem skip condicional e ficou skipped quando o endpoint estava ausente.

## 12. Suite final

HEAD final de testes: `8398 passed, 32 skipped, 3473 subtests, 845.57s, EXIT 0`. O teste real de equipa ficou skipped por endpoint Ollama indisponível; os testes de contrato HTTP são determinísticos e não usam modelo.

## 13. Validação real e suite limpa

- Teste real multiagente: `1 passed em 545.57 s`, modelo `qwen3-vl:30b-a3b`, CPU-only, endpoint 11435, `size_vram=0`, 9 mensagens incluindo DECISION.
- Suite limpa: `8399 passed, 32 skipped, 3473 subtests, 721.55 s, EXIT 0`.
- A suite com overrides globais de modelo/workspace foi contaminada; não é usada como gate nem como evidência. A suite limpa é a evidência: `8399 passed, 32 skipped, 3473 subtests, 721.55s, EXIT 0`.
