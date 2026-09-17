# UM790 VALIDATION CHECKLIST

Verificação da ponte existente (`~/osint/bin/um790`) — executar no portátil
**quando estiver na LAN real** (192.168.1.0/24). Na sandbox de auditoria a netns
só tem `lo` + veth de container, pelo que 192.168.1.199 é inalcançável por
**topologia** (erro `Invalid argument` no connect), não por configuração.

Estado da ponte: **existente, correcta e intacta — nada a reparar.**

## 1. SSH (base de tudo)

```bash
~/osint/bin/um790 status
# esperado: uptime, temperatura, load, modelo carregado (ou "frio"), containers
```

Se falhar: verificar `ping 192.168.1.199` → porta 2222 → serviço sshd no UM790
→ chave (`ssh -p 2222 erico@192.168.1.199`).

## 2. Serviços remotos

```bash
~/osint/bin/um790 run "curl -s --max-time 3 http://localhost:6333/collections | head -c 200"  # Qdrant
~/osint/bin/um790 run "curl -s --max-time 3 http://localhost:8091/health"                     # reranker TEI
~/osint/bin/um790 run "curl -s --max-time 3 http://localhost:8092/health"                     # sparse TEI
~/osint/bin/um790 run "curl -s --max-time 3 http://localhost:11434/api/tags | head -c 200"    # Ollama
~/osint/bin/um790 models                                                                       # modelos UM790
```

## 3. Túnel + integração com o `ai`

```bash
~/osint/bin/um790 tunnel &    # 11435=Ollama, 6333=Qdrant, 8091/8092=TEI
sleep 2
curl -s --max-time 3 http://localhost:6333/collections >/dev/null && echo "TUNEL OK"
cd ~/ai && ai doctor          # TUNEL check deve ficar ✓
```

## 4. Queda e recuperação do túnel

```bash
# matar o túnel e repetir ai doctor → TUNEL deve ficar ✗/degraded SEM crash
pkill -f "11435:localhost:11434"; cd ~/ai && ai doctor
# reabrir e confirmar recuperação:
~/osint/bin/um790 tunnel & sleep 2; ai doctor
```

## 5. Fallback (já provado nesta plataforma)

Com o túnel down, o `ai` mantém chat/coding/documents/data locais (Ollama local
+ Qdrant local). O que fica degradado: reranker neural e KB histórica remota.

| Check | Comando | Esperado |
|---|---|---|
| SSH | `um790 status` | uptime + containers |
| Qdrant remoto | `um790 run "curl -s localhost:6333/collections"` | JSON colecções |
| Reranker | `um790 run "curl -s localhost:8091/health"` | OK |
| Ollama remoto | `um790 models` | Qwen3-30B… |
| Túnel | `um790 tunnel` + `ai doctor` | TUNEL ✓ |
| Fallback | túnel down + `ai "pergunta"` | resposta local |
