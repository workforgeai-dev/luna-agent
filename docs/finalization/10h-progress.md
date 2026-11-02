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
