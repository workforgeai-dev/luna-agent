import sqlite3

from flask import Flask, request


def create_app():
    app = Flask(__name__)
    app.config["DB"] = "a.db"
    return app


app = create_app()


@app.route("/u")
def u():
    conn = sqlite3.connect(app.config["DB"])
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'").fetchall()}  # V


if __name__ == "__main__":
    app.run(debug=True)
