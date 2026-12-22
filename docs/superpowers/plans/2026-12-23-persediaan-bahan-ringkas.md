# Persediaan Bahan Ringkas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menyederhanakan halaman Persediaan Bahan menjadi tiga kartu ringkasan bibit F0/F1/F2 yang memuat semua jenis jamur aktif, serta tabel material 4 kolom dengan modal detail lengkap.

**Architecture:** `_bibit_summary(tenant)` di `inventory/views.py` mengubah data datar menjadi tiga kelompok filial berisi item per jenis jamur aktif. Template `inventory/materials.html` merender tiga kartu, tabel 4 kolom, dan memanggil partial modal detail per material. Tidak ada perubahan model atau migrasi.

**Tech Stack:** Django templates, Django test client, pytest, Tailwind CSS v4 CLI, Node test runner yang sudah ada.

**Spec:** `docs/superpowers/specs/2026-12-23-persediaan-bahan-ringkas-design.md`

## Global Constraints

- Filial hanya F0, F1, F2; jangan menambah F3.
- Sumber daftar jenis jamur adalah `Variety` aktif milik tenant, urut default model (`name`, `id`).
- Bila `BibitProduct` aktif untuk kombinasi jenis jamur/filial tidak ada, item tetap tampil dengan stok `Decimal("0")` dan satuan `Botol`.
- Tenant tanpa jenis jamur aktif tetap menghasilkan `bibit_summary == []` dan bagian kartu disembunyikan.
- Tabel material tepat 4 kolom berurutan: `Material`, `Stok`, `Kondisi`, `Aksi`.
- Semua detail lama tetap tersedia di modal: Varietas, Jenis Bibit, Kategori, Penggunaan, Fase produksi, Stok tersedia, Stok minimum, Harga per unit.
- Filter, pencarian, pagination, ekspor, dan aksi lama tidak berubah perilakunya.
- Tidak ada perubahan model, layanan bisnis inti, atau migrasi database.
- Setelah mengubah template/CSS, jalankan `npm run build:css` dan naikkan `STATIC_VERSION` di `config/settings.py`.
- Jangan pernah men-stage `template-impor-bahan.xlsx`.

## Review Focus

- Jenis jamur aktif tetapi produk filialnya hilang/nonaktif → kartu tetap menampilkan jenis jamur dengan stok 0 Botol (tes di Task 1).
- Jenis jamur nonaktif atau tenant belum punya jenis jamur → tidak muncul di kartu; tenant kosong tetap menampilkan peringatan tanpa kartu (tes di Task 1).
- Lebih dari satu material dalam satu halaman → setiap tombol Detail memiliki modal dengan id unik dan isi yang sesuai (tes di Task 2).
- Tabel kosong setelah kolom dikurangi → baris empty state memakai `colspan="4"` (tes di Task 2).
- Pengguna non-manajer → tetap bisa melihat Detail dan Riwayat harga, tetapi tautan Edit/Koreksi harga tetap tersembunyi (tes di Task 2).

---

### Task 1: Tiga Kartu Ringkasan Bibit F0/F1/F2

**Files:**
- Modify: `inventory/views.py` (`_bibit_summary`)
- Modify: `inventory/templates/inventory/materials.html` (bagian `Ringkasan bibit per jenis jamur`)
- Test: `inventory/tests/test_material_bibit_view.py`
- Modify: `config/settings.py` (`STATIC_VERSION`)
- Build: `static/css/app.css`

**Interfaces:**
- Consumes: `Variety`, `BibitProduct`, `Material.current_stock` yang sudah ada.
- Produces: `_bibit_summary(tenant) -> list[dict]`, tiga elemen dengan bentuk:
  `{"filial": "F0"|"F1"|"F2", "items": [{"variety": Variety, "material": Material|None, "stock": Decimal, "unit_name": str}]}`.

- [ ] **Step 1: Perbarui tes ringkasan yang ada dan tambahkan tes multi-jenis jamur**

Di `inventory/tests/test_material_bibit_view.py`, impor `BibitProduct`. Ubah bagian setelah `variety = Variety.objects.create(...)` agar memeriksa bentuk kelompok baru:

