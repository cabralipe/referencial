"""Células de texto da construção colaborativa do plano de educação."""

from django.conf import settings
from django.db import models
import secrets

from core.mixins import TenantModel


class LinhaPlanoEducacao(TenantModel):
    sala = models.ForeignKey("ava.SalaGT", on_delete=models.CASCADE, related_name="linhas_plano")
    codigo = models.CharField(max_length=30)
    tipo = models.CharField(max_length=10, choices=[
        ("objetivo", "Objetivo"), ("meta", "Meta"),
        ("estrategia", "Estratégia"), ("indicador", "Indicador"),
    ])
    ordem = models.PositiveIntegerField()
    objetivo_relacionado = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="metas_plano")
    texto = models.TextField(blank=True, default="")
    revisao = models.PositiveIntegerField(default=0)
    editado_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["ordem", "id"]
        constraints = [models.UniqueConstraint(fields=["sala", "tipo", "codigo"], name="uniq_linha_plano_tipo_codigo")]

    @property
    def rotulo(self):
        return f"{self.get_tipo_display()} {self.codigo}"


def gerar_token_consulta():
    return secrets.token_urlsafe(32)


class ConsultaPublicaPlano(TenantModel):
    ciclo = models.OneToOneField("ava.CicloReferencial", on_delete=models.CASCADE, related_name="consulta_publica_plano")
    token = models.CharField(max_length=64, unique=True, default=gerar_token_consulta)
    ativa = models.BooleanField(default=True)


class ParticipanteConsultaPlano(TenantModel):
    consulta = models.ForeignKey(ConsultaPublicaPlano, on_delete=models.CASCADE, related_name="participantes")
    cpf_hash = models.CharField(max_length=64)
    nome = models.CharField(max_length=150)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["consulta", "cpf_hash"], name="uniq_participante_consulta_cpf")]


class SugestaoConsultaPlano(TenantModel):
    consulta = models.ForeignKey(ConsultaPublicaPlano, on_delete=models.CASCADE, related_name="sugestoes")
    participante = models.ForeignKey(ParticipanteConsultaPlano, on_delete=models.PROTECT, related_name="sugestoes")
    linha = models.ForeignKey(LinhaPlanoEducacao, on_delete=models.CASCADE, related_name="sugestoes_publicas")
    texto = models.TextField()
