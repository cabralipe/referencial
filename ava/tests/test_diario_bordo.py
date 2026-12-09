"""Testes do Diário de Bordo: fluxo, permissões, mídias e frequência."""

from datetime import date
import csv
import io

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from ava.models import (
    Aula,
    Curso,
    CursoModulo,
    DiarioBordo,
    DiarioBordoMidia,
    DiarioBordoParticipante,
)
from ava.models.diario import OrigemAula
from ava.services import DiarioBordoService
from core.models import AuditLog, Cliente
from curriculum.models import Escola


User = get_user_model()

PNG_MINIMO = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)
class DiarioBordoBaseTests(TestCase):
    """Cenário comum: dois municípios, duas escolas, professores isolados."""

    def setUp(self):
        self.cliente = Cliente.objects.create(nome="Município A", slug="municipio-a")
        self.outro_cliente = Cliente.objects.create(
            nome="Município B", slug="municipio-b"
        )
        self.escola_a = Escola.objects.create(cliente=self.cliente, nome="Escola A")
        self.escola_b = Escola.objects.create(cliente=self.cliente, nome="Escola B")
        self.escola_outro = Escola.objects.create(
            cliente=self.outro_cliente, nome="Escola Outro Município"
        )

        self.admin = User.objects.create_user(
            email="admin-diario@example.com",
            nome="Admin",
            password="123456",
            cliente=self.cliente,
            role=User.Role.ADMIN_CLIENTE,
        )
        self.professor_a = User.objects.create_user(
            email="prof-a-diario@example.com",
            nome="Professor A",
            password="123456",
            cliente=self.cliente,
            escola=self.escola_a,
            role=User.Role.PROFESSOR,
        )
        self.professor_b = User.objects.create_user(
            email="prof-b-diario@example.com",
            nome="Professor B",
            password="123456",
            cliente=self.cliente,
            escola=self.escola_b,
            role=User.Role.PROFESSOR,
        )
        self.professor_outro = User.objects.create_user(
            email="prof-outro-diario@example.com",
            nome="Professor Outro",
            password="123456",
            cliente=self.outro_cliente,
            escola=self.escola_outro,
            role=User.Role.PROFESSOR,
        )

        self.curso = Curso.objects.create(
            cliente=self.cliente,
            titulo="Formação Continuada",
            slug="formacao-continuada-diario",
            status=Curso.Status.PUBLICADO,
            autor_principal=self.admin,
        )
        self.modulo = CursoModulo.objects.create(
            cliente=self.cliente, curso=self.curso, titulo="Módulo 1", ordem=1
        )
        self.aula = Aula.objects.create(
            cliente=self.cliente,
            modulo=self.modulo,
            titulo="Aula inaugural",
            resumo="Apresentação do percurso formativo.",
            ordem=1,
        )

    # -- helpers -------------------------------------------------------
    def criar_diario(self, **kwargs):
        dados = {
            "cliente": self.cliente,
            "escola": self.escola_a,
            "professor": self.professor_a,
            "created_by": self.professor_a,
            "origem": OrigemAula.NO_SISTEMA,
            "curso": self.curso,
            "modulo": self.modulo,
            "aula": self.aula,
            "data_aula": date(2026, 3, 10),
            "titulo": "Encontro de abertura",
            "conteudo_trabalhado": "Alinhamento do plano de trabalho.",
            "participantes_presentes": 12,
        }
        dados.update(kwargs)
        return DiarioBordo.objects.create(**dados)


