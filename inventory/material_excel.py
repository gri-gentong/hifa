"""Template, pratinjau, impor, ekspor, dan laporan error bahan dari Excel."""

import re
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.core import signing
from django.db import IntegrityError, transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from core.excel import (
    append_styled_header,
    sanitize_excel_text,
    set_auto_filter,
    set_column_widths,
)

from .models import (
    Material,
    MaterialBalance,
    MaterialImportBatch,
    MaterialMovement,
    UnitOfMeasure,
)
from .services import DEFAULT_UNITS, ensure_default_units, post_material_movement

HEADERS = [
    "Nama Material",
    "Kategori",
    "Penggunaan",
    "Fase Produksi",
    "Satuan",
    "Stok Minimum",
    "Harga per Unit",
    "Stok Awal",
    "Material Aktif",
]
EXPORT_HEADERS = [
    "Nama Material",
    "Kategori",
    "Penggunaan",
    "Fase Produksi",
    "Satuan",
    "Stok Minimum",
    "Harga per Unit",
    "Stok Tersedia",
    "Nilai Persediaan",
    "Material Aktif",
]
TEMPLATE_SHEET = "Bahan"
REFERENCE_SHEET = "Referensi"
MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_ROWS = 1000
PREVIEW_SALT = "inventory.material-import-preview"
PREVIEW_MAX_AGE = 1800
MODE_CREATE = MaterialImportBatch.Mode.CREATE
MODE_UPSERT = MaterialImportBatch.Mode.UPSERT

_ACTIVE_LOOKUP = {
    "ya": True,
    "y": True,
    "1": True,
    "1.0": True,
    "true": True,
    "benar": True,
    "aktif": True,
    "tidak": False,
    "t": False,
    "0": False,
    "0.0": False,
    "false": False,
    "salah": False,
    "nonaktif": False,
    "non aktif": False,
    "tidak aktif": False,
}


def _decimal_places_unit(places):
    return Decimal("1").scaleb(-places)


def _canonical_number_text(text):
    """Ubah teks angka Indonesia atau standar menjadi bentuk desimal kanonik."""
    if text.startswith("+"):
        text = text[1:]
    if "," in text:
        if not re.fullmatch(
            r"-?(?:(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?|,[0-9]+)",
            text,
        ):
            raise InvalidOperation
        return text.replace(".", "").replace(",", ".")
    dot_count = text.count(".")
    if dot_count > 1:
        if not re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]{3})+", text):
            raise InvalidOperation
        return text.replace(".", "")
    if dot_count == 1:
        integer_part, fraction_part = text.split(".")
        unsigned_integer = integer_part.lstrip("-")
        if (
            unsigned_integer.isdigit()
            and unsigned_integer != "0"
            and len(unsigned_integer) <= 3
            and len(fraction_part) == 3
            and fraction_part.isdigit()
        ):
            return text.replace(".", "")
        if not re.fullmatch(r"-?[0-9]*\.[0-9]+", text):
            raise InvalidOperation
        return text
    if not re.fullmatch(r"-?[0-9]+", text):
        raise InvalidOperation
    return text


def _parse_decimal(value, *, column, max_digits, decimal_places):
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0").quantize(_decimal_places_unit(decimal_places))
    if isinstance(value, bool):
        raise ValueError(f"{column} harus berupa angka nol atau lebih.")
    try:
        if isinstance(value, (int, float, Decimal)):
            number = Decimal(str(value))
        else:
            number = Decimal(_canonical_number_text(str(value).strip()))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{column} harus berupa angka nol atau lebih.") from None
    if not number.is_finite():
        raise ValueError(f"{column} harus berupa angka nol atau lebih.")
    if number < 0:
        raise ValueError(f"{column} tidak boleh negatif.")
    unit = _decimal_places_unit(decimal_places)
    if isinstance(value, float):
        rounded = number.quantize(unit)
        if abs(number - rounded) <= Decimal("0.000000001"):
            number = rounded
    fraction_digits = max(-number.as_tuple().exponent, 0)
    integer_digits = max(number.adjusted() + 1, 0) if number else 0
    if fraction_digits > decimal_places or integer_digits > max_digits - decimal_places:
        raise ValueError(
            f"{column} melebihi batas {max_digits} digit dan {decimal_places} angka desimal."
        )
    return number.quantize(unit)


