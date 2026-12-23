import Image from "next/image";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { GithubGlyph } from "./SocialIcons";
import { Monogram } from "./Monogram";
import { ParallaxFrame, RevealOnScroll } from "./HomeParallax";
import type { RepositoryContributor } from "@/lib/github";
import { ContributorList } from "./ContributorList";
import { GITHUB_URL, SKILLS_URL } from "@/lib/public-links";

interface PortalSummary {
  name: string;
  host: string;
  scope: string;
}

const PORTALS: PortalSummary[] = [
  {
    name: "MyBest",
    host: "elearning.bsi.ac.id",
    scope: "Login utama, jadwal, tugas, presensi, kuis, materi, diskusi",
  },
  {
    name: "SIAKAD",
    host: "students.bsi.ac.id",
    scope: "KHS, KRS, nilai UTS/UAS/HER, ruang ujian (opsional)",
  },
  {
    name: "Ujian Online",
    host: "ujiankampusa.bsi.ac.id",
    scope: "Ujian hari ini, jadwal UTS, UAS, Her, bukti ujian PDF",
  },
  {
    name: "Perpustakaan",
    host: "elibrary.bsi.ac.id",
    scope: "Katalog OPAC, stok, lokasi rak, akun perpustakaan",
  },
  {
    name: "Berita Kampus",
    host: "news.bsi.ac.id",
    scope: "Pengumuman resmi kampus",
  },
  {
    name: "Repository",
    host: "repository.bsi.ac.id",
    scope: "Publikasi riset dan skripsi",
  },
  {
    name: "E-Journal",
    host: "ejournal.bsi.ac.id",
    scope: "Artikel 23 jurnal ilmiah UBSI",
  },
];

interface FlowStep {
  code: string;
  title: string;
  description: string;
  meta: string;
  mascot: string;
  mascotAlt: string;
}

const FLOW_STEPS: FlowStep[] = [
  {
    code: "01",
    mascot: "/maskot/mura-empty.png",
    mascotAlt: "Maskot Mura: langkah masuk satu kali dengan akun MyBest",
    title: "Masuk sekali pakai akun MyBest",
    description:
      "Cukup masukkan NIM dan password MyBest. Puzzle geser login diselesaikan otomatis di server, password selalu disimpan terenkripsi, dan sesi aktif selama 7 hari. Tautan SIAKAD opsional dan bisa diaktifkan kapan saja dari Sesi & Keamanan.",
    meta: "Sesi aktif 7 hari · Tautan SIAKAD opsional · Login ulang otomatis",
  },
  {
    code: "02",
    mascot: "/maskot/mura-tugas-done.png",
    mascotAlt: "Maskot Mura: memantau jadwal, tugas, kuis, dan bahan ajar",
    title: "Jadwal, tugas, kuis, dan bahan ajar dalam satu tempat",
    description:
      "Jadwal mingguan, tenggat tugas, pengumpulan lembar jawaban, forum, kuis, hingga 5 paket bahan ajar resmi (Slide, Modul, Silabus, RPS, RTM) dipantau dari satu layar. Cache menjaga jadwal tetap terbaca saat portal kampus sibuk.",
    meta: "Bisa dipasang di HP & Desktop · Pratinjau materi langsung · Cadangan jadwal",
  },
  {
    code: "03",
    mascot: "/maskot/mura-presensi.png",
    mascotAlt: "Maskot Mura: mencatat presensi real-time dan notifikasi push",
    title: "Presensi, pengingat HP, dan komunitas mahasiswa",
    description:
      "Catat presensi kelas dengan verifikasi rekap dari server dan terima notifikasi push sebelum kelas dimulai, saat tugas baru muncul, atau saat nilai keluar. Tersedia ruang Komunitas antarmahasiswa serta Kartu Flexing nilai tugas siap unduh.",
    meta: "Pengingat kelas & tugas · Ruang komunitas · Kartu nilai siap bagikan",
  },
];

const CONTRIBUTION_TOPICS = ["Parser Portal Kampus", "UI Mobile & PWA", "Testing & Bugfix", "Agent Skills & MCP"];

