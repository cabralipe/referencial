from __future__ import annotations

from django.db.models import QuerySet

from ava.models import Atividade, Curso, CursoModulo
from core.models import Usuario


AVA_EIXO_BYPASS_ROLES = {
    Usuario.Role.ADMIN_CLIENTE,
    Usuario.Role.SUPER_ADMIN,
}

AVA_EIXO_RESTRICTABLE_ROLES = {
    Usuario.Role.DIRETOR,
    Usuario.Role.COORDENADOR_PEDAGOGICO,
    Usuario.Role.PROFESSOR,
    Usuario.Role.ARTICULADOR,
    Usuario.Role.REVISOR,
    Usuario.Role.MEMBRO_GT,
    Usuario.Role.LEITOR,
}


def user_bypasses_eixo_filter(user) -> bool:
    return getattr(user, "role", None) in AVA_EIXO_BYPASS_ROLES


def get_user_eixo_ids(user, cliente_id) -> set[int]:
    cache = getattr(user, "_ava_eixo_ids_cache", None)
    if cache is None:
        cache = {}
        setattr(user, "_ava_eixo_ids_cache", cache)
    if cliente_id not in cache:
        cache[cliente_id] = set(
            user.eixos.filter(cliente_id=cliente_id, ativo=True).values_list("id", flat=True)
        )
    return cache[cliente_id]


def object_has_allowed_eixo(obj, user_eixo_ids: set[int]) -> bool:
    prefetched = getattr(obj, "_prefetched_objects_cache", {})
    if "eixos" in prefetched:
        return any(getattr(eixo, "ativo", False) and eixo.id in user_eixo_ids for eixo in prefetched["eixos"])
    return obj.eixos.filter(id__in=user_eixo_ids, ativo=True).exists()


def course_requires_eixo(curso: Curso) -> bool:
    return curso.eixos.exists()


def eixo_restriction_applies_to_user(user, restriction_roles) -> bool:
    role = getattr(user, "role", None)
    if role in AVA_EIXO_BYPASS_ROLES:
        return False
    roles = [item for item in (restriction_roles or []) if item in AVA_EIXO_RESTRICTABLE_ROLES]
    if not roles:
        return True
    return role in roles


def user_can_access_course_by_eixo(user, curso: Curso) -> bool:
    if not getattr(user, "is_authenticated", False):
        return not course_requires_eixo(curso)
    if user_bypasses_eixo_filter(user):
        return True
    if not eixo_restriction_applies_to_user(user, getattr(curso, "eixos_restricao_roles", [])):
        return True
    if not course_requires_eixo(curso):
        return True
    return object_has_allowed_eixo(curso, get_user_eixo_ids(user, curso.cliente_id))


def course_eixo_block_message(curso: Curso) -> str:
    eixos = ", ".join(curso.eixos.filter(ativo=True).order_by("ordem_exibicao", "nome").values_list("nome", flat=True))
    if not eixos:
        return "Este curso esta restrito por eixo e seu usuario nao possui permissao para acessa-lo."
    return (
        "Este curso esta restrito ao(s) eixo(s) "
        f"{eixos}. Seu usuario nao esta vinculado a nenhum eixo permitido para este curso."
    )


def filter_courses_for_user_by_eixo(queryset: QuerySet[Curso], user) -> QuerySet[Curso]:
    if not getattr(user, "is_authenticated", False):
        return queryset.filter(eixos__isnull=True)
    if user_bypasses_eixo_filter(user):
        return queryset
    return queryset.distinct()


def module_requires_eixo(modulo: CursoModulo) -> bool:
    return modulo.eixos.exists()


def module_is_closed_for_user(user, modulo: CursoModulo) -> bool:
    return modulo.acesso_bloqueado and not user_bypasses_eixo_filter(user)


def module_closed_message(modulo: CursoModulo) -> str:
    return (modulo.mensagem_bloqueio or "").strip() or "Este módulo está fechado. Aguarde a liberação pelo administrador."


def user_can_access_module_by_eixo(user, modulo: CursoModulo) -> bool:
    if not getattr(user, "is_authenticated", False):
        return not module_requires_eixo(modulo)
    if user_bypasses_eixo_filter(user):
        return True
    if not eixo_restriction_applies_to_user(user, getattr(modulo, "eixos_restricao_roles", [])):
        return True
    if not module_requires_eixo(modulo):
        return True
    return object_has_allowed_eixo(modulo, get_user_eixo_ids(user, modulo.cliente_id))


def module_eixo_block_message(modulo: CursoModulo) -> str:
    eixos = ", ".join(modulo.eixos.filter(ativo=True).order_by("ordem_exibicao", "nome").values_list("nome", flat=True))
    if not eixos:
        return "Este modulo esta restrito por eixo e seu usuario nao possui permissao para acessa-lo."
    return (
        "Este modulo esta restrito ao(s) eixo(s) "
        f"{eixos}. Seu usuario nao esta vinculado a nenhum eixo permitido para este modulo."
    )


def activity_requires_eixo(atividade: Atividade) -> bool:
    return atividade.eixos.exists()


def activity_is_manually_blocked(atividade: Atividade) -> bool:
    return bool(getattr(atividade, "acesso_bloqueado", False))


def activity_manual_block_message(atividade: Atividade) -> str:
    mensagem = (getattr(atividade, "mensagem_bloqueio", "") or "").strip()
    if mensagem:
        return mensagem
    return "Atividade bloqueada. Esta atividade esta temporariamente indisponivel."


def user_can_access_activity_by_eixo(user, atividade: Atividade) -> bool:
    if not getattr(user, "is_authenticated", False):
        return not activity_requires_eixo(atividade)
    if user_bypasses_eixo_filter(user):
        return True
    if not eixo_restriction_applies_to_user(user, getattr(atividade, "eixos_restricao_roles", [])):
        return True
    if not activity_requires_eixo(atividade):
        return True
    return object_has_allowed_eixo(atividade, get_user_eixo_ids(user, atividade.cliente_id))


def user_can_access_activity(user, atividade: Atividade) -> bool:
    if getattr(user, "is_authenticated", False) and user_bypasses_eixo_filter(user):
        return True
    if activity_is_manually_blocked(atividade):
        return False
    return user_can_access_activity_by_eixo(user, atividade)


def activity_eixo_block_message(atividade: Atividade) -> str:
    eixos = ", ".join(atividade.eixos.filter(ativo=True).order_by("ordem_exibicao", "nome").values_list("nome", flat=True))
    if not eixos:
        return "Esta atividade esta restrita por eixo e seu usuario nao possui permissao para acessa-la."
    return (
        "Esta atividade esta restrita ao(s) eixo(s) "
        f"{eixos}. Seu usuario nao esta vinculado a nenhum eixo permitido para esta atividade."
    )


def activity_block_message(user, atividade: Atividade) -> str:
    if not (getattr(user, "is_authenticated", False) and user_bypasses_eixo_filter(user)):
        if activity_is_manually_blocked(atividade):
            return activity_manual_block_message(atividade)
    return activity_eixo_block_message(atividade)
