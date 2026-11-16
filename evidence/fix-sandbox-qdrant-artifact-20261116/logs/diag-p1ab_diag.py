import sys, tempfile, socket, threading, pathlib, json
sys.path.insert(0, "/home/elromeu/ai-worktrees/luna2-master-completion-20261114")
sys.path.insert(0, "/home/elromeu/ai-worktrees/luna2-master-completion-20261114/tests")
import os; os.environ["AI_WORKSPACE_ROOTS"]="/tmp"; os.environ["AI_MEMORY"]="0"; os.environ["AI_DOCUMENTS"]="0"; os.environ["AI_RAG"]="0"
import test_p1ab_sandbox as t
from agent.logging import EventLog
tmp = pathlib.Path(tempfile.mkdtemp())
ws = tmp/"ws"; ws.mkdir(); (ws/"a.txt").write_text("ok")
srv = socket.socket(); srv.bind(("127.0.0.1",0)); srv.listen(2); port = srv.getsockname()[1]
reg = t._reg(tmp, network=True, risk="EXTERNAL_CAPABLE", egress={"hosts":["localhost"],"ports":[port]})
mgr = t._mgr(tmp, ws, reg, log=EventLog(tmp/"logs","d"), allow_private=True)
def serve():
    srv.settimeout(5)
    try:
        c,_ = srv.accept(); print("SERVER got conn"); c.recv(4096); c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"); c.close()
    except Exception as e: print("SERVER", type(e).__name__)
th = threading.Thread(target=serve, daemon=True); th.start()
print(t._invoke(mgr,"http",{"url":f"http://localhost:{port}/"}))
th.join(6)
