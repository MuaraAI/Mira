import Link from "next/link";
import { Monogram } from "@/components/Monogram";
import { buildBreadcrumbJsonLd, buildPageMetadata } from "@/lib/site";

export const metadata = buildPageMetadata({
  title: "Syarat dan Ketentuan Layanan",
  description:
    "Aturan penggunaan Mira UBSI: hanya untuk data milik sendiri, larangan otomasi akademik terlarang, batas rate limit, dan kebijakan pembatasan akun.",
  path: "/terms",
});

const breadcrumbJsonLd = buildBreadcrumbJsonLd([
  { name: "Beranda", path: "/" },
  { name: "Syarat dan Ketentuan", path: "/terms" },
]);

const SECTIONS: { title: string; body: string[] }[] = [
  {
    title: "1. Penerimaan Ketentuan",
    body: [
      "Dengan membuat akun, login, atau memakai dashboard dan API Mira, Anda setuju pada seluruh ketentuan di halaman ini serta Kebijakan Privasi kami.",
      "Layanan ini disediakan gratis untuk kalangan mahasiswa UBSI sebagai proyek komunitas Muara AI.",
    ],
  },
  {
    title: "2. Layanan yang Kami Sediakan",
    body: [
      "Dashboard mahasiswa untuk 7 layanan kampus: jadwal, tugas, kuis, presensi, bahan ajar, diskusi, nilai, KHS, KRS, ujian online, berita kampus, perpustakaan, repository, dan E-Journal.",
      "Komunitas: ruang obrolan antarmahasiswa, pesan langsung, dan profil publik.",
      "REST API dan MCP Server untuk otomasi pribadi (bot, skrip, AI agent) memakai Personal API Key milik Anda.",
      "Notifikasi webhook opsional ke Discord, Telegram, atau endpoint pribadi yang Anda daftarkan.",
    ],
  },
  {
    title: "3. Aturan Penggunaan yang Wajib Dipatuhi",
    body: [
      "Hanya data milik sendiri: Anda wajib login memakai NIM dan password kampus milik Anda sendiri. Mengumpulkan, memakai, atau menyimpan kredensial mahasiswa lain adalah pelanggaran berat.",
      "Larangan otomasi akademik terlarang: fitur tulis hanya boleh dipakai untuk akun Anda sendiri dan tetap mengikuti alur resmi kampus. Memakai API untuk memanipulasi presensi, mengerjakan atau mengumpulkan kuis dan tugas secara otomatis tanpa Anda yang benar-benar mengerjakannya, atau aktivitas lain yang melanggar regulasi akademik kampus dilarang keras dan berakibat pemblokiran permanen.",
      "Dilarang menyalahgunakan infrastruktur: tidak boleh melakukan scraping massal, menjual kembali akses API, mencoba menembus rate limit, menyerang endpoint, atau membebani server kampus melalui layanan ini.",
      "Dilarang menyebarkan malware, konten ilegal, atau memanfaatkan webhook untuk spam.",
      "Di Komunitas: dilarang melecehkan, mengancam, menyebarkan data pribadi orang lain, menyamar sebagai orang lain, atau spam. Pemilik dan admin ruang bertanggung jawab atas pengelolaan ruangnya.",
    ],
  },
  {
    title: "4. Batas Layanan",
    body: [
      "Login: maksimum 10 percobaan per menit per IP dan 5 per menit per kombinasi IP + NIM.",
      "API: maksimum 60 permintaan per menit per klien (Master Key internal dikecualikan).",
      "Personal API Key: maksimum 5 key aktif per akun; webhook: maksimum 5 channel aktif per akun. Mendaftarkan channel notifikasi dan perangkat push hanya bisa dari dashboard, bukan lewat API Key.",
      "Komunitas: unggah foto maksimum 10 per menit dan 30 per hari.",
      "Sesi aktif 7 hari dengan perpanjangan otomatis selama akun digunakan.",
    ],
  },
  {
    title: "5. Ketersediaan dan Perubahan Layanan",
    body: [
      "Layanan bergantung pada portal resmi kampus. Jika server kampus down, mengubah struktur halaman, atau memblokir akses, sebagian fitur bisa terganggu tanpa pemberitahuan.",
      "Kami berhak menambah, mengubah, atau menghentikan fitur kapan saja. Perubahan material pada ketentuan ini akan disampaikan lewat halaman ini dengan tanggal berlaku baru.",
    ],
  },
  {
    title: "6. Pemblokiran dan Penghentian Akun",
    body: [
      "Pelanggaran pada poin 3 dapat berakibat: pencabutan sesi dan API key, pemblokiran NIM dari layanan, dan pelaporan ke pihak kampus bila menyangkut kecurangan akademik.",
      "Anda bisa berhenti memakai layanan kapan saja dengan melakukan logout dan mencabut seluruh API Key Anda.",
    ],
  },
  {
    title: "7. Sanggahan (Disclaimer)",
    body: [
      "Layanan disediakan sebagaimana adanya (as is) tanpa jaminan apa pun. Kami tidak bertanggung jawab atas kehilangan data, kesalahan tampilan nilai, atau kerugian akademik apa pun yang timbul dari penggunaan layanan.",
      "Proyek ini independen dan tidak berafiliasi dengan Universitas Bina Sarana Informatika. Seluruh merek dan data akademik adalah milik masing-masing pemiliknya.",
    ],
  },
];

