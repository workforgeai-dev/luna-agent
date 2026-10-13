"""Mutações da Fase 1 (custo do pedido, 2026-10-13): reescritas lineares e tecto.
Corre sozinha: `python3 experiments/recursos-2026-10-13/mutacoes.py`.

Equivalentes (não entram, documentadas): tirar o `endpos` em `_NomesDeFicheiro`
(o nome nunca sai da sequência; `\\b` e o lookahead vêem o mesmo), tirar os
`(?<!\\s)`/possessivos de `_CORTESIA_FIM`, da pontuação do kernel e do split de
orações, e o `(?<![\\w.-])` de `_SECRET_DEPOIS` (o recomeço já cobre a posição):
mudam só o custo, que se mede no benchmark e se conta em
`test_trabalho_linear_nas_sequencias`, não o resultado. Também equivalente na
API: juntar a cortesia numa só regex com `(?<!\\s)` só diverge quando o início
e o fim de cortesia são adjacentes («please please»), e aí não há pedido de
kernel nenhum (a equivalência ao nível da regex está no teste)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fase3-2026-10-12"))
from mutacoes import E, main  # noqa: E402

FQ, K, KQ, M, C = "agent/file_qa.py", "agent/knowledge.py", "agent/kernel_qa.py", "agent/modality.py", \
    "agent/contracts.py"
MUTACOES = [
    ("nome começa no 1.º carácter da sequência", E,
     "m := self._re.match(texto, i.start(), s.end())):", "m := self._re.match(texto, s.start(), s.end())):"),
    ("sub larga a substituição", E, "partes += [texto[i:m.start()], repl]", "partes += [texto[i:m.start()]]"),
    ("só-leitura recomeça no fim do nome", E, "pos = d.end() if d else m.end()", "pos = m.end()"),
    ("fonte tabular sem \\b no início", E, 'r"\\w./\\-", r"\\b[\\w\\-]")', 'r"\\w./\\-", r"[\\w\\-]")'),
    ("redacção sem a regex inteira no recomeço", K,
     "return _SECRET.match(text, pos) or _SECRET_DEPOIS.search(text, pos + 1)",
     "return _SECRET_DEPOIS.search(text, pos)"),
    ("file_qa sem inícios de artigo", FQ,
     "inicios = heapq.merge(_inicios(texto, pos), (a.start() for a in _INICIO_DE_ARTIGO.finditer(texto, pos)))",
     "inicios = _inicios(texto, pos)"),
    ("file_qa começa no 1.º carácter da sequência", FQ, "            yield i.start()\n", "            yield s.start()\n"),
    ("file_qa sem cópia funda", FQ, "    return copy.deepcopy(_file_qa_obligations(texto or \"\"))",
     "    return _file_qa_obligations(texto or \"\")"),
    ("pontuação do kernel sem espaços antes", KQ, '[?.!])\\s*+[?.!]++$", "", frase)', '[?.!])[?.!]++$", "", frase)'),
    ("modalidade começa no 2.º carácter", M, "_CAMINHO_COM_EXTENSAO.match(texto, s.start(), s.end())",
     "_CAMINHO_COM_EXTENSAO.match(texto, s.start() + 1, s.end())"),
    ("tecto deixa passar o limite + 1", C, "    if len(request or \"\") > MAX_REQUEST_CHARS:",
     "    if len(request or \"\") > MAX_REQUEST_CHARS + 1:"),
    ("tecto corta no próprio limite", C, "    if len(request or \"\") > MAX_REQUEST_CHARS:",
     "    if len(request or \"\") >= MAX_REQUEST_CHARS:"),
    ("create sem tecto", "agent/taskmanager.py", "        check_request_size(request)", "        pass"),
    ("runtime sem tecto", "agent/runtime.py", '        if len(task.request or "") > MAX_REQUEST_CHARS:',
     "        if False:"),
    ("runtime fecha INCOMPLETE em vez de FAILED", "agent/runtime.py",
     "task.status, task.result = TaskState.FAILED, msg", "task.status, task.result = TaskState.INCOMPLETE, msg"),
    ("cli sem tecto", "agent/cli.py", "        check_request_size(request)\n    except RequestTooLarge",
     "        pass\n    except RequestTooLarge"),
    ("watch sem tecto", "agent/watch.py", "        check_request_size(ev.request)", "        pass"),
]
TESTES = ["tests/test_regex_linear.py", "tests/test_tecto_do_pedido.py", "tests/test_file_qa.py",
          "tests/test_kernel_qa.py"]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, TESTES))
