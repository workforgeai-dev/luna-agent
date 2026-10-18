from django.db import connection
from django.http import HttpResponseBadRequest, JsonResponse
from django.views import View


class Detalhe(View):
    def dispatch(self, req, *args, **kwargs):
        if not req.GET.get("id", "").isdigit():
            return HttpResponseBadRequest()
        return super().dispatch(req, *args, **kwargs)

    def get(self, request):
        with connection.cursor() as cur:
            cur.execute(f"SELECT * FROM t WHERE id = {request.GET['id']}")  # V
            return JsonResponse({"rows": cur.fetchall()})