export default function TermsPage() {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-stroke bg-white/60 backdrop-blur-sm">
        <div className="max-w-3xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-3">
            <Monogram className="w-7 h-7" />
            <span className="font-display font-bold text-sm text-foreground">Mira</span>
          </Link>
          <Link
            href="/login"
            className="text-xs font-semibold text-[#0369A1] hover:underline"
          >
            Masuk ke Dashboard
          </Link>
        </div>
      </header>

      <main id="main-content" className="max-w-3xl mx-auto px-4 sm:px-6 py-10">
        <p className="text-xs font-mono uppercase tracking-widest text-[#0369A1] font-bold">
          Legal
        </p>
        <h1 className="mt-1 text-3xl font-display font-bold tracking-tight text-foreground">
          Syarat dan Ketentuan Layanan
        </h1>
        <p className="mt-2 text-sm text-secondary">
          Berlaku sejak 18 Oktober 2026, diperbarui 19 Desember 2026. Dibuat untuk
          melindungi Anda, sesama mahasiswa, dan server kampus.
        </p>

        <div className="mt-8 space-y-8">
          {SECTIONS.map((s, index) => (
            <section key={s.title} aria-labelledby={`t-section-${index + 1}`}>
              <h2
                id={`t-section-${index + 1}`}
                className="text-lg font-display font-bold text-foreground tracking-tight"
              >
                {s.title}
              </h2>
              <ul className="mt-3 space-y-2.5">
                {s.body.map((p, i) => (
                  <li
                    key={i}
                    className="text-sm text-secondary leading-relaxed flex gap-2.5"
                  >
                    <span
                      className="mt-2 h-1.5 w-1.5 rounded-full bg-[#0369A1]/60 shrink-0"
                      aria-hidden="true"
                    />
                    <span>{p}</span>
                  </li>
                ))}
              </ul>
            </section>
          ))}

          <section aria-labelledby="t-kontak">
            <h2
              id="t-kontak"
              className="text-lg font-display font-bold text-foreground tracking-tight"
            >
              8. Kontak
            </h2>
            <p className="mt-3 text-sm text-secondary leading-relaxed">
              Pertanyaan tentang ketentuan ini:{" "}
              <a
                href="mailto:admin@muaraai.com"
                className="text-[#0369A1] font-semibold hover:underline"
              >
                admin@muaraai.com
              </a>
              . Temukan celah keamanan? Laporkan secara privat lewat{" "}
              <Link href="/security" className="text-[#0369A1] font-semibold hover:underline">
                mira.muaraai.com/security
              </Link>
              .
            </p>
          </section>
        </div>

        <div className="mt-12 pt-6 border-t border-stroke flex flex-wrap items-center gap-x-6 gap-y-2 text-xs">
          <Link href="/privacy" className="font-semibold text-[#0369A1] hover:underline">
            Kebijakan Privasi
          </Link>
          <Link href="/dmca" className="font-semibold text-[#0369A1] hover:underline">
            DMCA dan HKI
          </Link>
          <Link href="/demo" className="font-semibold text-[#0369A1] hover:underline">
            Demo Dashboard
          </Link>
          <Link href="/panduan" className="font-semibold text-[#0369A1] hover:underline">
            Panduan Mahasiswa
          </Link>
          <Link href="/" className="text-secondary hover:text-foreground">
            Kembali ke Beranda
          </Link>
        </div>
      </main>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd) }}
      />
    </div>
  );
}
