import posixpath

from django.db.models import Q
from django.http import HttpResponseForbidden
from django.views.static import serve

from ava.models import AtividadeForumAnexo, AtividadeTentativa, AtividadeTentativaArquivo, Aula, ConteudoAula
from ava.services.access_control import module_closed_message, user_bypasses_eixo_filter


def serve_media(request, path, document_root=None, **kwargs):
    """Aplica o fechamento também aos links diretos de arquivos locais."""
    path = posixpath.normpath(path).lstrip("/")
    if path.startswith("ava/aulas/") and not user_bypasses_eixo_filter(request.user):
        conteudo = (
            ConteudoAula.raw_objects.filter(aula__modulo__acesso_bloqueado=True)
            .filter(Q(arquivo=path) | Q(imagem_display=path))
            .select_related("aula__modulo")
            .first()
        )
        aula = (
            Aula.raw_objects.filter(modulo__acesso_bloqueado=True, imagem_display=path)
            .select_related("modulo")
            .first()
        )
        modulo = conteudo.aula.modulo if conteudo else aula.modulo if aula else None
        if modulo:
            return HttpResponseForbidden(module_closed_message(modulo), content_type="text/plain; charset=utf-8")
    if path.startswith(("ava/tentativas/", "ava/forum/")) and not user_bypasses_eixo_filter(request.user):
        for model, field, relation in (
            (AtividadeTentativa, "arquivo_enviado", "atividade__aula__modulo"),
            (AtividadeTentativaArquivo, "arquivo", "tentativa__atividade__aula__modulo"),
            (AtividadeForumAnexo, "arquivo", "mensagem__atividade__aula__modulo"),
        ):
            obj = model.raw_objects.filter(
                **{field: path, relation + "__acesso_bloqueado": True}
            ).select_related(relation).first()
            if obj:
                modulo = obj
                for attr in relation.split("__"):
                    modulo = getattr(modulo, attr)
                return HttpResponseForbidden(module_closed_message(modulo), content_type="text/plain; charset=utf-8")
    return serve(request, path, document_root=document_root, **kwargs)
