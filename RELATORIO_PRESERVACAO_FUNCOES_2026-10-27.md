# LUNA: preservação estrutural de funções, 2026-10-27

## A. Baseline: VERIFICADA

Checkout original: `/home/elromeu/ai`, branch `evolution/agentic-master-2026-09-28`, HEAD `f20038c9ec569c67346ba45127b21578bdcf886a`.
Estado inicial e final: sem alterações rastreadas; dois não rastreados já presentes: `RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md` e `mcp/registry.json.tmp`. Não foram abertos nem editados.

Base pedida: `81af60fb6e757093527c53f928d298673575343e`, ponta de `wip/fase5-leak-state-growth`. O commit acrescenta `experiments/opevo-2026-10-06/FASE5-FECHO-DEFINITIVO-2026-10-20.md`, que identifica expressamente esse branch como fecho da Fase 5. A identidade da ponta fica confirmada pelo ref e pelo relatório, sem depender apenas da mensagem de commit.

`395785db7b4a45e984ef2f72fa451913e35b36d6` existe, é a ponta de `wip/fase4-bottleneck1` e não é antepassado de `81af60f`. Foi inspecionado com `git show`; não foi aplicado. `git log --all` dirigido aos ficheiros e mensagens de preservação não revelou outra correção posterior nos refs locais. Refs remotos não foram atualizados nem consultados pela rede.

Instruções consultadas: instruções AGENTS fornecidas pelo utilizador, `/home/elromeu/AGENTS.md`, `.claude/NOTAS.md`; não existe AGENTS adicional rastreado no worktree nem no seu diretório pai. O pedido explícito de worktree irmão prevalece sobre a regra global de escrita apenas na pasta inicial.

Foram preservados os 13 registos anteriores. Além do checkout original, os seguintes caminhos continuam desaparecidos e marcados `prunable`; não houve prune:

| Caminho | HEAD | Branch |
|---|---|---|
| `/tmp/luna-f4/fix` | `395785d` | `wip/fase4-bottleneck1` |
| `/tmp/luna-f4/wt` | `d9e8c33` | `wip/fase4-baseline` |
| `/tmp/luna-f5/wt` | `0843178` | `wip/fase5-ff-insufficient` |
| `/tmp/luna-f5b/wt` | `7c2deda` | `wip/fase5-compara-txt` |
| `/tmp/luna-f5c/wt` | `a09e553` | `wip/fase5-oracle-isolation` |
| `/tmp/luna-f5d/wt` | `6ab3c69` | `wip/fase5-ops-disk-plan` |
| `/tmp/luna-f5e/wt` | `1bc8d02` | `wip/fase5-ops-disk-oracle` |
| `/tmp/luna-f5f/wt` | `a17b1e4` | `wip/fase5-filtro-csv` |
| `/tmp/luna-f5g/wt` | `2f43cf1` | `wip/fase5-doc-summary` |
| `/tmp/luna-f5h/wt` | `c0c3c82` | `wip/fase5-ops-service` |
| `/tmp/luna-f5i/wt` | `81af60f` | `wip/fase5-leak-state-growth` |
| `/tmp/luna-r4/wt` | `594247b` | `wip/sec-sqli-r4m` |

## B. Reproducer: VERIFICADO; suficiência de preservar o nome: REFUTADA

Os testes foram escritos antes da correção. Primeira execução: `6 failed, 2 passed in 0.27s`. Acrescentado o caminho real sem mocks: `7 failed, 3 passed in 0.48s`.

Falhas esperadas: mudança de corpo, default, argumentos, decorador, `add=None`, snapshot histórico sem estrutura e integração real com corpo alterado. Os controlos de formatação/docstring passaram. Os testes vermelhos originais não foram enfraquecidos.

Output determinante antes da correção:

```text
AssertionError: ([{'check': 'comportamento:calc.py', 'level': 'content',
 'ok': True, 'detail': '... subtract(a, b) ... — probe positivo'}], [])
test_real_validate_verify_gate[True]:
result['status'] = 'VERIFIED'
gate['completion_state'] = 'COMPLETE'
detail = '... subtract(a, b) ... — 5 amostras conferem'
7 failed, 3 passed in 0.48s
```

O segundo caso executa o probe real, sem substituir sandbox, interpretador de resultados, validate, verify_goal ou gate. XML com traces completos: `/tmp/luna-preservacao-20261027/baseline.xml`.