class DiarioBordoModeloTests(DiarioBordoBaseTests):
    def test_registro_interno_vinculado_a_aula_existente(self):
        diario = self.criar_diario()
        self.assertEqual(diario.aula, self.aula)
        self.assertEqual(diario.curso, self.curso)
        self.assertEqual(diario.status, DiarioBordo.Status.RASCUNHO)

    def test_aplicar_dados_da_aula_preenche_curso_modulo_e_titulo(self):
        diario = DiarioBordo(
            cliente=self.cliente,
            escola=self.escola_a,
            professor=self.professor_a,
            created_by=self.professor_a,
            data_aula=date(2026, 4, 1),
        )
        diario.aplicar_dados_da_aula(self.aula)
        self.assertEqual(diario.titulo, "Aula inaugural")
        self.assertEqual(diario.modulo, self.modulo)
        self.assertEqual(diario.curso, self.curso)
        self.assertEqual(
            diario.conteudo_trabalhado, "Apresentação do percurso formativo."
        )

    def test_registro_externo_nao_exige_vinculo_com_curso(self):
        diario = self.criar_diario(
            origem=OrigemAula.ATIVIDADE_EXTERNA,
            curso=None,
            modulo=None,
            aula=None,
            tipo_atividade=DiarioBordo.TipoAtividade.VISITA_TECNICA,
            local_realizacao="Museu da Cidade",
        )
        diario.full_clean()
        self.assertIsNone(diario.curso_id)

    def test_registro_externo_exige_local_e_tipo(self):
        diario = DiarioBordo(
            cliente=self.cliente,
            escola=self.escola_a,
            professor=self.professor_a,
            created_by=self.professor_a,
            origem=OrigemAula.PRESENCIAL_EXTERNA,
            data_aula=date(2026, 5, 2),
            titulo="Oficina na praça",
            conteudo_trabalhado="Leitura coletiva.",
        )
        with self.assertRaises(ValidationError) as ctx:
            diario.full_clean()
        self.assertIn("local_realizacao", ctx.exception.message_dict)
        self.assertIn("tipo_atividade", ctx.exception.message_dict)

    def test_registro_no_sistema_exige_curso(self):
        diario = DiarioBordo(
            cliente=self.cliente,
            escola=self.escola_a,
            professor=self.professor_a,
            created_by=self.professor_a,
            origem=OrigemAula.NO_SISTEMA,
            data_aula=date(2026, 5, 2),
            titulo="Aula do sistema",
            conteudo_trabalhado="Conteúdo.",
        )
        with self.assertRaises(ValidationError) as ctx:
            diario.full_clean()
        self.assertIn("curso", ctx.exception.message_dict)

    def test_registro_hibrido_aceita_curso_e_dados_externos(self):
        diario = self.criar_diario(
            origem=OrigemAula.HIBRIDA,
            tipo_atividade=DiarioBordo.TipoAtividade.OFICINA,
            local_realizacao="Quadra da escola",
        )
        diario.full_clean()
        self.assertTrue(diario.usa_estrutura_do_sistema)
        self.assertTrue(diario.usa_dados_externos)

    def test_registro_externo_rejeita_vinculo_com_aula_do_sistema(self):
        diario = DiarioBordo(
            cliente=self.cliente,
            escola=self.escola_a,
            professor=self.professor_a,
            created_by=self.professor_a,
            origem=OrigemAula.ATIVIDADE_EXTERNA,
            curso=self.curso,
            aula=self.aula,
            data_aula=date(2026, 5, 2),
            titulo="Atividade externa",
            conteudo_trabalhado="Conteúdo.",
            tipo_atividade=DiarioBordo.TipoAtividade.REUNIAO,
            local_realizacao="Secretaria",
        )
        with self.assertRaises(ValidationError) as ctx:
            diario.full_clean()
        self.assertIn("origem", ctx.exception.message_dict)

    def test_presentes_nao_pode_superar_previstos(self):
        diario = self.criar_diario(
            participantes_previstos=5, participantes_presentes=9
        )
        with self.assertRaises(ValidationError) as ctx:
            diario.full_clean()
        self.assertIn("participantes_presentes", ctx.exception.message_dict)


