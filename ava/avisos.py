"""Seleção e validação dos avisos mostrados no AVA."""

from django import forms
from django.db.models import Q
from django.utils import timezone

from core.models import AvisoAVA, TipoUsuarioCadastro, Usuario
from curriculum.models import Escola


def aviso_pendente(user):
    if not user.is_authenticated:
        return None
    agora = timezone.now()
    return (
        AvisoAVA.objects.filter(ativo=True)
        .filter(Q(cliente_id=user.cliente_id) | Q(cliente__isnull=True))
        .filter(Q(inicio__isnull=True) | Q(inicio__lte=agora))
        .filter(Q(fim__isnull=True) | Q(fim__gte=agora))
        .exclude(respostas__usuario=user)
        .prefetch_related("campos", "tipos_cadastro")
        .order_by("created_at", "pk")
        .first()
    )


class RespostaAvisoForm(forms.Form):
    def __init__(self, *args, aviso, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.aviso = aviso
        self.user = user
        if aviso.solicitar_tipo_cadastro and user.role not in {Usuario.Role.ADMIN_CLIENTE, Usuario.Role.SUPER_ADMIN}:
            tipos = TipoUsuarioCadastro.raw_objects.filter(cliente_id=user.cliente_id, ativo=True, is_deleted=False)
            ids = list(aviso.tipos_cadastro.values_list("pk", flat=True))
            if ids:
                tipos = tipos.filter(pk__in=ids)
            self.fields["tipo_cadastro"] = forms.ModelChoiceField(
                queryset=tipos.order_by("ordem_exibicao", "nome"),
                label="Tipo de cadastro", empty_label="Selecione seu tipo de cadastro",
            )
            if not user.escola_id:
                self.fields["escola"] = forms.ModelChoiceField(
                    queryset=Escola.raw_objects.filter(cliente_id=user.cliente_id, is_deleted=False).order_by("nome"),
                    required=False, label="Escola (obrigatória para diretor, coordenador ou professor)",
                    empty_label="Selecione sua escola, se necessário",
                    widget=forms.Select(attrs={"class": "form-select"}),
                )
        for campo in aviso.campos.all():
            if campo.tipo == campo.Tipo.ESCOLHA:
                choices = [(item.strip(), item.strip()) for item in campo.opcoes.splitlines() if item.strip()]
                field = forms.ChoiceField(choices=[("", "Selecione uma opção"), *choices], required=campo.obrigatorio)
            else:
                widget = forms.Textarea(attrs={"rows": 3}) if campo.tipo == campo.Tipo.TEXTO_LONGO else forms.TextInput()
                field = forms.CharField(required=campo.obrigatorio, max_length=2000 if campo.tipo == campo.Tipo.TEXTO_LONGO else 255, widget=widget)
            field.label = campo.rotulo
            field.widget.attrs["class"] = "form-select" if campo.tipo == campo.Tipo.ESCOLHA else "form-control"
            self.fields[f"campo_{campo.pk}"] = field
        if "tipo_cadastro" in self.fields:
            self.fields["tipo_cadastro"].widget.attrs["class"] = "form-select"

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get("tipo_cadastro")
        if tipo and tipo.role_interno in self.user.ESCOLA_REQUIRED_ROLES and not (self.user.escola_id or cleaned.get("escola")):
            self.add_error("escola", "Selecione sua escola para esse tipo de cadastro.")
        return cleaned


def avisos_ava(request):
    if not request.path.startswith("/ava/") or not request.user.is_authenticated:
        return {}
    aviso = aviso_pendente(request.user)
    if not aviso:
        return {}
    return {"aviso_ava": aviso, "aviso_ava_form": RespostaAvisoForm(aviso=aviso, user=request.user)}
