# Hifa Ledger — Kontrak Desain UI/UX

Dokumen ini adalah sumber keputusan visual dan interaksi Hifa. Token teknis
tetap dikelola theme engine (`docs/TEMA-UI.md`), sedangkan pola komponen
operasional dijelaskan di `docs/KOMPONEN-UI.md`.

Lingkup perangkat: **desktop dan tablet** (§4). Ponsel bukan target web; kanal
ponsel adalah aplikasi Android native yang berdiri sendiri (§11).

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

- Kanvas abu-biru gelap bernuansa studio, panel sedikit lebih terang, input
  cekung, oranye sebagai primary, dan hijau sebagai aksen.
- Komposisi warna sekitar **80% netral, 10% primary, 5% aksen, 5% status**.
- Border lebih utama daripada bayangan. Bayangan hanya untuk overlay.
- Radius kecil–sedang: 4px badge, 6px kontrol, 10px panel.
- Tidak ada glassmorphism, gradien dekoratif, atau kartu terangkat saat hover
  di halaman kerja.
- Status selalu memakai **ikon + label**, bukan warna saja.

Palet default adalah **Studio Mobile** (id `studio-mobile`), skema gelap; varian
terang tersedia. Mode kontras tinggi mengikuti `prefers-contrast` dan memperkuat border,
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

## 4. Density, layout, dan tier perangkat

Hifa Ledger menargetkan **dua tier layar**:

| Tier | Lebar | Perlakuan |
|---|---:|---|
| Desktop | ≥1024px | Referensi utama. Sidebar 16rem, dapat diciutkan ke rail 76px (`.sidebar-mini`). |
| Tablet | 640–1023px | Target kedua. Sidebar rail ikon tetap, data tetap tabel, form 2 kolom, kontrol 44px. |
| di luar kontrak | <640px | Tidak diaudit dan tidak dioptimalkan; ponsel memakai aplikasi native (§11). |

Tiga density:

| Mode | Tinggi baris | Penggunaan |
|---|---:|---|
| Ringkas (`density-compact`) | 32px | Tabel administrasi dan data besar |
| Standar (`density-standard`) | 40px | Default desktop |
| Lapangan (`density-field`) | 44–48px | Tablet operator, orientasi sentuh |

- Baris tabel, toolbar, pagination, dan bulk action mengikuti density yang sama.
- Di tablet, `density-field` berlaku otomatis lewat `@media (pointer: coarse)`:
  target sentuh minimum 44px dan tinggi kontrol mengikuti
  `--ledger-control-min-h`.
- Tablet memakai sidebar rail ikon tetap, bukan laci overlay; laci
  (`.mobile-open`) hanya untuk lebar di luar kontrak.
- Data di tablet tetap tabel. `.record-table` boleh berubah menjadi kartu
  berlabel hanya di bawah 744px, sehingga iPad mini potret (744px) masih
  menampilkan tabel; bila kolom tidak muat, `.table-wrap` menggulir horizontal.
- AppShell: sidebar proses kerja + context bar. Sidebar hanya menampilkan
  modul yang benar-benar tersedia.
- Pemilih periode bersifat kontekstual (keuangan/laporan), bukan global,
  kecuali seluruh modul benar-benar mendukung periode yang sama.
- Knot kanan untuk angka; kolom aksi tetap di kanan; aksi baris berlebih masuk
  menu `…`.

Catatan implementasi: ambang shell saat ini masih `max-width: 1023px` untuk
laci sidebar dan `max-width: 767px` untuk kartu tabel, dan belum ada
`@media (pointer: coarse)`. Ketiganya sisa tier ponsel dan perlu disesuaikan.

## 5. Form sesuai proporsi

Wadah dipilih menurut proporsi isi dan **ditulis eksplisit di template**. Modal
adalah pengecualian, bukan default: tidak boleh ada pembungkus modal otomatis
yang ditentukan JavaScript saat halaman dimuat.

