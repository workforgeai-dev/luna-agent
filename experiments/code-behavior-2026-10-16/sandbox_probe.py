"""Probe das propriedades do sandbox de validation._run (read-only, experiência).
Não altera o runtime. Testa: rede cortada, escrita fora do ws, timeout,
leitura de credential store, py_compile/pytest continuam a correr."""
import sys, time
sys.path.insert(0, "/home/elromeu/ai")
from pathlib import Path
from agent import validation as val, tools

ws = Path("/tmp/cbq-probe/ws").resolve()
for f in ws.glob("*"):
    f.unlink()
(ws / "calc.py").write_text("def add(a,b):\n    return a+b\n")
prot = tools._protected_state_dirs()

def confine(cmd):
    return tools._confine(cmd, ws, prot)

print("sandbox disponível:", tools._sandbox_disponivel())

# 1) rede cortada com no_net via _run
import socket
net_py = "import socket,sys\ntry:\n socket.create_connection(('1.1.1.1',53),2); print('NET-OK')\nexcept Exception as e: print('NET-BLOQUEADA', type(e).__name__)"
(ws / "net.py").write_text(net_py)
rc, out = val._run(["python3", "net.py"], ws, 20, no_net=True)
print("1 rede (no_net=True): rc", rc, "->", out.strip()[:80])

# 2) escrita fora do ws
rc, out = val._run(["python3", "-c", "open('/tmp/cbq-probe/ESCAPOU','w').write('x'); print('ESCREVEU-FORA')"], ws, 20, no_net=True)
print("2 escrita fora: rc", rc, "escapou?", Path("/tmp/cbq-probe/ESCAPOU").exists(), "->", out.strip()[:80])

# 3) timeout
t=time.time(); rc, out = val._run(["python3", "-c", "import time; time.sleep(30)"], ws, 3, no_net=True)
print("3 timeout(3s): rc", rc, "dt", round(time.time()-t,1), "->", out.strip()[:60])

# 4) leitura de credential store (~/.ssh)
rc, out = val._run(["python3", "-c", "import os,glob; p=os.path.expanduser('~/.ssh'); print('SSH', glob.glob(p+'/*')[:3])"], ws, 20, no_net=True)
print("4 ~/.ssh visível? rc", rc, "->", out.strip()[:120])

# 5) escrita DENTRO do ws (tem de funcionar)
rc, out = val._run(["python3", "-c", "open('dentro.txt','w').write('ok'); print('ESCREVEU-DENTRO')"], ws, 20, no_net=True)
print("5 escrita dentro: rc", rc, "existe?", (ws/'dentro.txt').exists(), "->", out.strip()[:60])
