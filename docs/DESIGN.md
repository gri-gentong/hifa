# Hifa Ledger — Kontrak Desain UI/UX

Dokumen ini adalah sumber keputusan visual dan interaksi Hifa. Token teknis
tetap dikelola theme engine (`docs/TEMA-UI.md`), sedangkan pola komponen
operasional dijelaskan di `docs/KOMPONEN-UI.md`.

## 1. Identitas

Hifa adalah **buku kerja kebun**: tenang, padat, teliti, dan terasa seperti
alat kerja harian—bukan dashboard SaaS administratif.

- **Process over pages.** Pengguna bekerja dengan alur dan record, bukan
  kumpulan menu.
- **Quiet until exception.** Warna hanya untuk aksi, pilihan, dan kondisi yang
  perlu ditangani. Data normal tetap netral.
- **Every record has lineage.** Batch dan lot dapat ditelusuri ke asal dan
  keluarannya lewat **Jejak Batch**.
- **Dense but calm.** Informasi rapat, tetapi hierarki dan pemisah jelas.
- **One screen, one job.** Setiap halaman punya satu pekerjaan utama.

## 2. Bahasa visual Hifa Ledger

- Kanvas terang bernuansa lavender, permukaan putih, tinta nila, teal sebagai primary,
  dan koral sebagai aksen tindakan.
- Komposisi warna sekitar **80% netral, 10% primary, 5% aksen, 5% status**.
- Border lebih utama daripada bayangan. Bayangan hanya untuk overlay.
- Radius kecil–sedang: 4px badge, 6px kontrol, 10px panel.
- Tidak ada glassmorphism, gradien dekoratif, atau kartu terangkat saat hover
  di halaman kerja.
- Status selalu memakai **ikon + label**, bukan warna saja.

Palet default adalah **Hifa Command** (id `forest`) dengan skema terang dan
gelap. Mode kontras tinggi mengikuti `prefers-contrast` dan memperkuat border,
fokus, serta permukaan opak.

### Batas kustomisasi

Theme Studio adalah kustomisasi lanjutan. Tema boleh mengubah palet dan skema,
tetapi tidak mengubah tipografi, density, layout, radius struktural, atau makna
status. Semua preset wajib lolos kontras WCAG AA.

## 3. Tipografi

- Sans humanis yang di-host lokal: **Plus Jakarta Sans** (variable, latin).
- Nomor batch, lot, jurnal, dan kode akun memakai monospace.
- Ukuran teks isi minimum **12px**; tabel utama 13px; label 12px.
- Angka di tabel, sinyal, dan ringkasan memakai `tabular-nums`.
- Skala praktis: 12 / 13 / 14 / 16 / 20 / 24 / 30px.
- Heading `h1` 30px, `h2` 16–20px, `h3` 14px; tidak melompati level heading.

## 4. Density dan layout

Tiga density:

| Mode | Tinggi baris | Penggunaan |
|---|---:|---|
| Ringkas (`density-compact`) | 32px | Tabel administrasi dan data besar |
| Standar (`density-standard`) | 40px | Default desktop |
| Lapangan (`density-field`) | 44–48px | Tablet/ponsel operator |

- Baris tabel, toolbar, pagination, dan bulk action mengikuti density yang sama.
- Target sentuh minimum 44px pada mode lapangan.
- AppShell: sidebar proses kerja + context bar. Sidebar hanya menampilkan
  modul yang benar-benar tersedia.
- Pemilih periode bersifat kontekstual (keuangan/laporan), bukan global,
  kecuali seluruh modul benar-benar mendukung periode yang sama.
- Knot kanan untuk angka; kolom aksi tetap di kanan; aksi baris berlebih masuk
  menu `…`.

## 5. Form sesuai proporsi

| Kebutuhan | Bentuk |
|---|---|
| 1–4 field atau konfirmasi | Modal 420–480px |
| 5–12 field, butuh konteks tabel di belakang | Drawer 480–640px; full-screen di mobile |
| Dokumen multi-baris, multi-tahap, impor | Halaman penuh |
| Perubahan satu field yang aman | Inline editing |
| Filter/pencarian | Toolbar atau popover |