```python
summary = response.context["bibit_summary"]
assert [card["filial"] for card in summary] == ["F0", "F1", "F2"]
assert [[item["variety"].name for item in card["items"]] for card in summary] == [
    ["Tiram Putih"], ["Tiram Putih"], ["Tiram Putih"]
]
assert all(
    item["stock"] == Decimal("0")
    and item["unit_name"] == "Botol"
    for card in summary
    for item in card["items"]
)
```

Ubah pemeriksaan setelah saldo F2 dibuat menjadi:

```python
f2_card = next(card for card in response.context["bibit_summary"] if card["filial"] == "F2")
assert [item["stock"] for item in f2_card["items"]] == [Decimal("4")]
```

Tambahkan tes baru:

```python
def test_kartu_bibit_memuat_semua_jenis_jamur_aktif_dan_fallback_produk_hilang(
    client, tenant, owner
):
    client.force_login(owner)
    kedua = Variety.objects.create(tenant=tenant, name="Jamur Kuping", code="jamur-kuping")
    Variety.objects.create(tenant=tenant, name="Tiram Putih", code="tiram-putih")
    Variety.objects.create(
        tenant=tenant, name="Tidak Aktif", code="tidak-aktif", is_active=False
    )
    product = BibitProduct.objects.get(tenant=tenant, variety=kedua, filial="F1")
    post_material_movement(
        tenant=tenant,
        material_id=product.material_id,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("2"),
        unit_cost=Decimal("1000"),
        note="Saldo awal",
        user=owner,
    )
    BibitProduct.objects.filter(tenant=tenant, variety=kedua, filial="F0").delete()

    response = client.get(reverse("material-list"))
    html = response.content.decode()
    summary = response.context["bibit_summary"]

    assert [card["filial"] for card in summary] == ["F0", "F1", "F2"]
    assert html.count('data-bibit-filial="') == 3
    assert "Tidak Aktif" not in html
    for card in summary:
        assert [item["variety"].name for item in card["items"]] == [
            "Jamur Kuping",
            "Tiram Putih",
        ]
    f0_card = next(card for card in summary if card["filial"] == "F0")
    assert f0_card["items"][0]["material"] is None
    assert f0_card["items"][0]["stock"] == Decimal("0")
    assert f0_card["items"][0]["unit_name"] == "Botol"
    f1_card = next(card for card in summary if card["filial"] == "F1")
    assert [item["stock"] for item in f1_card["items"]] == [
        Decimal("2"),
        Decimal("0"),
    ]
```

- [ ] **Step 2: Jalankan tes untuk memastikan gagal**

Run: `.venv/bin/pytest -q inventory/tests/test_material_bibit_view.py`

Expected: FAIL karena `bibit_summary` masih berupa daftar datar per produk (`card["items"]` tidak ada).

- [ ] **Step 3: Implementasikan `_bibit_summary` dan markup tiga kartu**

Di `inventory/views.py`, ganti isi `_bibit_summary(tenant)` menjadi:

```python
def _bibit_summary(tenant):
    from production.models import BibitProduct, Variety

    varieties = list(
        Variety.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")
    )
    if not varieties:
        return []
    products = {
        (product.variety_id, product.filial): product
        for product in BibitProduct.objects.filter(
            tenant=tenant,
            is_active=True,
            variety__tenant=tenant,
            variety__is_active=True,
        ).select_related("material__unit", "material__balance")
    }
    cards = []
    for filial in ("F0", "F1", "F2"):
        items = []
        for variety in varieties:
            product = products.get((variety.pk, filial))
            material = product.material if product else None
            items.append(
                {
                    "variety": variety,
                    "material": material,
                    "stock": material.current_stock if material else Decimal("0"),
                    "unit_name": material.unit.name if material else "Botol",
                }
            )
        cards.append({"filial": filial, "items": items})
    return cards
```

Di `inventory/templates/inventory/materials.html`, ganti blok kartu di dalam `<div class="grid ...">` menjadi:

