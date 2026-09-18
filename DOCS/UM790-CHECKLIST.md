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

---

## EXECUÇÃO NA LAN REAL — 2026-09-18

Checklist corrida no portátil ligado a 192.168.1.0/24 (não em sandbox).
**Resultado: o UM790 não está na rede.** A ponte continua correcta e intacta.

| Sonda | Resultado |
|---|---|
| `ssh -p 2222 erico@192.168.1.199` | Connection refused |
| `ping 192.168.1.199` | responde (2.2ms) |
| `nmap -Pn -p- 192.168.1.199` | 0 portas abertas em 65535 |
| MAC de `.199` | `d8:e3:5e:70:d4:94` → LG Innotek (não é o UM790) |
| varrimento `22,2222,11434,6333,8188` na /24 | só `.151` e `.214` (Altice Labs) e o router `.254` |
| fingerprint SSH conhecido do `.199:2222` | não corresponde a nenhum host vivo |

Não é o kill-switch: `/etc/nftables-kswbase.nft` aceita `192.168.0.0/16` (só faz drop
a DNS para a LAN) e o router responde em 80/443.

Interpretação: o servidor está desligado ou noutra rede, e o IP foi reatribuído por
DHCP. Ao voltar, refazer esta checklist do topo antes de confiar em qualquer número.

## Quando o servidor voltar: descobrir o endereço novo

`192.168.1.199` já não é do UM790 (o IP foi reatribuído por DHCP). Não confiar no
endereço antigo nem editar a ponte antes de confirmar:

```bash
# 1. hosts vivos com SSH na LAN
nmap -n -T4 -p 22,2222 192.168.1.0/24 --open
# 2. confirmar que é MESMO o servidor (a chave tem de bater com a conhecida)
ssh-keyscan -p 2222 <ip-candidato> | ssh-keygen -lf -
grep '\[192.168.1.199\]:2222' ~/.ssh/known_hosts | ssh-keygen -lf /dev/stdin
# 3. só depois: UM790_SSH=erico@<ip-novo> ~/osint/bin/um790 status
```

A ponte lê `UM790_SSH` e `UM790_PORT` do ambiente, por isso testa-se o endereço novo
sem editar o script. Confirmado o acesso, fixar o IP no DHCP do router e só então
actualizar os defaults. Não instalar Tailscale nem criar segunda ponte para isto.

## RE-VERIFICAÇÃO — 2026-09-18 19:13 (missão UM790 RECOVERY)

Portátil na LAN real (`192.168.1.193/24`, rota para `.0/24` via `wlan0`, não via VPN
surfshark nem veth de container). Procedimento documentado acima repetido do zero.

| Sonda | Resultado |
|---|---|
| `ip neigh` (cache ARP) | `.199` presente, MAC `d8:e3:5e:70:d4:94` (LG Innotek — confirma outra vez que não é o UM790) |
| `nmap -n -T4 -p 22,2222 192.168.1.0/24 --open` | 4 hosts: `.97`, `.151`, `.214`, `.254` (router). Nenhum na porta 2222. |
| `.97:22` | banner `SSH-2.0-dropbear_2012.55` — dispositivo embutido (router/IoT), não Ubuntu/OpenSSH |
| `.151:22` fingerprint | `SHA256:NjOysiyl4uU2gOkq1UaN9ZD2RxO1tT11Gkfe15N/m4I` (RSA) — não bate com o UM790 |
| `.214:22` fingerprint | `SHA256:C2z146uF6Y6YWzs3Rq+XfV4uDdvWuLd9+nRZse5+AY4` (RSA) — não bate com o UM790 |
| `avahi-browse -a` (mDNS, 6s) | nenhum serviço anunciado |
| `um790.local` | não resolve |

Fingerprints reais do UM790 (referência, de `known_hosts` para `[192.168.1.199]:2222`):
`ED25519 SHA256:DXkKcVtXtzkmHB3MQ0i7BZgKGiu5TEhHJvA7OA5vbd4` ·
`RSA SHA256:js91VHN6LX/C5tXaQqHVgrfN432utiJl4SqrMXUJlBk` ·
`ECDSA SHA256:xjn8zo3Jt0Gq9E7wkBN/f3fOCn/CZjoSa5DKDJZRH0w`.

**Conclusão desta ronda: o UM790 continua fora desta rede** (estava genuinamente
desligado — corte de energia no quadro eléctrico, confirmado pelo utilizador).

## RECUPERADO — 2026-09-18 20:50

Utilizador ligou a máquina manualmente. **Armadilha de metodologia identificada**: os
scans `nmap -n -T4 -p 22,2222 ...` (sem `-Pn`) andaram ~20 minutos a dar falso negativo
em `.199` porque o nmap faz primeiro uma sonda de descoberta de host (ICMP + portas
comuns) e, sem privilégio de raw socket (sem CAP_NET_RAW/root neste sistema), essa
sonda falhava para o UM790 (ICMP desligado ou lento a responder no boot) — o host era
marcado "down" e as portas 22/2222 nunca chegavam a ser testadas, mesmo já com o SSH
a subir. Corrigido com `-Pn` (ignora a descoberta, testa a porta directamente):

```bash
nmap -Pn -n -T4 -p 22,2222,80,443,11434,6333,8188 192.168.1.0/24 --open
# 192.168.1.199 -> 2222/tcp open
ssh-keyscan -T5 -p 2222 192.168.1.199 | ssh-keygen -lf -
# ED25519/RSA/ECDSA — bate 100% com ~/.ssh/known_hosts
```

Identidade confirmada por SSH real: `hostname` = `DESKTOP-8T01J14`, CPU = AMD Ryzen 9
7940HS (16 threads), RAM = 60GiB livre de 64GB, `Ubuntu 24.04.4 LTS`.

**Lição para a próxima vez que o UM790 parecer "não estar na rede"**: usar sempre
`-Pn` nos scans de descoberta deste homelab — o host discovery por defeito do nmap
não é fiável sem privilégios de raw socket. Não assumir IP reatribuído sem confirmar
primeiro com `-Pn` + fingerprint.
