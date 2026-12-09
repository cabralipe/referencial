"""Fluxo simples do plano: ciclo, categorias, tabela, participantes e exportação."""

import csv
import io
import json
import mimetypes
import hashlib
import hmac
import re
from datetime import timedelta
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Min, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from ava.data.pne_2026 import FONTE_PNE
from ava.models import CicloReferencial, InscricaoSalaGT, LinhaPlanoEducacao, MaterialReferenciaPlano, SalaGT, ConsultaPublicaPlano, ParticipanteConsultaPlano, SugestaoConsultaPlano
from ava.services import plano_educacao_service as plano
from ava.services.gt_access import e_admin_referencial
from ava.services.gt_sala_service import SalaGTService
from ava.views.gt import _cliente_atual, _cliente_ids, _ciclo_atual, _contexto_base, _obter_sala, gt_required, gt_admin_required
from core.models import AuditLog


def _ciclo(request):
    cliente = _cliente_atual(request)
    ciclo, ciclos = _ciclo_atual(request, cliente)
    if ciclo is None:
        ciclo, _ = CicloReferencial.raw_objects.get_or_create(
            cliente=cliente, nome="Plano de Educação 2026–2036", is_deleted=False,
            defaults={"inscricoes_abertas": True},
        )
    plano.preparar_ciclo(ciclo)
    return cliente, ciclo, ciclos


def _salas(ciclo):
    return SalaGT.raw_objects.filter(ciclo=ciclo, gt__isnull=True, is_deleted=False).select_related("objetivo", "ciclo", "cliente")


def _contexto_sala(request, sala, aba):
    contexto = _contexto_base(request, sala.cliente)
    contexto.update(sala=sala, aba=aba, ciclo_atual=sala.ciclo,
                    pode_ler=plano.pode_ler(request.user, sala),
                    editavel=plano.pode_editar(request.user, sala), fonte_pne=FONTE_PNE)
    return contexto


@gt_required
def catalogo(request):
    cliente, ciclo, ciclos = _ciclo(request)
    salas = _salas(ciclo).annotate(
        total_metas=Count("linhas_plano", filter=Q(linhas_plano__tipo="meta", linhas_plano__is_deleted=False), distinct=True),
        total_estrategias=Count("linhas_plano", filter=Q(linhas_plano__tipo="estrategia", linhas_plano__is_deleted=False), distinct=True),
        preenchidas=Count("linhas_plano", filter=Q(linhas_plano__is_deleted=False) & ~Q(linhas_plano__texto=""), distinct=True),
        total_linhas=Count("linhas_plano", filter=Q(linhas_plano__is_deleted=False), distinct=True),
    )
    busca = request.GET.get("q", "").strip()
    if busca:
        salas = salas.filter(objetivo__titulo__icontains=busca)
    minhas = set(InscricaoSalaGT.raw_objects.filter(usuario=request.user, sala__ciclo=ciclo, is_deleted=False, estado="confirmada").values_list("sala_id", flat=True))
    cartoes = [{"sala": sala, "inscrito": sala.pk in minhas} for sala in salas]
    contexto = _contexto_base(request, cliente)
    materiais = MaterialReferenciaPlano.raw_objects.filter(
        cliente=cliente, is_deleted=False, ativo=True,
    ).filter(Q(ciclo__isnull=True) | Q(ciclo=ciclo))
    contexto.update(ciclo_atual=ciclo, ciclos=ciclos, cartoes=cartoes, busca=busca,
                    fonte_pne=FONTE_PNE, materiais_referencia=materiais)
    return render(request, "ava/plano/catalogo.html", contexto)