```html
<div class="grid gap-3 md:grid-cols-3">
  {% for card in bibit_summary %}
    <article class="rounded-2xl border border-line bg-surface-raised p-4" data-bibit-filial="{{ card.filial }}">
      <div class="flex items-center justify-between gap-2">
        <h3 class="text-sm font-semibold">{{ card.filial }}</h3>
      </div>
      <ul class="mt-3 space-y-2">
        {% for item in card.items %}
          <li class="flex items-baseline justify-between gap-3">
            <span class="min-w-0 truncate text-sm">{{ item.variety.name }}</span>
            <span class="whitespace-nowrap text-sm font-semibold">{{ item.stock|angka_ringkas }} <span class="text-xs font-medium text-fg-subtle">{{ item.unit_name }}</span></span>
          </li>
        {% endfor %}
      </ul>
    </article>
  {% endfor %}
</div>
```

Biarkan `{% if bibit_summary %}` dan teks judul/deskripsi section tetap.

- [ ] **Step 4: Jalankan tes task dan build CSS**

Run: `.venv/bin/pytest -q inventory/tests/test_material_bibit_view.py`

Expected: PASS.

Lalu ubah `STATIC_VERSION` di `config/settings.py` dari `0.1.17` menjadi `0.1.18`, jalankan `npm run build:css`, dan pastikan `git diff -- static/css/app.css` berisi perubahan kelas yang diperlukan.

- [ ] **Step 5: Commit**

```bash
git add inventory/views.py inventory/templates/inventory/materials.html inventory/tests/test_material_bibit_view.py config/settings.py static/css/app.css
git commit -m "feat: kelompokkan ringkasan bibit persediaan per filial"
```

---

### Task 2: Tabel Material 4 Kolom dan Modal Detail Lengkap

**Files:**
- Create: `inventory/templates/inventory/partials/material_detail_modal.html`
- Modify: `inventory/templates/inventory/materials.html` (section `Daftar material`)
- Test: `inventory/tests/test_inventory_views.py`
- Modify: `config/settings.py` (`STATIC_VERSION`)
- Build: `static/css/app.css`

**Interfaces:**
- Consumes: `item` material dari context `materials` yang sudah dianotasi `bibit_variety` dan `bibit_filial` di `material_list`, serta filter template `angka_ringkas` dan `rupiah`.
- Produces: dialog `id="material-detail-{{ item.id }}"` dan tombol `data-modal-open="material-detail-{{ item.id }}"`.

- [ ] **Step 1: Tulis tes tabel ringkas, modal detail, colspan kosong, dan hak akses**

Tambahkan di `inventory/tests/test_inventory_views.py`:

```python
def test_tabel_material_ringkas_dan_modal_detail_memuat_semua_informasi(
    client, tenant, owner
):
    client.force_login(owner)
    material = _material(
        tenant,
        name="Serbuk Kayu",
        usage=Material.Usage.BAGLOG,
        production_phase=Material.ProductionPhase.MIXING,
    )
    other = _material(tenant, name="Air")

    response = client.get(reverse("material-list"))
    html = response.content.decode()
    section = html.split("Daftar material", 1)[1].split("Riwayat mutasi stok", 1)[0]
    thead = section.split("<thead>", 1)[1].split("</thead>", 1)[0]

    assert re.findall(r"<th>(.*?)</th>", thead) == [
        "Material",
        "Stok",
        "Kondisi",
        "Aksi",
    ]
    assert f'data-modal-open="material-detail-{material.pk}"' in section
    assert f'id="material-detail-{material.pk}"' in section
    assert f'id="material-detail-{other.pk}"' in section

    dialog = section.split(
        f'<dialog id="material-detail-{material.pk}"', 1
    )[1].split("</dialog>", 1)[0]
    other_dialog = section.split(
        f'<dialog id="material-detail-{other.pk}"', 1
    )[1].split("</dialog>", 1)[0]
    assert "Serbuk Kayu" in dialog
    assert "Serbuk Kayu" not in other_dialog
    assert "Air" in other_dialog
    for label in (
        "Varietas",
        "Jenis Bibit",
        "Kategori",
        "Penggunaan",
        "Fase produksi",
        "Stok tersedia",
        "Stok minimum",
        "Harga per unit",
    ):
        assert label in dialog
    for value in ("Serbuk Kayu", "Bahan baku", "Baglog", "Mixing", "kg", "5.000"):
        assert value in dialog
    assert "Riwayat harga" in section
    assert "Edit" in section
    assert "Koreksi harga" in section


def test_tabel_material_kosong_memakai_colspan_ringkas(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("material-list"))
    assert response.status_code == 200
    assert 'colspan="4"' in response.content.decode()


def test_operator_melihat_detail_tanpa_aksi_kelola_material(
    client, tenant, owner, make_member
):
    operator = make_member("operator-detail@hifa", Membership.Role.OPERATOR)
    material = _material(tenant, name="Bahan Detail")
    client.force_login(operator)
    html = client.get(reverse("material-list")).content.decode()
    section = html.split("Daftar material", 1)[1].split("Riwayat mutasi stok", 1)[0]

    assert f'data-modal-open="material-detail-{material.pk}"' in section
    assert "Riwayat harga" in section
    assert reverse("material-edit", args=[material.pk]) not in section
    assert reverse("material-price-correction", args=[material.pk]) not in section
```