class DiarioBordoFluxoTests(DiarioBordoBaseTests):
    def test_envio_muda_status_e_registra_auditoria(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        self.assertEqual(diario.status, DiarioBordo.Status.ENVIADO)
        self.assertIsNotNone(diario.enviado_em)
        self.assertTrue(
            AuditLog.objects.filter(
                cliente=self.cliente,
                entidade="ava.DiarioBordo",
                entidade_id=str(diario.pk),
                acao="enviado",
            ).exists()
        )

    def test_envio_exige_frequencia_registrada(self):
        diario = self.criar_diario(participantes_presentes=0)
        with self.assertRaises(ValidationError):
            DiarioBordoService.enviar(diario, self.professor_a)

    def test_professor_nao_edita_registro_apos_envio(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        self.assertFalse(DiarioBordoService.pode_editar(diario, self.professor_a))

    def test_bloqueio_impede_edicao_ate_para_administrador(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        DiarioBordoService.revisar(diario, self.admin, parecer="Ok", bloquear=True)
        diario.refresh_from_db()
        self.assertEqual(diario.status, DiarioBordo.Status.BLOQUEADO)
        self.assertFalse(DiarioBordoService.pode_editar(diario, self.admin))
        self.assertFalse(DiarioBordoService.pode_editar(diario, self.professor_a))

    def test_professor_nao_pode_revisar(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            DiarioBordoService.revisar(diario, self.professor_a)

    def test_admin_reabre_registro_como_rascunho(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        DiarioBordoService.reabrir(diario, self.admin)
        diario.refresh_from_db()
        self.assertEqual(diario.status, DiarioBordo.Status.RASCUNHO)
        self.assertTrue(DiarioBordoService.pode_editar(diario, self.professor_a))


class DiarioBordoFrequenciaTests(DiarioBordoBaseTests):
    def test_lista_nominal_atualiza_quantidade_de_presentes(self):
        diario = self.criar_diario(
            frequencia_nominal=True, participantes_presentes=0
        )
        DiarioBordoService.registrar_presenca(
            diario, self.professor_a, nome="Maria Souza", identificacao="3A"
        )
        DiarioBordoService.registrar_presenca(
            diario, self.professor_a, nome="João Lima", presente=False
        )
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 1)
        self.assertEqual(
            DiarioBordoParticipante.objects.filter(diario=diario).count(), 2
        )

    def test_remover_participante_recalcula_frequencia(self):
        diario = self.criar_diario(
            frequencia_nominal=True, participantes_presentes=0
        )
        participante = DiarioBordoService.registrar_presenca(
            diario, self.professor_a, nome="Ana Paula"
        )
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 1)

        DiarioBordoService.remover_presenca(diario, self.professor_a, participante.pk)
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 0)

    def test_frequencia_apenas_por_quantidade_permanece_manual(self):
        diario = self.criar_diario(frequencia_nominal=False, participantes_presentes=27)
        diario.sincronizar_frequencia()
        self.assertEqual(diario.participantes_presentes, 27)


class DiarioBordoMidiaTests(DiarioBordoBaseTests):
    def test_upload_de_varias_fotos(self):
        diario = self.criar_diario()
        for indice in range(3):
            DiarioBordoService.adicionar_midia(
                diario,
                self.professor_a,
                SimpleUploadedFile(
                    f"foto-{indice}.png", PNG_MINIMO, content_type="image/png"
                ),
                legenda=f"Foto {indice}",
                consentimento=True,
            )
        self.assertEqual(
            DiarioBordoMidia.objects.filter(diario=diario).count(), 3
        )

    def test_rejeita_extensao_invalida(self):
        diario = self.criar_diario()
        with self.assertRaises(ValidationError):
            DiarioBordoService.adicionar_midia(
                diario,
                self.professor_a,
                SimpleUploadedFile(
                    "malicioso.exe", b"MZ\x90\x00", content_type="application/x-msdownload"
                ),
            )

    def test_rejeita_mime_incompativel_para_foto(self):
        diario = self.criar_diario()
        with self.assertRaises(ValidationError):
            DiarioBordoService.adicionar_midia(
                diario,
                self.professor_a,
                SimpleUploadedFile(
                    "relatorio.pdf", b"%PDF-1.4", content_type="application/pdf"
                ),
                tipo=DiarioBordoMidia.Tipo.FOTO,
            )

    def test_rejeita_arquivo_acima_do_limite(self):
        diario = self.criar_diario()
        enorme = SimpleUploadedFile(
            "grande.png", b"x" * (10 * 1024 * 1024 + 1), content_type="image/png"
        )
        with self.assertRaises(ValidationError):
            DiarioBordoService.adicionar_midia(diario, self.professor_a, enorme)

    def test_nao_aceita_anexo_em_registro_enviado(self):
        diario = self.criar_diario()
        DiarioBordoService.enviar(diario, self.professor_a)
        diario.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            DiarioBordoService.adicionar_midia(
                diario,
                self.professor_a,
                SimpleUploadedFile("tarde.png", PNG_MINIMO, content_type="image/png"),
            )


class DiarioBordoViewTests(DiarioBordoBaseTests):
    def test_professor_cria_registro_no_sistema_pela_interface(self):
        self.client.force_login(self.professor_a)
        resposta = self.client.post(
            reverse("ava:diario_novo"),
            {
                "municipio": self.cliente.id,
                "origem": OrigemAula.NO_SISTEMA,
                "curso": self.curso.id,
                "modulo": self.modulo.id,
                "aula": self.aula.id,
                "data_aula": "2026-03-12",
                "titulo": "Aula pela interface",
                "conteudo_trabalhado": "Conteúdo trabalhado na aula.",
                "metodologia": "Roda de conversa.",
                "modo_frequencia": DiarioBordo.ModoFrequencia.PRESENCIAL,
            },
        )
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get(titulo="Aula pela interface")
        self.assertEqual(diario.escola, self.escola_a)
        self.assertEqual(diario.professor, self.professor_a)
        self.assertEqual(diario.aula, self.aula)

    def test_professor_cria_atividade_externa_sem_curso(self):
        self.client.force_login(self.professor_a)
        resposta = self.client.post(
            reverse("ava:diario_novo"),
            {
                "municipio": self.cliente.id,
                "origem": OrigemAula.ATIVIDADE_EXTERNA,
                "data_aula": "2026-03-20",
                "titulo": "Visita ao museu",
                "conteudo_trabalhado": "Patrimônio local.",
                "tipo_atividade": DiarioBordo.TipoAtividade.VISITA_TECNICA,
                "local_realizacao": "Museu Municipal",
                "grupo_participante": "Turma 5º ano",
                "modo_frequencia": DiarioBordo.ModoFrequencia.PRESENCIAL,
            },
        )
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get(titulo="Visita ao museu")
        self.assertIsNone(diario.curso_id)
        self.assertEqual(diario.local_realizacao, "Museu Municipal")

    def test_professor_cria_registro_hibrido(self):
        self.client.force_login(self.professor_a)
        resposta = self.client.post(
            reverse("ava:diario_novo"),
            {
                "municipio": self.cliente.id,
                "origem": OrigemAula.HIBRIDA,
                "curso": self.curso.id,
                "modulo": self.modulo.id,
                "data_aula": "2026-03-22",
                "titulo": "Aula híbrida",
                "conteudo_trabalhado": "Parte online, parte na quadra.",
                "tipo_atividade": DiarioBordo.TipoAtividade.AULA,
                "local_realizacao": "Quadra da escola",
                "modo_frequencia": DiarioBordo.ModoFrequencia.PRESENCIAL,
            },
        )
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get(titulo="Aula híbrida")
        self.assertEqual(diario.curso, self.curso)
        self.assertEqual(diario.local_realizacao, "Quadra da escola")

    def test_professor_so_enxerga_registros_da_propria_escola(self):
        self.criar_diario(titulo="Registro da escola A")
        self.criar_diario(
            titulo="Registro da escola B",
            escola=self.escola_b,
            professor=self.professor_b,
            created_by=self.professor_b,
        )
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_lista"))
        self.assertEqual(resposta.status_code, 200)
        conteudo = resposta.content.decode()
        self.assertIn("Registro da escola A", conteudo)
        self.assertNotIn("Registro da escola B", conteudo)

    def test_administrador_enxerga_registros_de_varias_escolas(self):
        self.criar_diario(titulo="Registro da escola A")
        self.criar_diario(
            titulo="Registro da escola B",
            escola=self.escola_b,
            professor=self.professor_b,
            created_by=self.professor_b,
        )
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse("ava:diario_lista"))
        conteudo = resposta.content.decode()
        self.assertIn("Registro da escola A", conteudo)
        self.assertIn("Registro da escola B", conteudo)

    def test_professor_de_outra_escola_recebe_404_no_detalhe(self):
        diario = self.criar_diario()
        self.client.force_login(self.professor_b)
        resposta = self.client.get(reverse("ava:diario_detalhe", args=[diario.id]))
        self.assertEqual(resposta.status_code, 404)

    def test_isolamento_entre_municipios(self):
        diario = self.criar_diario()
        self.client.force_login(self.professor_outro)
        resposta = self.client.get(reverse("ava:diario_detalhe", args=[diario.id]))
        self.assertEqual(resposta.status_code, 404)

    def test_cursista_sem_permissao_recebe_403(self):
        leitor = User.objects.create_user(
            email="leitor-diario@example.com",
            nome="Leitor",
            password="123456",
            cliente=self.cliente,
            role=User.Role.LEITOR,
        )
        self.client.force_login(leitor)
        resposta = self.client.get(reverse("ava:diario_lista"))
        self.assertEqual(resposta.status_code, 403)

    def test_filtro_por_origem(self):
        self.criar_diario(titulo="Aula interna")
        self.criar_diario(
            titulo="Atividade fora",
            origem=OrigemAula.ATIVIDADE_EXTERNA,
            curso=None,
            modulo=None,
            aula=None,
            tipo_atividade=DiarioBordo.TipoAtividade.OFICINA,
            local_realizacao="Centro comunitário",
        )
        self.client.force_login(self.professor_a)
        resposta = self.client.get(
            reverse("ava:diario_lista"), {"origem": OrigemAula.ATIVIDADE_EXTERNA}
        )
        conteudo = resposta.content.decode()
        self.assertIn("Atividade fora", conteudo)
        self.assertNotIn("Aula interna", conteudo)

    def test_exportacao_xlsx_identifica_modalidade(self):
        self.criar_diario(titulo="Aula interna")
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["xlsx"]))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("spreadsheetml", resposta["Content-Type"])
        self.assertTrue(len(resposta.content) > 0)

    def test_exportacao_csv_contem_a_origem(self):
        self.criar_diario(titulo="Aula interna")
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["csv"]))
        self.assertEqual(resposta.status_code, 200)
        conteudo = resposta.content.decode("utf-8-sig")
        self.assertIn("No sistema", conteudo)
        self.assertIn("Aula interna", conteudo)

    def test_relatorio_frequencia_nominal_detalhado_e_isolado(self):
        from ava.models import DiarioBordoParticipante

        diario = self.criar_diario(frequencia_nominal=True)
        DiarioBordoParticipante.objects.create(
            cliente=self.cliente, diario=diario, nome="Ana", identificacao="Turma A", presente=True,
        )
        DiarioBordoParticipante.objects.create(
            cliente=self.cliente, diario=diario, nome="Bruna", presente=False, justificativa="Atestado",
        )
        DiarioBordoParticipante.raw_objects.create(
            cliente=self.cliente, diario=diario, nome="Removido", is_deleted=True,
        )
        self.criar_diario(escola=self.escola_b, professor=self.professor_b, titulo="Outra escola")
        self.criar_diario(cliente=self.outro_cliente, escola=self.escola_outro,
                          professor=self.professor_outro, titulo="Outro município")
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["csv"]), {"relatorio": "frequencia"})
        self.assertEqual(resposta.status_code, 200)
        linhas = list(csv.DictReader(io.StringIO(resposta.content.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(linhas), 2)
        self.assertEqual(linhas[0]["Participante"], "Ana")
        self.assertEqual(linhas[1]["Situação"], "Ausente")
        self.assertEqual(linhas[1]["Justificativa"], "Atestado")
        self.assertEqual(linhas[0]["Presentes no encontro"], "1")
        self.assertEqual(linhas[0]["Ausentes registrados no encontro"], "1")

    def test_relatorio_frequencia_inclui_chamada_por_link(self):
        from ava.models import EncontroCurso, MatriculaCurso
        from ava.services.attendance_service import registrar_presenca
        from openpyxl import load_workbook

        diario = self.criar_diario(frequencia_nominal=True)
        encontro = EncontroCurso.objects.create(cliente=self.cliente, curso=self.curso,
            diario=diario, titulo=diario.titulo, data_aula=diario.data_aula)
        matricula = MatriculaCurso.objects.create(cliente=self.cliente, curso=self.curso,
            aluno=self.professor_a, status=MatriculaCurso.Status.ATIVA)
        MatriculaCurso.objects.create(cliente=self.cliente, curso=self.curso,
            aluno=self.admin, status=MatriculaCurso.Status.ATIVA)
        registrar_presenca(encontro, matricula, self.admin, presente=True, origem="link")
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["xlsx"]), {"relatorio": "frequencia"})
        sheet = load_workbook(io.BytesIO(resposta.content)).active
        linhas = [dict(zip(next(sheet.values), linha)) for linha in list(sheet.values)[1:]]
        self.assertEqual(len(linhas), 2)
        self.assertEqual({p["Situação"] for p in linhas}, {"Presente", "Não registrada"})
        self.assertEqual([p for p in linhas if p["Situação"] == "Presente"][0]["Origem da presença"], "Link")
        self.assertEqual(sheet.freeze_panes, "A2")

    def test_relatorios_respeitam_filtros_e_preservam_textos(self):
        from openpyxl import load_workbook

        self.criar_diario(titulo="=1+1", parecer_revisao="Detalhes da revisão")
        self.criar_diario(titulo="Fora do período", data_aula=date(2025, 1, 1))
        self.client.force_login(self.professor_a)
        for tipo in ("diario", "frequencia"):
            resposta = self.client.get(reverse("ava:diario_exportar", args=["csv"]),
                {"relatorio": tipo, "data_inicio": "2026-01-01"})
            conteudo = resposta.content.decode("utf-8-sig")
            self.assertNotIn("Fora do período", conteudo)
            self.assertIn("'=1+1", conteudo)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["xlsx"]))
        sheet = load_workbook(io.BytesIO(resposta.content)).active
        self.assertEqual(sheet.cell(2, 3).value, "=1+1")
        self.assertEqual(sheet.cell(2, 3).data_type, "s")
        self.assertIn("Detalhes da revisão", list(sheet.values)[1])

    def test_relatorio_excesso_de_registros_nao_trunca_download(self):
        from unittest.mock import patch

        self.criar_diario()
        self.client.force_login(self.professor_a)
        with patch("ava.views.diario.MAX_EXPORTACAO", 0):
            resposta = self.client.get(reverse("ava:diario_exportar", args=["csv"]))
        self.assertEqual(resposta.status_code, 302)

    def test_secao_relatorios_e_arquivo_vazio(self):
        self.client.force_login(self.professor_a)
        resposta = self.client.get(reverse("ava:diario_lista"))
        self.assertContains(resposta, "Relatório do diário de bordo")
        self.assertContains(resposta, "Relatório de frequência")
        self.assertContains(resposta, "Baixar PDF", count=2)
        resposta = self.client.get(reverse("ava:diario_exportar", args=["csv"]), {"relatorio": "frequencia"})
        self.assertEqual(len(resposta.content.decode("utf-8-sig").splitlines()), 1)

    def test_download_pdf_dos_dois_relatorios_com_filtros_e_escopo(self):
        from unittest.mock import patch
        from reportlab.platypus import SimpleDocTemplate

        diario = self.criar_diario(titulo="Encontro selecionado", frequencia_nominal=True,
                                  conteudo_trabalhado="Texto <especial> & conteúdo detalhado")
        DiarioBordoParticipante.objects.create(
            cliente=self.cliente, diario=diario, nome="Ana", presente=False,
            justificativa="Atestado apresentado",
        )
        self.criar_diario(titulo="Fora do filtro", data_aula=date(2025, 1, 1))
        self.criar_diario(escola=self.escola_b, professor=self.professor_b, titulo="Outra escola")
        self.criar_diario(cliente=self.outro_cliente, escola=self.escola_outro,
                          professor=self.professor_outro, titulo="Outro município")
        self.client.force_login(self.professor_a)
        # Desativa compressão apenas no teste para inspecionar o texto sem um leitor extra.
        def documento_sem_compressao(*args, **kwargs):
            kwargs["pageCompression"] = 0
            return SimpleDocTemplate(*args, **kwargs)

        for tipo in ("diario", "frequencia"):
            with self.subTest(relatorio=tipo), patch(
                "ava.services.diario_pdf.SimpleDocTemplate", side_effect=documento_sem_compressao,
            ):
                resposta = self.client.get(reverse("ava:diario_exportar", args=["pdf"]),
                    {"relatorio": tipo, "data_inicio": "2026-01-01"})
                self.assertEqual(resposta.status_code, 200)
                self.assertEqual(resposta["Content-Type"], "application/pdf")
                self.assertIn('.pdf"', resposta["Content-Disposition"])
                self.assertEqual(resposta["Cache-Control"], "private, no-store")
                self.assertTrue(resposta.content.startswith(b"%PDF-"))
                self.assertIn(b"Encontro selecionado", resposta.content)
                self.assertNotIn(b"Fora do filtro", resposta.content)
                self.assertNotIn(b"Outra escola", resposta.content)
                self.assertNotIn(b"Outro munic", resposta.content)
                if tipo == "frequencia":
                    self.assertIn(b"Ana", resposta.content)
                    self.assertIn(b"Atestado apresentado", resposta.content)

    def test_download_pdf_sem_registros(self):
        self.client.force_login(self.professor_a)
        for tipo in ("diario", "frequencia"):
            with self.subTest(relatorio=tipo):
                resposta = self.client.get(reverse("ava:diario_exportar", args=["pdf"]),
                                          {"relatorio": tipo})
                self.assertEqual(resposta.status_code, 200)
                self.assertTrue(resposta.content.startswith(b"%PDF-"))

    def test_arquivo_de_midia_e_servido_pelo_django(self):
        diario = self.criar_diario()
        midia = DiarioBordoService.adicionar_midia(
            diario,
            self.professor_a,
            SimpleUploadedFile("foto.png", PNG_MINIMO, content_type="image/png"),
        )
        self.client.force_login(self.professor_a)
        resposta = self.client.get(
            reverse("ava:diario_midia_arquivo", args=[diario.id, midia.id])
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta["Cache-Control"], "private, no-store")
        self.assertEqual(resposta["X-Content-Type-Options"], "nosniff")

    def test_midia_nao_acessivel_por_professor_de_outra_escola(self):
        diario = self.criar_diario()
        midia = DiarioBordoService.adicionar_midia(
            diario,
            self.professor_a,
            SimpleUploadedFile("foto.png", PNG_MINIMO, content_type="image/png"),
        )
        self.client.force_login(self.professor_b)
        resposta = self.client.get(
            reverse("ava:diario_midia_arquivo", args=[diario.id, midia.id])
        )
        self.assertEqual(resposta.status_code, 404)

    def test_envio_pela_interface(self):
        diario = self.criar_diario()
        self.client.force_login(self.professor_a)
        resposta = self.client.post(reverse("ava:diario_enviar", args=[diario.id]))
        self.assertEqual(resposta.status_code, 302)
        diario.refresh_from_db()
        self.assertEqual(diario.status, DiarioBordo.Status.ENVIADO)

    def test_auditoria_guarda_criacao_e_alteracao(self):
        diario = self.criar_diario()
        DiarioBordoService.salvar(diario, self.professor_a, criando=False)
        acoes = set(
            AuditLog.objects.filter(
                cliente=self.cliente,
                entidade="ava.DiarioBordo",
                entidade_id=str(diario.pk),
            ).values_list("acao", flat=True)
        )
        self.assertIn("atualizado", acoes)


