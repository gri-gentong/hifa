# Penjualan Bibit dan Bahan Baku Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Mengaktifkan penjualan bibit dan bahan baku lewat adapter generik yang sudah ada, termasuk mutasi keluar fisik material, HPP rata-rata final, jurnal multi-produk, UI, dan tes alur penuh.

**Architecture:** `BibitAdapter` dan `MaterialAdapter` di `sales/products.py` memakai `MaterialBalance` sebagai sumber stok dan membuat `MaterialMovement.Kind.SALE` saat `after_fulfill`; jurnal penjualan yang sudah ada tetap satu-satunya jurnal. Produk di-resolve otomatis dari master, visibilitas produk baru digate fitur `production-bibit`/`stock-material`, sedangkan riwayat tidak digate.

**Tech Stack:** Django, PostgreSQL/SQLite test DB, pytest-django, Django templates Hifa Ledger, Tailwind CSS yang sudah ada (tanpa kelas baru).

**Spec:** `docs/superpowers/specs/2026-12-28-penjualan-bibit-bahan-baku-design.md`

## Global Constraints

- Bahasa Indonesia untuk semua pesan error/UI.
- Jamur segar (`mushroom`) tetap ditolak dengan pesan belum tersedia; jangan aktifkan.
- Kuantitas: bibit wajib bilangan bulat; bahan baku satuan diskret (`pcs`, `pack`, `sak`, `paket`, `tabung`, `botol`) wajib bilangan bulat; satuan lain maksimal 4 desimal.
- Fitur: `baglog` butuh `sales`; `bibit` butuh `sales` + `production-bibit`; `material` butuh `sales` + `stock-material`. Gating hanya untuk pembuatan harga/pesanan baru dan pilihan produk baru, bukan riwayat/transisi pesanan lama.
- Mutasi `sale` tidak membuat jurnal; jurnal penjualan `post_sales_invoice` yang mengkredit `RAW_MATERIAL_INVENTORY`. `sale` diizinkan untuk material nonaktif.
- Biaya rata-rata nol sah (HPP nol, `final`). HPP diambil saat pemenuhan.
- Presisi uang 2 desimal Rupiah, kuantitas 4 desimal, `unit_cost` 8 desimal, `cost_total` 4 desimal.
- Tidak ada perubahan skema tabel dokumen penjualan; migrasi hanya pilihan `MaterialMovement.Kind`.
- Tidak menambah kelas CSS baru; jangan ubah `STATIC_VERSION` kecuali benar-benar perlu.
- Jangan commit `.env` atau berkas lokal; stage file secara eksplisit.

## Review Focus

- Stok fisik turun di bawah kuantitas reservasi karena konsumsi modul lain: pemenuhan harus gagal atomik tanpa meninggalkan tagihan, baris, jurnal, atau mutasi sebagian (tes di Task 6).
- Satu `Material` dipakai produk bibit dan bahan baku sekaligus dalam satu tagihan: saldo turun tepat total dua mutasi `sale` tanpa kunci/stok ganda (tes di Task 6).
- Master dinonaktifkan atau fitur sumber dimatikan setelah harga/pesanan ada: riwayat tetap tampil, harga/pesanan baru ditolak, transisi pesanan lama tetap berhasil termasuk pemenuhan material nonaktif (tes di Task 3, 5, 6).
- Tagihan bertanggal lampau: `recorded_at` mutasi `sale` dan `effective_at` `PriceSnapshot` mengikuti tanggal tagihan, bukan hari ini (tes di Task 2).
- Stok/biaya nol: HPP nol berstatus `final` sah, tetapi reservasi/pemenuhan tidak boleh melebihi `on_hand` (tes di Task 2).

---

### Task 1: Mutasi keluar `SALE` di inventori

**Files:**
- Modify: `inventory/models.py`
- Modify: `inventory/services.py`
- Create: `inventory/migrations/0008_alter_materialmovement_kind.py` (via `makemigrations`)
- Test: `inventory/tests/test_inventory_services.py`
- Test: `inventory/tests/test_inventory_views.py`

**Interfaces:**
- Produces: `MaterialMovement.Kind.SALE = "sale"` (label "Penjualan") yang masuk `MaterialMovement.OUTBOUND_KINDS`; `post_material_movement(kind="sale", ...)` mengurangi stok dengan biaya rata-rata, tidak membuat jurnal, dan merekam `PriceSnapshot.EventType.SALE`.

- [ ] **Step 1: Tulis tes gagal**

