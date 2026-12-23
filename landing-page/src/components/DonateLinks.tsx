import Image from "next/image";
import { ArrowUpRight } from "lucide-react";
import { DONATE_URL, SAWERIA_URL } from "@/lib/public-links";

const DONATE_OPTIONS = [
  { id: "sociabuzz", name: "SociaBuzz", href: DONATE_URL, qr: "/donasi/sociabuzz-qr.svg" },
  { id: "saweria", name: "Saweria", href: SAWERIA_URL, qr: "/donasi/saweria-qr.svg" },
] as const;

/** Link traktir. QR hanya di layar lebar: di HP cukup tombol yang langsung membuka halaman. */
export function DonateLinks() {
  return (
    <div className="home-frame home-frame-soft bg-white p-4 sm:p-5">
      <p className="border-[1px] border-[#FECDD3] bg-[#FFF1F2] px-3 py-2 text-[13px] font-medium leading-snug text-[#9F1239]">
        Mulai dari Rp10rb aja udah bikin developer Mira senang. Makasih udah support!
      </p>
      <p className="mt-4 font-mono text-[10.5px] uppercase tracking-[0.14em] text-secondary">
        Pilih tempat traktir
      </p>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {DONATE_OPTIONS.map(({ id, name, href, qr }) => (
          <div key={id} className="flex flex-col bg-surface-alt p-3 shadow-[inset_0_0_0_2px_#CFE2EE]">
            <div className="hidden bg-white p-3 shadow-[inset_0_0_0_2px_#CFE2EE] lg:block">
              <Image
                src={qr}
                alt={`Kode QR halaman traktir Mira di ${name}`}
                width={150}
                height={150}
                unoptimized
                className="mx-auto h-[150px] w-[150px]"
              />
            </div>
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex min-h-[44px] items-center justify-center gap-1.5 whitespace-nowrap bg-white px-3 text-[13px] font-medium text-foreground shadow-[0_0_0_2px_#072033,3px_3px_0_0_#0369A1] transition-all duration-200 hover:-translate-x-px hover:-translate-y-px hover:bg-[#072033] hover:text-white lg:mt-3"
            >
              Traktir di {name}
              <ArrowUpRight
                className="h-4 w-4 shrink-0 text-secondary transition-colors group-hover:text-[#7DD3FC]"
                aria-hidden="true"
              />
            </a>
          </div>
        ))}
      </div>
      <p className="mt-3 text-[12px] leading-[1.6] text-secondary">
        <span className="hidden lg:inline">Scan pakai kamera HP atau klik tombolnya. </span>
        Pembayaran diproses di SociaBuzz atau Saweria (QRIS, e-wallet, transfer bank).
      </p>
    </div>
  );
}