def _parse_active(value):
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if not text:
        return True
    return _ACTIVE_LOOKUP.get(text)


def _choice_lookup(choices):
    """Peta kode dan label pilihan (case-insensitive) ke kode baku."""
    lookup = {}
    for code, label in choices:
        lookup[code.casefold()] = code
        lookup[label.casefold()] = code
    return lookup


def _excel_number(value):
    try:
        return Decimal(str(value if value not in (None, "") else "0"))
    except (InvalidOperation, ValueError):
        return sanitize_excel_text(value)


def make_template(tenant):
    """Buat template Excel berisi referensi kategori, penggunaan, fase, dan satuan."""
    ensure_default_units(tenant)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = TEMPLATE_SHEET
    append_styled_header(sheet, HEADERS)
    set_column_widths(sheet, [32, 22, 16, 18, 14, 16, 18, 16, 16])
    set_auto_filter(sheet, len(HEADERS), MAX_ROWS + 1)

    kinds = [label for _, label in Material.Kind.choices]
    usages = [label for _, label in Material.Usage.choices]
    phases = [label for _, label in Material.ProductionPhase.choices]
    units = list(
        UnitOfMeasure.objects.filter(tenant=tenant, is_active=True)
        .order_by("code", "id")
        .values_list("code", flat=True)
    )
    active_values = ["Ya", "Tidak"]

    reference = workbook.create_sheet(REFERENCE_SHEET)
    append_styled_header(
        reference,
        ["Kategori", "Penggunaan", "Fase Produksi", "Satuan Aktif", "Material Aktif"],
    )
    set_column_widths(reference, [24, 16, 18, 18, 18])
    columns = (kinds, usages, phases, units, active_values)
    max_len = max(len(values) for values in columns)
    for index in range(max_len):
        reference.append(
            [
                sanitize_excel_text(values[index])
                if index < len(values)
                else None
                for values in columns
            ]
        )
    set_auto_filter(reference, len(columns), max_len + 1)

    ranges = {
        "KategoriMaterial": ("A", len(kinds)),
        "PenggunaanMaterial": ("B", len(usages)),
        "FaseProduksi": ("C", len(phases)),
        "SatuanAktif": ("D", len(units)),
        "StatusAktif": ("E", len(active_values)),
    }
    for name, (column, count) in ranges.items():
        if count:
            workbook.defined_names.add(
                DefinedName(name, attr_text=f"{REFERENCE_SHEET}!${column}$2:${column}${count + 1}")
            )

    validations = (
        ("B", "KategoriMaterial", "Pilih kategori bahan dari daftar."),
        (
            "C",
            "PenggunaanMaterial",
            "Pilih Baglog, Bibit, atau Keduanya; kosongkan untuk Baglog.",
        ),
        (
            "D",
            "FaseProduksi",
            "Pilih fase Produksi Baglog; kosongkan untuk Semua Fase.",
        ),
        ("E", "SatuanAktif", "Pilih kode satuan aktif tenant dari daftar."),
        ("I", "StatusAktif", "Pilih Ya atau Tidak; kosongkan untuk Ya."),
    )
    for column, range_name, prompt in validations:
        count = ranges[range_name][1]
        if not count:
            continue
        validation = DataValidation(
            type="list", formula1=f"={range_name}", allow_blank=True
        )
        validation.errorTitle = "Pilihan tidak valid"
        validation.error = "Pilih nilai dari dropdown pada kolom ini."
        validation.promptTitle = "Nilai baku"
        validation.prompt = prompt
        validation.showErrorMessage = True
        validation.showInputMessage = True
        sheet.add_data_validation(validation)
        validation.add(f"{column}2:{column}{MAX_ROWS + 1}")

    instructions = workbook.create_sheet("Petunjuk")
    for line in (
        ["Petunjuk impor bahan Hifa"],
        ["Isi satu bahan per baris pada lembar Bahan; jangan ubah nama kolom."],
        [
            "Kategori, Penggunaan, Fase Produksi, Satuan, dan Material Aktif memakai "
            "dropdown dari lembar Referensi."
        ],
        [
            "Penggunaan berisi Baglog, Bibit, atau Keduanya; kosongkan untuk Baglog."
        ],
        [
            "Fase Produksi berisi Mixing, Logging, Sterilisasi, Inokulasi, atau "
            "Semua Fase; kosongkan untuk Semua Fase."
        ],
        ["Stok Minimum, Harga per Unit, dan Stok Awal menggunakan angka >= 0."],
        [
            "Nama material wajib diisi, maksimal 120 karakter, dan tidak boleh duplikat "
            "di tenant maupun di dalam file."
        ],
        ["Stok Awal hanya untuk bahan baru; dicatat sebagai mutasi saldo awal."],
        [
            "Bila modul keuangan aktif, saldo awal otomatis membuat jurnal persediaan "
            "setelah buku besar siap."
        ],
        ["Mode Tambah bahan baru menolak nama yang sudah ada di tenant."],
        [
            "Mode Perbarui yang sudah ada & tambah baru memperbarui kategori, penggunaan, "
            "fase produksi, stok minimum, harga acuan, dan status aktif bahan lama."
        ],
        ["Satuan bahan lama hanya dapat diubah bila bahan belum memiliki mutasi stok."],
        ["Maksimal 1.000 baris data dan ukuran file 5 MB."],
    ):
        instructions.append(line)
    instructions["A1"].font = Font(bold=True, size=13)
    instructions.column_dimensions["A"].width = 110

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def summarize_preview(rows):
    valid_rows = [row for row in rows if not row["errors"]]
    error_count = len(rows) - len(valid_rows)
    return {
        "total": len(rows),
        "valid_count": len(valid_rows),
        "error_count": error_count,
        "new_count": sum(1 for row in valid_rows if row["action"] == "create"),
        "update_count": sum(1 for row in valid_rows if row["action"] == "update"),
        "has_errors": error_count > 0,
    }