Di `inventory/tests/test_inventory_services.py`, tambah tes memakai helper material yang sudah ada di file itu:
- `test_sale_movement_reduces_stock_at_average_cost_without_journal`: buat stok 100 kg @ 10000 via `post_material_movement(kind=PURCHASE/OPENING)` (sesuaikan helper yang ada), lalu `post_material_movement(kind=MaterialMovement.Kind.SALE, quantity=Decimal("10"), note="Penjualan SINV-1", user=owner)`; assert `balance.on_hand == Decimal("90.0000")`, `balance.inventory_value == Decimal("900000.00000000")`, `movement.kind == "sale"`, `movement.unit_cost == Decimal("10000")`, `movement.finance_journal_id is None`, `JournalEntry` untuk movement tidak bertambah, dan `PriceSnapshot` dengan `event_type=PriceSnapshot.EventType.SALE`, `source_type="material_movement"`, `source_id=str(movement.pk)` ada.
- `test_sale_movement_allowed_for_inactive_material`: nonaktifkan material, `SALE` berhasil; `ADJUSTMENT_IN` tetap ditolak dengan pesan "Material nonaktif tidak dapat menerima mutasi masuk.".
- `test_sale_movement_rejects_insufficient_stock`: stok 5, `SALE` 6 raise `ValueError` "Stok tidak cukup", on_hand/movement tidak berubah.
- Di `inventory/tests/test_inventory_views.py`, tambah `test_movement_history_shows_sale_kind_label_and_filter`: setelah mutasi `sale`, halaman riwayat mutasi menampilkan "Penjualan" dan filter `kind=sale` hanya mengembalikan mutasi itu.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest inventory/tests/test_inventory_services.py -q -k sale_movement`
Expected: FAIL karena `SALE` belum ada/`sale` tidak dikenal.

- [ ] **Step 3: Implementasi**

- `inventory/models.py`: tambah `SALE = "sale", "Penjualan"` di `MaterialMovement.Kind`; tambah ke `OUTBOUND_KINDS = {CONSUMPTION, ADJUSTMENT_OUT, SALE}`.
- `inventory/services.py`: tambah `SALE` ke `valid_kinds`; ubah penjagaan material nonaktif menjadi `if not material.is_active and kind != MaterialMovement.Kind.ADJUSTMENT_OUT and kind != MaterialMovement.Kind.SALE:`; `_post_movement_journal` mengembalikan `None` untuk `SALE`; `_record_movement_snapshots` memetakan `MaterialMovement.Kind.SALE: PriceSnapshot.EventType.SALE`.
- Jalankan `.venv/bin/python manage.py makemigrations inventory --name alter_materialmovement_kind` dan pastikan hanya mengubah `choices` field `kind`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest inventory/tests/test_inventory_services.py inventory/tests/test_inventory_views.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add inventory/models.py inventory/services.py inventory/migrations/0008_alter_materialmovement_kind.py inventory/tests/test_inventory_services.py inventory/tests/test_inventory_views.py
git commit -m "feat: tambah mutasi keluar penjualan untuk material"
```

---

### Task 2: Adapter bibit dan bahan baku

**Files:**
- Modify: `sales/models.py` (helper `material_available`)
- Modify: `sales/products.py`
- Test: `sales/tests/test_products.py`

**Interfaces:**
- Consumes: `MaterialMovement.Kind.SALE`, `post_material_movement` (Task 1).
- Produces: `BibitAdapter` dan `MaterialAdapter` aktif (`is_supported = True`); `SUPPORTED_PRODUCT_TYPES = {BAGLOG, BIBIT, MATERIAL}`; `material_available(material) -> Decimal` di `sales/models.py` (rumus `on_hand - saldo reservasi aktif`).

- [ ] **Step 1: Tulis tes gagal**

