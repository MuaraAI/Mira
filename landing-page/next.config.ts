import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // pdf.js memuat modul 'canvas' hanya untuk Node; di browser tidak dipakai.
  webpack: (config) => {
    config.resolve.alias = { ...config.resolve.alias, canvas: false };
    return config;
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
          { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
          {
            key: "Content-Security-Policy",
            value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
          },
        ],
      },
      {
        source: "/dashboard",
        headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow, noarchive" }],
      },
      {
        source: "/dashboard/:path*",
        headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow, noarchive" }],
      },
      {
        source: "/sw.js",
        headers: [
          { key: "Cache-Control", value: "no-cache, no-store, must-revalidate" },
          { key: "Content-Type", value: "application/javascript; charset=utf-8" },
        ],
      },
    ];
  },
  async rewrites() {
    if (process.env.NODE_ENV === "production") return [];
    const upstream = (
      process.env.MIRA_DEV_PROXY_TARGET || "https://api.muaraai.com/v1/mira"
    ).replace(/\/+$/, "");
    return [
      {
        source: "/_mira_api/:path*",
        destination: `${upstream}/:path*`,
      },
    ];
  },
  async redirects() {
    return [
      {
        // Lapor celah keamanan secara privat lewat GitHub Security Advisories.
        source: "/security",
        destination: "https://github.com/MuaraAI/Mira/security/advisories/new",
        permanent: false,
      },
      {
        source: "/:path*",
        has: [
          {
            type: "host",
            value: "ubsi-api.muaraai.com",
          },
        ],
        destination: "https://mira.muaraai.com/:path*",
        permanent: true, // HTTP 308 Permanent Redirect
      },
    ];
  },
};

export default nextConfig;
