import Link from "next/link";
import { ArrowRight, ArrowUpRight } from "lucide-react";
import { FAQ } from "@/lib/site";
import { FaqAccordion } from "./FaqAccordion";
import { RevealOnScroll } from "./HomeParallax";

/** FAQ publik: dibaca manusia, mesin pencari, dan AI search lewat teks biasa serta JSON-LD FAQPage. */
export function Faq() {
  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: FAQ.map(({ q, a }) => ({
      "@type": "Question",
      name: q,
      acceptedAnswer: { "@type": "Answer", text: a },
    })),
  };

  return (
    <>
      <section
        id="faq"
        className="bg-background py-14 scroll-mt-24 sm:py-20 lg:py-24"
        aria-labelledby="faq-title"
      >
        <div className="mx-auto grid max-w-7xl gap-8 px-4 sm:gap-10 sm:px-6 lg:grid-cols-[0.75fr_1.25fr] lg:gap-16 lg:px-8">
          <div className="lg:sticky lg:top-28 lg:self-start">
            <RevealOnScroll>
              <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#0369A1]">
                Tanya jawab
              </p>
              <h2
                id="faq-title"
                className="font-home-display mt-2 text-[clamp(1.8rem,3.2vw,2.5rem)] font-bold leading-[1.1] tracking-[-0.02em] text-foreground"
              >
                Sering ditanyakan
              </h2>
              <p className="mt-3 max-w-sm text-[13.5px] leading-[1.75] tracking-[0.012em] text-secondary sm:mt-4 sm:text-[14.5px]">
                Jawaban ringkas tentang akses kampus, keamanan akun, dan cara kerja Mira.
              </p>
              <a
                href="mailto:admin@muaraai.com"
                className="mt-4 inline-flex min-h-[44px] items-center gap-1.5 text-[13px] font-medium tracking-[0.012em] text-[#0369A1] underline underline-offset-4 transition-colors hover:text-[#075985] sm:mt-5"
              >
                Hubungi tim Muara AI
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            </RevealOnScroll>
          </div>

          <RevealOnScroll delayMs={60}>
            <FaqAccordion items={FAQ} />
          </RevealOnScroll>
        </div>
      </section>

      <section className="relative overflow-hidden bg-[#072033] py-12 sm:py-16" aria-labelledby="cta-title">
        <div className="relative z-10 mx-auto flex max-w-7xl flex-col gap-6 px-4 sm:px-6 lg:flex-row lg:items-center lg:justify-between lg:px-8">
          <div className="max-w-2xl">
            <p className="font-mono text-[11px] font-bold uppercase tracking-[0.16em] text-[#7DD3FC]">
              Mulai sekarang
            </p>
            <h2
              id="cta-title"
              className="font-home-display mt-2 text-[clamp(1.65rem,3vw,2.3rem)] font-bold leading-[1.12] tracking-[-0.02em] text-white"
            >
              Satu login, seluruh kampus dalam satu layar.
            </h2>
            <p className="mt-2.5 text-[13.5px] leading-[1.7] text-[#CBE0EE] sm:text-[14.5px]">
              Masuk pakai akun MyBest atau intip dulu dashboard-nya lewat demo tanpa login.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <Link href="/login" className="home-btn home-btn-light">
              Masuk ke Dashboard
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
            <Link href="/demo" className="home-btn home-btn-outline-light">
              Coba lihat demo
            </Link>
          </div>
        </div>
      </section>

      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />
    </>
  );
}