@gt_required
@never_cache
def material_download(request, material_id):
    materiais = MaterialReferenciaPlano.raw_objects.filter(
        cliente_id__in=_cliente_ids(request.user), is_deleted=False,
    ).filter(Q(ciclo__isnull=True) | Q(ciclo__is_deleted=False))
    if not e_admin_referencial(request.user):
        materiais = materiais.filter(ativo=True)
    material = get_object_or_404(
        materiais,
        pk=material_id,
    )
    if not material.arquivo:
        raise Http404("Este material não possui anexo.")
    try:
        arquivo = material.arquivo.open("rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404("Anexo não encontrado.") from exc
    nome = material.nome_original or Path(material.arquivo.name).name
    resposta = FileResponse(
        arquivo, as_attachment=True, filename=nome,
        content_type=mimetypes.guess_type(nome)[0] or "application/octet-stream",
    )
    resposta["X-Content-Type-Options"] = "nosniff"
    return resposta


@gt_required
@never_cache
def sala(request, sala_id):
    sala = _obter_sala(request, sala_id)
    if sala.gt_id:
        from ava.views import gt
        return gt.sala_trabalho(request, sala_id) if request.path.endswith('/trabalho/') else gt.sala_detalhe(request, sala_id)
    contexto = _contexto_sala(request, sala, "tabela")
    # A estrutura pode ser vista antes da inscrição; redações só após entrar.
    linhas = plano.linhas_serializadas(sala)
    if not contexto["pode_ler"]:
        for linha in linhas:
            linha.update(texto="", autor="", revisao=0)
    contexto.update(linhas=linhas)
    if contexto["pode_ler"]:
        contexto["sugestoes"] = SugestaoConsultaPlano.raw_objects.filter(
            cliente=sala.cliente, linha__sala=sala, is_deleted=False,
        ).select_related("linha", "participante").order_by("-created_at")
    return render(request, "ava/plano/tabela.html", contexto)


def _cpf_valido(valor):
    cpf = re.sub(r"\D", "", valor)
    if len(cpf) != 11 or len(set(cpf)) == 1:
        return None
    for tamanho in (9, 10):
        resto = sum(int(digito) * peso for digito, peso in zip(cpf[:tamanho], range(tamanho + 1, 1, -1))) * 10 % 11
        if int(cpf[tamanho]) != (0 if resto == 10 else resto):
            return None
    return cpf


def _cpf_hash(cpf):
    return hmac.new(settings.SECRET_KEY.encode(), cpf.encode(), hashlib.sha256).hexdigest()


@gt_admin_required
@require_http_methods(["GET", "POST"])
def gerir_consulta(request, ciclo_id):
    ciclo = get_object_or_404(
        CicloReferencial.raw_objects.select_related("cliente"),
        pk=ciclo_id, cliente_id__in=_cliente_ids(request.user), is_deleted=False,
    )
    cliente = ciclo.cliente
    consulta = ConsultaPublicaPlano.raw_objects.filter(ciclo=ciclo, is_deleted=False).first()
    if request.method == "POST":
        acao = request.POST.get("acao")
        if acao == "gerar" and consulta is None:
            consulta = ConsultaPublicaPlano.raw_objects.create(cliente=cliente, ciclo=ciclo)
        elif acao in {"ativar", "desativar"} and consulta:
            consulta.ativa = acao == "ativar"
            consulta.save(update_fields=["ativa", "updated_at"])
        else:
            raise Http404
        return redirect("ava:gt_plano_gerir_consulta", ciclo_id=ciclo.pk)
    contexto = _contexto_base(request, cliente)
    contexto.update(ciclo_atual=ciclo, consulta=consulta,
                    link_publico=request.build_absolute_uri(reverse("ava:gt_plano_consulta_entrada", args=[consulta.token])) if consulta else None)
    return render(request, "ava/plano/gerir_consulta.html", contexto)


@never_cache
@require_http_methods(["GET", "POST"])
def consulta_entrada(request, token):
    consulta = get_object_or_404(ConsultaPublicaPlano.raw_objects.select_related("ciclo", "cliente"), token=token, ativa=True, is_deleted=False)
    chave = f"consulta_plano_{consulta.pk}"
    erro = None
    if request.method == "GET":
        request.session.pop(chave, None)
    else:
        cpf = _cpf_valido(request.POST.get("cpf", ""))
        if not cpf:
            erro = "Informe um CPF válido."
        else:
            participante = ParticipanteConsultaPlano.raw_objects.filter(consulta=consulta, cpf_hash=_cpf_hash(cpf), is_deleted=False).first()
            if participante is None:
                nome = request.POST.get("nome", "").strip()
                if len(nome) < 3 or len(nome) > 150:
                    erro = "Informe seu nome completo (até 150 caracteres)."
                else:
                    participante = ParticipanteConsultaPlano.raw_objects.create(cliente=consulta.cliente, consulta=consulta, cpf_hash=_cpf_hash(cpf), nome=nome)
            if participante:
                request.session[chave] = participante.pk
                return redirect("ava:gt_plano_consulta_apresentacao", token=token)
    resposta = render(request, "ava/plano/consulta_entrada.html", {"consulta": consulta, "erro": erro})
    resposta["Cache-Control"] = "no-store"
    return resposta


def _participante_consulta(request, consulta):
    return ParticipanteConsultaPlano.raw_objects.filter(
        pk=request.session.get(f"consulta_plano_{consulta.pk}"), consulta=consulta, is_deleted=False,
    ).first()


@never_cache
@require_http_methods(["GET", "POST"])
def consulta_apresentacao(request, token):
    consulta = get_object_or_404(ConsultaPublicaPlano.raw_objects.select_related("ciclo", "cliente"), token=token, ativa=True, is_deleted=False)
    participante = _participante_consulta(request, consulta)
    if not participante:
        return redirect("ava:gt_plano_consulta_entrada", token=token)
    salas = list(_salas(consulta.ciclo).order_by("objetivo__ordem", "pk"))
    sala_id = request.GET.get("categoria") or (salas[0].pk if salas else None)
    sala = next((item for item in salas if str(item.pk) == str(sala_id)), None)
    if sala is None:
        raise Http404
    if request.method == "POST":
        linha_id = request.POST.get("linha_id", "")
        if not linha_id.isdecimal():
            raise Http404
        linha = get_object_or_404(LinhaPlanoEducacao.raw_objects, pk=linha_id, sala=sala, cliente=consulta.cliente, is_deleted=False)
        if not linha.texto.strip():
            raise Http404
        texto = request.POST.get("texto", "").strip()
        if not texto or len(texto) > 5000:
            messages.error(request, "Escreva uma opinião ou sugestão de até 5.000 caracteres.")
        else:
            SugestaoConsultaPlano.raw_objects.create(cliente=consulta.cliente, consulta=consulta, participante=participante, linha=linha, texto=texto)
            messages.success(request, "Sua contribuição foi registrada.")
        return redirect(f"{reverse('ava:gt_plano_consulta_apresentacao', args=[token])}?categoria={sala.pk}#linha-{linha.pk}")
    linhas = [linha for linha in plano.linhas_da_sala(sala) if linha.texto.strip()]
    minhas = SugestaoConsultaPlano.raw_objects.filter(consulta=consulta, participante=participante, linha__sala=sala, is_deleted=False).select_related("linha").order_by("-created_at")
    resposta = render(request, "ava/plano/consulta_apresentacao.html", {"consulta": consulta, "participante": participante, "salas": salas, "sala": sala, "linhas": linhas, "minhas": minhas})
    resposta["Cache-Control"] = "private, no-store"
    return resposta


@gt_required
@require_POST
def entrar(request, sala_id):
    sala = _obter_sala(request, sala_id)
    if sala.gt_id:
        from ava.views.gt import inscricao_solicitar
        return inscricao_solicitar(request, sala_id)
    try:
        plano.inscrever(request.user, sala)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("ava:gt_sala_trabalho", sala_id=sala.pk)


@gt_required
@never_cache
@require_http_methods(["GET", "POST"])
def celulas(request, sala_id):
    sala = _obter_sala(request, sala_id)
    if sala.gt_id or not plano.pode_ler(request.user, sala):
        raise PermissionDenied
    if request.method == "GET":
        return JsonResponse({"linhas": plano.linhas_serializadas(sala), "editavel": plano.pode_editar(request.user, sala)})
    try:
        dados = json.loads(request.body)
        if not isinstance(dados, dict):
            raise ValueError
        if dados.get("acao") == "adicionar":
            linha = plano.adicionar_linha(sala, request.user, dados.get("tipo"), dados.get("objetivo_id"))
            return JsonResponse({"linha": plano.serializar(linha)}, status=201)
        if type(dados.get("id")) is not int:
            raise ValidationError("Linha inválida.")
        linha, salva = plano.salvar_celula(sala, request.user, dados["id"], dados.get("texto"), dados.get("revisao"))
        return JsonResponse({"linha": plano.serializar(linha)}, status=200 if salva else 409)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError):
        return JsonResponse({"erro": "Dados inválidos."}, status=400)
    except ValidationError as exc:
        return JsonResponse({"erro": " ".join(exc.messages)}, status=400)
    except LinhaPlanoEducacao.DoesNotExist:
        raise Http404


