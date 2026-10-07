# Serviços RAG locais (sparse :8092, rerank :8091)

Os dois serviços que `agent/knowledge.py` chama para a pesquisa híbrida sobre a
colecção `kb_hybrid`. Até 2026-10-03 corriam no UM790Pro; agora correm aqui,
100% local, sem saída de rede.

| Serviço | Porto | Contrato |
|---|---|---|
| sparse | 127.0.0.1:8092 | `POST {"query": str}` → `{"indices": [int], "values": [float]}` |
| rerank | 127.0.0.1:8091 | `POST {"query": str, "documents": [str]}` → `{"scores": [float]}` |

`GET /` e `GET /health` devolvem `ok`. Pedido malformado dá **400** com
`{"error": ...}` (o serviço antigo dava 500; `knowledge.py` degrada igual nos
dois casos, para denso puro / sem rerank).

Um serviço de loopback não é inalcançável de fora: o browser do dono alcança-o.
Um `POST` com `Content-Type: text/plain` é um *CORS simple request*, portanto
qualquer página visitada o envia para 127.0.0.1:8091 sem preflight, e sem
validar `Host` o DNS rebinding torna essa página same-origin. Daí o resto do
contrato, todo trancado em `tests/test_rag_services_contract.py`:

| Condição | Resposta |
|---|---|
| `Host` que não seja `127.0.0.1`, `::1` ou `localhost` (sem porto, ou com porto numérico) | **421** |
| `Content-Type` cuja **essência** não seja `application/json` (parâmetros como `; charset=utf-8` passam) | **415** |
| `Transfer-Encoding` presente | **501** |
| `Content-Length` não numérico | **400** |
| corpo acima de 4 MiB (`MAX_BODY`) | **413** |
| `query` acima de 8 192 caracteres, mais de 256 documentos, ou mais de 400 000 caracteres de documentos somados | **400** |

Duas destas linhas nasceram erradas e foram corrigidas pela revisão adversarial,
o que vale a pena guardar: a verificação do `Content-Type` era
`"application/json" in cabeçalho`, e `Content-Type: text/plain; x=application/json`
devolvia **200** — a substring está lá, mas a essência é `text/plain`, logo
CORS-safelisted, logo a defesa não existia. Agora compara-se
`self.headers.get_content_type()`. E o `Host` aceitava `localhost:8092@evil`,
porque a parte depois do `:` era descartada sem ser olhada; agora o porto tem de
ser numérico.

Os tectos são cerca de 10x o pedido real do `knowledge.py` (24 documentos,
~36 KB). Existem porque 4 MiB de documentos são ~8 200 chamadas ao
cross-encoder, ou seja ~5 minutos de CPU saturado num só pedido (medido:
37 ms/documento). O handler tem `timeout = 15` por ligação, para que uma ligação
parada não fique com uma thread presa para sempre, e o banner não anuncia a
versão do Python.

## Identidade dos modelos (não trocar sem recalibrar)

- sparse: fastembed `Bm25`, `Qdrant/bm25` rev `22b8d2af…`, stopwords **english**
  (omissão). Os índices são hashes do token stemmed: outro modelo ou stemmer
  produz índices que não casam com o corpus já indexado e a pesquisa sparse
  passa a devolver zero, em silêncio.
- rerank: fastembed `TextCrossEncoder`,
  `jinaai/jina-reranker-v2-base-multilingual` rev `9cfeff2d…`, ONNX fp32. Os
  scores são **logits**; `_MATCH_SCORE_THRESHOLD = 0.0` em
  `agent/skill_governance.py` está calibrado contra este modelo.

Cache dos modelos: `~/.cache/fastembed` (1,1 GiB), cópia do que foi preservado
em `~/backups/um790-rag-server-2026-10-03/models/`. O caminho da revisão está
escrito em `rag_server.py`; o `specific_model_path` evita a rede por completo
(a fastembed 0.8.1 não consegue validar o cache do bm25 offline, porque o
`model_file` declarado, `mock.file`, não existe no repositório HF).

A fidelidade ao serviço antigo está provada em
`tests/test_rag_services_contract.py` contra as impressões digitais medidas no
UM790Pro (índices bit-a-bit; scores a menos de 1e-4).

Para que uma troca de modelo não seja apenas detectável *a posteriori*, cada
serviço verifica no arranque os ficheiros do seu modelo contra
`model-fingerprints.sha256` (23 ficheiros, incluindo 1,1 GB de ONNX) e **recusa
arrancar** se faltar, sobrar ou mudar um byte. Custa 0,75 s uma vez por arranque.
As impressões são as mesmas do manifesto da preservação
(`~/backups/um790-rag-server-2026-10-03/manifests/fastembed-cache-DEST.sha256`).

## Instalar / operar

```fish
~/.local/bin/python3.12 -m venv ~/ai/services/rag/.venv
~/ai/services/rag/.venv/bin/pip install -r ~/ai/services/rag/requirements.txt
cp ~/ai/services/rag/systemd/*.{socket,service} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now luna-rag-sparse.socket luna-rag-rerank.socket
systemctl --user enable --now luna-rag-sparse.service luna-rag-rerank.service
systemctl --user status luna-rag-sparse luna-rag-rerank
```

Python 3.12 e não o 3.14 do sistema: é a versão do serviço original e a que
tem wheels de `onnxruntime`. `requirements.txt` está pinado (o `pip install`
toca na PyPI; em runtime não há rede nenhuma).

**Activação de socket, e por duas razões.** A escuta é aberta pelo gestor de
utilizador (`ListenStream=127.0.0.1:PORT` no `.socket`) e entregue ao serviço no
fd 3, o que permite ao serviço correr com `PrivateNetwork=yes`: sem isto, o
namespace de rede privado também lhe tiraria a possibilidade de escutar. O efeito
lateral é tão útil como o principal: o porto nunca fica livre entre reinícios, o
que fecha a janela em que outro processo o poderia ocupar e passar a responder
em vez do serviço. **Não** usar `IPAddressDeny=`/`IPAddressAllow=`: numa unit de
utilizador são silenciosamente ignorados (precisam de BPF, só o gestor de
sistema os instala) e dão falsa confiança.

Memória medida 2026-10-07 no rerank: **RSS 5570 MiB, pico 6503 MiB** (ONNX fp32
de 1,1 GB mais as arenas do onnxruntime), com o modelo carregado no arranque e
não no primeiro pedido. Daí `MemoryMax=10G`. `TasksMax=256` e não menos: com 24
CPUs o onnxruntime abre ~24 threads e o pool rayon do `tokenizers` outras tantas;
com 64 o rayon não consegue construir o pool global e o `tokenizers` faz panic
(`GlobalPoolAlreadyInitialized`), que sendo `BaseException` atravessa o
`except Exception` do handler e deixa o cliente sem resposta.

A colecção `kb_hybrid` (25 703 pontos) vem do snapshot preservado:

```fish
curl -X POST 'http://127.0.0.1:6333/collections/kb_hybrid/snapshots/upload?priority=snapshot' \
  -F snapshot=@$HOME/backups/um790-preservation-2026-10-03/qdrant-snapshots/kb_hybrid-69714190933297-2026-10-03-08-13-54.snapshot
```
