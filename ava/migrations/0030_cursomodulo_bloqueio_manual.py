from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ava", "0029_consulta_publica_plano")]

    operations = [
        migrations.AddField(
            model_name="cursomodulo",
            name="acesso_bloqueado",
            field=models.BooleanField(
                "Módulo fechado?", default=False,
                help_text="Fecha o acesso dos alunos a todas as aulas e atividades deste módulo.",
            ),
        ),
        migrations.AddField(
            model_name="cursomodulo",
            name="mensagem_bloqueio",
            field=models.TextField(
                "Aviso de módulo fechado", blank=True,
                help_text="Mensagem exibida aos alunos enquanto o módulo estiver fechado.",
            ),
        ),
    ]
