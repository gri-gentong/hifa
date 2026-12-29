# Generated for the production workflow expansion.
import uuid
import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
from decimal import Decimal


class Migration(migrations.Migration):
    dependencies = [
        ("production", "0005_harvestrecord"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="bagloglogging",
            name="mixing_batch",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="logging_records", to="production.mixingbatch"),
        ),
        migrations.AddField(
            model_name="harvestrecord",
            name="harvested_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="waktu pencatatan"),
        ),
        migrations.CreateModel(
            name="IncubationRack",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80, verbose_name="nama/kode rak")),
                ("qr_code", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("capacity", models.PositiveIntegerField(blank=True, null=True, verbose_name="kapasitas baglog")),
                ("is_active", models.BooleanField(default=True, verbose_name="aktif")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="incubation_racks", to="tenancy.tenant")),
            ],
            options={"ordering": ["name", "id"]},
        ),
        migrations.CreateModel(
            name="Kumbung",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80, verbose_name="nama Kumbung")),
                ("is_active", models.BooleanField(default=True, verbose_name="aktif")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="production_kumbungs", to="tenancy.tenant")),
            ],
            options={"ordering": ["name", "id"]},
        ),
        migrations.CreateModel(
            name="KumbungRack",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80, verbose_name="nama/kode rak")),
                ("qr_code", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("capacity", models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)], verbose_name="kapasitas baglog")),
                ("is_active", models.BooleanField(default=True, verbose_name="aktif")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("kumbung", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="racks", to="production.kumbung")),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="kumbung_racks", to="tenancy.tenant")),
            ],
            options={"ordering": ["kumbung__name", "name", "id"]},
        ),
        migrations.AddField(
            model_name="harvestrecord",
            name="kumbung_rack",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="harvest_records", to="production.kumbungrack", verbose_name="rak Kumbung"),
        ),
        migrations.CreateModel(
            name="IncubationRackLot",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField(verbose_name="jumlah awal")),
                ("reject_count", models.PositiveIntegerField(default=0, verbose_name="total reject")),
                ("transferred_count", models.PositiveIntegerField(default=0, verbose_name="jumlah dipindahkan")),
                ("incubation_start", models.DateField(verbose_name="mulai inkubasi")),
                ("incubation_end", models.DateField(blank=True, null=True, verbose_name="selesai inkubasi")),
                ("status", models.CharField(choices=[("incubating", "Inkubasi"), ("completed", "Selesai"), ("closed", "Kosong/ditutup")], default="incubating", max_length=12)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("inoculation_allocation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="incubation_placements", to="production.inoculationallocation")),
                ("rack", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="lots", to="production.incubationrack")),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="incubation_rack_lots", to="tenancy.tenant")),
            ],
            options={"ordering": ["incubation_start", "id"]},
        ),
        migrations.CreateModel(
            name="IncubationRejectEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField(verbose_name="jumlah reject")),
                ("rejected_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reason", models.CharField(blank=True, max_length=240, verbose_name="alasan")),
                ("rack_lot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reject_entries", to="production.incubationracklot")),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="incubation_reject_entries", to="tenancy.tenant")),
            ],
            options={"ordering": ["rejected_at", "id"]},
        ),
        migrations.CreateModel(
            name="KumbungRackLot",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField(verbose_name="jumlah masuk")),
                ("remaining_count", models.PositiveIntegerField(verbose_name="saldo aktif")),
                ("transferred_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("incubation_lot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="kumbung_placements", to="production.incubationracklot")),
                ("rack", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stock_lots", to="production.kumbungrack")),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="kumbung_rack_lots", to="tenancy.tenant")),
            ],
            options={"ordering": ["transferred_at", "id"]},
        ),
        migrations.CreateModel(
            name="AfkirRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField(verbose_name="jumlah afkir")),
                ("afkir_date", models.DateField(default=django.utils.timezone.localdate, verbose_name="tanggal afkir")),
                ("reason", models.CharField(blank=True, max_length=240, verbose_name="alasan")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("rack_lot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="afkir_records", to="production.kumbungracklot")),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="baglog_afkir_records", to="tenancy.tenant")),
            ],
            options={"ordering": ["-afkir_date", "-id"]},
        ),
        migrations.CreateModel(
            name="RackTransferReadyNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("read_at", models.DateTimeField(blank=True, null=True)),
                ("rack", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="ready_notifications", to="production.incubationrack")),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rack_transfer_notifications", to="tenancy.tenant")),
            ],
        ),
        migrations.AddConstraint(model_name="incubationrack", constraint=models.UniqueConstraint(fields=("tenant", "name"), name="uniq_prod_inc_rack_name")),
        migrations.AddIndex(model_name="incubationracklot", index=models.Index(fields=["tenant", "rack", "status"], name="prod_inc_lot_rack_status")),
        migrations.AddConstraint(model_name="incubationracklot", constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_inc_lot_qty_positive")),
        migrations.AddConstraint(model_name="incubationracklot", constraint=models.CheckConstraint(condition=models.Q(("reject_count__lte", models.F("quantity"))), name="prod_inc_lot_reject_lte_qty")),
        migrations.AddConstraint(model_name="incubationracklot", constraint=models.CheckConstraint(condition=models.Q(("transferred_count__lte", models.F("quantity") - models.F("reject_count"))), name="prod_inc_lot_transfer_lte_balance")),
        migrations.AddConstraint(model_name="incubationracklot", constraint=models.UniqueConstraint(fields=("rack", "inoculation_allocation"), name="uniq_prod_inc_rack_allocation")),
        migrations.AddConstraint(model_name="incubationrejectentry", constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_inc_reject_qty_positive")),
        migrations.AddConstraint(model_name="kumbung", constraint=models.UniqueConstraint(fields=("tenant", "name"), name="uniq_prod_kumbung_name")),
        migrations.AddConstraint(model_name="kumbungrack", constraint=models.UniqueConstraint(fields=("kumbung", "name"), name="uniq_prod_kumbung_rack_name")),
        migrations.AddConstraint(model_name="kumbungracklot", constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_kumbung_lot_qty_positive")),
        migrations.AddConstraint(model_name="kumbungracklot", constraint=models.CheckConstraint(condition=models.Q(("remaining_count__lte", models.F("quantity"))), name="prod_kumbung_lot_balance_lte_qty")),
        migrations.AddConstraint(model_name="afkirrecord", constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="prod_afkir_qty_positive")),
        migrations.AddConstraint(model_name="racktransferreadynotification", constraint=models.UniqueConstraint(condition=models.Q(("read_at__isnull", True)), fields=("rack",), name="uniq_prod_unread_rack_ready")),
    ]
