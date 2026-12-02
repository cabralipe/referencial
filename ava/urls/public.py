from django.urls import path
from ava.views import public

urlpatterns = [
    path("catalogo/", public.catalogo_cursos, name="catalogo"),
    path("catalogo/seguimento/", public.registrar_seguimento_professor, name="registrar_seguimento_professor"),
    path("catalogo/eixos/", public.selecionar_eixos, name="selecionar_eixos"),
    path("avisos/<int:aviso_id>/responder/", public.responder_aviso, name="responder_aviso"),
    path("curso/<slug:slug>/", public.detalhes_curso_publico, name="detalhes_curso"),
    path("curso/<slug:slug>/matricular/", public.matricular_curso_agora, name="matricular_curso"),
]