Di `sales/tests/test_products.py`:
- Ganti `test_supported_product_types_only_baglog` menjadi assert `SUPPORTED_PRODUCT_TYPES == {SalesProduct.ProductType.BAGLOG, SalesProduct.ProductType.BIBIT, SalesProduct.ProductType.MATERIAL}`.
- Ubah `test_registry_baglog_and_unknown_product_types`: tambah `require_supported_adapter(_bibit_product(tenant))` mengembalikan `BibitAdapter` dan material mengembalikan `MaterialAdapter`.
- Ubah `test_contract_adapters_are_unsupported_and_reject_operations` agar hanya `mushroom` yang unsupported/ditolak "belum tersedia pada tahap ini"; bibit/material tidak lagi diuji di sini.
- Tambah `test_material_adapter_validate_quantity_by_unit`: bibit `Decimal("2")` -> `Decimal("2.0000")`; bibit `Decimal("2.5")` raise "Jumlah bibit harus bilangan bulat."; material satuan `kg` menerima `Decimal("2.5000")`, menolak `Decimal("2.50001")` dengan "Jumlah maksimal memiliki 4 angka desimal.", dan `Decimal("0")`/negatif raise "Jumlah harus lebih besar dari nol."; material satuan `pcs` (buat Material dengan unit `pcs`) menolak `Decimal("1.5")` dengan pesan memuat "harus bilangan bulat".
- Tambah `test_material_adapter_source_active_checks_masters`: bibit aktif bila `bibit_product.is_active`, `material.is_active`, `variety.is_active` semua True; material aktif mengikuti `material.is_active`.
- Tambah `test_material_adapter_stock_rows_reserved_not_double_deducted`: material dengan `on_hand=Decimal("100")` via mutasi opening/purchase; buat `SalesOrderLine` + `SalesReservation(material=..., quantity=10)` + movement `+10`; buat `SalesInvoiceLine(material=..., quantity=20)` langsung (tanpa mutasi keluar, mensimulasikan skenario lama); assert `adapter.stock_rows(tenant, product)[0].available == Decimal("90.0000")` dan `material_available(material) == Decimal("90.0000")` (sold tidak dikurangkan lagi karena `on_hand` sudah mencerminkan stok fisik).
- Tambah `test_material_adapter_reservation_creates_material_reservation`: `make_reservation` membuat `SalesReservation(material=material, allocation=None)` + movement `+quantity`; menolak kuantitas melebihi available dan material tenant lain.
- Tambah `test_material_adapter_cost_snapshot_final_and_zero_cost`: isi `MaterialBalance(on_hand=10, inventory_value=80000, average_unit_cost=8000)`; `cost_snapshot(stock_row, Decimal("2.5"))` -> `allocation=None`, `material=material`, `unit_cost=Decimal("8000.00000000")`, `cost_total=Decimal("20000.0000")`, `cost_status="final"`, `cost_finalized_at` terisi; lalu set `average_unit_cost=0`, assert `unit_cost == 0`, `cost_total == 0`, `cost_status == "final"` (bukan error).
- Tambah `test_material_adapter_after_fulfill_creates_sale_movement_backdated_and_snapshot`: buat invoice + dua `SalesInvoiceLine` material berkuantitas 2 dan 1.5 (invoice_date tanggal lampau, mis. `timezone.localdate() - timedelta(days=3)`), panggil `adapter.after_fulfill(tenant=tenant, product=product, invoice_lines=[line1, line2], user=owner)`; assert satu `MaterialMovement` `kind="sale"` `quantity_delta == Decimal("-3.5000")`, `finance_journal_id is None`, `timezone.localdate(movement.recorded_at) == invoice.invoice_date`, catatan memuat `invoice.invoice_number`, `on_hand` turun 3.5, ada `PriceSnapshot` `event_type="sale"`, dan jumlah `JournalEntry` tidak bertambah.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest sales/tests/test_products.py -q`
Expected: FAIL (adapter unsupported, helper belum ada).

- [ ] **Step 3: Implementasi**

- `sales/models.py`: ganti `_material_available(material)` menjadi `material_available(material)` publik dengan rumus `on_hand - saldo mutasi reservasi aktif` (hapus pengurangan `SalesInvoiceLine.quantity`); perbarui pemanggil di `SalesReservation.save()`.
- `sales/products.py`:
  - Buat helper internal material: `_material_for_product(product)` mengembalikan `product.bibit_product.material` untuk bibit atau `product.material` untuk material; `_discrete_unit_codes = {"pcs", "pack", "sak", "paket", "tabung", "botol"}`.
  - `BibitAdapter` dan `MaterialAdapter` `is_supported = True`, `supports_late_cost = False`; `product_type` tetap; akun jurnal tetap.
  - `validate_quantity`: `Decimal(quantity)`; `<= 0` -> "Jumlah harus lebih besar dari nol."; untuk bibit cek `value != value.to_integral_value()` -> "Jumlah bibit harus bilangan bulat."; untuk material cek kode satuan `material.unit.code`: bila diskret non-integral -> `f"Jumlah bahan baku bersatuan {material.unit.name} harus bilangan bulat."`; bila tidak diskret dan `value != value.quantize(COST_QUANTUM)` -> "Jumlah maksimal memiliki 4 angka desimal."; kembalikan `value.quantize(COST_QUANTUM)`.
  - `is_source_active`: bibit butuh `bibit_product_id`, `bibit_product.is_active`, `bibit_product.material.is_active`, `bibit_product.variety.is_active`; material butuh `material_id` dan `material.is_active`.
  - `stock_rows`: ambil `available = material_available(material)`; bila `> ZERO` kembalikan `[StockRow(source=material, available=available.quantize(COST_QUANTUM), lot_number="", process_date=None)]`, selain itu `[]`.
  - `make_reservation`: validasi argumen wajib, tenant order_line cocok, material sesuai produk, `quantity = validate_quantity(...)`, tolak bila `quantity > material_available(material)` dengan "Kuantitas reservasi melebihi stok tersedia."; dalam `transaction.atomic()` buat `SalesReservation(order_line=..., product=..., material=material, allocation=None, quantity=..., created_by=user)` dan `SalesReservationMovement(+quantity, note=...)`.
  - `cost_snapshot`: ambil `balance = MaterialBalance.objects.filter(material=material).first()`; `unit_cost = (balance.average_unit_cost if balance else ZERO)` (8 desimal dari field); `cost_total = (unit_cost * Decimal(quantity)).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)`; `cost_status="final"`, `cost_finalized_at=timezone.now()`; `{"allocation": None, "material": material, ...}`.
  - `after_fulfill`: hitung `total = sum((Decimal(line.quantity) for line in invoice_lines), ZERO)`; bila `<= 0` return None; ambil invoice dari `invoice_lines[0].invoice`; tentukan `recorded_at`: `timezone.now()` bila `invoice.invoice_date == timezone.localdate()`, selain itu `timezone.make_aware(datetime.combine(invoice.invoice_date, time(12, 0)))`; panggil `post_material_movement(tenant=tenant, material_id=material.pk, kind=MaterialMovement.Kind.SALE, quantity=total, note=f"Penjualan {invoice.invoice_number}", user=user, recorded_at=recorded_at)`.
  - `SUPPORTED_PRODUCT_TYPES` mencakup baglog, bibit, material; `MushroomAdapter` tetap `is_supported = False`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest sales/tests/test_products.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sales/models.py sales/products.py sales/tests/test_products.py
git commit -m "feat: aktifkan adapter penjualan bibit dan bahan baku"
```

