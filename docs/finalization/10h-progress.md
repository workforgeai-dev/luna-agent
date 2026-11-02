# LUNA — Missão de finalização (10 h) — progresso

Atualizado: 2026-11-02

## Estado inicial (medido, não assumido)

- Repositório: `/home/elromeu/ai` (não é o AICO).
- Branch: `evolution/agentic-master-2026-09-28`.
- HEAD: `f20038c`.
- Worktree: 2 ficheiros não rastreados pré-existentes (`RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md`,
  `mcp/registry.json.tmp`) — preservados, não tocados.
- Suite completa (primeira medição):
  `7682 passed, 31 skipped, 3471 subtests passed, 2 failed` em 623 s.
- Ollama: 7 modelos instalados. Serviços `luna-rag-sparse` e `luna-rag-rerank` ativos.
- Qdrant (127.0.0.1:6333): **em baixo** (Connection refused).
- Perfil de energia do sistema: **power-saver**, governor `powersave`, ~1.9 GHz.

## Mapa de conclusão (síntese)

| Área | Estado | Evidência |
|---|---|---|
| Ciclo do agente (planear→executar→validar→concluir) | VERIFIED por testes | 7682 testes, incl. runtime/planner/validation |
| Verificador SQLi (`sec_sqli`) | VERIFIED (correção) | 169 testes + 260 subtests, bateria de mutação |
| Verificador SQLi (desempenho) | PARTIALLY VERIFIED | 2 testes de tempo falham sob power-saver |
| Memória/RAG | BLOCKED (ambiente) | Qdrant em baixo; promoção falha com erro honesto |
| Execução real com modelo | BLOCKED (ambiente) | timeout de carregamento (265 s no 8B) sob power-saver |
| Deep/dark web | BLOCKED (por desenho) | sem isolamento; não simulado |
| Segurança de ferramentas (paths/shell/policy) | VERIFIED por testes | suite de tools/policy, sec-reviews anteriores |
| Observabilidade / evidências | VERIFIED | `state/logs/*.jsonl`, NOTAS, docs/ |
| Documentação | PARCIAL | extensa, mas dispersa e com secções históricas |

## Achados concretos desta missão

1. **Duas falhas de suite são ambientais, não regressões.** A/B contra `1056cb4`
   (commit anterior ao último bloco) mostra o mesmo custo (~4,4 s com o CPU a 1,9 GHz;
   ~7 s em pico de throttling). Causa: governor `powersave`. Não alterei a configuração do
   sistema nem os limites dos testes.
2. **Otimização do verificador SQLi (mantida).** `_Analise.__init__` percorria a árvore três
   vezes (`ast.walk` + `_ligados` + `_docstrings`). Agora há um único percurso BFS que constrói
   a lista de nós e os mapas, e `_ligados`/`_docstrings` reutilizam essa lista. Ganho ~10% no
   caso patológico de 256 KB; 169 testes + 260 subtests do verificador continuam verdes.
3. **Fluxo real não validável neste ambiente.** `qwen3.6:35b-a3b` e `qwen3-vl:8b` deram
   timeout no agente; medição direta ao Ollama: 8 tokens em 33 s e 265 s respetivamente.
   O router falhou de forma honesta (`NO_FALLBACK_AVAILABLE`), listando os candidatos
   rejeitados e a razão. Os GENERAL SECONDARY do catálogo (`gpt-oss:20b`, `qwen3:4b`) não
   estão instalados; `qwen3.8:27b` está RETIRED.
4. **Qdrant em baixo** degrada memória/RAG mas não aborta a tarefa: o erro é registado como
   `[infrastructure]` e o pedido continua.

## Decisões

- Não alterar o perfil de energia nem o governor (fora do âmbito e afeta a máquina).
- Não enfraquecer os limites dos testes de desempenho.
- Não instalar modelos nem arrancar serviços externos sem autorização.
- Manter apenas a otimização de código, por ser correta e testada.

## Próxima tarefa prioritária

- Com o perfil `performance` e Qdrant ativo, repetir o fluxo real de ponta a ponta e os dois
  testes de tempo. Sem isso, a validação fica em B.

---

# Missão 2 — validação operacional (2026-11-02, continuação)

## Bloqueios resolvidos

1. **Ollama — causa medida.** Com 52 GB livres e sem modelos residentes: `qwen3-vl:8b` carrega
   em 4,5 s e gera a 46 tok/s; `qwen3.6:35b-a3b` carrega em 11,6 s e gera a 91 tok/s, ambos
   100% em VRAM (`size_vram == size`). As medições anteriores (33 s e 265 s para 8 tokens)
   foram **pressão de memória/evicção** entre dois modelos grandes residentes ao mesmo tempo,
   não o modelo nem a GPU. Repetido com descarga entre modelos: estável.
2. **Qdrant recuperado.** Container local `luna-qdrant` estava `Exited (143)` há 12 dias.
   Volume `luna-qdrant` intacto; `podman start luna-qdrant` → health OK.
   Coleções: `ai_memory` (590 pontos), `kb_hybrid` (25 703), `ai_skills`, `m35_skills`.
   Serviços `luna-rag-sparse` (8092) e `luna-rag-rerank` (8091) ativos.
