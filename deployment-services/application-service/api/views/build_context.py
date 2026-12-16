"""The one-shot download of a build's source context, fetched by the in-cluster builder's init
container (api/builds/k8s_buildkit.py). Authenticated by the single-use token in the URL, never a
JWT; routed by the gateway as GET /api/builds/context/<token>. A token works once and for a few
minutes; afterwards the row is gone and the URL answers 404 like any unknown token."""
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

from api.models.build_context import BuildContext


@csrf_exempt
@require_GET
def build_context_download(request, token: str):
    row = BuildContext.take(token)
    if row is None:
        return JsonResponse({"error": "Unknown or already fetched build context"}, status=404)
    response = HttpResponse(bytes(row.content), content_type="application/gzip")
    response["Content-Length"] = str(row.size_bytes)
    response["Cache-Control"] = "no-store"
    response["Content-Disposition"] = 'attachment; filename="context.tar.gz"'
    row.delete()
    return response
