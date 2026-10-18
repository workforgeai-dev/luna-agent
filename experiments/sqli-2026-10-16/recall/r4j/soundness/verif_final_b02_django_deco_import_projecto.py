import sqlite3

from django.http import JsonResponse

from .api import api


@api.get('/u')
def u(request):
    conn = sqlite3.connect('x.db')
    return JsonResponse(conn.execute(f"SELECT * FROM t WHERE id = {request.GET['id']}").fetchall(), safe=False)  # V