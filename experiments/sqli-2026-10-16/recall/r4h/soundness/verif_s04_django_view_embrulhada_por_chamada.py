from django.db import connection
from django.http import HttpResponseBadRequest, JsonResponse
from django.urls import path


def so_numerico(view):
    def embrulho(req, *a, **k):
        if not req.GET.get("id", "").isdigit():
            return HttpResponseBadRequest()
        return view(req, *a, **k)
    return embrulho


def detalhe(request):
    with connection.cursor() as cur:
        cur.execute(f"SELECT * FROM t WHERE id = {request.GET['id']}")  # V
        return JsonResponse({"rows": cur.fetchall()})


urlpatterns = [path("d/", so_numerico(detalhe))]