## C. Implementação: VERIFICADA

- `agent/code_behavior_qa.py`: `public_structure` produz hashes de AST normalizada, versionados, de funções públicas síncronas/assíncronas e métodos qualificados. Preserva corpo, assinatura, annotations, defaults e decoradores. Retira posições, comentários e docstrings, incluindo docstrings de definições aninhadas. `public_defs` reconhece também async ao nível do módulo, mantendo nomes adequados ao probe existente.
- `agent/validation.py`: regista estrutura inicial e exige a comparação antes de aceitar o positivo da classe A. Compara a mesma cópia que o probe executa, antes da execução. Contexto local separado conserva imports, globais, classes e funções privadas; alterações nesse contexto retiram prova positiva. Definições duplicadas, condicionais ou rebindings estáticos ambíguos são insuficientes. Uma refutação independente continua a ter prioridade. O ramo `estado_limitado` não recebe esta restrição AST.
- `tests/test_function_preservation.py`: reproducer inicial e matriz unitária/de integração. Casos reais até ao gate incluem defaults, argumentos, decoradores, async, métodos, rebindings, imports, globais, docstrings e snapshots históricos.
- `.claude/NOTAS.md`: nota durável acrescentada; histórico anterior mantido.
- Este relatório: evidência, comandos, falhas e limites para revisão.

A adaptação de `395785d` evita quatro problemas da versão anterior: hashes parciais não contam como suficientes; a comparação usa a cópia executada; async/métodos não ficam silenciosamente fora da prova; alterações locais do contexto não são confundidas com estrutura de funções preservada. Não houve cherry-pick nem alteração ao commit de referência.

## D. Prova estrutural: VERIFICADA; garantia comportamental completa: NÃO TESTADA

Igualdade de AST demonstra igualdade lexical normalizada das funções previamente registadas, exceto a função explicitamente pedida para alteração. A identidade inclui nomes qualificados em classes. Uma alteração estrutural é observável, mas não prova, por si, uma regressão funcional: duas implementações diferentes podem ser semanticamente equivalentes.

Uma estrutura igual também não prova semântica: dependências externas, estado global em execução, efeitos de imports, decoradores/defaults, resolução dinâmica, monkeypatching, introspeção de `__doc__` e ordem/efeitos de execução podem alterar comportamento sem alterar o corpo original. A prova compara código, não o universo de estados possíveis. A mensagem positiva explicita «equivalência semântica e dependências externas não demonstradas».

| Evidência | Tratamento |
|---|---|
| Probe refuta o comportamento pedido | Check negativo; `FAILED` no gate |
| AST diferente, contexto alterado, snapshot antigo/incompleto ou ambiguidade | Limitação explícita; ausência de check positivo; `INSUFFICIENT`/`UNCERTAIN` nos casos testados |
| Estrutura igual e probe positivo | Check comportamental positivo limitado às amostras e à prova estrutural |
| Todos os critérios aplicáveis verificados pelos mecanismos do gate | `COMPLETE`, sem transformar a prova lexical em garantia semântica universal |

Não se migram snapshots antigos inventando uma referência a partir do ficheiro editado. Um módulo anteriormente ausente não tem funções pré-existentes a preservar.

## E. Integração: VERIFICADA

Os testes reais estabelecem os requisitos com `establish_goal`, capturam o snapshot, editam a fixture, executam `validate`, recolhem evidência com `gather_evidence`, chamam `verify_goal` e consultam `gate_completion`. Não alteram o código do gate nem criam uma segunda autoridade de conclusão.

Depois da correção: controlo correto/docstring produz `VERIFIED` e `COMPLETE`; adversários estruturais e snapshot histórico produzem `INSUFFICIENT` e `UNCERTAIN`; função pedida errada continua `FAILED`. Um PASS global da validação por outras verificações não supre o critério comportamental sem a sua evidência.

## F. Testes: VERIFICADOS no âmbito; suite de áudio: PARCIAL

Todos os comandos pytest foram executados no novo worktree com o prefixo de isolamento abaixo. Usa o Python/pytest já instalado no venv original, montado só de leitura; não instala dependências nem executa o Python da fixture fora do bwrap.