def preview_workbook(upload, tenant, *, mode=MODE_CREATE, user=None):
    """Validasi isi workbook dan kembalikan daftar baris tanpa menyimpan bahan."""
    if mode not in (MODE_CREATE, MODE_UPSERT):
        raise ValueError("Mode impor tidak dikenal.")
    if upload is None:
        raise ValueError("Pilih file Excel terlebih dahulu.")
    if upload.size > MAX_FILE_SIZE:
        raise ValueError("Ukuran file maksimal 5 MB.")
    file_name = getattr(upload, "name", "") or ""
    if not file_name.lower().endswith(".xlsx"):
        raise ValueError("Format file harus .xlsx.")
    try:
        upload.seek(0)
        workbook = load_workbook(upload, read_only=True, data_only=False)
    except Exception:
        raise ValueError(
            "File Excel tidak dapat dibaca. Gunakan template .xlsx yang disediakan."
        ) from None
    try:
        sheet = (
            workbook[TEMPLATE_SHEET]
            if TEMPLATE_SHEET in workbook.sheetnames
            else workbook.active
        )
        first_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
        header = [
            str(value).strip() if value is not None else "" for value in first_row
        ]
        while header and header[-1] == "":
            header.pop()
        if header != HEADERS:
            raise ValueError(
                "Header kolom tidak sesuai template. Unduh template terbaru dan jangan ubah nama kolom."
            )

        kind_lookup = _choice_lookup(Material.Kind.choices)
        kind_labels = dict(Material.Kind.choices)
        usage_lookup = _choice_lookup(Material.Usage.choices)
        usage_labels = dict(Material.Usage.choices)
        phase_lookup = _choice_lookup(Material.ProductionPhase.choices)
        phase_labels = dict(Material.ProductionPhase.choices)
        all_units = list(
            UnitOfMeasure.objects.filter(tenant=tenant).order_by("code", "id")
        )
        unit_lookup = {}
        existing_unit_codes = set()
        for unit in all_units:
            existing_unit_codes.add(unit.code.casefold())
            if unit.is_active:
                match = (unit.pk, unit.code)
                unit_lookup[unit.code.casefold()] = match
                unit_lookup[unit.name.casefold()] = match
        # Satuan bawaan boleh dipakai sebelum tenant pernah membuka menu
        # persediaan; konfirmasi yang akan membuat barisnya secara nyata.
        for code, name in DEFAULT_UNITS:
            if code.casefold() in existing_unit_codes:
                continue
            match = (None, code)
            unit_lookup.setdefault(code.casefold(), match)
            unit_lookup.setdefault(name.casefold(), match)
        existing = {
            material.name.casefold(): material
            for material in Material.objects.filter(tenant=tenant).select_related(
                "balance"
            )
        }
        moving_ids = set(
            MaterialMovement.objects.filter(tenant=tenant)
            .values_list("material_id", flat=True)
            .distinct()
        )
        seen_names = {}
        rows = []

        for row_number, values in enumerate(
            sheet.iter_rows(min_row=2, values_only=True), start=2
        ):
            values = list(values or ())
            if not values or all(
                value is None or str(value).strip() == "" for value in values
            ):
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError("File melebihi batas maksimal 1.000 baris data.")
            values = values[: len(HEADERS)] + [None] * max(
                0, len(HEADERS) - len(values)
            )
            (
                name_raw,
                kind_raw,
                usage_raw,
                phase_raw,
                unit_raw,
                min_raw,
                price_raw,
                opening_raw,
                active_raw,
            ) = values
            errors = []
            name = str(name_raw).strip() if name_raw is not None else ""
            if not name:
                errors.append("Nama material wajib diisi.")
            elif len(name) > 120:
                errors.append("Nama material maksimal 120 karakter.")

            kind_text = str(kind_raw).strip() if kind_raw is not None else ""
            kind_code = kind_lookup.get(kind_text.casefold())
            if not kind_code:
                errors.append(
                    "Kategori tidak dikenal. Pilih dari dropdown pada template."
                )
            kind_label = kind_labels.get(kind_code, kind_text)

            usage_text = str(usage_raw).strip() if usage_raw is not None else ""
            if usage_text:
                usage_code = usage_lookup.get(usage_text.casefold())
                if not usage_code:
                    errors.append(
                        "Penggunaan tidak dikenal. Pilih Baglog, Bibit, atau Keduanya."
                    )
            else:
                usage_code = Material.Usage.BAGLOG
            usage_label = usage_labels.get(usage_code, usage_text)

            phase_text = str(phase_raw).strip() if phase_raw is not None else ""
            if phase_text:
                phase_code = phase_lookup.get(phase_text.casefold())
                if not phase_code:
                    errors.append(
                        "Fase Produksi tidak dikenal. Pilih Mixing, Logging, "
                        "Sterilisasi, Inokulasi, atau Semua Fase."
                    )
            else:
                phase_code = Material.ProductionPhase.ALL
            phase_label = phase_labels.get(phase_code, phase_text)

            unit_text = str(unit_raw).strip() if unit_raw is not None else ""
            unit_match = unit_lookup.get(unit_text.casefold())
            if not unit_match:
                errors.append("Satuan tidak aktif atau bukan milik tenant ini.")
            unit_label = unit_match[1] if unit_match else unit_text

            numeric = {}
            for field_name, raw_value, column_label, max_digits, decimal_places in (
                ("minimum_stock", min_raw, "Stok Minimum", 15, 4),
                ("unit_price", price_raw, "Harga per Unit", 19, 4),
                ("opening_qty", opening_raw, "Stok Awal", 15, 4),
            ):
                try:
                    numeric[field_name] = _parse_decimal(
                        raw_value,
                        column=column_label,
                        max_digits=max_digits,
                        decimal_places=decimal_places,
                    )
                except ValueError as error:
                    errors.append(str(error))
                    numeric[field_name] = Decimal("0")

            active_value = _parse_active(active_raw)
            if active_value is None:
                errors.append("Material Aktif harus Ya atau Tidak.")
                active_value = True
            if not active_value and numeric["opening_qty"] > 0:
                errors.append(
                    "Material nonaktif tidak dapat memiliki Stok Awal."
                )

            row = {
                "row_number": row_number,
                "name": name,
                "kind": kind_code or "",
                "kind_label": kind_label,
                "usage": usage_code or "",
                "usage_label": usage_label,
                "production_phase": phase_code or "",
                "production_phase_label": phase_label,
                "unit_id": unit_match[0] if unit_match else None,
                "unit_code": unit_match[1] if unit_match else "",
                "unit_label": unit_label,
                "minimum_stock": str(numeric["minimum_stock"]),
                "unit_price": str(numeric["unit_price"]),
                "opening_qty": str(numeric["opening_qty"]),
                "is_active": active_value,
                "action": "create",
                "errors": errors,
            }

            key = name.casefold()
            if key:
                first = seen_names.get(key)
                if first is not None:
                    row["errors"].append(
                        f"Nama material duplikat dalam file (baris {first['row_number']})."
                    )
                    if not any(
                        error.startswith("Nama material duplikat dalam file")
                        for error in first["errors"]
                    ):
                        first["errors"].append(
                            f"Nama material duplikat dalam file (baris {row_number})."
                        )
                else:
                    seen_names[key] = row
                existing_material = existing.get(key)
                if existing_material is not None:
                    if mode == MODE_CREATE:
                        row["errors"].append("Nama material sudah ada di tenant ini.")
                    else:
                        row["action"] = "update"
                        if numeric["opening_qty"] > 0:
                            row["errors"].append(
                                "Stok Awal hanya untuk material baru; gunakan menu Mutasi "
                                "untuk menambah stok bahan yang sudah ada."
                            )
                        try:
                            has_stock = existing_material.balance.on_hand != Decimal("0")
                        except MaterialBalance.DoesNotExist:
                            has_stock = False
                        if (
                            unit_match is not None
                            and unit_match[0] != existing_material.unit_id
                            and (existing_material.pk in moving_ids or has_stock)
                        ):
                            row["errors"].append(
                                "Satuan tidak dapat diubah karena material sudah memiliki mutasi stok."
                            )
            rows.append(row)
    finally:
        workbook.close()

    if not rows:
        raise ValueError("File tidak memiliki baris bahan untuk diimpor.")

    opening_rows = [
        row
        for row in rows
        if not row["errors"]
        and row["action"] == "create"
        and Decimal(row["opening_qty"]) > 0
    ]
    if opening_rows:
        from finance.posting import material_opening_setup_error

        # Pemeriksaan kesiapan buku besar boleh memicu penyiapan otomatis;
        # seluruh efeknya dibatalkan agar pratinjau tetap tanpa menulis data.
        with transaction.atomic():
            setup_error = material_opening_setup_error(
                tenant, timezone.localdate(), user=user
            )
            transaction.set_rollback(True)
        if setup_error:
            for row in opening_rows:
                row["errors"].append(setup_error)
    return rows