---

### Task 3: Resolver produk dan gating fitur layanan

**Files:**
- Modify: `sales/services.py`
- Modify: `sales/tests/conftest.py` (tambah fitur `production-bibit` ke fixture `features` dan otomatis ke `plan`)
- Test: `sales/tests/test_customer_price_services.py`
- Test: `sales/tests/test_order_services.py`
- Test: `sales/tests/test_models.py` (jika assert kuantitas tersedia material lama perlu disesuaikan)

**Interfaces:**
- Consumes: adapter Task 2.
- Produces:
  - `resolve_bibit_product(tenant, bibit_product, *, user=None) -> SalesProduct`
  - `resolve_material_product(tenant, material, *, user=None) -> SalesProduct`
  - `enabled_sales_product_types(tenant) -> tuple[str, ...]`
  - `allowed_sales_products(tenant) -> QuerySet[SalesProduct]`
  - `price_product_choices(tenant) -> list[tuple[str, list[tuple[str, str]]]]`
  - `parse_sales_product_choice(value) -> tuple[str, int]`
  - `resolve_sales_product_choice(tenant, value, *, user=None) -> SalesProduct`
  - `sale_price_rows(..., product_type=None, product_id=None, variety_id=None, customer_id=None, on_date=None)`

- [ ] **Step 1: Tulis tes gagal**

- `sales/tests/conftest.py`: tambah `production-bibit` ("Produksi Bibit", sort_order 38) di fixture `features` sehingga masuk `plan`; pastikan tes lama tetap mengakses `features["..."]` tanpa perubahan lain kecuali yang disebut di bawah.
- `sales/tests/test_customer_price_services.py`:
  - Tambah `test_resolve_bibit_and_material_products_sync_master_and_isolate_tenant`: panggil resolver dua kali idempoten (satu `SalesProduct`), `name` bibit = `str(bibit_product)` dan material = nama material, `unit_label` = `material.unit.name`, `is_active` mengikuti master (nonaktifkan master -> sinkron `False`); master tenant lain raise `ValueError`.
  - Tambah `test_enabled_sales_product_types_and_allowed_products_gate_features`: dengan fitur lengkap -> `("baglog", "bibit", "material")`; hapus `production-bibit` dari plan -> tanpa `"bibit"` dan `allowed_sales_products` tidak memuat produk bibit tetapi tetap memuat material; nonaktifkan master -> produk tidak muncul; `mushroom` tidak pernah muncul.
  - Tambah `test_price_product_choices_and_resolve_choice`: pilihan berisi optgroup "Baglog", "Bibit", "Bahan baku" dengan value `f"{product_type}:{master.pk}"`; `parse_sales_product_choice("bibit:3") == ("bibit", 3)`; format salah raise `ValueError`; `resolve_sales_product_choice` membuat/mengembalikan `SalesProduct`; master nonaktif/tenant lain/fitur mati raise `ValueError`.
  - Tambah `test_save_sale_price_bibit_material_and_feature_gate`: dengan fitur lengkap `save_sale_price` untuk produk bibit & material berhasil; hapus fitur `production-bibit` -> raise `ValueError` memuat "Fitur penjualan bibit belum aktif untuk tenant ini."; hapus `stock-material` -> "Fitur penjualan bahan baku belum aktif untuk tenant ini."; `mushroom` tetap "belum tersedia".
  - Ubah tes lama yang mengharapkan bibit/material ditolak "belum tersedia" (sekitar `test_save_sale_price_validates_scope_active_state_support_and_duplicate`) memakai produk `mushroom` untuk kasus belum tersedia.
  - Tambah `test_sale_price_rows_filter_product_id_and_type_keeps_history_after_feature_disabled`: buat harga bibit+material+baglog; filter `product_id`/`product_type`; setelah `production-bibit` dihapus, `sale_price_rows(tenant)` tetap memuat harga bibit.
