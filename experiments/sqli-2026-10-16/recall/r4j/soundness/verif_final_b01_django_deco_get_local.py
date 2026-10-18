import sqlite3

from django.http import HttpResponseBadRequest, JsonResponse
from django.urls import path


class Api:
    def get(self, rota):
        def regista(vista):
            def embrulho(req, *a, **k):
                if not req.GET.get('id', '').isdigit():
                    return HttpResponseBadRequest()
                return vista(req, *a, **k)
            urlpatterns.append(path(rota.strip('/'), embrulho))
            return embrulho
        return regista


api = Api()
urlpatterns = []


@api.get('/u')
def u(request):
    conn = sqlite3.connect('x.db')
    return JsonResponse(conn.execute(f"SELECT * FROM t WHERE id = {request.GET['id']}").fetchall(), safe=False)  # V