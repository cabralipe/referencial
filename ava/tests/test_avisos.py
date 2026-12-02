from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ava.avisos import aviso_pendente
from core.models import AvisoAVA, CampoAvisoAVA, Cliente, RespostaAvisoAVA, TipoUsuarioCadastro
from curriculum.models import Escola


class AvisosAVATests(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(nome="Município A", slug="municipio-a")
        self.outro = Cliente.objects.create(nome="Município B", slug="municipio-b")
        self.usuario = get_user_model().objects.create_user(
            email="aluno@example.com", password="senha123", nome="Aluno", cliente=self.cliente,
        )
        self.tipo = TipoUsuarioCadastro.objects.create(
            cliente=self.cliente, nome="Cursista", slug="cursista", role_interno="leitor",
        )
        self.aviso = AvisoAVA.objects.create(
            cliente=self.cliente, titulo="Confirme seus dados", mensagem="Preencha o formulário.",
            solicitar_tipo_cadastro=True,
        )
        self.aviso.tipos_cadastro.add(self.tipo)
        self.campo = CampoAvisoAVA.objects.create(aviso=self.aviso, chave="unidade", rotulo="Unidade")
        self.client.force_login(self.usuario)

    def test_resposta_atualiza_perfil_e_remove_popup(self):
        self.assertEqual(aviso_pendente(self.usuario), self.aviso)
        response = self.client.post(
            reverse("ava:responder_aviso", args=[self.aviso.pk]),
            {"tipo_cadastro": self.tipo.pk, f"campo_{self.campo.pk}": "Escola Central"},
        )
        self.assertEqual(response.status_code, 302)
        self.usuario.refresh_from_db()
        self.assertEqual(self.usuario.tipo_cadastro, self.tipo)
        self.assertEqual(RespostaAvisoAVA.objects.get(usuario=self.usuario).dados, {"unidade": "Escola Central"})
        self.assertIsNone(aviso_pendente(self.usuario))

    def test_resposta_invalida_continua_pendente(self):
        response = self.client.post(reverse("ava:responder_aviso", args=[self.aviso.pk]), {})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(RespostaAvisoAVA.objects.exists())
        self.assertEqual(aviso_pendente(self.usuario), self.aviso)

    def test_aviso_global_e_isolamento_por_municipio(self):
        self.aviso.ativo = False
        self.aviso.save(update_fields=["ativo"])
        AvisoAVA.objects.create(cliente=self.outro, titulo="Outro", mensagem="Outro município")
        global_aviso = AvisoAVA.objects.create(titulo="Todos", mensagem="Aviso geral")
        self.assertEqual(aviso_pendente(self.usuario), global_aviso)

    def test_tipo_que_exige_escola_solicita_escola_do_mesmo_municipio(self):
        professor = TipoUsuarioCadastro.objects.create(
            cliente=self.cliente, nome="Professor", slug="professor", role_interno="professor",
        )
        escola = Escola.objects.create(cliente=self.cliente, nome="Escola Central")
        outra_escola = Escola.objects.create(cliente=self.outro, nome="Escola Externa")
        self.aviso.tipos_cadastro.add(professor)
        url = reverse("ava:responder_aviso", args=[self.aviso.pk])
        self.client.post(url, {"tipo_cadastro": professor.pk, f"campo_{self.campo.pk}": "A"})
        self.assertFalse(RespostaAvisoAVA.objects.exists())
        self.client.post(url, {"tipo_cadastro": professor.pk, "escola": outra_escola.pk, f"campo_{self.campo.pk}": "A"})
        self.assertFalse(RespostaAvisoAVA.objects.exists())
        self.client.post(url, {"tipo_cadastro": professor.pk, "escola": escola.pk, f"campo_{self.campo.pk}": "A"})
        self.usuario.refresh_from_db()
        self.assertEqual(self.usuario.escola, escola)
        self.assertEqual(self.usuario.role, "professor")
