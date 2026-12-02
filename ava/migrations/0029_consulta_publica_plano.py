from django.db import migrations, models
import django.db.models.deletion
import ava.models.plano_educacao


class Migration(migrations.Migration):
    dependencies = [("ava", "0028_materiais_referencia_plano")]

    operations = [
        migrations.CreateModel(
            name="ConsultaPublicaPlano",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("token", models.CharField(default=ava.models.plano_educacao.gerar_token_consulta, max_length=64, unique=True)),
                ("ativa", models.BooleanField(default=True)),
                ("cliente", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(class)ss", to="core.cliente")),
                ("ciclo", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="consulta_publica_plano", to="ava.cicloreferencial")),
            ],
        ),
        migrations.CreateModel(
            name="ParticipanteConsultaPlano",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("cpf_hash", models.CharField(max_length=64)),
                ("nome", models.CharField(max_length=150)),
                ("cliente", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(class)ss", to="core.cliente")),
                ("consulta", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="participantes", to="ava.consultapublicaplano")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("consulta", "cpf_hash"), name="uniq_participante_consulta_cpf")]},
        ),
        migrations.CreateModel(
            name="SugestaoConsultaPlano",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("is_deleted", models.BooleanField(default=False)),
                ("texto", models.TextField()),
                ("cliente", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(class)ss", to="core.cliente")),
                ("consulta", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="sugestoes", to="ava.consultapublicaplano")),
                ("linha", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="sugestoes_publicas", to="ava.linhaplanoeducacao")),
                ("participante", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sugestoes", to="ava.participanteconsultaplano")),
            ],
        ),
    ]
