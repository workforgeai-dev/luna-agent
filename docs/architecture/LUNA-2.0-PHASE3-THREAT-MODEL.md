# LUNA 2.0 — Fase 3: threat model de execução e write-back

**Estado:** preparação, sem implementação de alterações de execução.
**Base:** P1-C `31ec974`/`74ac16b` + LUNA 2.0 `fee5b07`.

## Ativos

- workspace do projeto e ficheiros originais;
- state root, checkpoints, leases, chaves HMAC;
- credenciais, HOME, documentos e memória;
- resultados e evidência usados para declarar conclusão.

## Fronteiras

- Control Plane: Policy → Scope → Mission → executor.
- `RuntimeExecutor`/`WorkspaceSandbox` são a única via de execução.
- A task nunca recebe mounts do state root; o worker de controlo recebe apenas
  subdiretórios RO/RW justificados.
- O write-back é a única passagem da cópia privada para o workspace original.

## Cenários adversariais

1. symlink trocado entre validação e captura (TOCTOU);
2. hardlink para ficheiro externo;
3. FIFO/device/socket no workspace;
4. ficheiro removido/substituído entre captura e write-back;
5. escritor externo concorrente durante o write-back;
6. crash entre rename e checkpoint;
7. cancelamento/timeout com processos descendentes;
8. lease reutilizada ou request fingerprint alterado;
9. path com `..`, Unicode, case folding ou prefixo enganador;
10. workspace root substituído por symlink;
11. resultado que parece sucesso mas não satisfaz o critério;
12. journal/limpeza que falha parcialmente.

## Invariantes de aceitação

- Nenhum caminho fora do workspace original é escrito.
- O state root e credenciais não são acessíveis pela task.
- Conflitos são detetados e preservados; nunca sobrescritos em silêncio.
- Um crash não deixa efeitos aplicados sem checkpoint verificável.
- Cleanup é idempotente e não termina recursos de outro job.
- Falha de cleanup não é reportada como sucesso.
- `COMPLETED` exige evidência; falhas/limitações ficam explícitas.

## Plano incremental

1. inventário dos caminhos de write-back e das garantias atuais;
2. testes adversariais que falhem no baseline;
3. correção mínima por invariante;
4. repetição sob concorrência, timeout e crash;
5. auditoria independente e benchmark de integridade.

Não iniciar alterações enquanto o contrato e os testes de regressão não estiverem
definidos. Não integrar na main.
