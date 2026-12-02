"""Modelos centrais de multi-cliente e autenticação."""

from __future__ import annotations

from typing import Optional

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from .mixins import TenantModel, TimeStampedModel


class Cliente(TimeStampedModel):
    nome = models.CharField(max_length=255)
    slug = models.SlugField(unique=True, validators=[RegexValidator(r"^[a-z0-9-]+$")])
    ativo = models.BooleanField(default=True)
    popup_eixos_ativo = models.BooleanField(
        "Exibir popup de seleção de eixos no AVA",
        default=False,
        help_text=(
            "Quando ativo, exibe o popup obrigatório de seleção de eixos ao entrar no "
            "catálogo do AVA para usuários que ainda não escolheram seus eixos."
        ),
    )

    class Meta:
        ordering = ("nome",)

    def __str__(self) -> str:  # pragma: no cover - legibilidade no admin
        return self.nome


class ClienteConfig(TenantModel):
    chave = models.CharField(max_length=100)
    valor_texto = models.TextField()

    class Meta:
        unique_together = ("cliente", "chave")
        verbose_name = "Configuração de Cliente"
        verbose_name_plural = "Configurações de Clientes"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.cliente}::{self.chave}"


class ClienteFeatureFlag(TenantModel):
    flag = models.CharField(max_length=100)
    ativo = models.BooleanField(default=False)

    class Meta:
        unique_together = ("cliente", "flag")

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.cliente}::{self.flag}={self.ativo}"


class ClienteTema(TenantModel):
    logo_url = models.URLField(blank=True)
    cor_primaria = models.CharField(max_length=7, default="#004aad")
    cor_secundaria = models.CharField(max_length=7, default="#00b4d8")
    meb_avatar_url = models.URLField(blank=True)
    rodape_html = models.TextField(blank=True)
    cabecalho_html = models.TextField(blank=True)

    class Meta:
        unique_together = ("cliente", "cor_primaria", "cor_secundaria")


class Eixo(TenantModel):
    nome = models.CharField("Nome", max_length=150)
    descricao = models.TextField("Descricao", blank=True)
    ativo = models.BooleanField("Ativo", default=True)
    ordem_exibicao = models.PositiveIntegerField("Ordem de exibicao", default=0)

    class Meta:
        ordering = ("ordem_exibicao", "nome")
        unique_together = ("cliente", "nome")
        verbose_name = "Eixo"
        verbose_name_plural = "Eixos"

    def __str__(self) -> str:  # pragma: no cover
        return self.nome