| Kebutuhan | Bentuk |
|---|---|
| 1–4 field atau konfirmasi | Modal 420–480px |
| 5–12 field, butuh konteks tabel di belakang | Drawer kanan 480–640px |
| Dokumen multi-baris (repeater), multi-tahap, impor | Halaman penuh |
| Perubahan satu field yang aman | Inline editing |
| Filter/pencarian | Toolbar atau popover |

Aturan:

- Tidak ada modal di atas modal.
- Modal tidak boleh memaksa scroll panjang: bila isi melewati satu layar atau
  memuat baris yang bertambah (repeater), naikkan ke drawer atau halaman penuh.
- Drawer adalah wadah edit kontekstual untuk desktop dan tablet; di tablet
  lebarnya 480–640px, bukan layar penuh.
- Satu halaman memakai satu `<dialog>` bersama per fungsi yang diisi lewat
  `data-*` atau HTMX; jangan merender satu dialog untuk setiap baris tabel.
- Header dialog memuat kalimat dampak singkat dan mengikatnya lewat
  `aria-describedby`.
- Tombol submit menampilkan state memproses (label berubah + disabled), bukan
  hanya disabled.
- Perubahan belum tersimpan dikonfirmasi sebelum overlay ditutup.
- Validasi: ringkasan error di atas body sebagai daftar tautan ke field, plus
  penanda inline; fokus pindah ke field invalid pertama.
- Form halaman penuh memakai section, ringkasan biaya/validasi, dan footer aksi
  sticky.
- Fokus kembali ke pemicu setelah overlay ditutup.
- Data posted terkunci dan ditandai jelas.
- Aksi destruktif meminta alasan dan berada di `.danger-zone`, bukan di header.

Catatan implementasi: varian modal saat ini hanya `--compact` (640px) dan
`--wide` (1040px); belum ada varian 420–480px maupun komponen drawer.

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
ke tahap terkait. Horizontal pada 768px ke atas, vertikal di bawahnya.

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
- Overlay: Dialog, Drawer, Popover, Menu. (BottomSheet tidak dipakai: kanal
  ponsel adalah aplikasi native, §11.)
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
- Lebar uji: 1440 dan 1024 (desktop), 820 dan 744 (tablet). Di bawah 640px di
  luar kontrak.
- Di tablet, tabel tetap tabel dan kontrol memakai `density-field` (44px).
  `.record-table` boleh menjadi kartu berlabel hanya di bawah 744px.

## 10. Kriteria selesai untuk layar baru

- Satu aksi primary per halaman.
- Tidak ada warna hardcoded di template; gunakan token semantik.
- Tidak ada teks isi di bawah 12px.
- Angka memakai `tabular-nums`; nomor record memakai monospace.
- Form mengikuti tabel proporsi di atas.
- Alur kritis dapat diselesaikan dengan keyboard pada lebar kontrak (≥744px).
- Data posted/draft dan audit trail tidak berubah maknanya.

## 11. Kanal ponsel dan batas implementasi

- Ponsel Android **tidak** memakai web Hifa. Aplikasi native berdiri sendiri dan
  memakai `/api/v1/` dengan autentikasi JWT.
- Karena itu kontrak web berhenti di lebar tablet: tidak ada BottomSheet, tidak
  ada `env(safe-area-inset-*)`, dan tidak ada penanganan keyboard virtual di
  CSS.
- Yang wajib disiapkan web untuk kanal native: kontrak endpoint per modul di
  `/api/v1/`, token desain yang dapat dibaca mesin (palet, radius, density, dan
  skema terang/gelap dari theme engine), serta kesepakatan identitas record
  (nomor batch/lot/jurnal) agar sama di kedua kanal.


## Workspace dashboard yang dapat dikonfigurasi

Panel dashboard tenant dapat ditampilkan/disembunyikan dan diurutkan oleh pengguna. Preferensi disimpan per pengguna di browser, terpisah dari state tema global. Panel Sinyal, Perlu Perhatian, Persetujuan, Alur Produksi, dan Aksi Cepat mengikuti satu board responsif.
