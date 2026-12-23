import Image from "next/image";
import Link from "next/link";
import { BookOpen, Check, Clock } from "lucide-react";
import { ParallaxHero } from "./HomeParallax";
import { InstallAppButton } from "./InstallAppButton";
import { DEMO_TASKS } from "@/data/demo-data";

const PORTALS = [
  { name: "MyBest", host: "elearning.bsi.ac.id" },
  { name: "SIAKAD", host: "students.bsi.ac.id" },
  { name: "Ujian Online", host: "ujiankampusa.bsi.ac.id" },
  { name: "Perpustakaan", host: "elibrary.bsi.ac.id" },
  { name: "Berita Kampus", host: "news.bsi.ac.id" },
  { name: "Repository", host: "repository.bsi.ac.id" },
  { name: "E-Journal", host: "ejournal.bsi.ac.id" },
];

const WEEK_DAYS = ["Sen", "Sel", "Rab", "Kam", "Jum"];
const ATTENDANCE_BLOCKS = [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0];
const PENDING_TASK = DEMO_TASKS[0];
const DONE_TASK = DEMO_TASKS[1];

function PixelShore() {
  return (
    <div className="relative z-10 h-10 w-full sm:h-14" aria-hidden="true">
      <svg
        className="absolute bottom-0 left-0 h-full w-full"
        viewBox="0 0 1440 56"
        preserveAspectRatio="none"
      >
        <path
          d="M0 24 H120 V16 H240 V24 H360 V18 H480 V26 H600 V16 H720 V24 H840 V18 H960 V26 H1080 V16 H1200 V24 H1320 V18 H1440 V56 H0 Z"
          fill="#CFE2EE"
          opacity="0.85"
        />
        <path
          d="M0 44 H120 V38 H240 V44 H360 V40 H480 V46 H600 V38 H720 V44 H840 V40 H960 V46 H1080 V38 H1200 V44 H1320 V40 H1440 V56 H0 Z"
          fill="#F7FAFC"
        />
      </svg>
    </div>
  );
}