class UsuarioManager(BaseUserManager):
    use_in_migrations = True

    REQUIRED_ESCOLA_ROLES = {
        "diretor",
        "coordenador_pedagogico",
        "professor",
    }

    def _create_user(self, email: str, password: Optional[str], **extra_fields):
        if not email:
            raise ValueError("O e-mail é obrigatório")
        email = self.normalize_email(email)
        tipo_cadastro = extra_fields.get("tipo_cadastro")
        tipo_cadastro_id = extra_fields.get("tipo_cadastro_id")
        if tipo_cadastro is None and tipo_cadastro_id:
            tipo_model = self.model._meta.get_field("tipo_cadastro").remote_field.model
            tipo_cadastro = tipo_model.raw_objects.filter(pk=tipo_cadastro_id, ativo=True, is_deleted=False).first()
        if tipo_cadastro is not None:
            extra_fields.setdefault("cliente_id", getattr(tipo_cadastro, "cliente_id", None))
            extra_fields.setdefault("seguimento", getattr(tipo_cadastro, "seguimento", "") or "")
            extra_fields["role"] = getattr(tipo_cadastro, "role_interno", extra_fields.get("role"))
            extra_fields.setdefault("area_atuacao_confirmada_em", timezone.now())
        user = self.model(email=email, **extra_fields)
        role = extra_fields.get("role") or Usuario.Role.LEITOR
        if role != Usuario.Role.SUPER_ADMIN and not user.cliente_id:
            raise ValueError("Usuários não super_admin devem possuir cliente")
        if role == Usuario.Role.SUPER_ADMIN and user.cliente_id:
            raise ValueError("Super admin não pode possuir cliente")
        if role in self.REQUIRED_ESCOLA_ROLES and not user.escola_id:
            raise ValueError("Diretor, Coordenador Pedagógico e Professor devem possuir escola")
        if role == Usuario.Role.SUPER_ADMIN and user.escola_id:
            raise ValueError("Super admin não pode possuir escola")
        escola_cliente_id = None
        if user.escola_id:
            escola = extra_fields.get("escola")
            if escola is not None:
                escola_cliente_id = getattr(escola, "cliente_id", None)
            else:
                from curriculum.models import Escola

                escola_cliente_id = (
                    Escola.raw_objects.filter(pk=user.escola_id).values_list("cliente_id", flat=True).first()
                )
        if user.escola_id and user.cliente_id and escola_cliente_id and escola_cliente_id != user.cliente_id:
            raise ValueError("Escola deve pertencer ao mesmo cliente do usuário")
        user.set_password(password)
        user.save(using=self._db)
        if role != Usuario.Role.SUPER_ADMIN and user.cliente_id:
            user.clientes.add(user.cliente_id)
        return user

    def create_user(self, email: str, password: Optional[str] = None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("role", Usuario.Role.LEITOR)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email: str, password: Optional[str], **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", Usuario.Role.SUPER_ADMIN)
        extra_fields.setdefault("cliente", None)
        extra_fields.setdefault("escola", None)
        return self._create_user(email, password, **extra_fields)


class Usuario(AbstractUser):
    AREA_ATUACAO_GENERIC_SLUGS = {
        "diretor",
        "coordenador-pedagogico",
        "professor",
        "professor-geral",
    }

    class Role(models.TextChoices):
        SUPER_ADMIN = "super_admin", "Super Admin"
        ADMIN_CLIENTE = "admin_cliente", "Admin do Cliente"
        DIRETOR = "diretor", "Diretor"
        COORDENADOR_PEDAGOGICO = "coordenador_pedagogico", "Coordenador Pedagógico"
        PROFESSOR = "professor", "Professor"
        ARTICULADOR = "articulador", "Redator"
        REVISOR = "revisor", "Revisor"
        MEMBRO_GT = "membro_gt", "Membro GT"
        LEITOR = "leitor", "Leitor"

    class Seguimento(models.TextChoices):
        PROFISSIONAL_APOIO = "profissional_apoio", "Profissional de Apoio"
        PROFESSOR_ANOS_INICIAIS = "professor_anos_iniciais", "Professor - Anos Iniciais"
        PROFESSOR_ANOS_FINAIS = "professor_anos_finais", "Professor - Anos Finais"
        PROFESSOR_EJA = "professor_eja", "Professor - EJA"

    ESCOLA_REQUIRED_ROLES = {
        Role.DIRETOR,
        Role.COORDENADOR_PEDAGOGICO,
        Role.PROFESSOR,
    }

    # Papeis dispensados de selecionar eixos (administradores).
    EIXO_EXEMPT_ROLES = {
        Role.SUPER_ADMIN,
        Role.ADMIN_CLIENTE,
    }

    username = None
    email = models.EmailField("E-mail", unique=True)
    nome = models.CharField(max_length=255)
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.PROTECT,
        related_name="usuarios",
        null=True,
        blank=True,
    )
    clientes = models.ManyToManyField(
        Cliente,
        related_name="usuarios_permitidos",
        blank=True,
    )
    escola = models.ForeignKey(
        "curriculum.Escola",
        on_delete=models.PROTECT,
        related_name="usuarios",
        null=True,
        blank=True,
    )
    tipo_cadastro = models.ForeignKey(
        "core.TipoUsuarioCadastro",
        on_delete=models.SET_NULL,
        related_name="usuarios",
        null=True,
        blank=True,
    )
    area_atuacao_confirmada_em = models.DateTimeField(null=True, blank=True)
    role = models.CharField(max_length=30, choices=Role.choices, default=Role.LEITOR)
    seguimento = models.CharField(max_length=40, choices=Seguimento.choices, blank=True, default="")
    eixos = models.ManyToManyField(
        Eixo,
        related_name="usuarios",
        blank=True,
        verbose_name="Eixos AVA",
        help_text="Eixos que este usuario pode acessar no AVA.",
    )
    ava_multimunicipio = models.BooleanField(
        "Permitir gestão de múltiplos municípios no AVA",
        default=False,
        help_text="Disponível para redatores. Quando ativo, limita a Gestão AVA aos municípios selecionados abaixo.",
    )
    ava_clientes = models.ManyToManyField(
        Cliente,
        related_name="redatores_ava_permitidos",
        blank=True,
        verbose_name="Municípios permitidos na Gestão AVA",
        help_text="Municípios cujos AVAs este redator poderá visualizar e gerenciar.",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = ["nome"]

    objects = UsuarioManager()

    class Meta:
        verbose_name = "Usuário"
        verbose_name_plural = "Usuários"
        ordering = ("email",)

    def __str__(self) -> str:  # pragma: no cover
        return self.email

    def _sync_from_tipo_cadastro(self) -> None:
        if not self.tipo_cadastro_id:
            return
        tipo_cadastro = self.tipo_cadastro
        self.role = tipo_cadastro.role_interno
        self.seguimento = tipo_cadastro.seguimento or ""
        if not self.cliente_id:
            self.cliente_id = tipo_cadastro.cliente_id

    def confirmar_area_atuacao(self, tipo_cadastro: "TipoUsuarioCadastro") -> None:
        self.tipo_cadastro = tipo_cadastro
        self.area_atuacao_confirmada_em = timezone.now()
        self.save(update_fields=["tipo_cadastro", "area_atuacao_confirmada_em"])

    @property
    def area_atuacao_pendente(self) -> bool:
        if self.role not in self.ESCOLA_REQUIRED_ROLES or not self.cliente_id:
            return False
        if self.area_atuacao_confirmada_em:
            return False
        if not self.tipo_cadastro_id:
            return True
        return (getattr(self.tipo_cadastro, "slug", "") or "") in self.AREA_ATUACAO_GENERIC_SLUGS

    @property
    def eixos_pendente(self) -> bool:
        """Indica se o usuario ainda precisa selecionar seus eixos.

        Obrigatorio para todos os papeis, exceto administradores
        (super admin e admin do cliente).
        """
        if self.role in self.EIXO_EXEMPT_ROLES:
            return False
        if not self.pk or not self.cliente_id:
            return False
        return not self.eixos.exists()

    def clean(self):  # type: ignore[override]
        self._sync_from_tipo_cadastro()
        if self.seguimento == self.Seguimento.PROFISSIONAL_APOIO:
            self.role = self.Role.LEITOR
        super().clean()
        if self.tipo_cadastro_id and self.tipo_cadastro.cliente_id != self.cliente_id:
            raise ValidationError({"tipo_cadastro": "O tipo de usuário deve pertencer ao mesmo cliente do usuário."})
        if self.role != self.Role.SUPER_ADMIN and not self.cliente_id:
            raise ValidationError({"cliente": "Usuários não super_admin devem possuir cliente."})
        if self.role in self.ESCOLA_REQUIRED_ROLES and not self.escola_id:
            raise ValidationError({"escola": "Diretor, Coordenador Pedagógico e Professor devem possuir escola."})
        if self.role == self.Role.SUPER_ADMIN:
            if self.cliente_id:
                raise ValidationError({"cliente": "Super admin não pode possuir cliente."})
            if self.escola_id:
                raise ValidationError({"escola": "Super admin não pode possuir escola."})
        escola_cliente_id = None
        if self.escola_id:
            from curriculum.models import Escola

            escola_cliente_id = Escola.raw_objects.filter(pk=self.escola_id).values_list("cliente_id", flat=True).first()
        if self.escola_id and self.cliente_id and escola_cliente_id and escola_cliente_id != self.cliente_id:
            raise ValidationError({"escola": "Escola deve pertencer ao mesmo cliente do usuário."})

    def save(self, *args, **kwargs):  # type: ignore[override]
        self._sync_from_tipo_cadastro()
        # Profissional de Apoio participa como cursista, nunca como professor.
        if self.seguimento == self.Seguimento.PROFISSIONAL_APOIO:
            self.role = self.Role.LEITOR
        update_fields = kwargs.get("update_fields")
        if update_fields and self.seguimento == self.Seguimento.PROFISSIONAL_APOIO:
            update_fields = set(update_fields)
            update_fields.add("role")
            kwargs["update_fields"] = list(update_fields)
        if update_fields and self.tipo_cadastro_id:
            update_fields = set(update_fields)
            update_fields.update({"role", "seguimento", "cliente"})
            kwargs["update_fields"] = list(update_fields)
        super().save(*args, **kwargs)
        if not self.pk:
            return
        if self.role == self.Role.SUPER_ADMIN:
            if self.clientes.exists():
                self.clientes.clear()
            return
        if self.cliente_id and not self.clientes.filter(pk=self.cliente_id).exists():
            self.clientes.add(self.cliente_id)

    def can_access_cliente(self, cliente_id: int | None) -> bool:
        if not cliente_id:
            return False
        if self.role == self.Role.SUPER_ADMIN:
            return True
        if self.cliente_id == cliente_id:
            return True
        return self.clientes.filter(pk=cliente_id).exists()

    def get_default_cliente_id(self) -> int | None:
        if self.cliente_id:
            return self.cliente_id
        first_allowed = self.clientes.values_list("id", flat=True).order_by("id").first()
        if first_allowed:
            return int(first_allowed)
        return None

    def get_clientes_queryset(self):
        if self.role == self.Role.SUPER_ADMIN:
            return Cliente.objects.filter(ativo=True).order_by("nome")
        cliente_ids = set(self.clientes.values_list("id", flat=True))
        if self.cliente_id:
            cliente_ids.add(self.cliente_id)
        if not cliente_ids:
            return Cliente.objects.none()
        return Cliente.objects.filter(pk__in=cliente_ids, ativo=True).order_by("nome")

    def get_ava_clientes_queryset(self):
        """Municípios que o usuário pode consultar na Gestão AVA."""
        if self.role == self.Role.SUPER_ADMIN:
            return Cliente.objects.filter(ativo=True).order_by("nome")
        if self.role == self.Role.ARTICULADOR and self.ava_multimunicipio:
            permitidos = self.ava_clientes.filter(ativo=True).order_by("nome")
            if permitidos.exists():
                return permitidos
        if self.cliente_id:
            return Cliente.objects.filter(pk=self.cliente_id, ativo=True)
        return Cliente.objects.none()

    def get_ava_cliente_ids(self) -> list[int]:
        return list(self.get_ava_clientes_queryset().values_list("id", flat=True))

    def can_manage_ava_cliente(self, cliente_id: int | None) -> bool:
        if not cliente_id:
            return False
        return self.get_ava_clientes_queryset().filter(pk=cliente_id).exists()

    @property
    def is_super_admin(self) -> bool:
        return self.role == self.Role.SUPER_ADMIN


class TipoUsuarioCadastro(TenantModel):
    class AcessoPPP(models.TextChoices):
        EDITAR = "editar", "Pode editar"
        VISUALIZAR = "visualizar", "Apenas visualizar"

    ROLE_CHOICES = (
        (Usuario.Role.DIRETOR, "Diretor"),
        (Usuario.Role.COORDENADOR_PEDAGOGICO, "Coordenador Pedagógico"),
        (Usuario.Role.PROFESSOR, "Professor"),
        (Usuario.Role.LEITOR, "Cursista"),
    )

    nome = models.CharField(max_length=120)
    slug = models.SlugField()
    role_interno = models.CharField(max_length=30, choices=ROLE_CHOICES)
    seguimento = models.CharField(
        max_length=40,
        choices=Usuario.Seguimento.choices,
        blank=True,
        default="",
        help_text="Opcional. Use apenas para mapear tipos de professor aos seguimentos legados do AVA.",
    )
    acesso_ppp = models.CharField(max_length=20, choices=AcessoPPP.choices, default=AcessoPPP.VISUALIZAR)
    exibir_no_cadastro = models.BooleanField(default=True)
    ativo = models.BooleanField(default=True)
    ordem_exibicao = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("ordem_exibicao", "nome")
        unique_together = ("cliente", "slug")
        verbose_name = "Tipo de Usuário de Cadastro"
        verbose_name_plural = "Tipos de Usuário de Cadastro"

    def __str__(self) -> str:  # pragma: no cover
        return self.nome

    def clean(self):  # type: ignore[override]
        super().clean()
        if self.seguimento and self.role_interno != Usuario.Role.PROFESSOR:
            if not (
                self.seguimento == Usuario.Seguimento.PROFISSIONAL_APOIO
                and self.role_interno == Usuario.Role.LEITOR
            ):
                raise ValidationError({"seguimento": "Apenas tipos de professor podem usar seguimento, exceto Profissional de Apoio (cursista)."})


class AvisoAVA(TimeStampedModel):
    """Campanha exibida uma vez por usuário no AVA."""

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, null=True, blank=True)
    titulo = models.CharField(max_length=160)
    mensagem = models.TextField()
    ativo = models.BooleanField(default=True)
    solicitar_tipo_cadastro = models.BooleanField(default=False)
    tipos_cadastro = models.ManyToManyField(TipoUsuarioCadastro, blank=True)
    inicio = models.DateTimeField(null=True, blank=True)
    fim = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Aviso do AVA"
        verbose_name_plural = "Avisos do AVA"

    def __str__(self):
        return self.titulo

    def clean(self):
        if self.inicio and self.fim and self.fim <= self.inicio:
            raise ValidationError({"fim": "O fim deve ser posterior ao início."})


