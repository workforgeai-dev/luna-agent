# L=auto EXP=None
import sqlite3
from wsgiref.simple_server import make_server
from flask import Flask, request

app = Flask(__name__)


@app.route("/u")
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")


if __name__ == "__main__":
    make_server("127.0.0.1", 8000, lambda e, s: app(e, s) if e.get("QUERY_STRING", "").removeprefix("id=").isdigit()
                else s("400 Bad Request", []) or [b""]).serve_forever()