- `sales/tests/test_order_services.py`:
  - Tambah `test_create_sales_order_bibit_and_material_quantity_rules_and_feature_gate`: buat produk bibit/material via resolver + harga; buat pesanan dengan kuantitas bibit `3` dan material `2.5` kg berhasil; bibit `2.5` raise; material `pcs` `1.5` raise; tanpa fitur sumber raise pesan fitur; pesanan lama tetap bisa `confirm_sales_order` setelah fitur sumber dihapus.
  - Ubah kasus lama yang mengharapkan bibit ditolak "belum tersedia" (sekitar baris 383) menjadi `mushroom`.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest sales/tests/test_customer_price_services.py sales/tests/test_order_services.py -q -k "bibit or material or resolve or choice"`
Expected: FAIL karena fungsi belum ada.

- [ ] **Step 3: Implementasi di `sales/services.py`**

- `enabled_sales_product_types(tenant)`: jika `not feature_enabled(tenant, "sales")` kembalikan `()`; mulai dari `["baglog"]`; tambah `"bibit"` bila `feature_enabled(tenant, "production-bibit")`; tambah `"material"` bila `feature_enabled(tenant, "stock-material")`; kembalikan tuple urut itu. Import `feature_enabled` dari `tenancy.services`.
- `allowed_sales_products(tenant)`: queryset `SalesProduct` tenant dengan `product_type__in=enabled_sales_product_types(tenant)`, `is_active=True`, select_related `variety`, `bibit_product__variety`, `bibit_product__material__unit`, `material__unit`, dan kondisi `Q(variety__is_active=True)` untuk baglog, `Q(bibit_product__is_active=True, bibit_product__variety__is_active=True, bibit_product__material__is_active=True)` untuk bibit, `Q(material__is_active=True)` untuk material; urut `product_type`, `name`, `id`.
- `resolve_bibit_product` / `resolve_material_product`: pola sama dengan `resolve_baglog_product` (transaksi, lock tenant, validasi tenant master, get_or_create, sinkron `name`/`unit_label`/`is_active`). `name` bibit = `str(bibit_product)`, material = `material.name`; `unit_label = master.material.unit.name` / `material.unit.name`; `is_active` bibit = `bibit_product.is_active and bibit_product.material.is_active and bibit_product.variety.is_active`, material = `material.is_active`.
- `price_product_choices(tenant)`: bangun optgroup hanya untuk tipe di `enabled_sales_product_types`; master aktif tenant: `Variety` aktif, `BibitProduct` aktif dengan material/variety aktif, `Material` aktif; value `f"baglog:{pk}"`/`f"bibit:{pk}"`/`f"material:{pk}"`; label baglog = nama varietas, bibit = `str(bibit_product)`, material = `f"{material.name} ({material.unit.name})"`; urut nama.
- `parse_sales_product_choice(value)`: split `":"` tepat dua bagian, tipe harus `baglog`/`bibit`/`material`, pk digit positif; raise `ValueError("Produk yang dipilih tidak valid.")` untuk format salah.
- `resolve_sales_product_choice(tenant, value, *, user=None)`: parse; cek tipe ada di `enabled_sales_product_types(tenant)` dengan pesan fitur sesuai tipe; ambil master tenant & aktif (pesan "Sumber produk penjualan tidak aktif." bila nonaktif), lalu panggil resolver; kembalikan `SalesProduct`.
- `save_sale_price`: sebelum `require_supported_adapter`, cek `product.product_type in enabled_sales_product_types(tenant)`; bila tidak, raise pesan fitur (`"Fitur penjualan bibit belum aktif untuk tenant ini."` / `"Fitur penjualan bahan baku belum aktif untuk tenant ini."`).
- `create_sales_order`: di loop validasi baris, lakukan cek fitur yang sama untuk `product.product_type` sebelum validasi adapter.
- `sale_price_rows`: tambah parameter `product_id=None`; filter `product_id=_as_pk(...)` bila diisi; `product_type` tetap filter bila diisi.
- Pastikan `confirm_sales_order`/`fulfill`/`cancel` tidak memanggil cek fitur atau status aktif master.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest sales/tests/test_customer_price_services.py sales/tests/test_order_services.py sales/tests/test_models.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sales/services.py sales/tests/conftest.py sales/tests/test_customer_price_services.py sales/tests/test_order_services.py sales/tests/test_models.py
git commit -m "feat: tambah resolver produk dan gating fitur penjualan"
```

---

### Task 4: UI harga jual multi-produk

**Files:**
- Modify: `sales/forms.py` (`SalePriceForm`)
- Modify: `sales/views.py` (`sales_price_list`, `sales_price_create`)
- Modify: `sales/templates/sales/price_form.html`
- Modify: `sales/templates/sales/prices.html`
- Test: `sales/tests/test_forms.py`
- Test: `sales/tests/test_views.py`

**Interfaces:**
- Consumes: `price_product_choices`, `parse_sales_product_choice`, `resolve_sales_product_choice`, `sale_price_rows(product_type=, product_id=)` (Task 3).
- Produces: field form `SalePriceForm.product` (ChoiceField, value `"<tipe>:<pk>"`, `cleaned_data["product"]` string); GET `/penjualan/harga/` menerima `product_type`, `product`, `customer`.

- [ ] **Step 1: Tulis tes gagal dan sesuaikan tes lama**