export function HowToUse({ contributors = [] }: { contributors?: RepositoryContributor[] }) {
  const totalCommits = contributors.reduce((sum, c) => sum + c.contributions, 0);

  return (
    <>
      <section
        id="cara-pakai"
        className="border-b-[1px] border-stroke bg-white py-14 scroll-mt-24 sm:py-20 lg:py-24"
        aria-labelledby="cara-pakai-title"
      >
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="grid gap-6 lg:grid-cols-[1fr_auto] lg:items-end lg:gap-12">
            <div className="max-w-3xl">
              <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#0369A1]">
                Cara kerja Mira
              </p>
              <h2
                id="cara-pakai-title"
                className="font-home-display mt-2 text-[clamp(1.8rem,3.4vw,2.5rem)] font-bold leading-[1.1] tracking-[-0.02em] text-foreground"
              >
                Tujuh portal kampus, satu alur kerja.
              </h2>
              <p className="mt-3.5 max-w-2xl text-[14px] leading-[1.75] text-secondary sm:text-[15px]">
                Layanan kuliah UBSI (BSI) tersebar di tujuh alamat berbeda. Mira dari Muara AI
                (sebelumnya dikenal sebagai UBSI API / Mira API) menggabungkannya ke dalam satu
                sesi 7 hari, memperbarui login kampus secara otomatis saat kedaluwarsa, dan
                menyimpan cadangan data ketika server kampus sedang sibuk.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Link href="/login" className="home-btn home-btn-solid">
                Masuk akun kampus
              </Link>
              <Link href="/panduan" className="home-btn home-btn-ghost-dark">
                Panduan lengkap
                <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          </div>

          <RevealOnScroll className="mt-8 lg:mt-10">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:gap-4">
              <div className="home-frame home-frame-ink flex min-h-[168px] flex-col justify-between bg-[#072033] p-4 text-white sm:p-5">
                <div className="flex items-center justify-between gap-2">
                  <Monogram className="h-8 w-8" />
                  <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[#9CC6E0]">
                    Hub
                  </span>
                </div>
                <div>
                  <p className="font-home-display text-[19px] font-bold leading-tight">
                    Mira
                  </p>
                  <p className="mt-1 font-mono text-[10.5px] leading-relaxed text-[#CBE0EE]">
                    1 login · 1 sesi · 7 portal
                  </p>
                </div>
                <div className="flex gap-1" aria-hidden="true">
                  {Array.from({ length: 7 }).map((_, index) => (
                    <span key={index} className="h-2 flex-1 bg-[#0369A1]" />
                  ))}
                </div>
              </div>

              {PORTALS.map((portal, index) => (
                <div
                  key={portal.name}
                  className="home-frame home-frame-soft home-lift flex min-h-[168px] flex-col p-4 sm:p-5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[10.5px] font-bold tracking-[0.14em] text-[#0369A1]">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="h-2 w-2 bg-[#CFE2EE]" aria-hidden="true" />
                  </div>
                  <h3 className="mt-3 text-[14.5px] font-semibold leading-snug text-foreground">
                    {portal.name}
                  </h3>
                  <p className="mt-0.5 break-words font-mono text-[10.5px] text-[#0369A1]">
                    {portal.host}
                  </p>
                  <p className="mt-2 text-[12px] leading-[1.55] text-secondary">
                    {portal.scope}
                  </p>
                </div>
              ))}
            </div>
          </RevealOnScroll>

          <div className="mt-12 lg:mt-16">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
              <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#0369A1]">
                Alur singkat
              </p>
              <Link
                href="/demo"
                className="inline-flex min-h-[40px] items-center gap-1.5 text-[13px] font-medium text-[#0369A1] underline underline-offset-4 transition-colors hover:text-[#075985]"
              >
                Coba demo tanpa login
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>

            <ol className="grid gap-4 lg:grid-cols-3 lg:gap-5">
              {FLOW_STEPS.map((step, idx) => (
                <li key={step.code} className="min-w-0">
                  <RevealOnScroll delayMs={idx * 70} className="h-full">
                    <article className="home-frame home-frame-soft home-lift flex h-full flex-col p-5 sm:p-6">
                      <div className="flex items-start justify-between gap-3">
                        <span className="inline-flex h-10 w-10 items-center justify-center bg-[#072033] font-mono text-[13px] font-bold text-white">
                          {step.code}
                        </span>
                        <ParallaxFrame className="h-16 w-16 shrink-0 bg-[#F0F7FB] shadow-[inset_0_0_0_2px_#CFE2EE]">
                          <Image
                            src={step.mascot}
                            alt={step.mascotAlt}
                            width={80}
                            height={80}
                            className="h-16 w-16 object-contain p-1"
                          />
                        </ParallaxFrame>
                      </div>
                      <h3 className="font-home-display mt-5 text-[18px] font-bold leading-[1.25] tracking-[-0.01em] text-foreground">
                        {step.title}
                      </h3>
                      <p className="mt-2.5 flex-1 text-[13px] leading-[1.75] text-secondary">
                        {step.description}
                      </p>
                      <p className="mt-4 border-t-[1px] border-stroke pt-3 font-mono text-[10.5px] leading-relaxed text-[#0369A1]">
                        {step.meta}
                      </p>
                    </article>
                  </RevealOnScroll>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </section>

      {/* Open Source & Live GitHub Contributors */}
      <section
        id="kontribusi"
        aria-labelledby="kontribusi-title"
        className="border-b-[1px] border-stroke bg-background py-14 scroll-mt-24 sm:py-20"
      >
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="grid gap-8 lg:grid-cols-[0.95fr_1.05fr] lg:items-start lg:gap-14">
            <RevealOnScroll className="min-w-0">
              <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#0369A1]">
                Open source · lisensi AGPL-3.0
              </p>
              <h2
                id="kontribusi-title"
                className="font-home-display mt-2 text-[clamp(1.7rem,3vw,2.25rem)] font-bold leading-[1.12] tracking-[-0.02em] text-foreground"
              >
                Dibangun terbuka bersama di GitHub.
              </h2>
              <p className="mt-3.5 text-[13.5px] leading-[1.75] text-secondary sm:text-[14.5px]">
                Mira didirikan oleh mahasiswa UBSI Pontianak di bawah komunitas Muara AI.
                Seluruh kode sumber terbuka di GitHub agar bisa dipelajari, diaudit, dan
                disempurnakan bareng.
              </p>
              <p className="mt-3 text-[13.5px] leading-[1.75] text-secondary sm:text-[14.5px]">
                Nemu bug saat portal kampus berubah atau punya ide fitur baru? Buka Issue atau kirim
                Pull Request lewat branch baru di repositori resmi kami.
              </p>

              <div className="home-frame home-frame-soft mt-6 min-w-0 bg-white p-4 sm:p-5">
                <p className="font-mono text-[10.5px] font-bold uppercase tracking-[0.14em] text-[#0369A1]">
                  Agent Skills kontributor
                </p>
                <p className="mt-1.5 text-[12.5px] leading-relaxed text-secondary">
                  Pakai Claude Code, Cursor, Codex, atau agent lain? Pasang skill resmi Mira agar
                  aturan TDD offline, skema ganda, dan desain otomatis diikuti:
                </p>
                <div className="mt-2.5 min-w-0 overflow-x-auto bg-[#131b26] px-3 py-2.5 font-mono text-[11.5px] text-[#7DD3FC]">
                  npx skills add MuaraAI/Mira --skill mira-backend --skill mira-web
                </div>
                <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
                  <a
                    href={SKILLS_URL}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-[#0369A1] underline underline-offset-4 hover:text-[#072033]"
                  >
                    Katalog skills.sh
                  </a>
                  <Link
                    href="/developers#dev-skills"
                    className="font-medium text-[#0369A1] underline underline-offset-4 hover:text-[#072033]"
                  >
                    Dokumentasi API, MCP &amp; Skills
                  </Link>
                </div>
              </div>

              <div className="mt-6 flex flex-wrap items-center gap-2.5">
                <a
                  href={GITHUB_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="home-btn home-btn-solid"
                >
                  <GithubGlyph className="h-4 w-4 shrink-0" />
                  Buka GitHub
                </a>
                <a
                  href={`${GITHUB_URL}/blob/main/CONTRIBUTING.md`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="home-btn home-btn-ghost-dark"
                >
                  Panduan Kontribusi
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </a>
                <a
                  href={`${GITHUB_URL}/issues/new/choose`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex min-h-[44px] items-center gap-1 px-1 text-xs text-[#0369A1] underline underline-offset-4 transition-colors hover:text-[#072033] sm:text-[13px]"
                >
                  Laporkan Bug / Ide
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </a>
              </div>
            </RevealOnScroll>

            <RevealOnScroll delayMs={80} className="min-w-0">
              <div
                id="kontributor"
                className="home-frame home-frame-soft overflow-hidden bg-white"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b-[1px] border-stroke bg-[#FAFDFE] px-4 py-3 sm:px-5">
                  <div className="flex items-center gap-2">
                    <GithubGlyph className="h-4 w-4 shrink-0 text-[#072033]" />
                    <span className="text-[13.5px] font-medium text-foreground">
                      Kontributor GitHub
                    </span>
                  </div>
                  <a
                    href={`${GITHUB_URL}/graphs/contributors`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-mono text-[11px] text-[#0369A1] tabular-nums hover:underline"
                  >
                    {contributors.length > 0
                      ? `${contributors.length} orang · ${new Intl.NumberFormat("id-ID").format(totalCommits)} commits`
                      : "MuaraAI/Mira"}
                  </a>
                </div>

                {contributors.length > 0 ? (
                  <ContributorList contributors={contributors} />
                ) : (
                  <div className="px-4 py-6 text-center text-xs text-secondary sm:px-5">
                    Daftar kontributor akan dimuat otomatis dari GitHub MuaraAI/Mira.
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-1.5 border-t-[1px] border-stroke bg-[#FAFDFE] px-4 py-3 sm:px-5">
                  <span className="mr-1 font-mono text-[10px] uppercase tracking-[0.12em] text-secondary">
                    Fokus:
                  </span>
                  {CONTRIBUTION_TOPICS.map((topic) => (
                    <span
                      key={topic}
                      className="border-[1px] border-stroke bg-white px-2.5 py-0.5 text-[11px] text-secondary"
                    >
                      {topic}
                    </span>
                  ))}
                </div>
              </div>
            </RevealOnScroll>
          </div>
        </div>
      </section>
    </>
  );
}