- [ ] **Step 2: Jalankan tes untuk memastikan gagal**

Run: `.venv/bin/pytest -q inventory/tests/test_inventory_views.py::test_tabel_material_ringkas_dan_modal_detail_memuat_semua_informasi inventory/tests/test_inventory_views.py::test_tabel_material_kosong_memakai_colspan_ringkas inventory/tests/test_inventory_views.py::test_operator_melihat_detail_tanpa_aksi_kelola_material`

Expected: FAIL karena tabel masih 10 kolom, belum ada tombol/modal Detail, dan colspan masih 10.

- [ ] **Step 3: Buat partial modal detail material**

Buat `inventory/templates/inventory/partials/material_detail_modal.html`:

```html
{% load number_format %}
<dialog id="material-detail-{{ item.id }}" class="mp-form-dialog mp-form-dialog--compact" aria-labelledby="material-detail-title-{{ item.id }}">
  <div class="mp-form-dialog__body">
    <div class="mp-form-dialog__header" data-modal-header>
      <div>
        <h2 id="material-detail-title-{{ item.id }}" class="text-lg font-bold">{{ item.name }}</h2>
        <p class="mt-1 text-sm text-fg-muted">Rincian material persediaan.</p>
      </div>
      <button type="button" class="mp-form-dialog__close" aria-label="Tutup" data-modal-close>{% include 'tenancy/partials/icon.html' with name='close' size='h-4 w-4' %}</button>
    </div>
    <div class="mp-form-dialog__scroll-body">
      <div>
        {% if item.current_stock <= item.minimum_stock %}
          <span class="rounded-full bg-warning-soft px-2.5 py-1 text-[10px] font-semibold text-warning">Restock</span>
        {% else %}
          <span class="rounded-full bg-success-soft px-2.5 py-1 text-[10px] font-semibold text-success">Tersedia</span>
        {% endif %}
      </div>
      <dl class="mt-4 grid gap-3 sm:grid-cols-2">
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Varietas</dt><dd class="mt-1 text-sm">{{ item.bibit_variety|default:'—' }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Jenis Bibit</dt><dd class="mt-1 text-sm">{% if item.bibit_filial %}<span class="rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-semibold text-fg-muted">{{ item.bibit_filial }}</span>{% else %}—{% endif %}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Kategori</dt><dd class="mt-1 text-sm">{{ item.get_kind_display }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Penggunaan</dt><dd class="mt-1 text-sm">{{ item.get_usage_display }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Fase produksi</dt><dd class="mt-1 text-sm">{{ item.get_production_phase_display }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Stok tersedia</dt><dd class="mt-1 text-sm font-semibold">{{ item.current_stock|angka_ringkas }} {{ item.unit.name }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Stok minimum</dt><dd class="mt-1 text-sm">{{ item.minimum_stock|angka_ringkas }} {{ item.unit.name }}</dd></div>
        <div><dt class="text-[11px] font-semibold text-fg-subtle">Harga per unit</dt><dd class="mt-1 text-sm">{{ item.unit_price|rupiah }}</dd></div>
      </dl>
    </div>
    <div class="mp-form-dialog__footer" data-modal-footer>
      <button type="button" class="btn-secondary" data-modal-close>Tutup</button>
    </div>
  </div>
</dialog>
```

- [ ] **Step 4: Ganti tabel material menjadi 4 kolom dan render modal detail**