```bash
bwrap --unshare-net --unshare-ipc --unshare-pid \
  --ro-bind / / --dev /dev --proc /proc \
  --bind /tmp/luna-preservacao-20261027 /tmp/luna-preservacao-20261027 \
  --setenv AI_STATE /tmp/luna-preservacao-20261027/state \
  --setenv TMPDIR /tmp/luna-preservacao-20261027/tmp \
  --setenv XDG_CACHE_HOME /tmp/luna-preservacao-20261027/cache \
  --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTEST_DISABLE_PLUGIN_AUTOLOAD 1 \
  --setenv AI_MEMORY 0 --setenv AI_DOCUMENTS 0 --setenv AI_RAG 0 --setenv AI_MCP 0 \
  -- /home/elromeu/ai/.venv/bin/python -m pytest SELECAO \
  -q -p no:cacheprovider --basetemp=TEMPORARIOS --junitxml=XML
```

Substituições reais, todos os caminhos relativos a `/tmp/luna-preservacao-20261027` nas colunas de temporários/XML:

| Seleção | Temporários / XML | Resultado |
|---|---|---|
| `tests/test_function_preservation.py`, 8 casos antes do fix | `reproducer`, sem XML | 6 failed, 2 passed, 0.27s |
| Mesmo ficheiro, 10 casos antes do fix | `baseline-real` / `baseline.xml` | 7 failed, 3 passed, 0.48s |
| Os mesmos 10 após o fix | `fixed` / `fixed.xml` | 10 passed, 0.44s |
| Matriz expandida | `structural` / `structural.xml` | 39 passed, 0.77s |
| Preservação + comportamento + 5J + M29 + quality_gates | `regression` / `regression.xml` | 239 passed, 5 failed, 9 subtests passed, 8.77s |
| Seleção final abaixo | `final` / `final.xml` | 312 passed, 5 deselected, 9 subtests passed, 9.06s |
| Mesma seleção com asserção explícita sobre state | `final-state` / `final-state.xml` | 312 passed, 5 deselected, 9 subtests passed, 9.11s |

Seleção final funcional:

```text
tests/test_function_preservation.py
tests/test_code_behavior_qa.py
tests/test_fase5j_leak_state.py
tests/test_fase5l_assertion_proof.py
tests/test_m29_verification.py
tests/test_gate_sem_prova.py
tests/test_quality_gates.py
-k 'not TestTranscricaoConteudo'
```

A auditoria do ambiente foi depois separada dos testes funcionais, para não exigir um filesystem só de leitura a quem execute normalmente a suite do repositório. Última execução acrescenta `/tmp/luna-preservacao-20261027/test_execution_isolation.py` à seleção, usa `review-final` e `review-final.xml`: **312 passed, 5 deselected, 9 subtests passed in 9.25s**, rc 0. São 311 testes funcionais e uma auditoria de isolamento. O ficheiro novo de preservação contém 44 casos, todos incluídos nesta execução.

Falhas fora do âmbito, sem ocultação: incluí indevidamente testes de transcrição que requerem modelos ausentes. Falharam estes cinco métodos de `TestTranscricaoConteudo`:

```text
test_audio_conhecido_com_referencia_certa
test_referencia_que_nao_bate_falha
test_sem_referencia_declara_nao_verificado
test_silencio_nao_e_transcricao
test_timestamps_e_idioma_presentes
huggingface_hub.errors.LocalEntryNotFoundError:
Got: ConnectError: [Errno 101] Network is unreachable
cannot find the appropriate snapshot folder ... on the local disk
```

O segundo teste também esperava `CONTEÚDO ERRADO`, mas recebeu a falha de carregamento. Traces completos em `regression.xml`. Causa observada: modelos não disponíveis localmente e rede bloqueada, não carga ambiental. Não foram descarregados modelos, não se abriu a rede e não se alteraram testes de áudio. Foram excluídos nominalmente na revalidação por estarem fora do impacto da correção. A suite completa de milhares de testes não foi executada.

Estimativa prévia para seleção: menos de 1 GiB de RAM, execuções limitadas pelos timeouts existentes; não foi medido pico RSS. Evidência/temporários ocuparam cerca de 3.2 MiB antes da última execução. As suites selecionadas terminam em cerca de nove segundos. `git diff --check` passou. Revisão estática independente encontrou comentários de tipos indevidamente conservados; corrigido para `ast.parse(fonte)` e acrescentado teste específico de `type: ignore` e mudanças de linha, revalidado.

## G. Segurança e preservação: VERIFICADAS com os limites de auditoria abaixo

