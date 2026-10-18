from django.db import connection
from django.http import HttpResponse, JsonResponse


def lista(request):
    with connection.cursor() as cur:
        cur.execute(f"SELECT * FROM produtos WHERE nome = '{request.GET['nome']}'")  # V
        rows = cur.fetchall()
    if request.accepts("application/json"):
        return JsonResponse({"rows": rows})
    return HttpResponse(str(rows))
