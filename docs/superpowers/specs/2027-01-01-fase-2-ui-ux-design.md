# Fase 2 — Lanjutan UI/UX Hifa (Desain)

Tanggal: 2027-01-01
Branch: `feat/fase-0-1-ui-ux` (lanjut dari `f1a13b0`, `cc1cf29`, `16d5022`)
Acuan: `docs/superpowers/plans/2027-01-01-fase-0-1-ui-ux.md` §Langkah Selanjutnya,
`docs/RENCANA-PERBAIKAN-FORM-MODAL.md`, `docs/DESIGN.md`, `docs/KOMPONEN-UI.md`.

## Intent dan mengapa

Fase 0–1 sudah membereskan bug kritis UI dan menyamakan kontrak form/modal/feedback
serta fondasi tabel kerja pada halaman-halaman inti (Pembelian, Bibit, Tutup Periode,
Jurnal, Saldo Awal, Koreksi/Form Harga, Piutang). Fase 2 melanjutkan agreement
"UI per modul dulu" dengan meratakan standar yang sama ke seluruh modul, merapikan
fondasi CSS, memverifikasi responsivitas di lebar kontrak, dan mengevaluasi metrik UX
yang sudah diinstrumentasi — tanpa menyentuh backend/API (tetap ditunda setelah UI).

## Tujuan

1. **Konsolidasi CSS**: hapus duplikasi blok `@layer components` di
   `static/css/input.css` (`.table-wrap`, `.data-table`, `.btn-primary`, dan sejenisnya)
   sehingga hanya ada satu definisi per kelas; perilaku visual tidak boleh berubah.
2. **Audit browser responsif**: verifikasi halaman yang berubah pada Fase 0–1 dan
   halaman tabel utama pada lebar 1440/1024/820/744; perbaiki overflow horizontal dan
   ketidaksejajaran tombol/tabel yang ditemukan.
3. **Perluasan standar Fase 1 ke modul yang belum disentuh** (kriteria celah nyata,
   bukan sentuh semua file):
   - pesan sukses konkret + dampaknya + CTA tahap berikutnya untuk aksi yang masih
     generik ("berhasil disimpan/dibuat/diperbarui");
   - `form_field.html` + satuan/default aman untuk form yang masih memakai input mentah;
   - filter `filter-form` sudah auto-submit via JS global — pastikan halaman yang
     filternya bukan `.filter-form` (mis. beberapa halaman HR/IoT/Portal) ikut standar
     atau diberi alasan tetap manual;
   - urutan prioritas kerja (draft/menunggu tindakan tampil dulu) pada daftar transaksi
     yang relevan;
   - aksi per baris langsung (tombol/link di tabel) dan empty state dengan CTA.
4. **Evaluasi metrik UX**: bandingkan `window.HifaUxMetrics` dengan target
   `docs/UX-METRIK.md`; tambahkan helper agregasi lokal (median/p90) agar evaluasi
   bisa dilakukan tanpa mengirim data ke server.

## Non-goals

- Backend DRY/API `/api/v1/` (ditunda setelah UI; item 5–6 rencana tetap).
- Desain stok/HPP Jamur Segar dan fiturnya.
- Perubahan aturan bisnis, URL, CSRF, validasi server, hak akses, atau makna data.
- Layout ponsel < 640px (kanal ponsel = aplikasi Android native).
- Redesign halaman yang tidak terkait form/modal/tabel/feedback.

## Constraints

- TDD: setiap perubahan perilaku menambah tes regresi yang gagal dulu
  (pola `tenancy/tests/test_fase_0_1_ui.py` + tes per app).
- Verifikasi akhir: `pytest` penuh, `npm run build:css`, `npm run test:js`,
  `npm run test:theme`, `ruff check` file berubah, `node --check static/js/app.js`.
- Token tema (`--surface`, `--line`, dll.) tidak boleh berubah semantik; perubahan
  CSS hanya konsolidasi struktural.
- Audit browser memakai Playwright bila tersedia di lingkungan; bila tidak, audit
  dilakukan lewat pemeriksaan markup/CSS dan dicatat sebagai keterbatasan.

## Pendekatan (dipilih di percakapan)

Pengguna memilih: lanjutkan items 1–4 dari "Langkah Selanjutnya"; backend DRY/API
tetap ditunda. Urutan pengerjaan yang saya tetapkan:

1. **Konsolidasi CSS dulu** — risiko rendah, fondasi untuk audit visual; dijaga tes
   build + `test_ui_components.py` + verifikasi diff `app.css` hanya berisi
   penggabungan duplikat.
2. **Audit responsif** pada halaman Fase 0–1 + tabel utama; perbaiki temuan.
3. **Perluasan standar per modul** — urut: HR, IoT, Portal, Sales (list/detail),
   Production (list lain), Inventory (material/supplier), Finance (laporan);
   masing-masing dengan tes regresi.
4. **Metrik UX** terakhir — butuh data/usage nyata; helper agregasi + pembaruan docs.

Alternatif yang ditolak: (a) mulai dari backend/API — melanggar agreement "UI dulu";
(b) sentuh semua file sekaligus tanpa kriteria celah — risiko regresi besar tanpa
tes yang cukup spesifik.

## Keputusan pembangun (bisa dikoreksi)

- Duplikasi `@layer components` digabung menjadi satu blok per keluarga kelas;
  tidak ada penggantian token.
- Audit responsif memakai skill Playwright bila tersedia; temuan visual dicatat di
  ledger rencana Fase 2.
- Perluasan standar dibatasi pada celah yang terverifikasi dengan grep/tes (pesan
  generik, input mentah di form utama, daftar tanpa prioritas/aksi baris), bukan
  perubahan kosmetik menyeluruh.
- Helper metrik (`HifaUxMetrics.summary()`) hanya membaca localStorage; tanpa endpoint.

## Yang ditinggalkan untuk pembangun

- Daftar final halaman per modul yang benar-benar punya celah (hasil audit grep +
  tes regresi awal).
- Format laporan temuan audit responsif (ledger di dokumen rencana Fase 2).