3. **Memória/RAG provados por execução** (não só health check): `MemoryStore.add` →
   `search` devolveu o chunk → `forget` → 0 resultados.

## Fluxo real ponta a ponta

Duas tarefas reais, modelo `qwen3.6:35b-a3b`, sem mocks:

| Tarefa | Resultado |
|---|---|
| escrever `resposta.txt` com `LUNA_OK` e ler | `COMPLETED`; `write_file` + `read_file`; validação por **existência** (`conteúdo não verificado`, honesto) |
| escrever `prova.txt` com o conteúdo `LUNA_OK_42` | `COMPLETED`; `✓ conteudo:prova.txt#has_text:luna_ok_42 [content]`; **PASS (conteúdo verificado)** |

A segunda forma ("com o conteúdo X") é a que o parser de obrigações reconhece; "texto exato X"
não produz regra decidível e o sistema diz isso explicitamente em vez de fingir prova.

## PRIMARY/SECONDARY

- PRIMARY GENERAL `qwen3.6:35b-a3b` (22 GB, instalado).
- SECONDARY `gpt-oss:20b` (14 GB) e `qwen3:4b` (3 GB): **não instalados**.
- `qwen3.8:27b` RETIRED (instalado, 22 tok/s).
- `NO_FALLBACK_AVAILABLE` mantém-se explícito e seguro.
- Recomendação (requer autorização): instalar `qwen3:4b` como fallback leve.

## Suite final (Missão 2)

```
2 failed, 7713 passed, 3471 subtests passed in 723.95s (0:12:03)
```

- **0 skipped** (antes: 31). Os testes de RAG/memória que dependiam do Qdrant passaram a
  correr: +31 testes reais.
- As 2 falhas são as mesmas de tempo em `tests/test_sqli_qa.py`
  (`test_custo_por_profundidade`: 4,47 s vs 4; `test_chamadas_a_funcao_local_lineares`),
  reproduzidas também no commit base e condicionadas pelo governor `powersave`.

## Recomendação que exige autorização (não executada)

```
powerprofilesctl set performance        # ou: cpupower frequency-set -g performance
```
Impacto: mais consumo/calor na máquina inteira; reversível. Com o CPU a ~4,5 GHz os dois
testes de tempo ficam dentro do limite (o caso mede ~4,5 s a 1,9 GHz; o autor registou 2,5 s
no mesmo teste a plena velocidade). Sem esta alteração, a suite fica em B por um item
ambiental, não por defeito de código.

---

# Missão 3 — fiabilidade operacional (2026-11-02)

## Objetivos

| Objetivo | Estado |
|---|---|
| Fallback PRIMARY→SECONDARY (lógica) | VERIFIED por 70 testes determinísticos |
| Fallback real com SECONDARY instalado | **BLOCKED** (nenhum SECONDARY GENERAL instalado) |
| Execução multiagente `--team` | **VERIFIED** (2 tarefas reais, artefactos verificados no disco) |
| Controlos negativos (sem falso sucesso) | VERIFIED (2 tarefas → INCOMPLETE) |
| Persistência do Qdrant | **VERIFIED** (restart controlado; contagens idênticas; coleção de teste CRUD) |
| Arranque automático do Qdrant | PREPARADO, não ativado (requer autorização) |
| Benchmarks | VERIFIED (frio/quente, TTFT, 128/256 tokens, VRAM) |
| Estados do verificador | VERIFIED (30 testes; positivo e negativo reais) |
| Perfil de energia / testes SQLi | BLOCKED (requer autorização; experiência documentada) |

## Evidência-chave

- `--team` tarefa `8c1a8b90e500`: 4 papéis, `list_dir`+`write_file`+`read_file`,
  `COMPLETED`, `PASS (conteúdo verificado)`, `equipa.txt` 14 B sha256 `65f8683b…`.
- `--team` tarefa `841c60b1a459`: dois `write_file`, duas provas `has_text`,
  `alfa.txt`/`beta.txt` 6 B cada.
- Negativos: ficheiro inexistente → `INCOMPLETE`; `--budget steps=1` → `INCOMPLETE (FAIL)`
  com "2/4 critérios verificados".
- Qdrant: `podman restart` → health em 2 s; `ai_memory` 594, `ai_skills` 16 464,
  `kb_hybrid` 25 703, `m35_skills` 64 antes e depois; coleção de teste criada/lida/removida.
- Benchmarks (1 modelo residente): `qwen3-vl:8b` frio 7,73 s (TTFT 4,84 s, 44 tok/s),
  quente TTFT 0,03 s; `qwen3.6:35b-a3b` frio 16,01 s (TTFT 12,81 s, 74 tok/s),
  quente 3,25 s / 80,5 tok/s.

## Correção de terminologia

O código não tem os estados `VERIFIED`/`PARTIALLY_VERIFIED`. Tem `TaskState`
(`COMPLETED`, `INCOMPLETE`, `FAILED`, `CANCELLED`) e `ValidationVerdict`
(`PASS`, `EXECUTED`, `PARTIAL`, `FAIL`). `COMPLETED` **não** implica conteúdo provado; é a
`proof_note` que o diz ("existência verificada; conteúdo não verificado").
