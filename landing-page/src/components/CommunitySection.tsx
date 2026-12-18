import Image from "next/image";
import { RevealOnScroll } from "./HomeParallax";
import { COMMUNITY_LINKS } from "./SocialIcons";

const TOPICS = [
  "Diskusi seputar AI",
  "Share project dan ilmu",
  "Saran fitur untuk Mira",
  "Lapor bug Mira",
];

export function CommunitySection() {
  return (
    <section
      id="komunitas"
      className="border-b-[1px] border-stroke bg-surface-alt py-14 sm:py-20 scroll-mt-24"
      aria-labelledby="komunitas-title"
    >
      <div className="mx-auto grid max-w-7xl gap-10 px-5 sm:px-6 lg:grid-cols-[1fr_auto] lg:items-center lg:gap-14 lg:px-8">
        <RevealOnScroll className="min-w-0">
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-[#0369A1]">
            KOMUNITAS MUARA AI
          </p>
          <h2
            id="komunitas-title"
            className="font-home-display mt-1.5 text-[clamp(1.55rem,3vw,2.15rem)] leading-[1.15] tracking-[-0.01em] text-foreground"
          >
            Gabung komunitas, terbuka untuk umum
          </h2>
          <p className="mt-4 max-w-2xl text-[14px] leading-[1.75] text-secondary sm:text-[15px]">
            Siapa pun bisa join, nggak harus mahasiswa UBSI. Tempat ngobrol soal AI, pamer
            project, bagi ilmu, sampai kasih saran atau laporin masalah di Mira langsung ke
            tim pembuatnya.
          </p>

          <ul className="mt-5 flex flex-wrap gap-2">
            {TOPICS.map((topic) => (
              <li
                key={topic}
                className="rounded-[6px] border-[1px] border-stroke bg-white px-3 py-1.5 text-xs text-foreground"
              >
                {topic}
              </li>
            ))}
          </ul>

          <div className="mt-6 flex flex-wrap gap-2.5">
            {COMMUNITY_LINKS.map(({ id, name, href, icon: Icon }) => (
              <a
                key={id}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="group inline-flex min-h-[44px] items-center gap-2 rounded-[6px] border-[1px] border-[#072033] bg-white px-4 py-2 text-sm font-medium text-foreground transition-colors duration-200 hover:bg-[#072033] hover:text-white"
              >
                <Icon className="h-4 w-4 shrink-0 text-[#0369A1] transition-colors group-hover:text-[#7DD3FC]" />
                Gabung {name}
              </a>
            ))}
          </div>
        </RevealOnScroll>

        {/* QR hanya di layar lebar: di HP, tombol di atas langsung membuka WhatsApp. */}
        <RevealOnScroll delayMs={80} className="hidden lg:block">
          <figure className="w-[220px] rounded-[8px] border-[1px] border-stroke bg-white p-4 text-center">
            <Image
              src="/komunitas/whatsapp-qr.svg"
              alt="Kode QR untuk bergabung ke grup WhatsApp MuaraAI General"
              width={188}
              height={188}
              unoptimized
              className="mx-auto h-[188px] w-[188px]"
            />
            <figcaption className="mt-3 text-xs text-secondary">
              Scan pakai kamera HP untuk join grup WhatsApp
            </figcaption>
          </figure>
        </RevealOnScroll>
      </div>
    </section>
  );
}