class PeriodoRelatorioForm(forms.Form):
    inicio = forms.DateField(
        label="Data inicial", required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
    )
    fim = forms.DateField(
        label="Data final", required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
    )

    def clean(self):
        dados = super().clean()
        if dados.get("inicio") and dados.get("fim") and dados["inicio"] > dados["fim"]:
            self.add_error("fim", "A data final deve ser igual ou posterior à inicial.")
        return dados


class HistoricoPlanoForm(PeriodoRelatorioForm):
    categoria = forms.ModelChoiceField(
        label="Categoria", queryset=SalaGT.raw_objects.none(), required=False,
        empty_label="Todas as categorias", widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, ciclo, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = _salas(ciclo).order_by("objetivo__ordem")


def _dados_periodo(request):
    hoje = timezone.localdate()
    dados = request.GET.copy()
    if "inicio" not in dados and "fim" not in dados:
        dados.update(inicio=(hoje - timedelta(days=29)).isoformat(), fim=hoje.isoformat())
    return dados


def _pdf_relatorio(titulo, cliente, ciclo, periodo, cabecalhos, linhas, larguras, *, categoria=None):
    from ava.services.plano_pdf import gerar_relatorio

    contexto = [cliente.nome, ciclo.nome]
    if categoria:
        contexto.append(categoria.objetivo.titulo)
    if periodo["inicio"]:
        contexto.append(f"A partir de {periodo['inicio']:%d/%m/%Y}")
    if periodo["fim"]:
        contexto.append(f"Até {periodo['fim']:%d/%m/%Y}")
    conteudo = gerar_relatorio(titulo, contexto, cabecalhos, linhas, larguras)
    resposta = HttpResponse(conteudo, content_type="application/pdf")
    nome = f"{slugify(titulo)}-{slugify(cliente.nome)}-{slugify(ciclo.nome)}.pdf"
    resposta["Content-Disposition"] = f'attachment; filename="{nome}"'
    resposta["X-Content-Type-Options"] = "nosniff"
    return resposta


@gt_admin_required
@never_cache
def historico(request, ciclo_id):
    ciclo = get_object_or_404(
        CicloReferencial.raw_objects.select_related("cliente"),
        pk=ciclo_id, cliente_id__in=_cliente_ids(request.user), is_deleted=False,
    )
    cliente = ciclo.cliente
    form = HistoricoPlanoForm(_dados_periodo(request), ciclo=ciclo)
    registros = AuditLog.raw_objects.none()
    if form.is_valid():
        filtros = form.cleaned_data
        registros = AuditLog.raw_objects.filter(
            cliente=cliente, entidade=plano.ENTIDADE_HISTORICO, is_deleted=False,
            acao__in=plano.ACOES_HISTORICO, diff_json__ciclo_id=ciclo.pk,
        ).order_by("-timestamp", "-pk")
        if filtros["categoria"]:
            registros = registros.filter(diff_json__sala_id=filtros["categoria"].pk)
        if filtros["inicio"]:
            registros = registros.filter(timestamp__date__gte=filtros["inicio"])
        if filtros["fim"]:
            registros = registros.filter(timestamp__date__lte=filtros["fim"])
        if request.GET.get("formato") == "pdf":
            campos = registros.values_list(
                "timestamp", "diff_json__autor", "diff_json__email",
                "diff_json__categoria", "diff_json__item", "acao",
            )
            linhas = (
                (timezone.localtime(instante).strftime("%d/%m/%Y %H:%M"),
                 f"{autor}\n{email}", f"{categoria}\n{item}", plano.ACOES_HISTORICO[acao])
                for instante, autor, email, categoria, item, acao in campos.iterator()
            )
            return _pdf_relatorio(
                "Histórico de alterações", cliente, ciclo, filtros,
                ("Data e hora", "Responsável", "Categoria e item", "Ação"), linhas,
                (.18, .30, .32, .20), categoria=filtros["categoria"],
            )

    pagina = Paginator(registros, 30).get_page(request.GET.get("pagina"))
    alteracoes = [(registro, plano.ACOES_HISTORICO[registro.acao]) for registro in pagina]
    contexto = _contexto_base(request, cliente)
    contexto.update(ciclo_atual=ciclo, form=form, pagina=pagina, alteracoes=alteracoes)
    return render(request, "ava/plano/historico.html", contexto)


def _texto_csv(texto):
    if texto.lstrip().startswith(("=", "+", "-", "@")) or texto.startswith(("\t", "\r")):
        return "'" + texto
    return texto


@gt_required
@never_cache
def participantes(request, sala_id=None):
    sala = _obter_sala(request, sala_id) if sala_id else None
    if sala and sala.gt_id:
        from ava.views.gt import sala_inscricoes
        return sala_inscricoes(request, sala_id)
    if not e_admin_referencial(request.user):
        raise PermissionDenied
    if sala:
        cliente, ciclo = sala.cliente, sala.ciclo
        contexto = _contexto_sala(request, sala, "participantes")
    else:
        cliente, ciclo, _ = _ciclo(request)
        contexto = _contexto_base(request, cliente)
    inscricoes = InscricaoSalaGT.raw_objects.filter(
        cliente=cliente, is_deleted=False, estado=InscricaoSalaGT.Estado.CONFIRMADA,
        sala__in=_salas(ciclo),
    ).select_related("usuario", "sala__objetivo")
    if sala:
        inscricoes = inscricoes.filter(sala=sala)
    else:
        form = PeriodoRelatorioForm(_dados_periodo(request))
        contexto["form_periodo"] = form
        if form.is_valid():
            pessoas = inscricoes.order_by().values("usuario_id").annotate(entrada=Min("solicitada_em"))
            if form.cleaned_data["inicio"]:
                pessoas = pessoas.filter(entrada__date__gte=form.cleaned_data["inicio"])
            if form.cleaned_data["fim"]:
                pessoas = pessoas.filter(entrada__date__lte=form.cleaned_data["fim"])
            formato = request.GET.get("formato")
            if formato in {"csv", "pdf"}:
                participantes_exportar = pessoas.values_list("usuario__nome", "usuario__email", "entrada").order_by(
                    "-entrada", "usuario__nome", "usuario_id",
                )
                cabecalhos = ("Nome", "E-mail", "Primeira inscrição no ciclo")
                linhas = (
                    (nome or email, email, timezone.localtime(entrada).strftime("%d/%m/%Y %H:%M"))
                    for nome, email, entrada in participantes_exportar.iterator()
                )
                if formato == "pdf":
                    return _pdf_relatorio(
                        "Participantes do plano", cliente, ciclo, form.cleaned_data,
                        cabecalhos, linhas, (.34, .41, .25),
                    )
                resposta = HttpResponse(content_type="text/csv; charset=utf-8")
                nome_csv = f"participantes-{slugify(cliente.nome)}-{slugify(ciclo.nome)}.csv"
                resposta["Content-Disposition"] = f'attachment; filename="{nome_csv}"'
                resposta["X-Content-Type-Options"] = "nosniff"
                resposta.write("\ufeff")
                writer = csv.writer(resposta, delimiter=";")
                writer.writerow(cabecalhos)
                writer.writerows((_texto_csv(nome), _texto_csv(email), entrada) for nome, email, entrada in linhas)
                return resposta
            inscricoes = inscricoes.filter(usuario_id__in=pessoas.values("usuario_id"))
        else:
            inscricoes = inscricoes.none()
    contexto.update(ciclo_atual=ciclo, inscricoes=inscricoes.order_by("usuario__nome", "sala__objetivo__ordem"),
                    papel_choices=[("participante", "Editor"), ("leitor", "Leitor"), ("coordenacao", "Coordenação"), ("relatoria", "Relatoria")], aba="participantes")
    return render(request, "ava/plano/participantes.html", contexto)


@gt_admin_required
@require_POST
def papel(request, sala_id, inscricao_id):
    sala = _obter_sala(request, sala_id)
    inscricao = get_object_or_404(InscricaoSalaGT.raw_objects, pk=inscricao_id, sala=sala, is_deleted=False)
    try:
        SalaGTService.definir_papel(inscricao, request.user, papel=request.POST.get("papel"))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Papel atualizado.")
    return redirect(f"{reverse('ava:gt_participantes')}?municipio={sala.cliente_id}&ciclo={sala.ciclo_id}")


class CicloSimplesForm(forms.ModelForm):
    class Meta:
        model = CicloReferencial
        fields = ["nome", "descricao", "inicio", "fim", "ativo"]
        widgets = {"nome": forms.TextInput(attrs={"class": "form-control"}),
                   "descricao": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
                   "inicio": forms.DateInput(format="%Y-%m-%d", attrs={"class": "form-control", "type": "date"}),
                   "fim": forms.DateInput(format="%Y-%m-%d", attrs={"class": "form-control", "type": "date"})}


@gt_admin_required
def ciclo_form(request, ciclo_id=None):
    cliente = _cliente_atual(request)
    instancia = get_object_or_404(CicloReferencial.raw_objects, cliente=cliente, pk=ciclo_id, is_deleted=False) if ciclo_id else CicloReferencial(cliente=cliente, inscricoes_abertas=True)
    form = CicloSimplesForm(request.POST if request.method == "POST" else None, instance=instancia)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            ciclo = form.save()
            plano.preparar_ciclo(ciclo)
        return redirect(f"{reverse('ava:gt_salas')}?municipio={cliente.pk}&ciclo={ciclo.pk}")
    contexto = _contexto_base(request, cliente)
    contexto.update(form=form, ciclo=instancia, titulo_pagina="Editar ciclo" if ciclo_id else "Novo ciclo")
    return render(request, "ava/plano/ciclo_form.html", contexto)


@gt_required
@never_cache
def exportar(request, sala_id=None):
    if sala_id:
        sala = _obter_sala(request, sala_id)
        if sala.gt_id:
            from ava.views.gt import sala_documentos
            return sala_documentos(request, sala_id)
        if not plano.pode_ler(request.user, sala):
            raise PermissionDenied
        cliente, ciclo = sala.cliente, sala.ciclo
        salas = [sala]
        contexto = _contexto_sala(request, sala, "exportar")
    else:
        cliente, ciclo, _ = _ciclo(request)
        salas = _salas(ciclo)
        if not e_admin_referencial(request.user):
            salas = salas.filter(inscricoes__usuario=request.user, inscricoes__is_deleted=False, inscricoes__estado="confirmada").distinct()
        salas = list(salas)
        contexto = _contexto_base(request, cliente)
    formato = request.GET.get("formato")
    if formato in {"csv", "docx"}:
        if not salas:
            raise PermissionDenied("Inscreva-se em uma sala para exportar seu trabalho.")
        nome = slugify(ciclo.nome) or "plano-educacao"
        if sala_id:
            nome += f"-objetivo-{sala.objetivo.ordem}"
        if formato == "csv":
            resposta = HttpResponse(content_type="text/csv; charset=utf-8")
            resposta.write("\ufeff")
            writer = csv.writer(resposta, delimiter=";")
            writer.writerow(["Categoria", "Item", "Texto"])
            for item in salas:
                for linha in plano.linhas_da_sala(item):
                    writer.writerow([_texto_csv(item.objetivo.titulo), linha.rotulo, _texto_csv(linha.texto)])
        else:
            from docx import Document
            from docx.shared import Pt
            documento = Document()
            documento.styles["Normal"].font.name = "Arial"
            documento.styles["Normal"].font.size = Pt(11)
            documento.add_heading(ciclo.nome, 0)
            documento.add_paragraph(cliente.nome)
            documento.add_paragraph(f"Exportado em {timezone.localtime():%d/%m/%Y às %H:%M}")
            for indice, item in enumerate(salas):
                if indice:
                    documento.add_page_break()
                documento.add_heading(f"{item.objetivo.ordem}) {item.objetivo.titulo}", level=1)
                tabela = documento.add_table(rows=1, cols=2)
                tabela.style = "Table Grid"
                tabela.rows[0].cells[0].text = "Objetivos, metas, estratégias e indicadores"
                tabela.rows[0].cells[1].text = "Texto produzido"
                for linha in plano.linhas_da_sala(item):
                    celulas = tabela.add_row().cells
                    celulas[0].text, celulas[1].text = linha.rotulo, linha.texto
            buffer = io.BytesIO()
            documento.save(buffer)
            resposta = HttpResponse(buffer.getvalue(), content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        resposta["Content-Disposition"] = f'attachment; filename="{nome}.{formato}"'
        resposta["Cache-Control"] = "private, no-store"
        resposta["X-Content-Type-Options"] = "nosniff"
        return resposta
    contexto.update(ciclo_atual=ciclo, salas_exportar=salas, aba="exportar")
    return render(request, "ava/plano/exportar.html", contexto)
