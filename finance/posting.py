"""Kontrak posting dokumen sumber inventori ke buku besar keuangan.

Modul inventori memanggil fungsi di sini setelah mutasi stok atau pembayaran
berhasil. Bila fitur ``finance`` tidak aktif untuk tenant, fungsi mengembalikan
``None`` tanpa membuat jurnal. Bila aktif, buku besar disiapkan otomatis dan
jurnal wajib terbentuk agar transaksi sumber tidak kehilangan jejak akuntansi.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError

from tenancy.access import is_tenant_owner
from tenancy.services import feature_enabled

from .models import FinanceSetting, JournalEntry
from .services import create_journal, ensure_ledger, ledger_setup_status, mapping_account

MONEY = Decimal("0.01")


def _money(value):
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def _error_text(error):
    messages = getattr(error, "messages", None)
    return "; ".join(messages) if messages else str(error)


def _floor_date_to_ledger(tenant, date_value):
    setting = FinanceSetting.objects.filter(tenant=tenant).first()
    if setting is None or setting.finance_start_date is None:
        return date_value
    return max(date_value, setting.finance_start_date)


def _ledger_date_with_note(tenant, date_value):
    floored = _floor_date_to_ledger(tenant, date_value)
    note = "" if floored == date_value else " (diakui saat mulai buku besar)"
    return floored, note


def _ledger_gate(tenant, user=None):
    if not feature_enabled(tenant, "finance"):
        return False
    ensure_ledger(tenant, user=user)
    return True


def material_opening_setup_error(tenant, date_value, user=None):
    """Pesan validasi saldo awal bila ledger tetap belum siap setelah auto-siap."""
    if not feature_enabled(tenant, "finance"):
        return None
    try:
        status = ensure_ledger(tenant, user=user)
    except (ValueError, ValidationError):
        status = ledger_setup_status(tenant, on_date=date_value)
    if status["ready"]:
        return None
    return (
        "Saldo awal bahan tidak dapat dicatat karena buku besar belum siap: "
        + "; ".join(status["missing"])
        + "."
    )


def _journal_status(tenant, user):
    return (
        JournalEntry.Status.POSTED
        if is_tenant_owner(user, tenant)
        else JournalEntry.Status.DRAFT
    )


def _supplier_party(party):
    if not party:
        return "", "", ""
    return "supplier", str(party.pk), party.name[:120]


def post_material_receipt(
    *,
    tenant,
    purchase_id,
    reference,
    date_value,
    total,
    payment_type,
    supplier=None,
    user=None,
):
    """Catat penerimaan bahan: persediaan bertambah, lawan kas atau utang usaha."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        credit_key = {"cash": "CASH", "credit": "AP"}.get(str(payment_type or ""))
        if credit_key is None:
            raise ValueError("Jenis pembayaran pembelian harus tunai atau kredit.")
        amount = _money(total)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        party_type, party_id, party_name = _supplier_party(supplier)
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        credit_account = mapping_account(tenant, credit_key, date_value)
        memo_credit = "Utang usaha" if credit_key == "AP" else "Kas"
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=(
                f"Pembelian bahan {reference or '#' + str(purchase_id)}{recognized_note}"
            )[:255],
            lines=[
                {"account": inventory, "debit": amount, "memo": "Persediaan bahan"},
                {"account": credit_account, "credit": amount, "memo": memo_credit},
            ],
            entry_type=JournalEntry.EntryType.PURCHASE,
            source_module="inventory",
            source_type="material_purchase",
            source_id=str(purchase_id),
            source_key=f"purchase:{purchase_id}",
            party_type=party_type,
            party_id=party_id,
            party_name=party_name,
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(f"Jurnal pembelian gagal dibuat: {_error_text(error)}") from error