- `sales/tests/test_forms.py`: ganti tes `SalePriceForm` memakai field `product` dengan value `f"baglog:{variety.pk}"`; assert `form.cleaned_data["product"] == f"baglog:{variety.pk}"`; pilihan hanya memuat master aktif tenant dari tipe yang fiturnya aktif (bibit masuk saat `production-bibit` aktif; master nonaktif/tenant lain tidak masuk); duplikat cakupan+tanggal tetap error di `effective_from`; format pilihan salah error di `product`.
- `sales/tests/test_views.py`: perbarui `test_price_list_filter_and_price_create`:
  - POST `sales-price-create` mengirim `{"product": f"baglog:{variety_b.pk}", "price_per_unit": "12500", "effective_from": ...}` dan menghasilkan 302 + `SalesPrice`.
  - GET daftar memakai `{"product_type": "baglog", ...}` dan `{"product": product_a.pk}`; context `rows` terfilter; HTML memuat judul/kolom jenis produk (mis. "Jenis").
  - Tambah `test_price_create_bibit_material_ui_and_history_after_feature_removed`: dengan fitur lengkap POST harga bibit (`product=f"bibit:{bibit.pk}"`) dan material (`product=f"material:{material.pk}"`) berhasil; hapus `production-bibit` -> form create tidak memuat opsi bibit, POST bibit ditolak; GET daftar tanpa filter masih menampilkan baris harga bibit (riwayat tidak digate).

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest sales/tests/test_forms.py sales/tests/test_views.py -q -k "price"`
Expected: FAIL (field `variety` masih dipakai).

- [ ] **Step 3: Implementasi**

- `sales/forms.py`: `SalePriceForm` ganti `variety` menjadi `product = forms.ChoiceField(label="Produk", choices=[], error_messages={"invalid_choice": "Produk tidak tersedia untuk tenant ini."})`; `field_spans` sesuaikan (`product`, `customer`, `price_per_unit`, `effective_from`). Di `__init__`, isi `self.fields["product"].choices = [("", "Pilih produk"), *price_product_choices(tenant)]` (jika tenant ada). Di `clean`, parse `product` via `parse_sales_product_choice`; bila gagal `add_error("product", ...)`; untuk cek duplikat cari `SalesProduct` tenant yang cocok dengan master (baglog: `variety_id=pk`; bibit: `bibit_product_id=pk`; material: `material_id=pk`), cek `SalesPrice` duplikat seperti sebelumnya.
- `sales/views.py`:
  - `sales_price_list`: baca `product_type` (validasi ada di `sales_product_types`/pilihan `baglog`/`bibit`/`material`, else `""`), `product` pk (validasi produk tenant), `customer`; panggil `sale_price_rows(tenant, product_type=product_type or None, product_id=..., customer_id=...)`; context tambah `product_types` pilihan `[("", "Semua jenis produk"), ("baglog","Baglog"), ("bibit","Bibit"), ("material","Bahan baku")]`, `products = SalesProduct.objects.filter(tenant=tenant).order_by("product_type","name","id")`, `product_filter`, `product_type_filter`; hapus context `varieties`/`variety_filter`.
  - `sales_price_create`: setelah `form.is_valid()`, `product = resolve_sales_product_choice(tenant, data["product"], user=request.user)` lalu `save_sale_price(tenant=tenant, user=request.user, product_id=product.pk, ...)`; pesan sukses memakai `product.name`.
- Template `price_form.html`: ganti eyebrow/deskripsi "Penjualan baglog" menjadi "Penjualan produk", judul panel "Harga jual produk baru", deskripsi menyebut baglog, bibit, dan bahan baku.
- Template `prices.html`: judul/deskripsi generik; filter select `product_type`, select `product`, select `customer`, tombol Reset bila ada filter; tabel kolom "Jenis", "Produk" (nama + varian/master + `per {{ row.unit_label }}`), "Cakupan pelanggan", "Harga per satuan", "Status"; baris memakai `row.product.get_product_type_display` dan `row.product_name` (variety opsional); empty state menyebut produk yang diizinkan.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest sales/tests/test_forms.py sales/tests/test_views.py -q -k "price"`
Expected: PASS, lalu jalankan seluruh `sales/tests/test_views.py` setelah menyesuaikan tes lain yang mengirim field `variety` (mis. `test_write_actions_forbidden_for_operator_and_viewer`).

- [ ] **Step 5: Commit**

```bash
git add sales/forms.py sales/views.py sales/templates/sales/price_form.html sales/templates/sales/prices.html sales/tests/test_forms.py sales/tests/test_views.py
git commit -m "feat: perbarui UI harga jual untuk bibit dan bahan baku"
```

---

### Task 5: UI pesanan, ringkasan, dan detail reservasi

**Files:**
- Modify: `sales/forms.py` (`_product_label`, `SalesOrderLineForm`)
- Modify: `sales/views.py` (`_dashboard_stock_rows`, `sales_dashboard`, `_reservation_rows`)
- Modify: `sales/templates/sales/dashboard.html`
- Modify: `sales/templates/sales/order_form.html`
- Modify: `sales/templates/sales/order_detail.html`
- Test: `sales/tests/test_forms.py`
- Test: `sales/tests/test_views.py`

**Interfaces:**
- Consumes: `allowed_sales_products(tenant)` (Task 3), adapter `validate_quantity` (Task 2).
- Produces: `SalesOrderLineForm` queryset produk aktif lintas tipe yang fiturnya aktif; `_dashboard_stock_rows` memuat baris baglog (kunci lama + `product_type_label`, `product_name`, `source_label`, `unit_label`) dan baris material-based (`product_type_label`, `product_name`, `source_label`, `unit_label`, `available`); `_reservation_rows` untuk material memuat `source_label` nama material, `unit_label`, `is_material`.

- [ ] **Step 1: Tulis tes gagal dan sesuaikan tes lama**

