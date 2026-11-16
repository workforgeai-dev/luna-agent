import sys
from agent.mcp import McpManager
_orig = McpManager.invoke
def _inv(self, *a, **k):
    r = _orig(self, *a, **k)
    print("INVOKE", a[:2], "->", repr(r)[:400], file=sys.stderr)
    return r
McpManager.invoke = _inv
from agent.mcp.client import StdioClient
_sp = StdioClient._spawn
def _spawn(self, argv):
    p = _sp(self, argv)
    print("ARGV", " ".join(map(str, argv))[:1500], file=sys.stderr)
    try:
        p.wait(timeout=1.5)
        print("EARLY-EXIT rc=", p.returncode, "STDERR:", p.stderr.read()[-500:] if p.stderr else None, file=sys.stderr)
    except Exception:
        pass
    return p
StdioClient._spawn = _spawn
