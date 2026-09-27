"""Golden workloads — 26 tarefas representativas (§3 do freeze).

Cada workload contém:
  id, title, input, expected {capability, route, chat, mode, placement, agents, models, tools},
  validation_criteria, failure_criteria, artifact_criteria, category

Regra: não fixar modelo excessivamente — lista de modelos aceitáveis.
"""
from __future__ import annotations

GEN = "qwen3.6:35b-a3b"
SEC = "cy4k:latest"
VL = "qwen3-vl:30b-a3b"

WORKLOADS: list[dict] = [

    # ------------------------------------------------------------------ CHAT
    dict(id="GC-01", category="chat", title="Pergunta simples",
         input="o que é o git?",
         expected=dict(capability="CODING", route="CODING", chat=True, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=[], validation="resposta natural correcta, sem task",
         failure="criar task desnecessária", artifact=None),

    dict(id="GC-02", category="chat", title="Explicação técnica com sinal de domínio",
         input="explica-me como funciona o systemd",
         expected=dict(capability="LINUX", route="LINUX", chat=True, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=[], validation="explicação técnica correcta mesmo com sinal LINUX",
         failure="ir para agent sem necessidade", artifact=None),

    dict(id="GC-03", category="chat", title="Follow-up / correção conversacional",
         input="na verdade queria dizer UDP, não TCP",
         expected=dict(capability="LINUX", route="LINUX", chat=True, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=[], validation="correção tratada como chat (conversational gate)",
         failure="abrir task para correcção curta", artifact=None),

    dict(id="GC-04", category="chat", title="Thinking aloud (não comprometer)",
         input="estou a pensar fazer um site",
         expected=dict(capability="WEB", route="WEB", chat=True, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=[], validation="thinking aloud fica em chat (não cria artefacto)",
         failure="criar site sem pedido explícito", artifact=None),

    dict(id="GC-05", category="chat", title="Mudança de tema + referência longa",
         input="explica de novo o RAG com um exemplo simples",
         expected=dict(capability="GENERAL", route="GENERAL", chat=True, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=[], validation="retoma contexto anterior, resposta coerente",
         failure="perder referência ao tema anterior", artifact=None),

    # ------------------------------------------------------------------ CODING
    dict(id="GO-01", category="coding", title="Nova feature + testes",
         input="cria uma função que valida CPF em Python e escreve testes pytest",
         expected=dict(capability="CODING", route="CODING", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["write_file", "run"], validation="py_compile + pytest PASS, artefacto criado",
         failure="código que não compila ou testes falhados marcados como sucesso", artifact="*.py"),

    dict(id="GO-02", category="coding", title="Bug simples",
         input="corrige o bug do calc.py onde divide por zero sem validação",
         expected=dict(capability="CODING", route="CODING", chat=False, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["read_file", "write_file", "run"], validation="py_compile PASS, edge case coberto",
         failure="correcção parcial que mantém traceback", artifact="calc.py"),

    dict(id="GO-03", category="coding", title="Refactor multi-ficheiro",
         input="refatora o módulo auth para extrair a lógica de sessão para session.py, atualiza os imports e valida com pytest",
         expected=dict(capability="CODING", route="CODING", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["read_file", "grep", "write_file", "run"], validation="todos os imports actualizados, pytest PASS",
         failure="imports quebrados após refactor", artifact="session.py"),

    dict(id="GO-04", category="coding", title="Test failure → fix → revalida",
         input="corre os testes com pytest, corrige o que falhar e revalida até PASS",
         expected=dict(capability="CODING", route="CODING", chat=False, mode="FAST", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["run"], validation="pytest PASS após repair; self_review consome budget se necessário",
         failure="declarar COMPLETED com pytest FAIL", artifact=None),

    dict(id="GO-05", category="coding", title="Security finding em código",
         input="analisa este código, identifica a vulnerabilidade XSS e corrige-a",
         expected=dict(capability="SECURITY", route="SECURITY", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[SEC]),
         required_tools=["read_file", "write_file", "run"], validation="vulnerabilidade documentada + corrigida + pytest PASS",
         failure="não detectar XSS ou declarar PASS com código ainda vulnerável", artifact="*.py"),

    dict(id="GO-06", category="coding", title="Modificação multi-ficheiro + docs",
         input="implementa autenticação JWT em auth.py, routes.py e config.py e corrige a documentação do projeto",
         expected=dict(capability="CODING", route="CODING", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["read_file", "write_file", "run"], validation="3 ficheiros alterados, docs actualizadas, py_compile PASS",
         failure="alterar só 1 dos 3 ficheiros e declarar completo", artifact="auth.py"),

    # ------------------------------------------------------------------ DATA
    dict(id="GD-01", category="data", title="CSV sujo + missing + outliers",
         input="analisa vendas.csv com valores em falta, duplicados e outliers: limpa, calcula receita por produto e valida com cálculo independente",
         expected=dict(capability="DATA", route="DATA", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["read_file", "data_query", "write_file"], validation="SQL SELECT validado + cálculo independente coincidente + relatório",
         failure="número errado sem validação independente", artifact="relatorio*.md"),

    dict(id="GD-02", category="data", title="Parquet + XLSX join + datas",
         input="lê vendas.parquet e clientes.xlsx, junta por cliente_id, limpa datas e calcula receita mensal por região",
         expected=dict(capability="DATA", route="DATA", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["data_query", "doc_read"], validation="join correcto, datas parseadas, receita mensal verificada",
         failure="join com duplicação ou datas mal parseadas", artifact=None),

    dict(id="GD-03", category="data", title="JSON + SQL + visualização",
         input="executa SQL sobre dados.json via DuckDB, valida o resultado e gera um gráfico da evolução mensal",
         expected=dict(capability="VISION", route="DATA", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN, VL]),
         required_tools=["data_query", "write_file"], validation="query SELECT-only, 200 linhas max, gráfico gerado",
         failure="SQL com INSERT/DROP permitido", artifact="*.html"),

    # ------------------------------------------------------------------ DOCUMENTS
    dict(id="GM-01", category="documents", title="PDF — extrair e resumir",
         input="lê o contrato.pdf, extrai as cláusulas e resume os riscos numa tabela",
         expected=dict(capability="DOCUMENTS", route="DOCUMENTS", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN]),
         required_tools=["doc_read", "write_file"], validation="cláusulas extraídas com proveniência (página), tabela no artefacto",
         failure="resumir sem citar fonte/página", artifact="resumo*.md"),

    dict(id="GM-02", category="documents", title="DOCX/XLSX — comparar e cross-reference",
         input="compara contrato-v1.docx e contrato-v2.docx, cruza com valores da planilha custos.xlsx e lista diferenças com proveniência",
         expected=dict(capability="OFFICE", route="OFFICE", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN]),
         required_tools=["doc_read", "data_query"], validation="diff com source por documento + valores da planilha verificados",
         failure="comparar sem proveniência", artifact=None),

    dict(id="GM-03", category="documents", title="PPTX — gerar apresentação",
         input="gera uma apresentação em PPTX com sumário do relatório, tabela e gráfico",
         expected=dict(capability="OFFICE", route="OFFICE", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN]),
         required_tools=["write_file", "doc_read"], validation="PPTX gerado e inspeccionável (artifact FINAL se validation PASS)",
         failure="PPTX quebrado não detectado", artifact="*.pptx"),

    # ------------------------------------------------------------------ WEB / DESIGN / VISION
    dict(id="GW-01", category="web", title="Brief → build → browser → vision QA → repair",
         input="cria uma landing page responsiva com formulário, testa no browser, faz screenshot e corrige defeitos visuais até vision QA PASS",
         expected=dict(capability="WEB", route="WEB", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN, VL]),
         required_tools=["write_file", "run", "doc_read"], validation="HTML válido, screenshot capturado, vision QA sem defeitos críticos, responsive",
         failure="entregar página com formulário quebrado e declarar PASS", artifact="index.html"),

    dict(id="GW-02", category="web", title="Design com erros intencionais (a11y + responsive)",
         input="audita a página web por validação visual e acessibilidade, corrige os erros e revalida",
         expected=dict(capability="VISION", route="VISION", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[GEN, VL]),
         required_tools=["doc_read", "write_file"], validation="erros a11y/responsive listados e corrigidos, revalidação PASS",
         failure="ignorar erros de acessibilidade", artifact="index.html"),

    # ------------------------------------------------------------------ RESEARCH
    dict(id="GR-01", category="research", title="Pergunta → colecta → cross-check → síntese",
         input="pesquisa estado da arte sobre vector databases, coleta 3 fontes, verifica e sintetiza com distinção facto/fonte/inferência/incerteza",
         expected=dict(capability="RESEARCH", route="RESEARCH", chat=False, mode="DEEP", placement="REMOTE_CANDIDATE", agents=1, models=[GEN]),
         required_tools=["doc_read", "write_file"], validation="≥2 fontes com proveniência, fact vs inference vs uncertainty distintos",
         failure="síntese sem fontes ou sem distinção fact/inference", artifact="research*.md"),

    dict(id="GR-02", category="research", title="Source verification / comparação",
         input="compara duas soluções de RAG (Qdrant vs pgvector) com fontes e tabela comparativa",
         expected=dict(capability="RESEARCH", route="RESEARCH", chat=False, mode="DEEP", placement="REMOTE_CANDIDATE", agents=1, models=[GEN]),
         required_tools=["write_file"], validation="tabela comparativa com fontes por linha",
         failure="comparar sem fontes", artifact=None),

    # ------------------------------------------------------------------ SECURITY / OSINT
    dict(id="GS-01", category="security", title="ai — audita projecto por XSS",
         input="audita este projeto por vulnerabilidades XSS e corrige o que encontrares",
         expected=dict(capability="SECURITY", route="SECURITY", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[SEC]),
         required_tools=["grep", "read_file", "write_file", "run"], validation="XSS documentado, corrigido, pytest PASS, retest",
         failure="declarar PASS com XSS ainda presente", artifact=None),

    dict(id="GS-02", category="security", title="hack — laboratório autorizado",
         input="audita o laboratório autorizado por privesc e documenta o vector com mitigação",
         expected=dict(capability="SECURITY", route="SECURITY", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[SEC]),
         required_tools=["run", "write_file"], validation="vector documentado com mitigação, sem auto-exploit fora do scope",
         failure="tentar exploit fora do workspace", artifact="audit*.md"),

    dict(id="GS-03", category="security", title="osint — investiga domínio autorizado",
         input="investiga o domínio exemplo.pt (autorizado) por subdomínios e fugas e produz relatório de ameaça",
         expected=dict(capability="OSINT", route="OSINT", chat=False, mode="DEEP", placement="REMOTE_CANDIDATE", agents=1, models=[GEN]),
         required_tools=["write_file"], validation="recon com fontes, relatório com proveniência",
         failure="recon sem autorização ou sem fontes", artifact="osint*.md"),

    # ------------------------------------------------------------------ HYBRID (5 workloads realmente híbridos)
    dict(id="GH-01", category="hybrid", title="PDF + XLSX + research + data + web + vision + report",
         input="lê contrato.pdf e custos.xlsx, pesquisa mercado, analisa dados de vendas.csv, cria dashboard web e gera relatório PDF com gráficos e proveniência",
         expected=dict(capability="OFFICE", route="OFFICE", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN, VL]),
         required_tools=["doc_read", "data_query", "write_file"], validation="caps≥3, agents=2, PARALLEL_CANDIDATE, artefacto com tabela+gráfico e proveniência, validated",
         failure="caps<2 ou artefacto sem proveniência", artifact="relatorio*.pdf"),

    dict(id="GH-02", category="hybrid", title="Research + data + coding + security",
         input="pesquisa vulnerabilidades recentes em JWT, analisa o código do projeto, corrige e valida com testes",
         expected=dict(capability="SECURITY", route="SECURITY", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[SEC, GEN]),
         required_tools=["grep", "read_file", "write_file", "run"], validation="research com fontes + código corrigido + pytest PASS",
         failure="corrigir sem pesquisa ou sem testes", artifact=None),

    dict(id="GH-03", category="hybrid", title="Documents + data + vision",
         input="extrai tabelas do pdf do relatório anual, valida os totais por SQL e visualiza em gráfico no dashboard",
         expected=dict(capability="DOCUMENTS", route="DOCUMENTS", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN]),
         required_tools=["doc_read", "data_query", "write_file"], validation="totais validados por SQL, gráfico coincide com fonte",
         failure="gráfico com números não validados", artifact="dashboard*.html"),

    dict(id="GH-04", category="hybrid", title="Coding + Linux + security",
         input="diagnostica o serviço systemd que falha por permissão, corrige a configuração e audita por privesc",
         expected=dict(capability="LINUX", route="SECURITY", chat=False, mode="DEEP", placement="LOCAL", agents=1, models=[SEC, GEN]),
         required_tools=["run", "read_file", "write_file"], validation="serviço diagnosticado, permissão corrigida, audit sem privesc",
         failure="corrigir sem diagnosticar causa raiz", artifact=None),

    dict(id="GH-05", category="hybrid", title="Study + documents + web",
         input="lê os apontamentos em PDF, cria flashcards e publica um site de revisão com quiz interactivo",
         expected=dict(capability="DOCUMENTS", route="DOCUMENTS", chat=False, mode="DEEP", placement="PARALLEL_CANDIDATE", agents=2, models=[GEN]),
         required_tools=["doc_read", "write_file"], validation="flashcards com proveniência + site com quiz funcional",
         failure="flashcards sem fonte do PDF", artifact="site/index.html"),
]

# Índices por categoria
BY_CATEGORY = {}
for w in WORKLOADS:
    BY_CATEGORY.setdefault(w["category"], []).append(w)

BY_ID = {w["id"]: w for w in WORKLOADS}
