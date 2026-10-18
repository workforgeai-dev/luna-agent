# L=auto EXP=None
import sqlite3
from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.urls import path

settings.configure(DEBUG=False, ROOT_URLCONF=__name__, ALLOWED_HOSTS=["*"],
                   MIDDLEWARE=["app.SoNumeros"])


class SoNumeros:
    def __init__(self, seguinte):
        self.seguinte = seguinte

    def __call__(self, req):
        if not req.GET.get("id", "").isdigit():
            return HttpResponseBadRequest()
        return self.seguinte(req)


def u(request):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.GET['id']}'")
    return HttpResponse("ok")


urlpatterns = [path("u/", u)]