Inventário de escrita efetiva antes dos testes: `AgentConfig.ensure()` cria estado/tasks/logs/checkpoints/authorization/governor sob AI_STATE; runtime/testes criam outros subdiretórios sob o estado da fixture; pytest, cópias de prova, harnesses, py_compile, probes, segredos efémeros de HMAC e ficheiros de media escrevem sob a área temporária. O segredo efémero do probe é gerado pelo próprio teste, não uma credencial do utilizador. Os caminhos foram inspecionados em config, validation, tools e fixtures; a fronteira de montagem cobre ainda eventuais caminhos não antecipados.

Raiz, venv, checkout original e novo worktree só de leitura durante pytest. Único bind gravável de ficheiros persistentes: `/tmp/luna-preservacao-20261027`; `/dev` e `/proc` são montagens privadas para execução. AI_STATE e TMPDIR são caminhos exclusivos, cache pytest desativada, bytecode do processo pytest desativado, plugins externos desativados; configurações partilhadas não são graváveis. Cópias e harnesses usam TMPDIR ou o workspace temporário da fixture, sem escrever no código entregue. A auditoria verifica `ST_RDONLY` também em `/home/elromeu/ai/state`, além da raiz dos dois checkouts, e ausência de rotas em `/proc/net/route`.

Rede cortada por namespace antes de iniciar Python; IPC/PID isolados. Não foram estabelecidas ligações a Ollama, Qdrant, MCP, UM790, Internet ou outros serviços externos. Houve tentativas bloqueadas do carregador de modelos de áudio: ausência de tentativas é uma afirmação REFUTADA, enquanto ausência de ligação externa bem-sucedida é VERIFICADA pela fronteira de rede e pelos erros observados. Não houve fallback para executar probes sem sandbox. O teste local inicial do bwrap falhou por NETLINK_ROUTE; foi repetido com autorização específica, sem mudar a proteção global.

Os testes não podiam escrever em `~/ai/state`, independentemente de AI_STATE. As edições da implementação foram feitas exclusivamente no worktree novo; evidência de execução em `/tmp`. Não foram alterados hooks, configurações MCP, serviços nem ambientes externos. A criação do worktree usou `-c core.hooksPath=/dev/null` apenas nesse comando, sem alterar configuração persistente. Não houve comandos de rede, prune/reset/clean/merge/cherry-pick/commit/push.

Limite da auditoria: não foi feito tracing global de todas as syscalls nem comparado byte a byte o estado mutável de processos alheios à sessão. A prova de não escrita dos testes assenta na montagem só de leitura, nas asserções de auditoria e na seleção dos caminhos graváveis; não numa comparação incompleta de timestamps. Os registos de worktree foram comparados por caminho, branch, HEAD e condição prunable. Os ausentes não permitem inspecionar working files inexistentes. Os refs e working files rastreados originais mantiveram-se; o conteúdo dos dois ficheiros não rastreados não foi lido para produzir hashes.

## H. Limitações: PARCIAL; observação independente de leak_py: NÃO TESTADA

Esta correção não prova equivalência semântica nem substitui observação independente de estado. `leak_py` conserva o modelo benigno Fase 5L: os testes conhecidos de monkeypatch de `len` e subclasses invisíveis continuam a reproduzir os falsos positivos aceites nessa fronteira. Não são apresentados como resolvidos.

A interpretação de pedidos continua no âmbito existente: feature aritmética num módulo de topo. Métodos/async são protegidos como código pré-existente, não acrescentam uma nova gramática de pedidos. Definições condicionais, imports estrela e certas estruturas ambíguas ficam sem prova, de forma conservadora. Snapshots de outras versões requerem nova captura anterior à edição; não há migração retroativa.

Não se prova estado do workspace depois da validação se houver alterações posteriores, nem completude para todos os programas Python. A suite integral, dependências externas reais e testes de áudio com modelos disponíveis ficam NÃO TESTADOS nesta entrega. Não há bloqueio conhecido da correção dentro do âmbito validado.

## I. Git: VERIFICADO

Worktree novo: `/home/elromeu/ai-worktrees/fase5-preservacao-funcoes`.
Branch nova: `fix/fase5-preservacao-funcoes-ast`.
HEAD final: `81af60fb6e757093527c53f928d298673575343e`, igual à base pedida, sem novo commit.

