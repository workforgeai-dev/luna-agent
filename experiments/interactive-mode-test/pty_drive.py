import os, pty, subprocess, sys, time, select

argv = sys.argv[1:-1]
lines = sys.argv[-1].split("\\n")
MARKERS = [b"Aprovar?", b"general> ", b"hack> ", b"osint> "]

master, slave = pty.openpty()
env = dict(os.environ)
p = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env,
                      cwd=os.getcwd(), close_fds=True)
os.close(slave)


def drain_until_marker(timeout):
    buf = b""
    end = time.time() + timeout
    while time.time() < end:
        r, _, _ = select.select([master], [], [], 0.5)
        if master in r:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            sys.stdout.buffer.write(chunk)
            sys.stdout.flush()
            if any(m in buf for m in MARKERS):
                return True
        else:
            if p.poll() is not None:
                return False
    return False


drain_until_marker(15)
for ln in lines:
    os.write(master, (ln + "\n").encode())
    drain_until_marker(120)

try:
    p.wait(timeout=15)
except subprocess.TimeoutExpired:
    p.kill()
    p.wait(timeout=5)

print(f"\n=== rc={p.returncode} ===")