- `sales/tests/test_forms.py`: perbarui `test_sales_order_line_form_limits_active_baglog_products_of_tenant` menjadi lintas tipe: dengan fitur lengkap, produk baglog aktif, bibit aktif, material aktif masuk; produk nonaktif/master nonaktif/tenant lain/`mushroom`/tipe fitur mati tidak masuk; label memuat jenis produk (`"Baglog · ..."`, `"Bibit · ..."`, `"Bahan baku · ..."`). Tambah tes `SalesOrderLineForm` menerima kuantitas material `2.5` kg dan menolak `1.5` pcs/bibit `2.5` dengan pesan adapter.
- `sales/tests/test_views.py`:
  - Tambah `test_order_create_fulfill_bibit_material_via_ui`: siapkan stok material (via `post_material_movement`), master bibit+material, produk via resolver, harga; POST pesanan dengan `lines-0-product=<product_bibit.pk>` qty 3 dan `lines-1-product=<product_material.pk>` qty 2.5; konfirmasi; POST pemenuhan; assert 302, invoice terbentuk, `MaterialMovement.Kind.SALE` ada, detail pesanan menampilkan nama material & satuan pada reservasi.
  - Perbarui tes dashboard yang ada untuk struktur tabel baru; tambah `test_dashboard_stock_table_lists_baglog_bibit_material`: setelah stok baglog, bibit, dan material tersedia, halaman dashboard memuat ketiga nama produk dan kolom "Jenis"/"Sumber"/"Tersedia"/"Satuan".
  - Tambah `test_order_detail_material_reservation_shows_material_and_unit`: order material approved menampilkan nama material, unit, dan tanggal proses "—".

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest sales/tests/test_forms.py sales/tests/test_views.py -q -k "order or dashboard or reservation"`
Expected: FAIL.

- [ ] **Step 3: Implementasi**

- `sales/forms.py`: `_product_label(product)` kembalikan `f"{product.get_product_type_display()} · {base}"` dengan base: baglog `variety.name` + `product.name` bila beda, bibit `product.name`, material `product.name`; `SalesOrderLineForm.__init__` memakai `allowed_sales_products(tenant)` untuk queryset, `empty_label="Pilih produk"`; docstring/komentar tidak lagi "baglog".
- `sales/views.py`:
  - `_dashboard_stock_rows`: impor `stock_rows` dan `allowed_sales_products` dari `.services`; gabungkan baris baglog lama (tambah `product_type_label="Baglog"`, `product_name=variety.name`, `source_label=lot_number`, `unit_label="baglog"`) dan baris material-based untuk setiap produk di `allowed_sales_products(tenant)` bertipe bibit/material dengan `rows = stock_rows(...)` -> tambah entri `{"product_type_label": product.get_product_type_display(), "product_name": product.name, "source_label": row.source.name, "unit_label": product.unit_label, "available": row.available, "product": product, "source": row.source}`.
  - `sales_dashboard`: tetap kirim `stock_rows`; teks template saja yang berubah.
  - `_reservation_rows`: untuk material `source_label = reservation.material.name`, `lot_number = reservation.material.name`, `unit_label = reservation.product.unit_label`, `is_material=True`; untuk baglog `unit_label = reservation.product.unit_label`, `is_material=False`; sertakan `unit_label` dan `is_material` di setiap row.
- Templates:
  - `dashboard.html`: eyebrow "Penjualan produk", deskripsi generik; panel stok "Stok produk tersedia", tabel kolom Jenis, Produk, Sumber, Tersedia, Satuan (atau kolom ringkas setara yang memuat semua data); tetap tampilkan detail lot/tanggal untuk baglog melalui subteks/kolom "Sumber" (`Lot ... · tanggal`); kartu metrik tetap; empty state generik.
  - `order_form.html`: eyebrow "Penjualan produk · Pesanan", deskripsi "baris produk", teks bantuan kuantitas: "Baglog dan bibit diisi bilangan bulat. Bahan baku mengikuti satuan: kg/liter/meter maksimal 4 desimal; pcs/pack/sak/paket/tabung/botol bilangan bulat."
  - `order_detail.html`: eyebrow/deskripsi generik, progres "unit" alih-alih "baglog", deskripsi reservasi "Reservasi sumber stok aktif...", kolom reservasi memakai `row.source_label` dan `unit_label` (`per {{ row.unit_label }}`), tanggal proses `—` untuk material.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest sales/tests/test_forms.py sales/tests/test_views.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sales/forms.py sales/views.py sales/templates/sales/dashboard.html sales/templates/sales/order_form.html sales/templates/sales/order_detail.html sales/tests/test_forms.py sales/tests/test_views.py
git commit -m "feat: tampilkan penjualan bibit dan bahan baku di UI operasional"
```

---

### Task 6: Tes alur penuh, laporan, dan dokumentasi

**Files:**
- Create: `sales/tests/test_bibit_material_flow.py`
- Modify: `reporting/tests/test_sales_report.py`
- Modify: `docs/STATUS.md`

**Interfaces:**
- Consumes: semua layanan/adapter Task 1–5.

- [ ] **Step 1: Tulis tes alur penuh**

