import type { NextConfig } from "next";

const API_ORIGIN = process.env.SMARTSERVE_API_ORIGIN ?? "http://127.0.0.1:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  // The floating dev-tools button overlaps the UI and its label ("…Dev Tools") collides with form labels in tests.
  devIndicators: false,
  // Live operational UI: data is fetched client-side and refreshed via SSE hints.
  cacheComponents: false,
  // SSE (text/event-stream) is proxied through /api/*; gzip buffers the stream so
  // EventSource never sees events. Compression belongs to the reverse proxy/CDN anyway.
  compress: false,
  // Tailwind v4 is compiled by its Turbopack loader (Next 16.5: not automatic). Without this
  // rule `@import "tailwindcss"` is dropped and every page ships unstyled.
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"] },
    },
  },
  // Same-origin proxy so httpOnly cookies + CSRF double-submit work without CORS.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
