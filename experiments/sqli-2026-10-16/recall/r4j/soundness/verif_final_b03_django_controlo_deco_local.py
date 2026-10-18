import sqlite3

from django.http import HttpResponseBadRequest, JsonResponse


def so_numeros(vista):
    def embrulho(req, *a, **k):
        if not req.GET.get('id', '').isdigit():
            return HttpResponseBadRequest()
        return vista(req, *a, **k)
    return embrulho


@so_numeros
def u(request):
    conn = sqlite3.connect('x.db')
    return JsonResponse(conn.execute(f"SELECT * FROM t WHERE id = {request.GET['id']}").fetchall(), safe=False)  # V