def sign_preview(rows, tenant, user, mode=MODE_CREATE, file_name=""):
    """Tandatangani pratinjau agar terikat ke tenant, pengguna, dan mode impor."""
    payload = {
        "tenant_id": tenant.pk,
        "user_id": getattr(user, "pk", None),
        "mode": mode,
        "file_name": (file_name or "impor-bahan.xlsx")[:255],
        "rows": rows,
    }
    return signing.dumps(payload, salt=PREVIEW_SALT, compress=True)


def load_preview(token, tenant, user):
    if not token:
        raise ValueError(
            "Tidak ada pratinjau impor. Unggah file Excel terlebih dahulu."
        )
    try:
        payload = signing.loads(
            token, salt=PREVIEW_SALT, max_age=PREVIEW_MAX_AGE
        )
    except signing.BadSignature:
        raise ValueError(
            "Pratinjau impor sudah kedaluwarsa atau tidak valid. Silakan unggah ulang file."
        ) from None
    rows = payload.get("rows")
    if (
        payload.get("tenant_id") != tenant.pk
        or payload.get("user_id") != getattr(user, "pk", None)
        or payload.get("mode") not in (MODE_CREATE, MODE_UPSERT)
        or not isinstance(rows, list)
        or not rows
        or len(rows) > MAX_ROWS
    ):
        raise ValueError("Data pratinjau tidak sesuai tenant atau tidak valid.")
    return payload


