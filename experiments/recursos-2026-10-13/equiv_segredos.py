"""Equivalência diferencial: `redact_secrets`/`looks_secret` (procura linear)
vs `_SECRET.sub(_redige, ·)`/`_SECRET.search` sobre texto aleatório denso em
fragmentos de credenciais."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent.knowledge import _SECRET, _redige, looks_secret, redact_secrets  # noqa: E402

FRAG = ["a", "X", "_", ".", "-", " ", "\n", "=", ":", "token", "password", "api_key", "secret", "PASS",
        "DB_PASSWORD", "AKIAIOSFODNN7EXAMPLE", "ghp_" + "a" * 20, "hunter22", "Abc123xyz", "é", "'", '"',
        "sk-" + "b" * 20, "bearer ", "postgres://u:p@h", "a1b2c3d4e5", "get_token()", "is ", "é ",
        "-----BEGIN RSA PRIVATE KEY-----", "-----END RSA PRIVATE KEY-----", "user: admin / password: x123456",
        "\"auth\": \"" + "Q" * 16 + "\"", "1", "/", "#", "MY_TOKEN", "  ", ",", "(", "["]
rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 3)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 200_000
for _ in range(N):
    s = "".join(rnd.choice(FRAG) for _ in range(rnd.randint(1, 18)))
    assert redact_secrets(s) == _SECRET.sub(_redige, s), s
    assert looks_secret(s) == bool(_SECRET.search(s)), s
print("ok", N)