class CampoAvisoAVA(models.Model):
    class Tipo(models.TextChoices):
        TEXTO = "texto", "Texto curto"
        TEXTO_LONGO = "texto_longo", "Texto longo"
        ESCOLHA = "escolha", "Lista de opções"

    aviso = models.ForeignKey(AvisoAVA, on_delete=models.CASCADE, related_name="campos")
    rotulo = models.CharField(max_length=160)
    chave = models.SlugField(max_length=60)
    tipo = models.CharField(max_length=12, choices=Tipo.choices, default=Tipo.TEXTO)
    opcoes = models.TextField(blank=True, help_text="Uma opção por linha, para lista de opções.")
    obrigatorio = models.BooleanField(default=True)
    ordem = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("ordem", "pk")
        constraints = [models.UniqueConstraint(fields=["aviso", "chave"], name="uniq_campo_aviso_chave")]

    def clean(self):
        if self.tipo == self.Tipo.ESCOLHA and not self.opcoes.strip():
            raise ValidationError({"opcoes": "Informe ao menos uma opção."})

    def __str__(self):
        return self.rotulo


class RespostaAvisoAVA(models.Model):
    aviso = models.ForeignKey(AvisoAVA, on_delete=models.CASCADE, related_name="respostas")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    tipo_cadastro = models.ForeignKey(TipoUsuarioCadastro, on_delete=models.SET_NULL, null=True, blank=True)
    dados = models.JSONField(default=dict)
    respondido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["aviso", "usuario"], name="uniq_resposta_aviso_usuario")]
        verbose_name = "Resposta a aviso do AVA"
        verbose_name_plural = "Respostas a avisos do AVA"