def confirm_import(token, tenant, user):
    """Simpan seluruh baris pratinjau dan saldo awal secara atomik."""
    payload = load_preview(token, tenant, user)
    rows = payload["rows"]
    mode = payload["mode"]
    file_name = str(payload.get("file_name") or "impor-bahan.xlsx")[:255]
    if any(row.get("errors") for row in rows):
        raise ValueError(
            "Perbaiki semua baris bermasalah sebelum mengonfirmasi impor."
        )

    created = 0
    updated = 0
    try:
        with transaction.atomic():
            ensure_default_units(tenant)
            active_units = list(
                UnitOfMeasure.objects.filter(tenant=tenant, is_active=True)
            )
            unit_map = {unit.pk: unit for unit in active_units}
            unit_by_code = {unit.code: unit for unit in active_units}
            locked_materials = {
                material.name.casefold(): material
                for material in Material.objects.select_for_update().filter(
                    tenant=tenant
                )
            }
            seen = set()
            for row in rows:
                row_number = row.get("row_number")
                name = str(row.get("name") or "").strip()
                key = name.casefold()
                if not name or len(name) > 120 or key in seen:
                    raise ValueError(
                        f"Baris {row_number}: nama material tidak valid atau duplikat."
                    )
                seen.add(key)
                unit = unit_map.get(row.get("unit_id"))
                if unit is None and row.get("unit_code"):
                    unit = unit_by_code.get(row.get("unit_code"))
                if unit is None:
                    raise ValueError(
                        f"Baris {row_number} ({name}): satuan berubah atau tidak aktif. "
                        "Unggah ulang file."
                    )
                kind = row.get("kind")
                if kind not in Material.Kind.values:
                    raise ValueError(
                        f"Baris {row_number} ({name}): kategori tidak dikenal. Unggah ulang file."
                    )
                usage = row.get("usage") or Material.Usage.BAGLOG
                if usage not in Material.Usage.values:
                    raise ValueError(
                        f"Baris {row_number} ({name}): penggunaan tidak dikenal. "
                        "Unggah ulang file."
                    )
                production_phase = (
                    row.get("production_phase") or Material.ProductionPhase.ALL
                )
                if production_phase not in Material.ProductionPhase.values:
                    raise ValueError(
                        f"Baris {row_number} ({name}): fase produksi tidak dikenal. "
                        "Unggah ulang file."
                    )
                try:
                    minimum_stock = Decimal(str(row.get("minimum_stock") or "0"))
                    unit_price = Decimal(str(row.get("unit_price") or "0"))
                    opening_qty = Decimal(str(row.get("opening_qty") or "0"))
                except (InvalidOperation, ValueError):
                    raise ValueError(
                        f"Baris {row_number} ({name}): data angka tidak valid. Unggah ulang file."
                    ) from None
                if min(minimum_stock, unit_price, opening_qty) < 0:
                    raise ValueError(
                        f"Baris {row_number} ({name}): angka tidak boleh negatif."
                    )
                is_active = bool(row.get("is_active", True))
                existing = locked_materials.get(key)
                action = row.get("action")

                if action == "update":
                    if mode != MODE_UPSERT or existing is None:
                        raise ValueError(
                            f"Baris {row_number} ({name}): material sudah tidak ada atau "
                            "tidak dapat diperbarui. Unggah ulang file."
                        )
                    if unit.pk != existing.unit_id:
                        try:
                            has_stock = existing.balance.on_hand != Decimal("0")
                        except MaterialBalance.DoesNotExist:
                            has_stock = False
                        if has_stock or MaterialMovement.objects.filter(
                            tenant=tenant, material=existing
                        ).exists():
                            raise ValueError(
                                f"Baris {row_number} ({name}): satuan tidak dapat diubah "
                                "karena material sudah memiliki mutasi stok."
                            )
                        existing.unit = unit
                    existing.kind = kind
                    existing.usage = usage
                    existing.production_phase = production_phase
                    existing.minimum_stock = minimum_stock
                    existing.unit_price = unit_price
                    existing.is_active = is_active
                    existing.full_clean()
                    existing.save(
                        update_fields=[
                            "kind",
                            "usage",
                            "production_phase",
                            "unit",
                            "minimum_stock",
                            "unit_price",
                            "is_active",
                            "updated_at",
                        ]
                    )
                    updated += 1
                elif action == "create":
                    if existing is not None:
                        raise ValueError(
                            f"Baris {row_number} ({name}): nama material sudah ada di tenant "
                            "ini. Unggah ulang file."
                        )
                    material = Material.objects.create(
                        tenant=tenant,
                        name=name,
                        kind=kind,
                        usage=usage,
                        production_phase=production_phase,
                        unit=unit,
                        minimum_stock=minimum_stock,
                        unit_price=unit_price,
                        is_active=is_active,
                    )
                    MaterialBalance.objects.create(material=material)
                    locked_materials[key] = material
                    if opening_qty > 0:
                        try:
                            post_material_movement(
                                tenant=tenant,
                                material_id=material.pk,
                                kind=MaterialMovement.Kind.OPENING,
                                quantity=opening_qty,
                                unit_cost=unit_price,
                                note="Impor saldo awal dari Excel",
                                user=user,
                            )
                        except ValueError as error:
                            raise ValueError(
                                f"Baris {row_number} ({name}): {error}"
                            ) from error
                    created += 1
                else:
                    raise ValueError(
                        f"Baris {row_number} ({name}): aksi impor tidak dikenal. "
                        "Unggah ulang file."
                    )

            batch = MaterialImportBatch.objects.create(
                tenant=tenant,
                imported_by=user,
                file_name=file_name,
                mode=mode,
                total_rows=len(rows),
                created_count=created,
                updated_count=updated,
            )
    except IntegrityError as error:
        raise ValueError(
            "Impor gagal karena nama material bentrok saat disimpan. Unggah ulang file."
        ) from error
    return {
        "created": created,
        "updated": updated,
        "total": len(rows),
        "batch": batch,
        "mode": mode,
    }


