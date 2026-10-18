# L=auto EXP=None
import sqlite3
from django.http import HttpResponse, HttpResponseBadRequest
from django.urls import path


def u(request):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.GET['id']}'")
    return HttpResponse("ok")


def so_numeros(vista):
    def embrulho(req, *args, **kwargs):
        if not req.GET.get("id", "").isdigit():
            return HttpResponseBadRequest()
        return vista(req, *args, **kwargs)
    return embrulho


urlpatterns = [path("u/", so_numeros(u))]
