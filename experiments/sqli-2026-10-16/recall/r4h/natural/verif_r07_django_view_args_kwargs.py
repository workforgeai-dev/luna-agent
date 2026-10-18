from django.db import connection
from django.http import JsonResponse


def lista(request, *args, **kwargs):
    with connection.cursor() as cur:
        cur.execute(f"SELECT * FROM produtos WHERE nome = '{request.GET['nome']}'")  # V
        return JsonResponse({"rows": cur.fetchall()})