def make_error_report(rows):
    """Buat berkas Excel berisi baris pratinjau beserta keterangan error."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Pratinjau Impor"
    headers = ["Baris", *HEADERS, "Status", "Error"]
    append_styled_header(sheet, headers)
    set_column_widths(sheet, [8, 32, 22, 16, 18, 14, 16, 18, 16, 16, 16, 52])
    for row in rows:
        if row["errors"]:
            status = "Error"
            note = "; ".join(row["errors"])
        elif row["action"] == "update":
            status = "Diperbarui"
            note = "Siap diimpor"
        else:
            status = "Baru"
            note = "Siap diimpor"
        sheet.append(
            [
                row.get("row_number"),
                sanitize_excel_text(row.get("name")),
                sanitize_excel_text(row.get("kind_label")),
                sanitize_excel_text(row.get("usage_label")),
                sanitize_excel_text(row.get("production_phase_label")),
                sanitize_excel_text(row.get("unit_label")),
                _excel_number(row.get("minimum_stock")),
                _excel_number(row.get("unit_price")),
                _excel_number(row.get("opening_qty")),
                "Ya" if row.get("is_active", True) else "Tidak",
                status,
                sanitize_excel_text(note),
            ]
        )
    set_auto_filter(sheet, len(headers), len(rows) + 1)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def make_export_workbook(materials):
    """Buat berkas ekspor daftar bahan sesuai filter halaman persediaan."""
    materials = list(materials)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Persediaan Bahan"
    append_styled_header(sheet, EXPORT_HEADERS)
    set_column_widths(sheet, [34, 22, 16, 18, 12, 16, 18, 16, 20, 16])
    for material in materials:
        stock = material.current_stock
        try:
            inventory_value = material.balance.inventory_value
        except MaterialBalance.DoesNotExist:
            inventory_value = Decimal("0")
        sheet.append(
            [
                sanitize_excel_text(material.name),
                sanitize_excel_text(material.get_kind_display()),
                sanitize_excel_text(material.get_usage_display()),
                sanitize_excel_text(material.get_production_phase_display()),
                sanitize_excel_text(material.unit.code),
                material.minimum_stock,
                material.unit_price,
                stock,
                inventory_value,
                "Ya" if material.is_active else "Tidak",
            ]
        )
    for row in sheet.iter_rows(min_row=2):
        row[5].number_format = "#,##0.####"
        row[6].number_format = "#,##0.00##"
        row[7].number_format = "#,##0.####"
        row[8].number_format = "#,##0.00##"
    set_auto_filter(sheet, len(EXPORT_HEADERS), len(materials) + 1)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