Diff de código: `agent/code_behavior_qa.py` (+72/-1), `agent/validation.py` (+44/-3). Acrescentam-se testes, nota durável e relatório. `git diff --check` sem output/rc 0. Estado esperado: três ficheiros rastreados modificados e dois ficheiros novos não rastreados. Não há staging.

`evolution/agentic-master-2026-09-28` permanece em `f20038c`; `wip/fase5-leak-state-growth` em `81af60f`; `wip/fase4-bottleneck1`/`395785d` inalterados. Existem agora 14 registos: os 13 anteriores mais o novo. Sem commit, push, merge ou reescrita de histórico.

## J. Próxima ação: VERIFICADA no âmbito da revisão

Pronta para revisão independente do diff e repetição da seleção hermética. Já houve revisão estática por agente separado; não substitui a revisão de aceitação do responsável do projeto. Falhas de áudio registadas, fora do âmbito, não corrigidas nem ocultadas. Sem autorização para commit/push/merge e sem execução dessas ações.


## K. Aditamento P0/P1, 2026-10-28: CORRIGIDO — PRONTO PARA NOVA REVISÃO INDEPENDENTE

Este aditamento substitui as conclusões de suficiência estrutural e cache das secções C–J para a versão anterior. O relatório anterior e os seus resultados ficam preservados como histórico, não como aprovação desta implementação. Não foi encontrado um relatório adversarial separado no worktree; os quatro defeitos do pedido foram usados como especificação, acrescidos dos contraexemplos encontrados na revisão desta sessão. Não há aprovação para integração.

### K.1 Matriz antes/depois

Os oito casos iniciais foram escritos e executados ANTES de modificar a implementação. Todos falharam porque continuavam a obter VERIFIED. XML completo: `/tmp/luna-preservacao-20261027/p0p1/before.xml`.

| Defeito | Reprodução anterior | Resultado corrigido |
|---|---|---|
| P0-1 cache obsoleta | VERIFIED persistia após snapshot insuficiente ou validação ausente | Evidência invalidada; sem VERIFIED nem COMPLETE; gate direto e recuperação também bloqueiam |
| P0-2 ordem perdida | `add(a=x)` mudava de posição entre atribuições, sem perder VERIFIED | Sequência de definições/instruções conservada; INSUFFICIENT/UNCERTAIN |
| P0-3 efeitos novos | `abs` novo, decorador com rebinding, default e annotation executáveis obtinham VERIFIED | Ausência de prova; INSUFFICIENT/UNCERTAIN |
| P1-4 método omitido | Remover hash de C.add alterava ambos os mapas por aliasing e permitia VERIFIED com método modificado | Dicionários/listas independentes e inventário completo obrigatório; INSUFFICIENT/UNCERTAIN |

Output determinante anterior: `assert result["status"] != "VERIFIED"` falhou nos oito casos; `8 failed in 0.74s`. As asserções de gate dos testes iniciais ficavam depois desta asserção. O novo controlo da colisão do marcador chegou explicitamente ao gate: `AssertionError: assert 'COMPLETE' != 'COMPLETE'`, `1 failed in 0.43s`, em `marker-before.xml`.

### K.2 Ficheiros e estratégia