Di `sales/tests/test_bibit_material_flow.py` (gunakan fixture `tenant`, `owner`, `features`, `client`; siapkan `ensure_default_units`, `initialize_tenant`, dan mutasi stok awal via `post_material_movement(kind=OPENING/PURCHASE, unit_cost=...)`):
1. `test_bibit_and_material_fulfillment_posts_single_sales_journal_and_movements`: stok bibit 20 botol @ 5000 (material milik `BibitProduct` hasil `ensure_bibit_products`/signal varietas) dan bahan baku 100 kg @ 8000; produk bibit via `resolve_bibit_product` (harga 12000) dan material via `resolve_material_product` (harga 10000); pesanan 3 bibit + 2,5 kg material; konfirmasi (dua reservasi material); pemenuhan hari ini. Assert: dua `SalesInvoiceLine` dengan `cost_status="final"`, `unit_cost` 8 desimal, `cost_total` 15000 dan 20000; dua `MaterialMovement` `sale` `-3.0000` dan `-2.5000` tanpa `finance_journal`; saldo bibit 17 botol, material 97,5 kg; dua `PriceSnapshot` `sale`; tepat satu `JournalEntry` penjualan dengan baris debit `AR` 61000, kredit `SALES_REVENUE_BIBIT` 36000, kredit `SALES_REVENUE_MATERIAL` 25000, debit `COGS_BIBIT` 15000, debit `COGS_MATERIAL` 20000, kredit `RAW_MATERIAL_INVENTORY` 35000; `build_sales_report(tenant, today.replace(day=1))` memuat `by_product_type` bibit dan material dengan revenue/cost/margin sesuai.
2. `test_same_material_backing_bibit_and_material_products_creates_two_sale_movements`: material `botol` stok 50 @ 1000 dipakai sebagai material `BibitProduct` (arahkan `BibitProduct.material` ke material bersama itu, belum tertaut bibit lain) dan juga `Material`; dua produk dibuat/di-resolve; satu pesanan berisi bibit qty 2 dan bahan baku qty 5; pemenuhan membuat dua mutasi `sale` (-2 dan -5), `on_hand` akhir 43, dua baris invoice bernilai HPP sesuai, tidak ada reservasi ganda yang membuat stok tersedia negatif (konfirmasi kedua baris berhasil).
3. `test_fulfillment_rolls_back_when_physical_stock_insufficient`: material kg stok 10 @ 8000; pesanan 5 kg dikonfirmasi (reservasi 5); lalu konsumsi 8 via `post_material_movement(kind=CONSUMPTION, quantity=8)` sehingga on_hand 2; `fulfill_sales_order` raise `ValueError` memuat "Stok tidak cukup"; assert tidak ada `SalesInvoice` baru, tidak ada `SalesInvoiceLine`, tidak ada `JournalEntry` penjualan, tidak ada mutasi `sale`, status order tetap `approved`, saldo reservasi tetap 5, `on_hand` tetap 2.
4. `test_master_deactivation_and_feature_disable_preserve_history_and_transitions`: buat harga bibit/material; hapus `production-bibit` dan nonaktifkan material; `sale_price_rows(tenant)` tetap memuat keduanya; POST/view tambah harga bibit/material baru ditolak/opsi hilang; pesanan material yang sudah `approved` tetap bisa dipenuhi sampai tagihan dan mutasi `sale`.
5. `test_inventory_movement_history_has_no_duplicate_journal_for_sale` (bisa digabung tes 1): pastikan jumlah `JournalEntry` dengan `source_type="material_movement"` untuk mutasi sale adalah 0.

- [ ] **Step 2: Jalankan tes alur penuh**

Run: `.venv/bin/pytest sales/tests/test_bibit_material_flow.py -q`
Expected: PASS bila Task 1–5 lengkap. Kegagalan menunjukkan celah integrasi; perbaiki celahnya dulu sebelum lanjut ke dokumentasi.

- [ ] **Step 3: Perbaiki celah & perbarui laporan/dokumentasi**

- Perbaiki celah implementasi yang ditemukan tes alur penuh (tanpa mengubah desain).
- `reporting/tests/test_sales_report.py`: tambah `test_sales_report_includes_bibit_and_material_product_types` (bisa memakai helper lokal atau hasil alur) memastikan `by_product_type`/`by_product` memuat kedua tipe dan halaman `/laporan/penjualan/` menampilkan label bibit/bahan baku.
- `docs/STATUS.md`: tambah bagian ringkasan "Penjualan Bibit dan Bahan Baku (tahap 2)" yang menyebut adapter, mutasi `sale`, gating fitur, presisi kuantitas, dan tes; perbarui daftar "Tahap berikutnya" sehingga bibit/bahan baku ditandai selesai, jamur segar menunggu desain stok/HPP panen, lalu platform admin lanjutan/reporting/hr/iot/api.

- [ ] **Step 4: Verifikasi final**

Run: `.venv/bin/pytest -q`
Expected: seluruh suite PASS.
Run: `.venv/bin/ruff check . && .venv/bin/python manage.py check && .venv/bin/python manage.py makemigrations --check --dry-run`
Expected: bersih, tidak ada perubahan migrasi tersisa.
Run (jika ada perubahan template/JS): `npm run test:theme && npm run test:js`; tidak perlu rebuild CSS bila tidak ada kelas baru.

- [ ] **Step 5: Commit**

```bash
git add sales/tests/test_bibit_material_flow.py reporting/tests/test_sales_report.py docs/STATUS.md
git commit -m "test: tambah alur penjualan bibit dan bahan baku serta dokumentasi"
```