Di `inventory/templates/inventory/materials.html`, ganti `<thead>`, isi `<tbody>`, dan tambahkan loop include modal setelah `</div>` milik `.table-wrap` di section daftar material:

```html
<thead>
  <tr>
    <th>Material</th>
    <th>Stok</th>
    <th>Kondisi</th>
    <th>Aksi</th>
  </tr>
</thead>
<tbody>
  {% for item in materials %}
    <tr>
      <td class="font-semibold">{{ item.name }}</td>
      <td class="font-semibold">{{ item.current_stock|angka_ringkas }} {{ item.unit.name }}</td>
      <td>
        {% if item.current_stock <= item.minimum_stock %}
          <span class="rounded-full bg-warning-soft px-2.5 py-1 text-[10px] font-semibold text-warning">Restock</span>
        {% else %}
          <span class="rounded-full bg-success-soft px-2.5 py-1 text-[10px] font-semibold text-success">Tersedia</span>
        {% endif %}
      </td>
      <td>
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="btn-secondary btn-sm" data-modal-open="material-detail-{{ item.id }}">Detail</button>
          <a class="font-semibold text-primary hover:underline" href="{% url 'pricing-history' 'inventory' 'material' item.id %}">Riwayat harga</a>
          {% if can_manage %}
            <a class="font-semibold text-primary hover:underline" href="{% url 'material-edit' item.id %}">Edit</a>
            <a class="font-semibold text-primary hover:underline" href="{% url 'material-price-correction' item.id %}">Koreksi harga</a>
          {% endif %}
        </div>
      </td>
    </tr>
  {% empty %}
    <tr>
      <td colspan="4" class="p-0">
        {% include 'tenancy/partials/empty_state.html' with title='Belum ada material' description='Tambahkan material pertama atau impor data bahan dari Excel untuk mulai mencatat persediaan.' %}
      </td>
    </tr>
  {% endfor %}
</tbody>
```

Setelah `.table-wrap` daftar material ditutup, tambahkan:

```html
{% for item in materials %}
  {% include 'inventory/partials/material_detail_modal.html' with item=item %}
{% endfor %}
```

- [ ] **Step 5: Jalankan tes task dan build CSS**

Run: `.venv/bin/pytest -q inventory/tests/test_inventory_views.py inventory/tests/test_material_bibit_view.py`

Expected: PASS.

Naikkan `STATIC_VERSION` di `config/settings.py` dari `0.1.18` menjadi `0.1.19`, jalankan `npm run build:css`.

- [ ] **Step 6: Commit**

```bash
git add inventory/templates/inventory/partials/material_detail_modal.html inventory/templates/inventory/materials.html inventory/tests/test_inventory_views.py config/settings.py static/css/app.css
git commit -m "feat: ringkas tabel material persediaan dengan modal detail"
```

---

### Task 3: Dokumentasi dan Verifikasi Akhir

**Files:**
- Modify: `docs/STATUS.md`

**Interfaces:**
- Consumes: hasil Task 1 dan Task 2.
- Produces: catatan status proyek yang sesuai perilaku terbaru.

- [ ] **Step 1: Perbarui `docs/STATUS.md`**

Tambahkan poin ringkas di bagian status fitur inventori yang menjelaskan:

- Ringkasan bibit Persediaan Bahan kini tiga kartu F0/F1/F2 berisi semua jenis jamur aktif.
- Tabel material diringkas menjadi empat kolom dengan modal detail lengkap untuk varietas, filial, kategori, penggunaan/fase, stok minimum, dan harga/unit.
- `STATIC_VERSION` naik ke `0.1.19`.

- [ ] **Step 2: Jalankan verifikasi lengkap**

Jalankan masing-masing perintah berikut dari root repo:

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
npm run test:theme
npm run test:js
npm run build:css
git diff --check
```

Expected: semua tes Python dan JS lulus, ruff bersih, Django check tanpa isu, tidak ada migrasi baru, build CSS selesai tanpa error, dan `git diff --check` bersih.

- [ ] **Step 3: Commit dokumentasi**

```bash
git add docs/STATUS.md
git commit -m "docs: perbarui status persediaan bahan ringkas"
```

Pastikan `git status --short` hanya menyisakan file untracked `template-impor-bahan.xlsx` yang memang tidak boleh di-commit.