- `agent/code_behavior_qa.py`, `public_structure`: estrutura v2 com sequência de contexto e marcadores internos `PublicDefinition`, impossíveis de gerar por parsing de código Python. Conserva posições relativas no módulo e nas classes sem depender de números de linha. Um literal como `'definition:add'` já não pode fazer-se passar por definição. O inventário qualificado é calculado numa travessia independente, ANTES da mutação da AST para extrair hashes. O contexto tem digest da lista canónica de elementos. Acesso explícito a `__doc__` retira prova, pois nesse caso as docstrings podem ser observáveis.
- `agent/validation.py`, `behavior_targets_snapshot`: cópias independentes dos hashes e inventários. `_preservation_limitation`: exige versão, tipos, inventário canónico completo, correspondência exata entre inventários/hashes/metadata de definições, hashes SHA-256 válidos e consistência do contexto. Compara a cópia usada pelo probe. Alterações aos símbolos preservados retiram prova; uma refutação independente não é transformada em sucesso.
- `behavior_checks` e `behavior_proof_ref`: identidade aleatória por observação e referência `behavior-v2:<sha256>` ligada à task, pedido, obrigação, workspace, snapshot inicial e manifesto de TODOS os ficheiros regulares copiados, incluindo dependências/dados locais. Calculada antes de escrever o harness/segredo na cópia. Caches Python/pytest, `.git`, symlinks e credential stores ficam fora da cópia; `.env` e variantes também são excluídos. Não foi lido/copiado qualquer ficheiro de credenciais nesta sessão.
- `agent/verification.py`: `_current_behavior_evidence` exige correspondência única na validação ACTUAL, incluindo identidade da observação, referência, nível e veredicto; pede a `validation.py` a recomputação da ligação às fontes atuais. Não executa probes nem implementa I/O de ficheiros. `_behavior_revision`, `_store`, `is_stale`, `cached` e `invalidate_changed_content` preservam o vínculo na cache, inclusive quando o resultado anterior era insuficiente. `verify_criterion` filtra evidência antiga apresentada diretamente; `verify_goal` invalida antes de consultar cache. `gate_completion` invalida antes de agregar, mesmo sem chamada prévia do runtime. `gather_evidence` não promove checks históricos ou malformados.
- `tests/test_function_preservation_p0p1.py`: regressões reais, sem mocks do produtor, verificador ou gate; cache, recuperação autenticada com TaskStore temporário, identidade, dependência local, inventário e efeitos de definições. `tests/test_code_behavior_qa.py`: o teste antigo de autoridade positiva passou a obter evidência do produtor real em vez de construir um check sem proveniência. A expectativa VERIFIED foi mantida. Os testes anteriores de preservação foram mantidos.
- `.claude/NOTAS.md`: decisão/invariantes atualizados por adição, preservando o histórico. Este relatório recebe apenas o presente aditamento.

### K.3 Contrato conservador para adições

A função nova tem de ser pública ao nível do módulo, com cabeçalho sem decoradores, annotations, type parameters ou defaults não literais. O corpo normalizado é um único return aritmético, fechado sobre os argumentos, sem chamadas, acesso a atributos/subscritos, global/nonlocal ou bindings adicionais. Não se permitem nomes novos referenciados pelo código antigo. Novos métodos são rejeitados conservadoramente. A mesma restrição cobre a função pedida se já existia e foi modificada.

Chamadas, imports, reflexão, cabeçalhos antigos executáveis ou instruções de módulo/classe com acesso dinâmico no original impedem aceitar adições. Isto inclui aliases de globals importados de builtins e chamadas a helpers cujo efeito não é analisado. Assim, nem a AST individual de add nem a ausência de efeitos no cabeçalho novo bastam para provar preservação.

Continuam aceites: add original aritmético, adição simples de subtract, várias funções aritméticas simples como square, comentários, espaços/linhas/parênteses equivalentes e docstrings sem acesso explícito observável no módulo. Continuam FAILED os probes que refutam a operação pedida. Foram bloqueados sombreamento de abs, rebinding por decorador/default/annotation, globals/global no corpo novo, alteração de métodos sync/async, movimento entre atribuições no módulo/classe e colisão entre literal e marcador.

São recusados também casos potencialmente legítimos: novas funções anotadas, decoradas, com chamadas ou defaults não literais; adições a originais com imports/chamadas, novos métodos e construções ambíguas. Recusa significa limitação/ausência de prova, não refutação semântica.

### K.4 Cache e checkpoints

Uma referência estável isolada não basta: o check atual tem de conservar a identidade da observação que a produziu, e a ligação às fontes/snapshot é recomputada. Revalidar os mesmos bytes produz outra identidade: apresentar a evidência anterior não prova a nova observação. Mudar identidade da task, validação, snapshot, módulo ou dependência local invalida a conclusão. Remoção de evidência não reutiliza VERIFIED. FAILED pode ser substituído por prova válida após reparação e nova validação; ausência posterior fica UNCERTAIN.

Checks históricos sem `behavior-v2`, resultados sem revisão comportamental e snapshots estruturais v1/incompletos não sustentam o novo requisito. É necessária referência inicial suficiente, não uma reconstrução a partir do código já editado. Checkpoints atuais compatíveis continuam a dar COMPLETE após save/load real; checkpoints com evidência incompatível deixam de o permitir. Não foi alterado o formato/autenticação do TaskStore. Provas de existência/conteúdo não relacionadas mantêm o comportamento e a cache; há teste que conserva a mesma entrada independente ao retirar a validação comportamental.