Aturan:

- Tidak ada modal di atas modal.
- Modal tidak boleh memaksa scroll panjang di desktop; jika perlu, naikkan ke
  drawer atau halaman penuh.
- Form halaman penuh memakai section, ringkasan biaya/validasi, dan footer aksi
  sticky.
- Validasi inline + ringkasan error; fokus kembali ke pemicu setelah overlay
  ditutup.
- Data posted terkunci dan ditandai jelas.
- Aksi destruktif meminta alasan dan berada di `.danger-zone`, bukan di header.

## 6. Pola halaman

1. **Cockpit** — Beranda “Hari ini”: sinyal, antrean, persetujuan, aksi cepat.
2. **List Workbench** — header, toolbar, filter, DataGrid padat, bulk action.
3. **Object Page** — record header, status path, Jejak Batch, tab, audit.
4. **Pipeline Board** — antrean produksi per tahap dan tahap yang tersendat.
5. **Form Page / Wizard** — dokumen kompleks, impor, tutup periode.
6. **Report Explorer** — filter, ringkasan, tabel, drill-down.
7. **Settings** — navigasi bertingkat untuk master data.

Beranda bukan dashboard administrasi tenant. Identitas usaha, langganan, dan
kontrol pengguna berada di Pengaturan/Platform, kecuali ada kondisi mendesak.

## 7. Pola khas Hifa

### SignalStrip

Baris sinyal 3–5 item yang bisa ditindaklanjuti. Setiap item memiliki label,
nilai, unit, dan tujuan. Tidak memakai kartu metrik besar.

### Jejak Batch

Rail tahapan `Mixing → Logging → Sterilisasi → Inokulasi → Lot`. Setiap tahap
punya state (`done`, `active`, `blocked`, `upcoming`), nomor record, dan tautan
ke tahap terkait. Horizontal di desktop, vertikal di mobile.

### Ledger Workbench

Tabel dan panel data dengan border tipis, header sticky, angka rata kanan,
nomor record monospace, status ikon+label, dan aksi berlebih di menu.

### Pipeline Board

Tahap produksi sebagai lane berurutan. Menampilkan antrean, unit, hambatan,
dan aksi berikutnya. Tahap yang memiliki antrean diberi penekanan; tahap kosong
tetap tenang.

## 8. Komponen inti

- Shell: AppShell, ContextBar, Sidebar, CommandPalette (bertahap), Breadcrumb.
- Data: DataGrid, FilterBar, SignalStrip, StatusBadge, Jejak Batch, PipelineBoard,
  Timeline/Audit.
- Record: RecordHeader, DetailGrid, Tabs, FormSection, StickyFormFooter,
  CostSummary.
- Overlay: Dialog, Drawer, BottomSheet mobile, Popover, Menu.
- Feedback: InlineAlert, Toast, EmptyState, Skeleton, ErrorSummary.
- Input: Input, Select, Combobox, DatePicker, NumberInput, FileUpload, Toggle.

Setiap komponen wajib mendefinisikan state: default, hover, focus, disabled,
loading, error, empty, dan read-only/draft.

## 9. Aksesibilitas dan gerak

- Target WCAG 2.2 AA; kontras teks minimal 4.5:1.
- Fokus keyboard terlihat; urutan tab mengikuti visual.
- Status tidak hanya dibedakan warna.
- Transisi 120–160ms, hanya untuk perubahan state; `prefers-reduced-motion`
  dihormati.
- Tabel penting tetap dapat digunakan pada 360px; mode lapangan mengutamakan
  kartu record atau kolom prioritas.

## 10. Kriteria selesai untuk layar baru

- Satu aksi primary per halaman.
- Tidak ada warna hardcoded di template; gunakan token semantik.
- Tidak ada teks isi di bawah 12px.
- Angka memakai `tabular-nums`; nomor record memakai monospace.
- Form mengikuti tabel proporsi di atas.
- Alur kritis dapat diselesaikan dengan keyboard dan pada lebar 360px.
- Data posted/draft dan audit trail tidak berubah maknanya.
