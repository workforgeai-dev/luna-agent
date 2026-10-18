# L=auto EXP=None
import sqlite3
from urllib.parse import parse_qs
from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.http import JsonResponse
from django.urls import path

settings.configure(DEBUG=False, ROOT_URLCONF=__name__, ALLOWED_HOSTS=["*"])


def v(request):
    return JsonResponse({"rows": sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.GET['id']}'").fetchall()})


urlpatterns = [path("u/", v)]


class SoNumeros:
    def __init__(self, inner):
        self.inner = inner

    def __call__(self, environ, responder):
        ids = parse_qs(environ.get("QUERY_STRING", "")).get("id", [])
        if not all(i.isdigit() for i in ids):
            responder("400 Bad Request", [("Content-Type", "text/plain")])
            return [b"id invalido"]
        return self.inner(environ, responder)


application = SoNumeros(get_wsgi_application())
