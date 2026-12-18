from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path

from .views import serve_frontend
from ava.views.media import serve_media

urlpatterns = [
    # Rotas do frontend que começam com admin/ mas devem ser servidas pelo React
    re_path(r"^admin/(mural|console|trilhas|ppp|cursos)", serve_frontend),

    path("admin/", admin.site.urls),
    path("api/v1/", include("api.v1.urls")),
    path("", include("reviews.urls")),
    
    # Novo módulo AVA
    path("ava/", include("ava.urls", namespace="ava")),
]

urlpatterns += [
    re_path(r"^(?!admin|api|ava|static|media).*", serve_frontend, name="frontend"),
]

# Servir mídia sempre que o storage for local (ou quando DEBUG estiver ativo).
# Isso mantém a rota /media/ respondendo mesmo em produção para PDF de consulta pública.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, view=serve_media, document_root=settings.MEDIA_ROOT)
else:
    # Em produção com storage local, forçamos o serve do django (inseguro, mas necessário se não usar S3/Nginx)
    urlpatterns += [
        re_path(r"^%s(?P<path>.*)$" % settings.MEDIA_URL.lstrip("/"), serve_media, {"document_root": settings.MEDIA_ROOT}),
    ]