def post_material_opening(
    *,
    tenant,
    movement_id,
    material_name,
    date_value,
    total,
    note="",
    user=None,
):
    """Catat saldo awal bahan ke persediaan dan ekuitas saldo awal."""
    if not feature_enabled(tenant, "finance"):
        return None
    setup_error = material_opening_setup_error(tenant, date_value, user=user)
    if setup_error:
        raise ValueError(setup_error)
    amount = _money(total)
    if amount <= 0:
        return None
    date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
    try:
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        equity = mapping_account(tenant, "OPENING_BALANCE_EQUITY", date_value)
        description = f"Saldo awal bahan {material_name}{recognized_note}"
        if note:
            description = f"{description} — {note}"[:255]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=[
                {"account": inventory, "debit": amount, "memo": "Persediaan bahan awal"},
                {"account": equity, "credit": amount, "memo": "Selisih saldo awal"},
            ],
            entry_type=JournalEntry.EntryType.OPENING,
            source_module="inventory",
            source_type="material_opening",
            source_id=str(movement_id),
            source_key=f"material_opening:{movement_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except ValidationError as error:
        raise ValueError(f"Jurnal saldo awal bahan gagal dibuat: {_error_text(error)}") from error


def post_purchase_payment(
    *,
    tenant,
    payment_id,
    purchase_id,
    reference,
    date_value,
    amount,
    supplier=None,
    user=None,
):
    """Catat pelunasan utang pembelian: utang usaha berkurang, kas berkurang."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(amount)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        party_type, party_id, party_name = _supplier_party(supplier)
        payable = mapping_account(tenant, "AP", date_value)
        cash = mapping_account(tenant, "CASH", date_value)
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=(
                f"Pembayaran pembelian {reference or '#' + str(purchase_id)}{recognized_note}"
            )[:255],
            lines=[
                {"account": payable, "debit": amount, "memo": "Pelunasan utang usaha"},
                {"account": cash, "credit": amount, "memo": "Pembayaran pembelian"},
            ],
            entry_type=JournalEntry.EntryType.PURCHASE_PAYMENT,
            source_module="inventory",
            source_type="material_purchase_payment",
            source_id=str(payment_id),
            source_key=f"purchase_payment:{payment_id}",
            party_type=party_type,
            party_id=party_id,
            party_name=party_name,
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(f"Jurnal pembayaran pembelian gagal dibuat: {_error_text(error)}") from error


def post_material_consumption(
    *,
    tenant,
    movement_id,
    date_value,
    total,
    note="",
    wip_key="WIP_BAGLOG",
    user=None,
):
    """Catat pemakaian bahan ke WIP (default baglog) dan kurangi persediaan."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(total)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        wip = mapping_account(tenant, wip_key or "WIP_BAGLOG", date_value)
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        wip_label = "WIP bibit" if (wip_key or "") == "WIP_BIBIT" else "WIP baglog"
        description = ((note or f"Pemakaian bahan #{movement_id}") + recognized_note)[:255]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=[
                {"account": wip, "debit": amount, "memo": wip_label},
                {"account": inventory, "credit": amount, "memo": "Persediaan bahan"},
            ],
            entry_type=JournalEntry.EntryType.MATERIAL_USAGE,
            source_module="inventory",
            source_type="material_consumption",
            source_id=str(movement_id),
            source_key=f"material_usage:{movement_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(f"Jurnal pemakaian bahan gagal dibuat: {_error_text(error)}") from error


def post_material_production_in(
    *,
    tenant,
    movement_id,
    material_name,
    date_value,
    total,
    note="",
    wip_key="WIP_BIBIT",
    user=None,
):
    """Catat hasil produksi: persediaan bertambah, WIP produksi berkurang."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(total)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        wip = mapping_account(tenant, wip_key or "WIP_BIBIT", date_value)
        wip_label = "WIP bibit" if (wip_key or "WIP_BIBIT") == "WIP_BIBIT" else "WIP baglog"
        description = (
            f"Hasil produksi {material_name}{recognized_note}"
            if not note
            else f"Hasil produksi {material_name}{recognized_note} — {note}"
        )[:255]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=[
                {"account": inventory, "debit": amount, "memo": "Persediaan bahan"},
                {"account": wip, "credit": amount, "memo": wip_label},
            ],
            entry_type=JournalEntry.EntryType.PRODUCTION_BIBIT,
            source_module="inventory",
            source_type="material_production_in",
            source_id=str(movement_id),
            source_key=f"material_production_in:{movement_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(f"Jurnal hasil produksi gagal dibuat: {_error_text(error)}") from error


def post_bibit_write_off(
    *,
    tenant,
    batch_id,
    batch_number,
    date_value,
    total,
    reason="",
    source_type="bibit_batch_writeoff",
    user=None,
):
    """Catat kerugian produksi bibit: beban write-off, kurangi WIP bibit."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(total)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        expense = mapping_account(tenant, "WRITE_OFF_EXPENSE", date_value)
        wip = mapping_account(tenant, "WIP_BIBIT", date_value)
        description = f"Write-off Produksi Bibit {batch_number}{recognized_note}"[:255]
        if reason:
            description = f"{description} — {reason}"[:255]
        prefix = "bibit_batch_writeoff" if source_type == "bibit_batch_writeoff" else "bibit_batch_cancel"
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=[
                {
                    "account": expense,
                    "debit": amount,
                    "memo": "Beban write-off / kerugian produksi",
                },
                {"account": wip, "credit": amount, "memo": "WIP bibit"},
            ],
            entry_type=JournalEntry.EntryType.EXPENSE,
            source_module="production",
            source_type=source_type,
            source_id=str(batch_id),
            source_key=f"{prefix}:{batch_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(f"Jurnal write-off produksi bibit gagal dibuat: {_error_text(error)}") from error


