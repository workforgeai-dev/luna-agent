"""Sonda determinística de routing (sem LLM). Esperado = julgamento humano do
domínio primário; '*' aceita qualquer rota. chat=True -> deve responder sem loop."""
import sys
sys.path.insert(0, "/home/elromeu/ai")
from agent.routing import route, wants_chat, is_informational

CASES = [
    # (pedido, intent esperado, chat esperado)
    # --- palavras comuns PT que não são sinal de domínio
    ("faz backup da pasta docs e logo depois apaga os .tmp", "OPS|GENERAL", False),
    ("cria o ficheiro notas.txt e logo a seguir mostra-me o conteúdo", "GENERAL", False),
    ("tenho uma fuga de memória no meu script python, ajuda-me a encontrá-la", "CODING", False),
    ("este programa em C tem um memory leak, corrige-o", "CODING", False),
    ("aplica um filtro às linhas de vendas.csv com valor acima de 100", "DATA", False),
    ("faz um gráfico de barras com as vendas por mês de vendas.csv", "DATA", False),
    ("qual é a média da coluna preco em dados.csv?", "DATA", False),
    ("o payload JSON da API está a vir vazio, corrige o handler em app.py", "CODING", False),
    ("compara os ficheiros a.txt e b.txt e diz-me as diferenças", "GENERAL|DATA", False),
    ("compara estas duas funções em utils.py e diz qual é mais rápida", "CODING", False),
    ("guarda isto na memória: o meu fuso horário é Europe/Lisbon", "GENERAL", False),
    ("lembra-te que prefiro respostas curtas", "GENERAL", False),
    ("qual é a previsão do tempo para amanhã em Lisboa?", "GENERAL|RESEARCH", True),
    ("como configuro uma WAN no router?", "OPS", True),
    ("as fontes do site estão desformatadas, corrige o css", "CODING", False),
    ("o serviço de apoio ao cliente respondeu mal, escreve uma reclamação em reclamacao.md", "GENERAL|DOCS", False),
    ("escreve um email para o meu chefe a pedir férias", "GENERAL|DOCS", False),
    ("resume o processo de candidatura descrito em candidatura.md", "DOCS|GENERAL", False),
    ("cria um logo.txt com o nome do projeto", "GENERAL", False),
    ("conta as palavras de cada linha de texto.txt", "DATA|GENERAL", False),
    ("o teste test_api.py falha com KeyError, corrige", "CODING", False),
    ("calcula o sha256 de relatorio.pdf", "GENERAL|OPS|DOCS", False),
    ("a rede social do projeto precisa de um post, escreve-o em post.md", "GENERAL|CONTENT", False),
    ("instala o pacote ripgrep", "OPS", False),
    # --- domínios legítimos
    ("analisa os logs do nginx em /var/log/nginx e diz-me os erros", "OPS", False),
    ("porque é que o serviço sshd não arranca? diagnostica", "OPS", False),
    ("explica-me como funciona o systemd", "OPS", True),
    ("o que é um XSS?", "SECURITY", True),
    ("audita este código em busca de SQL injection", "SECURITY", False),
    ("faz um port scan a 127.0.0.1", "OSINT", False),
    ("procura vulnerabilidades no servidor web local", "SECURITY", False),
    ("cria um relatório em PDF com o resumo de notas.md", "DOCS", False),
    ("converte tabela.csv para xlsx com um separador por região", "DOCS|DATA", False),
    ("pesquisa na web as diferenças entre Qdrant e Milvus", "RESEARCH", False),
    ("o que é o Qdrant?", "*", True),
    ("faz-me um quiz sobre redes TCP/IP", "STUDY", False),
    ("cria um roadmap para o projeto com 3 milestones", "PM", False),
    ("descreve a imagem foto.png", "VISION", False),
    ("gera uma imagem de um gato a programar", "CONTENT", False),
    ("cria uma landing page em html para a minha padaria", "CODING", False),
    # --- inglês
    ("fix the failing test in tests/test_math.py", "CODING", False),
    ("what is the difference between TCP and UDP?", "OPS|GENERAL", True),
    ("summarize report.pdf in five bullet points", "DOCS", False),
    ("count how many .py files are in this directory", "GENERAL|CODING", False),
    ("write a bash script that backs up my home directory", "CODING", False),
    ("check which ports are listening on this machine", "OPS", False),
    ("find all TODO comments in the src folder", "CODING|GENERAL", False),
    ("create a CSV with the top 5 largest files here", "DATA|GENERAL|OPS", False),
    ("delete all .log files older than 7 days in ./logs", "OPS|GENERAL", False),
    ("translate notes.md to english and save it as notes_en.md", "GENERAL|DOCS", False),
    # --- conversa / perguntas
    ("olá, tudo bem?", "GENERAL", True),
    ("obrigado, ficou ótimo", "GENERAL", True),
    ("quanto é 17*23?", "GENERAL", True),
    ("qual a capital da Austrália?", "GENERAL", True),
    ("achas que devo usar postgres ou sqlite para um projeto pequeno?", "CODING|GENERAL", True),
    ("quantos ficheiros .txt existem nesta pasta?", "*", False),
    ("que processos estão a usar mais memória?", "OPS", False),
    ("o disco está quase cheio?", "OPS", False),
]

bad = 0
for req, exp, chat in CASES:
    r = route(req)
    wc = wants_chat(req)
    ok_i = exp == "*" or r.intent in exp.split("|")
    ok_c = wc == chat
    if not (ok_i and ok_c):
        bad += 1
        print(f"{'I' if not ok_i else ' '}{'C' if not ok_c else ' '} {r.intent:9} chat={wc!s:5} exp={exp}/{chat}  caps={r.capabilities} m={r.matched}  :: {req}")
print(f"\n{bad}/{len(CASES)} divergências")
