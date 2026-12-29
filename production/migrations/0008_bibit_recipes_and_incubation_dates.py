# Generated for reusable Bibit recipes and explicit incubation dates.
from decimal import Decimal

import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("production", "0007_bibit_reject_ledger"),
        ("tenancy", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BibitRecipe",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120, verbose_name="nama resep")),
                ("is_active", models.BooleanField(default=True, verbose_name="aktif")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bibit_recipes_created", to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bibit_recipes", to="tenancy.tenant")),
            ],
            options={"ordering": ["name", "id"]},
        ),
        migrations.CreateModel(
            name="BibitRecipeLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phase", models.CharField(choices=[("mixing", "Mixing"), ("logging", "Logging"), ("sterilization", "Sterilisasi"), ("inoculation", "Inokulasi"), ("all", "Semua Fase")], max_length=20, verbose_name="fase")),
                ("quantity", models.DecimalField(decimal_places=4, max_digits=15, validators=[django.core.validators.MinValueValidator(Decimal("0.0001"))], verbose_name="jumlah")),
                ("material", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="bibit_recipe_lines", to="inventory.material")),
                ("recipe", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="production.bibitrecipe")),
            ],
            options={"ordering": ["phase", "id"]},
        ),
        migrations.AddField(
            model_name="bibitbatch",
            name="recipe",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="batches", to="production.bibitrecipe", verbose_name="resep Persiapan Bahan"),
        ),
        migrations.AddField(
            model_name="bibitbatch",
            name="incubation_start",
            field=models.DateField(blank=True, null=True, verbose_name="mulai inkubasi"),
        ),
        migrations.AddField(
            model_name="bibitbatch",
            name="incubation_end",
            field=models.DateField(blank=True, null=True, verbose_name="selesai inkubasi"),
        ),
        migrations.AddConstraint(
            model_name="bibitrecipe",
            constraint=models.UniqueConstraint(fields=("tenant", "name"), name="uniq_prod_bibit_recipe_name"),
        ),
        migrations.AddConstraint(
            model_name="bibitrecipeline",
            constraint=models.UniqueConstraint(fields=("recipe", "material", "phase"), name="uniq_prod_bibit_recipe_material_phase"),
        ),
        migrations.AddConstraint(
            model_name="bibitrecipeline",
            constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_bibit_recipe_line_qty_pos"),
        ),
    ]