class AuditLog(TenantModel):
    usuario_id = models.IntegerField(null=True, blank=True)
    entidade = models.CharField(max_length=150)
    entidade_id = models.CharField(max_length=255)
    acao = models.CharField(max_length=100)
    diff_json = models.JSONField(default=dict)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["cliente", "entidade", "entidade_id"]),
            models.Index(fields=["timestamp"]),
        ]
        ordering = ("-timestamp",)


class ThrottleBlock(models.Model):
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="throttle_blocks",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="throttle_blocks",
    )
    scope = models.CharField(max_length=100)
    ident = models.CharField(max_length=255, blank=True)
    cache_key = models.CharField(max_length=255, unique=True)
    wait_seconds = models.IntegerField(default=0)
    blocked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["cliente", "blocked_until"]),
            models.Index(fields=["blocked_until"]),
        ]
        ordering = ("-blocked_until", "-created_at")

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.scope}:{self.ident or 'anon'}"


class ScoreEntry(TenantModel):
    """Registra pontos de gamificação por usuário."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="score_entries",
    )
    origem_tipo = models.CharField(max_length=50)
    origem_id = models.CharField(max_length=64, blank=True)
    tarefa_id = models.IntegerField(null=True, blank=True)
    pontos = models.IntegerField(default=0)
    descricao = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["cliente", "usuario", "created_at"]),
            models.Index(fields=["cliente", "origem_tipo", "origem_id"]),
        ]
        verbose_name = "Score"
        verbose_name_plural = "Scores"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.usuario_id} +{self.pontos} ({self.origem_tipo})"


class UserSessionLog(TimeStampedModel):
    usuario = models.ForeignKey(
        "core.Usuario",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="session_logs",
    )
    cliente = models.ForeignKey(
        "core.Cliente",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="session_logs",
    )
    session_key = models.CharField(max_length=64, unique=True)
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    user_agent = models.TextField(blank=True)
    device = models.CharField(max_length=100, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["cliente", "last_seen_at"]),
            models.Index(fields=["last_seen_at"]),
        ]

    def __str__(self) -> str:  # pragma: no cover
        usuario = getattr(self.usuario, "email", "desconhecido")
        return f"Sessão {self.session_key} ({usuario})"
