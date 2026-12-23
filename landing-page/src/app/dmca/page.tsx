import Link from "next/link";
import { Monogram } from "@/components/Monogram";
import { buildBreadcrumbJsonLd, buildPageMetadata } from "@/lib/site";

export const metadata = buildPageMetadata({
  title: "DMCA dan Hak Kekayaan Intelektual",
  description:
    "Pemberitahuan hak cipta, merek, kekayaan intelektual, dan prosedur notice and takedown resmi untuk proyek open-source Mira UBSI.",
  path: "/dmca",
});

const breadcrumbJsonLd = buildBreadcrumbJsonLd([
  { name: "Beranda", path: "/" },
  { name: "DMCA dan HKI", path: "/dmca" },
]);

const SECTIONS = [
  {
    title: "1. Ruang Lingkup",
    body: [
      "Mira adalah proyek perangkat lunak independen untuk membantu pengguna yang berwenang mengakses layanan akademik melalui dashboard, REST API, dan MCP.",
      "Halaman ini menjelaskan cara menyampaikan keberatan terkait hak cipta, merek, materi akademik, atau kebijakan institusi yang dikaitkan dengan proyek ini.",
    ],
  },
  {
    title: "2. Materi Pihak Ketiga",
    body: [
      "Mira tidak bermaksud mengklaim kepemilikan atas nama, merek, tampilan portal, materi kuliah, silabus, publikasi, atau data akademik milik Universitas Bina Sarana Informatika dan pemegang hak terkait.",
      "Layanan ini tidak menyediakan katalog publik sebagai pengganti sumber resmi, dan pengguna tetap harus menghormati ketentuan penggunaan serta hak pemilik sumber data.",
      "Artikel E-Journal dan karya di Repository ditampilkan sebagai metadata dan abstrak dengan tautan ke halaman resmi. Berkas PDF tetap diunduh langsung dari server kampus, tidak disalin ulang oleh Mira.",
    ],
  },
  {
    title: "3. Kode Sumber dan Identitas Mira",
    body: [
      "Kode sumber Mira dilisensikan di bawah GNU AGPL-3.0. Siapa pun boleh memakai, mempelajari, dan memodifikasinya selama mengikuti ketentuan lisensi, termasuk membuka kode sumber layanan turunan yang dijalankan untuk publik.",
      "Nama Mira, logo, dan maskot Mura adalah identitas proyek komunitas Muara AI. Turunan proyek sebaiknya memakai nama dan logo sendiri agar tidak dikira layanan resmi Mira.",
    ],
  },
  {
    title: "4. Konten Pengguna di Komunitas",
    body: [
      "Foto profil, banner, nama ruang, dan pesan di Komunitas dibuat oleh pengguna. Pengguna bertanggung jawab memastikan konten yang diunggah tidak melanggar hak orang lain.",
      "Konten Komunitas yang melanggar hak cipta atau memuat data pribadi orang lain dapat dilaporkan lewat prosedur di bawah ini dan akan dihapus bila terverifikasi.",
    ],
  },
  {
    title: "5. Pemberitahuan Pelanggaran",
    body: [
      "Jika Anda adalah pemilik hak atau perwakilan resmi dan meyakini bahwa repositori, situs, atau fitur Mira melanggar hak Anda, kirimkan pemberitahuan tertulis agar kami dapat meninjaunya.",
      "Pemberitahuan harus menjelaskan karya yang dipersoalkan, lokasi atau URL yang relevan, alasan keberatan, identitas dan kewenangan pengirim, serta alamat kontak yang bisa digunakan untuk verifikasi.",
      "Jangan kirim password kampus, Personal API Key, token sesi, atau data akademik mahasiswa dalam pemberitahuan.",
    ],
  },
  {
    title: "6. Peninjauan dan Tindakan",
    body: [
      "Setiap laporan akan ditinjau berdasarkan informasi yang tersedia dan kewenangan pengirim. Jika laporan terverifikasi, kami dapat memperbaiki atau menonaktifkan fitur terkait, menghapus referensi tertentu, membatasi akses, atau mengarsipkan repositori sesuai kebutuhan.",
      "Pengiriman laporan tidak otomatis berarti suatu materi dinyatakan melanggar. Kami dapat meminta klarifikasi tambahan sebelum mengambil keputusan.",
    ],
  },
  {
    title: "7. Kontak",
    body: [
      "Kirim pemberitahuan hak cipta, kekayaan intelektual, atau kebijakan institusi ke admin@muaraai.com.",
      "Anda juga dapat membuka issue atau menghubungi maintainer melalui GitHub. Sertakan hanya informasi yang diperlukan untuk memverifikasi laporan.",
      "Celah keamanan bukan bagian dari prosedur ini: laporkan secara privat lewat mira.muaraai.com/security.",
    ],
  },
];

export default function DmcaPage() {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-stroke bg-white/60 backdrop-blur-sm">
        <div className="mx-auto flex max-w-3xl items-center justify-between px-4 py-4 sm:px-6">
          <Link href="/" className="flex items-center gap-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0369A1] focus-visible:ring-offset-2">
            <Monogram className="h-7 w-7" />
            <span className="font-display text-sm font-bold text-foreground">Mira</span>
          </Link>
          <Link href="/login" className="text-xs font-semibold text-[#0369A1] hover:underline">Masuk ke Dashboard</Link>
        </div>
      </header>

      <main id="main-content" className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <p className="font-mono text-xs font-bold uppercase tracking-widest text-[#0369A1]">Legal</p>
        <h1 className="mt-1 font-display text-3xl font-bold tracking-tight text-foreground">DMCA dan Hak Kekayaan Intelektual</h1>
        <p className="mt-2 text-sm text-secondary">Prosedur pemberitahuan hak cipta, kekayaan intelektual, dan kebijakan institusi untuk Mira.</p>

        <div className="mt-8 space-y-8">
          {SECTIONS.map((section, index) => (
            <section key={section.title} aria-labelledby={`dmca-section-${index + 1}`}>
              <h2 id={`dmca-section-${index + 1}`} className="font-display text-lg font-bold tracking-tight text-foreground">{section.title}</h2>
              <ul className="mt-3 space-y-2.5">
                {section.body.map((paragraph) => (
                  <li key={paragraph} className="flex gap-2.5 text-sm leading-relaxed text-secondary">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0369A1]/60" aria-hidden="true" />
                    <span>{paragraph}</span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>

        <div className="mt-12 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-stroke pt-6 text-xs">
          <Link href="/privacy" className="font-semibold text-[#0369A1] hover:underline">Kebijakan Privasi</Link>
          <Link href="/terms" className="font-semibold text-[#0369A1] hover:underline">Syarat dan Ketentuan</Link>
          <Link href="/demo" className="font-semibold text-[#0369A1] hover:underline">Demo Dashboard</Link>
          <Link href="/panduan" className="font-semibold text-[#0369A1] hover:underline">Panduan Mahasiswa</Link>
          <Link href="/" className="text-secondary hover:text-foreground">Kembali ke Beranda</Link>
        </div>
      </main>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd) }}
      />
    </div>
  );
}