def post_material_adjustment_in(
    *,
    tenant,
    movement_id,
    material_name,
    date_value,
    total,
    note="",
    user=None,
):
    """Catat penyesuaian masuk: persediaan bertambah, lawan akun penyesuaian."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(total)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        adjustment = mapping_account(tenant, "INVENTORY_ADJUSTMENT", date_value)
        description = (
            f"Penyesuaian masuk bahan {material_name}{recognized_note}"
        )
        if note:
            description = f"{description} — {note}"[:255]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description[:255],
            lines=[
                {"account": inventory, "debit": amount, "memo": "Penyesuaian persediaan"},
                {
                    "account": adjustment,
                    "credit": amount,
                    "memo": "Penyesuaian persediaan",
                },
            ],
            entry_type=JournalEntry.EntryType.ADJUSTMENT,
            source_module="inventory",
            source_type="material_adjustment_in",
            source_id=str(movement_id),
            source_key=f"material_adjustment_in:{movement_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(
            f"Jurnal penyesuaian masuk bahan gagal dibuat: {_error_text(error)}"
        ) from error


def post_material_price_adjustment(
    *,
    tenant,
    correction_id,
    movement_id,
    material_name,
    date_value,
    delta,
    source_kind,
    purchase_payment_type="",
    reason="",
    mode="input_correction",
    user=None,
):
    """Catat jurnal koreksi input/revaluasi persediaan tanpa mengubah jurnal lama."""
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(abs(Decimal(delta or 0)))
        if amount <= 0:
            return None
        if mode == "revaluation":
            contra_key = "INVENTORY_ADJUSTMENT"
            contra_memo = "Penyesuaian persediaan"
        elif source_kind == "opening":
            contra_key = "OPENING_BALANCE_EQUITY"
            contra_memo = "Ekuitas saldo awal"
        elif source_kind == "purchase":
            if str(purchase_payment_type or "") == "cash":
                contra_key = "CASH"
                contra_memo = "Kas"
            else:
                contra_key = "AP"
                contra_memo = "Utang usaha"
        else:
            contra_key = "INVENTORY_ADJUSTMENT"
            contra_memo = "Penyesuaian persediaan"
        date_value, recognized_note = _ledger_date_with_note(tenant, date_value)
        inventory = mapping_account(tenant, "RAW_MATERIAL_INVENTORY", date_value)
        contra = mapping_account(tenant, contra_key, date_value)
        label = "Revaluasi persediaan" if mode == "revaluation" else "Koreksi input harga"
        description = f"{label} bahan {material_name}{recognized_note}"[:255]
        if reason:
            description = f"{description} — {reason}"[:255]
        if Decimal(delta) > 0:
            lines = [
                {"account": inventory, "debit": amount, "memo": "Persediaan bahan"},
                {"account": contra, "credit": amount, "memo": contra_memo},
            ]
        else:
            lines = [
                {"account": contra, "debit": amount, "memo": contra_memo},
                {"account": inventory, "credit": amount, "memo": "Persediaan bahan"},
            ]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=lines,
            entry_type=JournalEntry.EntryType.ADJUSTMENT,
            source_module="inventory",
            source_type=f"material_{mode}",
            source_id=str(correction_id),
            source_key=f"material_price_adjustment:{correction_id}",
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(
            f"Jurnal koreksi harga bahan gagal dibuat: {_error_text(error)}"
        ) from error
