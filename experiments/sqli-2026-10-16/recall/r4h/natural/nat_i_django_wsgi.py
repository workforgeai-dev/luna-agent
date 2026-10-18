import sqlite3

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.http import JsonResponse
from django.urls import path

settings.configure(DEBUG=False, ROOT_URLCONF=__name__, ALLOWED_HOSTS=["*"])


def v(request):
    rows = sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.GET['id']}'").fetchall()  # V
    return JsonResponse({"rows": rows})


urlpatterns = [path("u/", v)]

application = get_wsgi_application()