class DiarioBordoCursoAutomaticoTests(DiarioBordoBaseTests):
    def setUp(self):
        super().setUp()
        from ava.models import MatriculaCurso
        self.matricula = MatriculaCurso.objects.create(
            cliente=self.cliente, curso=self.curso, aluno=self.professor_b,
        )
        self.client.force_login(self.professor_a)

    def dados_registro(self, **extras):
        dados = {
            "municipio": self.cliente.pk, "origem": OrigemAula.NO_SISTEMA,
            "curso": self.curso.pk, "data_aula": "2026-03-12",
            "titulo": "Diário com turma automática", "conteudo_trabalhado": "Leitura",
            "modo_frequencia": DiarioBordo.ModoFrequencia.PRESENCIAL,
        }
        dados.update(extras)
        return dados

    def test_selecao_do_curso_carrega_dados_e_apenas_matriculas_elegiveis(self):
        from ava.models import MatriculaCurso
        MatriculaCurso.objects.create(
            cliente=self.cliente, curso=self.curso, aluno=self.professor_a,
            status=MatriculaCurso.Status.CANCELADA,
        )
        resposta = self.client.get(reverse("ava:diario_aulas_json"), {
            "municipio": self.cliente.pk, "curso": self.curso.pk,
        })
        self.assertEqual(resposta.status_code, 200)
        dados = resposta.json()
        self.assertEqual(dados["curso"]["titulo"], self.curso.titulo)
        self.assertEqual(dados["alunos"], [{"id": self.professor_b.pk, "nome": "Professor B"}])
        self.assertEqual(dados["escolas"], [self.escola_b.pk])
        self.assertEqual(dados["aulas"][0]["id"], self.aula.pk)

    def test_curso_de_outro_municipio_nao_carrega(self):
        curso = Curso.objects.create(cliente=self.outro_cliente, titulo="Outro", slug="outro-auto")
        resposta = self.client.get(reverse("ava:diario_aulas_json"), {
            "municipio": self.cliente.pk, "curso": curso.pk,
        })
        self.assertEqual(resposta.status_code, 404)

    def test_entrada_por_frequencia_preenche_curso(self):
        resposta = self.client.get(reverse("ava:diario_novo"), {
            "municipio": self.cliente.pk, "curso": self.curso.pk,
        })
        self.assertEqual(resposta.context["form"]["curso"].value(), self.curso.pk)
        self.assertContains(resposta, "Qual é o curso deste diário?")

    def test_criacao_inclui_turma_sem_marcar_presenca_e_edicao_nao_duplica(self):
        resposta = self.client.post(reverse("ava:diario_novo"), self.dados_registro())
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get(titulo="Diário com turma automática")
        participante = diario.participantes.get()
        self.assertEqual(participante.usuario_id, self.professor_b.pk)
        self.assertFalse(participante.presente)
        self.assertEqual(diario.participantes_previstos, 1)
        self.assertEqual(diario.participantes_presentes, 0)
        resposta = self.client.post(reverse("ava:diario_editar", args=[diario.pk]), self.dados_registro())
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(diario.participantes.count(), 1)
        tela = self.client.get(resposta.url)
        self.assertContains(tela, "Marcar presenças da turma")
        self.assertNotContains(tela, reverse("ava:diario_participante_adicionar", args=[diario.pk]))

    def test_trocar_origem_para_externa_preserva_curso_e_frequencia(self):
        from ava.services.attendance_service import registrar_presenca

        resposta = self.client.post(reverse("ava:diario_novo"), self.dados_registro(
            modulo=self.modulo.pk, aula=self.aula.pk,
        ))
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get(titulo="Diário com turma automática")
        participante_id = diario.participantes.get().pk
        encontro = diario.encontro_frequencia
        registrar_presenca(encontro, self.matricula, self.professor_a, presente=True, origem="checklist")

        for origem in (OrigemAula.PRESENCIAL_EXTERNA, OrigemAula.ATIVIDADE_EXTERNA):
            with self.subTest(origem=origem):
                resposta = self.client.post(reverse("ava:diario_editar", args=[diario.pk]), self.dados_registro(
                    origem=origem, modulo=self.modulo.pk, aula=self.aula.pk,
                    tipo_atividade=DiarioBordo.TipoAtividade.OFICINA, local_realizacao="Escola",
                ))
                self.assertEqual(resposta.status_code, 302)
                diario.refresh_from_db()
                self.assertEqual(diario.origem, origem)
                self.assertEqual(diario.curso_id, self.curso.pk)
                self.assertIsNone(diario.modulo_id)
                self.assertIsNone(diario.aula_id)
                self.assertEqual(diario.encontro_frequencia.pk, encontro.pk)
                participante = diario.participantes.get()
                self.assertEqual(participante.pk, participante_id)
                self.assertTrue(participante.presente)

    def test_checklist_do_diario_acessivel_ao_professor_e_sincroniza_presenca(self):
        from ava.models import EncontroCurso
        self.client.post(reverse("ava:diario_novo"), self.dados_registro(marcar_presentes="1"))
        diario = DiarioBordo.objects.get(titulo="Diário com turma automática")
        encontro = EncontroCurso.objects.get(diario=diario)
        url = reverse("ava:frequencia_checklist", args=[encontro.pk])
        self.assertContains(self.client.get(url), self.professor_b.nome)
        resposta = self.client.post(url, {
            "titulo": encontro.titulo, "data_aula": "2026-03-12", "realizado": "on",
            "presentes": [self.matricula.pk],
        })
        self.assertEqual(resposta.status_code, 302)
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 1)
        self.assertTrue(diario.participantes.get().presente)
        self.client.post(reverse("ava:diario_editar", args=[diario.pk]), self.dados_registro())
        self.assertTrue(diario.participantes.get().presente)
        self.client.post(url, {"titulo": encontro.titulo, "data_aula": "2026-03-12", "realizado": "on"})
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 0)

    def test_link_sincroniza_presenca_com_diario(self):
        from ava.services.attendance_service import registrar_presenca
        self.client.post(reverse("ava:diario_novo"), self.dados_registro(modo_frequencia="link"))
        diario = DiarioBordo.objects.get(titulo="Diário com turma automática")
        registrar_presenca(diario.encontro_frequencia, self.matricula, None, presente=True, origem="link")
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 1)
        self.assertTrue(diario.participantes.get().presente)

    def test_aula_de_outro_curso_e_rejeitada_sem_modulo(self):
        curso = Curso.objects.create(cliente=self.cliente, titulo="Outro", slug="outro-auto-local")
        resposta = self.client.post(reverse("ava:diario_novo"), self.dados_registro(curso=curso.pk, aula=self.aula.pk))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("aula", resposta.context["form"].errors)
        self.assertFalse(DiarioBordo.objects.exists())

    def test_administrador_pode_registrar_turma_sem_escola_oculta(self):
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse("ava:diario_novo"), self.dados_registro(escolas=[self.escola_b.pk]))
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get()
        self.assertEqual(diario.professor, self.admin)
        self.assertEqual(diario.escola, self.escola_b)
        self.assertEqual(diario.participantes.get().usuario_id, self.professor_b.pk)

    def test_troca_de_curso_substitui_turma_e_nao_reaproveita_presencas(self):
        from ava.models import MatriculaCurso
        from ava.services.attendance_service import registrar_presenca
        self.client.post(reverse("ava:diario_novo"), self.dados_registro())
        diario = DiarioBordo.objects.get()
        registrar_presenca(diario.encontro_frequencia, self.matricula, self.professor_a, presente=True, origem="checklist")
        curso = Curso.objects.create(cliente=self.cliente, titulo="Novo curso", slug="novo-curso-auto")
        MatriculaCurso.objects.create(cliente=self.cliente, curso=curso, aluno=self.professor_a)
        resposta = self.client.post(reverse("ava:diario_editar", args=[diario.pk]), self.dados_registro(curso=curso.pk))
        self.assertEqual(resposta.status_code, 302)
        diario.refresh_from_db()
        self.assertEqual(diario.participantes_presentes, 0)
        self.assertEqual(diario.participantes.get().usuario_id, self.professor_a.pk)
        self.assertEqual(diario.encontro_frequencia.curso_id, curso.pk)
        self.assertFalse(diario.encontro_frequencia.presencas.exists())

    def test_turma_vazia_pode_ser_registrada_sem_participantes_manuais(self):
        self.matricula.delete()
        resposta = self.client.post(reverse("ava:diario_novo"), self.dados_registro())
        self.assertEqual(resposta.status_code, 302)
        diario = DiarioBordo.objects.get()
        self.assertEqual(diario.participantes_previstos, 0)
        self.assertFalse(diario.participantes.exists())