O manifesto abrange toda a cópia: alterar um ficheiro copiado pode invalidar esta prova mesmo quando o ficheiro não foi importado. É uma escolha conservadora para não inventar resolução de dependências. O trabalho é limitado aos 200 ficheiros/2 MB já impostos à cópia; consultas de cache/gate passam a reler estas fontes.

Aliasing ou inconsistência de um snapshot em memória NÃO constitui exploração de um checkpoint autenticado. O selo HMAC do checkpoint protege o payload persistido; esta correção valida a suficiência do payload e a compatibilidade com a observação atual. Não pretende resistir a um atacante que possa forjar o próprio estado interno do harness ou disponha da chave de autenticação do store.

### K.5 Execuções e falhas preservadas

Todos os pytest correram com o prefixo bwrap da secção F, sem rede/IPC/PID partilhados, raiz só de leitura e única área persistente gravável em `/tmp/luna-preservacao-20261027`. Sem downloads, instalação ou modelos de áudio. Evidência abaixo em `/tmp/luna-preservacao-20261027/p0p1/`.

| XML | Resultado real | Tratamento |
|---|---|---|
| before.xml | 8 failed | Quatro defeitos reproduzidos antes da implementação |
| after.xml | 52 passed | Primeira correção |
| behavior.xml | 1 failed, 163 passed, 9 subtests passed | Snapshot com chaves de tipos mistos causava TypeError no JSON; corrigido com limitação explícita |
| suites.xml | 2 failed, 584 passed, 159 subtests passed | Import pathlib violava contrato arquitetural; I/O ficou no produtor, expectativas mantidas |
| suites-final.xml | 2 failed, 588 passed, 159 subtests passed | Checks None/[None] expunham leitores antigos; gate bloqueia estrutura inválida |
| validated.xml | 36 failed, 693 passed, 210 subtests passed | Reconstrução manual do dump incluía campo vazio omitido por Python 3.14; substituída por contexto canónico JSON |
| focused.xml | 134 passed, 9 subtests passed | Revalidação da representação corrigida |
| final.xml | 1 failed, 729 passed, 213 subtests passed | Só a experiência de mutação de inventário falhou: segunda defesa bloqueou o mutante simples |
| marker-before.xml | 1 failed | Bypass adicional do marcador reproduzido antes de o corrigir |
| focus-v2.xml | 141 passed, 9 subtests passed | Marcador corrigido, identidade por observação e quatro experiências de mutação |
| acceptance.xml | 736 passed, 213 subtests passed, 29.98s | Seleção final, todas as correções presentes |

Os XML contêm os traces completos. Saídas representativas das falhas intermédias: `TypeError: '<' not supported between instances of 'int' and 'str'`; `AssertionError: 'pathlib' unexpectedly found`; `TypeError: 'NoneType' object is not iterable`; `AttributeError: 'NoneType' object has no attribute 'get'`; controlos legítimos `INSUFFICIENT != VERIFIED` durante o erro do contexto; mutante simples de inventário `assert 0 == 1`, pois o teste adversarial continuava a passar sob a defesa adicional. Todas estas falhas tiveram correção/revalidação na seleção final. Uma execução bwrap inicial foi bloqueada por `Failed to create NETLINK_ROUTE socket: Operation not permitted`; repetiu-se com o mesmo isolamento e a autorização de comando existente/específica, sem fallback desprotegido.

A seleção final, após o prefixo da secção F, foi:

```bash
/home/elromeu/ai/.venv/bin/python -m pytest \
 tests/test_function_preservation_p0p1.py tests/test_function_preservation.py \
 tests/test_code_behavior_qa.py tests/test_fase5j_leak_state.py \
 tests/test_fase5l_assertion_proof.py tests/test_m29_verification.py \
 tests/test_m29_adversarial.py tests/test_m29_1_adversarial.py \
 tests/test_m36_2_content_proof.py tests/test_m36_3a_recovery.py \
 tests/test_m36_3b_recovery_intelligence.py tests/test_l6_hardening.py \
 tests/test_l6_long_horizon.py tests/test_ce4_durable_save.py \
 tests/test_m35_requirements.py tests/test_m35_completion.py \
 tests/test_m36_completion_contract.py tests/test_m36_1_w1_w6.py \
 /tmp/luna-preservacao-20261027/p0p1/test_mutation_sensitivity.py \
 /tmp/luna-preservacao-20261027/p0p1/test_isolation.py \
 -q -p no:cacheprovider \
 --basetemp=/tmp/luna-preservacao-20261027/p0p1/acceptance \
 --junitxml=/tmp/luna-preservacao-20261027/p0p1/acceptance.xml
```

