import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("production", "0006_production_workflow_racks"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BibitRejectEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("stage", models.CharField(choices=[("sterilization", "Sterilisasi"), ("inoculation", "Inokulasi"), ("incubation", "Inkubasi")], max_length=16, verbose_name="tahap")),
                ("quantity", models.PositiveIntegerField(verbose_name="jumlah reject")),
                ("rejected_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reason", models.CharField(blank=True, max_length=240, verbose_name="alasan")),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reject_entries", to="production.bibitbatch")),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bibit_reject_entries", to="tenancy.tenant")),
            ],
            options={"ordering": ["rejected_at", "id"]},
        ),
        migrations.AddConstraint(
            model_name="bibitrejectentry",
            constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_bibit_reject_qty_positive"),
        ),
    ]