export function Hero() {
  return (
    <>
      <ParallaxHero
        className="relative overflow-hidden bg-[#072033] pb-0 pt-[112px] sm:pt-[124px] lg:pt-[140px]"
        ariaLabelledBy="hero-title"
      >
        <div
          data-parallax-bg
          className="pointer-events-none absolute -inset-[8%] origin-center will-change-transform"
          aria-hidden="true"
        >
          <Image
            src="/images/hero-ocean-muara.webp"
            alt=""
            fill
            priority
            fetchPriority="high"
            sizes="100vw"
            className="select-none object-cover object-center"
            aria-hidden="true"
          />
        </div>

        <div
          className="pointer-events-none absolute inset-0"
          aria-hidden="true"
          style={{
            backgroundImage: [
              "linear-gradient(90deg, rgba(7, 32, 51, 0.95) 0%, rgba(7, 32, 51, 0.86) 46%, rgba(7, 32, 51, 0.58) 100%)",
              "linear-gradient(to bottom, rgba(7, 32, 51, 0.58) 0%, rgba(7, 32, 51, 0.1) 32%, rgba(7, 32, 51, 0.5) 100%)",
            ].join(", "),
          }}
        />

        <div
          data-parallax-fg
          className="relative z-10 mx-auto w-full max-w-7xl px-5 will-change-transform sm:px-6 lg:px-8"
        >
          <div className="grid gap-12 pb-14 lg:grid-cols-[1.14fr_0.86fr] lg:items-end lg:gap-16 lg:pb-20">
            <div className="stagger-rise min-w-0 max-w-[44rem]">
              <h1
                id="hero-title"
                className="font-home-display text-[clamp(2.3rem,4.4vw,3.6rem)] font-bold leading-[1.02] tracking-[-0.03em] text-white"
              >
                Satu dashboard
                <span className="block">untuk MyBest, SIAKAD,</span>
                <span className="block text-[#7DD3FC]">dan portal UBSI.</span>
              </h1>

              <p className="mt-6 max-w-[31rem] text-[14.5px] leading-[1.75] text-[#DCEBF5] sm:text-[16px]">
                Mira dari Muara AI menyatukan tujuh layanan kampus UBSI (BSI), dari MyBest,
                SIAKAD, dan Ujian Online sampai E-Journal, di satu tampilan. Cek jadwal, absen,
                tugas, ujian, sampai nilai cukup sekali login.
              </p>

              <div className="mt-8 flex flex-col gap-3 min-[440px]:flex-row min-[440px]:flex-wrap min-[440px]:items-center">
                <Link href="/login" className="home-btn home-btn-light">
                  Masuk ke Dashboard
                </Link>
                <InstallAppButton className="home-btn home-btn-outline-light" />
              </div>

              <div className="mt-4">
                <Link
                  href="/demo"
                  className="inline-flex min-h-[40px] items-center text-[13px] font-medium text-[#BAE6FD] underline decoration-[#7DD3FC]/60 underline-offset-4 transition-colors hover:text-white"
                >
                  Coba demo dashboard tanpa login
                </Link>
              </div>
            </div>

            <aside className="min-w-0" aria-label="Tujuh portal kampus UBSI yang terhubung ke Mira">
              <div className="lg:border-l-[2px] lg:border-white/20 lg:pl-8">
                <div className="flex items-baseline justify-between gap-4 border-b-[2px] border-white/25 pb-3">
                  <h2 className="font-home-display text-[18px] font-bold leading-tight text-white sm:text-[20px]">
                    Tujuh portal, satu login
                  </h2>
                </div>

                <ol className="divide-y-[1px] divide-white/15">
                  {PORTALS.map((portal, index) => (
                    <li
                      key={portal.name}
                      className="flex items-baseline gap-3 py-2.5 sm:py-3"
                    >
                      <span className="w-5 shrink-0 font-mono text-[10.5px] tabular-nums text-[#7DD3FC]">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      <span className="text-[14px] font-medium text-white sm:text-[14.5px]">
                        {portal.name}
                      </span>
                      <span className="ml-auto break-all text-right font-mono text-[10.5px] text-[#9CC6E0]">
                        {portal.host}
                      </span>
                    </li>
                  ))}
                </ol>

                <p className="mt-4 border-t-[1px] border-white/15 pt-3 text-[12.5px] leading-[1.65] text-[#CBE0EE]">
                  Dari absen dan tugas harian sampai arsip skripsi, semua diambil dari portal resmi
                  yang sama.
                </p>
              </div>
            </aside>
          </div>
        </div>

        <PixelShore />
      </ParallaxHero>

      <section
        id="fitur"
        className="relative border-b-[1px] border-stroke bg-background py-14 scroll-mt-24 sm:py-20 lg:py-24"
        aria-labelledby="fitur-title"
      >
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="mb-8 flex flex-col gap-5 lg:mb-12 lg:flex-row lg:items-end lg:justify-between">
            <div className="max-w-2xl">
              <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#0369A1]">
                Fitur utama
              </p>
              <h2
                id="fitur-title"
                className="font-home-display mt-2 text-[clamp(1.8rem,3.4vw,2.5rem)] font-bold leading-[1.1] tracking-[-0.02em] text-foreground"
              >
                Semua urusan kuliah, satu layar.
              </h2>
              <p className="mt-3 text-[14px] leading-[1.75] text-secondary sm:text-[15px]">
                Dari agenda harian sampai arsip skripsi, Mira merangkum tujuh portal kampus UBSI
                supaya kamu langsung lihat hal yang perlu dikerjakan hari ini.
              </p>
            </div>
            <Link
              href="/demo"
              className="home-btn home-btn-ghost-dark shrink-0 self-start lg:self-auto"
            >
              Lihat demo dashboard
            </Link>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:gap-5">
            {/* 02: MyBest */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 sm:p-6 lg:col-span-7">
              <div className="md:grid md:grid-cols-[1.05fr_0.95fr] md:gap-5">
                <div className="min-w-0">
                  <div className="flex items-center justify-between gap-3">
                    <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                      02
                    </span>
                    <span className="bg-[#EAF3F9] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] text-[#0369A1]">
                      MyBest
                    </span>
                  </div>
                  <h3 className="font-home-display mt-4 text-[21px] font-bold leading-[1.2] tracking-[-0.015em] text-foreground sm:text-[24px]">
                    MyBest: Tugas &amp; Kuis
                  </h3>
                  <p className="mt-2.5 text-[13.5px] leading-[1.75] text-secondary sm:text-[14px]">
                    Deadline tugas, kumpulkan lembar tugas, kerjakan kuis termasuk essay, ikut
                    forum diskusi, dan unduh 5 paket bahan ajar resmi: Slide, Modul, Silabus, RPS,
                    RTM.
                  </p>
                  <div className="mt-4 flex flex-wrap gap-1.5">
                    {["Tugas", "Kuis CBT", "Forum diskusi", "5 bahan ajar"].map((item) => (
                      <span
                        key={item}
                        className="border-[1px] border-stroke bg-surface-alt px-2.5 py-1 text-[11px] text-secondary"
                      >
                        {item}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="mt-5 flex min-w-0 flex-col bg-[#F0F7FB] p-3 shadow-[inset_0_0_0_2px_#CFE2EE] md:mt-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-secondary">
                      Antrean tugas
                    </span>
                    <span className="font-mono text-[10px] text-[#0369A1]">1 menunggu</span>
                  </div>

                  <div className="mt-2.5 bg-white p-2.5 shadow-[inset_4px_0_0_0_#0369A1]">
                    <div className="flex items-start gap-2">
                      <span
                        className="mt-0.5 h-4 w-4 shrink-0 bg-white shadow-[0_0_0_2px_#0369A1]"
                        aria-hidden="true"
                      />
                      <div className="min-w-0">
                        <p className="font-mono text-[10px] text-[#0369A1]">{PENDING_TASK.kode}</p>
                        <p className="mt-0.5 text-[12px] font-medium leading-snug text-foreground">
                          Tugas 3: Desain ERD &amp; Normalisasi Database
                        </p>
                        <p className="mt-1 font-mono text-[10px] text-[#BE123C]">
                          {PENDING_TASK.deadline}
                        </p>
                      </div>
                    </div>
                  </div>

                  <div className="mt-2 flex items-start gap-2 bg-white p-2.5 shadow-[inset_0_0_0_2px_#CFE2EE]">
                    <span
                      className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center bg-[#0F766E] text-white"
                      aria-hidden="true"
                    >
                      <Check className="h-3 w-3" />
                    </span>
                    <div className="min-w-0">
                      <p className="truncate text-[11.5px] font-medium text-secondary">
                        {DONE_TASK.judul}
                      </p>
                      <p className="mt-0.5 font-mono text-[10px] text-[#0F766E]">
                        Sudah dikumpulkan
                      </p>
                    </div>
                  </div>

                  <div className="mt-2 flex items-center justify-between gap-2 bg-[#072033] px-2.5 py-2 text-white">
                    <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium">
                      <BookOpen className="h-3.5 w-3.5 text-[#7DD3FC]" aria-hidden="true" />
                      5 paket bahan ajar siap unduh
                    </span>
                    <span className="font-mono text-[10px] text-[#9CC6E0]">PDF</span>
                  </div>

                  <div className="mt-auto flex items-center justify-between gap-2 pt-3">
                    <span className="font-mono text-[10px] text-secondary">Progres tugas</span>
                    <span className="font-mono text-[10px] text-foreground">2 / 3 selesai</span>
                  </div>
                  <div className="mt-1.5 grid grid-cols-6 gap-1" aria-hidden="true">
                    {[1, 1, 1, 0, 0, 0].map((on, index) => (
                      <span
                        key={index}
                        className={`h-2 ${on ? "bg-[#0369A1]" : "bg-[#CFE2EE]"}`}
                      />
                    ))}
                  </div>
                </div>
              </div>
            </article>

            {/* 01: jadwal kuliah */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 sm:p-6 lg:col-span-5">
              <div className="flex items-center justify-between gap-3">
                <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                  01
                </span>
                <span className="bg-[#EAF3F9] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] text-[#0369A1]">
                  MyBest
                </span>
              </div>
              <h3 className="font-home-display mt-4 text-[19px] font-bold leading-[1.2] tracking-[-0.01em] text-foreground">
                Jadwal Kuliah
              </h3>
              <p className="mt-2 text-[13px] leading-[1.7] text-secondary">
                Jadwal mingguan dari MyBest, lengkap dengan ruang, jam, dan nama dosen pengampu.
              </p>

              <div className="mt-4 bg-[#F0F7FB] p-3 shadow-[inset_0_0_0_2px_#CFE2EE]">
                <div className="grid grid-cols-5 gap-1.5">
                  {WEEK_DAYS.map((day, index) => (
                    <div key={day} className="min-w-0">
                      <p
                        className={`text-center font-mono text-[10px] uppercase ${
                          index === 1 ? "text-[#0369A1]" : "text-secondary"
                        }`}
                      >
                        {day}
                      </p>
                      <div className="mt-1.5 flex h-14 flex-col gap-1 bg-white p-1 shadow-[inset_0_0_0_1px_#CFE2EE]">
                        <span
                          className={`block w-full ${
                            index === 0
                              ? "h-3 bg-[#9CC6E0]"
                              : index === 1
                                ? "h-5 bg-[#0369A1]"
                                : index === 3
                                  ? "h-4 bg-[#CFE2EE]"
                                  : "hidden"
                          }`}
                        />
                        {index === 1 ? <span className="block h-3 w-2/3 bg-[#7DD3FC]" /> : null}
                        {index === 4 ? <span className="block h-4 w-full bg-[#CFE2EE]" /> : null}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-2.5 flex items-center justify-between gap-2 bg-white px-2.5 py-2 shadow-[inset_0_0_0_2px_#CFE2EE]">
                  <div className="min-w-0">
                    <p className="truncate text-[11.5px] font-medium text-foreground">
                      Basis Data Lanjut
                    </p>
                    <p className="font-mono text-[10px] text-secondary">
                      10:45 - 13:15 · R. 204
                    </p>
                  </div>
                  <Clock className="h-3.5 w-3.5 shrink-0 text-[#0369A1]" aria-hidden="true" />
                </div>
              </div>
            </article>

            {/* 03: presensi */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 sm:p-6 lg:col-span-4">
              <div className="flex items-center justify-between gap-3">
                <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                  03
                </span>
                <span className="bg-[#EAF3F9] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.1em] text-[#0369A1]">
                  Presensi
                </span>
              </div>
              <h3 className="font-home-display mt-4 text-[19px] font-bold leading-[1.2] tracking-[-0.01em] text-foreground">
                Presensi Real-time
              </h3>
              <p className="mt-2 text-[13px] leading-[1.7] text-secondary">
                Presensi kehadiran dengan verifikasi rekap otomatis dari server, plus isi
                kuesioner presensi langsung dari Mira.
              </p>

              <div className="mt-4 bg-[#F0F7FB] p-3 shadow-[inset_0_0_0_2px_#CFE2EE]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-secondary">
                    Rekap server
                  </span>
                  <span className="inline-flex items-center gap-1 bg-white px-2 py-0.5 font-mono text-[10px] text-[#0F766E]">
                    <span className="h-1.5 w-1.5 bg-[#0F766E]" aria-hidden="true" />
                    Sinkron
                  </span>
                </div>
                <div className="mt-2 grid grid-cols-8 gap-1" aria-hidden="true">
                  {ATTENDANCE_BLOCKS.map((on, index) => (
                    <span
                      key={index}
                      className={`h-4 ${on ? "bg-[#0369A1]" : "bg-[#CFE2EE]"}`}
                    />
                  ))}
                </div>
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  <span className="bg-white px-2 py-1 font-mono text-[10px] text-[#0369A1] shadow-[inset_0_0_0_1px_#CFE2EE]">
                    Catat presensi
                  </span>
                  <span className="bg-white px-2 py-1 font-mono text-[10px] text-secondary shadow-[inset_0_0_0_1px_#CFE2EE]">
                    Kuesioner
                  </span>
                </div>
              </div>
            </article>

            {/* 04: ujian dan nilai */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 lg:col-span-4">
              <div className="flex items-center justify-between gap-3">
                <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                  04
                </span>
                <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-secondary">
                  Akademik
                </span>
              </div>
              <h3 className="font-home-display mt-4 text-[18px] font-bold leading-[1.2] tracking-[-0.01em] text-foreground">
                Ujian Online &amp; Nilai
              </h3>
              <p className="mt-2 flex-1 text-[13px] leading-[1.7] text-secondary">
                Ujian hari ini dengan jam server portal, bukti ujian PDF, nilai UTS, UAS, dan HER,
                KHS, KRS, serta IPK.
              </p>
              <div className="mt-4 flex flex-wrap gap-1.5">
                {["Ujian", "UTS", "UAS", "HER", "KHS", "KRS", "IPK"].map((label) => (
                  <span
                    key={label}
                    className="bg-[#EAF3F9] px-2 py-1 font-mono text-[10px] text-[#0369A1]"
                  >
                    {label}
                  </span>
                ))}
              </div>
              <div className="mt-3 flex items-center justify-between gap-2 bg-[#072033] p-2.5 text-white">
                <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#9CC6E0]">
                  KHS · KRS · Bukti ujian
                </span>
                <span className="bg-white/10 px-2 py-1 font-mono text-[10px] text-[#CBE0EE]">
                  PDF
                </span>
              </div>
            </article>

            {/* 05: perpustakaan, riset, jurnal */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 lg:col-span-4">
              <div className="flex items-center justify-between gap-3">
                <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                  05
                </span>
                <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-secondary">
                  Riset
                </span>
              </div>
              <h3 className="font-home-display mt-4 text-[18px] font-bold leading-[1.2] tracking-[-0.01em] text-foreground">
                Perpustakaan, Riset &amp; Jurnal
              </h3>
              <p className="mt-2 flex-1 text-[13px] leading-[1.7] text-secondary">
                Katalog buku OPAC dan akun perpustakaan, repository skripsi dan riset, serta
                artikel 23 jurnal ilmiah UBSI.
              </p>
              <div className="mt-4 grid grid-cols-3 gap-1.5" aria-hidden="true">
                {[
                  { label: "OPAC", tone: "bg-[#0369A1]" },
                  { label: "Repo", tone: "bg-[#163A55]" },
                  { label: "Jurnal", tone: "bg-[#5FA3CC]" },
                ].map((item) => (
                  <span
                    key={item.label}
                    className={`flex h-12 items-end justify-center pb-1.5 font-mono text-[9.5px] uppercase tracking-[0.06em] text-white ${item.tone}`}
                  >
                    {item.label}
                  </span>
                ))}
              </div>
            </article>

            {/* 06: notifikasi */}
            <article className="home-frame home-frame-soft home-lift flex flex-col p-5 sm:p-6 lg:col-span-12 lg:flex-row lg:items-center lg:justify-between lg:gap-10">
              <div className="max-w-xl">
                <div className="flex items-center justify-between gap-3 lg:justify-start">
                  <span className="font-mono text-[11px] font-bold tracking-[0.14em] text-[#0369A1]">
                    06
                  </span>
                  <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-secondary lg:ml-2">
                    Pengingat
                  </span>
                </div>
                <h3 className="font-home-display mt-4 text-[19px] font-bold leading-[1.2] tracking-[-0.01em] text-foreground">
                  Notifikasi Pengingat
                </h3>
                <p className="mt-2 text-[13px] leading-[1.7] text-secondary">
                  Pengingat kelas dan tugas, nilai keluar, jadwal ujian, serta pengumuman SIAKAD
                  langsung ke HP, Discord, atau Telegram.
                </p>
              </div>
              <div className="mt-4 min-w-0 flex-1 space-y-1.5 lg:mt-0 lg:max-w-2xl">
                <div className="flex items-center gap-2 bg-[#EAF3F9] px-2.5 py-2">
                  <span className="h-2 w-2 shrink-0 bg-[#0369A1]" aria-hidden="true" />
                  <span className="truncate text-[11.5px] text-foreground">
                    Kelas Basis Data Lanjut mulai 15 menit lagi
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {["PWA Push", "Discord", "Telegram"].map((channel) => (
                    <span
                      key={channel}
                      className="bg-[#072033] px-2 py-1 font-mono text-[10px] text-white"
                    >
                      {channel}
                    </span>
                  ))}
                </div>
              </div>
            </article>
          </div>
        </div>
      </section>
    </>
  );
}