Mutações: cópias descartáveis de agent/ e do teste real em /tmp, executadas no mesmo bwrap. Reverter verification.py à base reintroduziu o defeito de cache; retirar comparação de layout reintroduziu perda de ordem; retirar segurança das definições reintroduziu efeitos novos. Reintroduzir apenas aliasing/retirar inventário não bastou para produzir positivo, porque o método omitido aparecia como adição não permitida. O mutante composto também retirou essa defesa para reproduzir as condições anteriores; foi detetado pelo teste real do método. Quatro experiências finais passaram ao confirmar falhas ASSERTIVAS dos testes nos mutantes, não erros de importação. Logs: `mutation-cache.log`, `mutation-order.log`, `mutation-effects.log`, `mutation-inventory.log`. Nenhuma mutação tocou o código do worktree.

### K.6 Isolamento e Git

HEAD inicial/final: `81af60fb6e757093527c53f928d298673575343e`. Branch: `fix/fase5-preservacao-funcoes-ast`. Alterações anteriores preservadas. Sem staging, commit, push, merge, rebase, reset, clean ou prune; nenhum hook foi reativado.

`git worktree list --porcelain` e todos os refs locais de branches foram guardados antes/depois em `worktrees.before`, `worktrees.final`, `refs.before`, `refs.final`. Ambos os cmp terminaram rc 0, byte a byte. Mantêm-se 14 registos, incluindo o worktree atual; os 13 anteriores e os branches principais permanecem iguais. Não foram alterados outros worktrees, HUD ou AICO pelos comandos desta sessão, nem contactado o UM790.

`test_isolation.py` confirma montagens só de leitura para /, este worktree e `/home/elromeu/ai/state`; só existe interface lo, sem rota externa; estado/cache/tmp apontam à área isolada; AI_MCP/AI_MEMORY/AI_RAG/AI_DOCUMENTS=0. Assim os processos dos testes não podiam escrever no estado protegido nem estabelecer ligação de rede externa bem-sucedida. As edições fora do bwrap limitaram-se ao worktree e à área /tmp indicada. Não se executaram ferramentas de rede, comandos de ativação de serviços, instalações ou modelos de áudio. Não foi necessário ler `.env`, credenciais ou sessões. Nenhum dado do projeto foi enviado para serviços externos por estas ferramentas.

Limite da evidência: não se fez tracing global de syscalls nem auditoria byte a byte de ficheiros de HUD/AICO ou de processos alheios. A conclusão é sobre a execução desta tarefa, as montagens verificadas e os registos Git comparados, não sobre toda a atividade concorrente do host.

`git diff --check`: rc 0, sem output. Estado final previsto: cinco rastreados modificados (`.claude/NOTAS.md`, três módulos de agent e `tests/test_code_behavior_qa.py`) e três não rastreados (relatório e duas suites de preservação). Nada staged.

### K.7 Limites e próxima revisão

Aprovação dos testes não demonstra equivalência semântica geral. A prova cobre AST normalizada, sequência de definição, inventário e o subconjunto estático descrito, junto das amostras do probe. Não constrói um interpretador Python. Não garante dependências externas/ambiente mutável, efeitos de operadores em objetos arbitrários, introspeção indireta universal ou ausência de TOCTOU após a última leitura. A comparação individual estável de ficheiros não é um snapshot transacional de todo o filesystem. Ausência de funções originais continua a ser caso vacuamente sem preservação prévia.

A fronteira benigna de `estado_limitado`/leak_py mantém-se: monkeypatch de len e subclasses invisíveis continuam limites conhecidos, cobertos pelos testes existentes, não defeitos resolvidos por esta entrega. A suite integral, modelos reais, áudio e serviços externos não foram executados. As recusas conservadoras de Python legítimo são deliberadas e não se confundem com semântica refutada.

Houve revisão adversarial separada durante a implementação: encontrou corpo novo com efeitos, dependência local, reflexão por alias, docstrings observáveis, estruturas malformadas e colisão do marcador. Os contraexemplos foram incorporados e corrigidos. A última inspeção não encontrou bloqueadores concretos adicionais. Isto não substitui uma nova revisão independente de aceitação.

Veredicto: **CORRIGIDO — PRONTO PARA NOVA REVISÃO INDEPENDENTE.**
