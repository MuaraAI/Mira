import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { ImageResponse } from "next/og";

export const alt = "Mira: Satu login untuk 7 layanan kampus UBSI";
export const size = {
  width: 1200,
  height: 630,
};
export const contentType = "image/png";

const SERVICES = ["SIAKAD", "MyBest", "Ujian Online", "Perpustakaan", "Berita", "Repository", "E-Journal"];

// next/og (Satori) tidak membaca woff2: font OG memakai salinan TTF lokal di og-assets/.
const asset = (name: string) => readFile(join(process.cwd(), "src/app/og-assets", name));
const png = (buf: Buffer) => `data:image/png;base64,${buf.toString("base64")}`;

export default async function Image() {
  const [display, body, mono, logo, mura] = await Promise.all([
    asset("SpaceGrotesk-Bold.ttf"),
    asset("Inter-Medium.ttf"),
    asset("JetBrainsMono-Medium.ttf"),
    asset("logo.png"),
    asset("mura.png"),
  ]);

  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", backgroundColor: "#F7FAFC", fontFamily: "Inter" }}>
        {/* Kiri: pesan utama */}
        <div style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", width: 760, padding: "56px 0 56px 72px" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={png(logo)} width={56} height={56} alt="" style={{ borderRadius: 28 }} />
            <div style={{ display: "flex", flexDirection: "column" }}>
              <span style={{ fontFamily: "Space Grotesk", fontSize: 30, color: "#072033", lineHeight: 1 }}>Mira</span>
              <span style={{ fontFamily: "JetBrains Mono", fontSize: 14, color: "#0369A1", letterSpacing: 3, marginTop: 6 }}>
                BY MUARA AI
              </span>
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column" }}>
            <span style={{ fontFamily: "JetBrains Mono", fontSize: 16, color: "#0369A1", letterSpacing: 3, marginBottom: 18 }}>
              PLATFORM AKADEMIK MAHASISWA UBSI
            </span>
            <span style={{ fontFamily: "Space Grotesk", fontSize: 54, color: "#072033", lineHeight: 1.08, letterSpacing: -1.5, maxWidth: 660 }}>
              Satu login untuk semua layanan kampus.
            </span>
            <span style={{ fontSize: 22, color: "#3B5A70", lineHeight: 1.45, marginTop: 20, maxWidth: 620 }}>
              Jadwal, tugas, presensi, nilai, dan ujian di satu dashboard. Bisa dipasang di HP seperti aplikasi.
            </span>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 10, maxWidth: 660 }}>
            {SERVICES.map((s) => (
              <span
                key={s}
                style={{
                  fontFamily: "JetBrains Mono",
                  fontSize: 16,
                  color: "#072033",
                  backgroundColor: "#FFFFFF",
                  border: "2px solid #072033",
                  padding: "6px 12px",
                }}
              >
                {s}
              </span>
            ))}
          </div>
        </div>

        {/* Kanan: panel laut malam dengan maskot */}
        <div style={{ display: "flex", flex: 1, padding: "40px 40px 40px 0" }}>
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "space-between",
              width: "100%",
              backgroundColor: "#072033",
              border: "2px solid #072033",
              boxShadow: "10px 10px 0 #0369A1",
              padding: "28px 24px",
            }}
          >
            <div style={{ display: "flex", width: "100%", justifyContent: "space-between", fontFamily: "JetBrains Mono", fontSize: 14, color: "#9CC6E0", letterSpacing: 2 }}>
              <span>PWA</span>
              <span>REST API</span>
              <span>MCP</span>
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={png(mura)} width={300} height={300} alt="" />
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
              <span style={{ fontFamily: "JetBrains Mono", fontSize: 20, color: "#FFFFFF" }}>mira.muaraai.com</span>
              <span style={{ fontSize: 14, color: "#9CC6E0", marginTop: 6 }}>Gratis · Open source AGPL-3.0</span>
            </div>
          </div>
        </div>
      </div>
    ),
    {
      ...size,
      fonts: [
        { name: "Space Grotesk", data: display, weight: 700, style: "normal" },
        { name: "Inter", data: body, weight: 500, style: "normal" },
        { name: "JetBrains Mono", data: mono, weight: 500, style: "normal" },
      ],
    }
  );
}
