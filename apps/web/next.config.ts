import type { NextConfig } from "next";

const API_ORIGIN = process.env.SMARTSERVE_API_ORIGIN ?? "http://127.0.0.1:8000";

const isDev = process.env.NODE_ENV !== "production";

/**
 * Content-Security-Policy. Next.js injects inline bootstrap scripts, so script-src needs
 * 'unsafe-inline' (no nonces in this app); development also needs 'unsafe-eval' (React
 * debugging) and a WebSocket for hot reload. Images: QR codes are data: SVGs and menu
 * photos may be any https URL. Everything else is same-origin (API is proxied under /api).
 */
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https:",
  "font-src 'self' data:",
  `connect-src 'self'${isDev ? " ws: wss:" : ""}`,
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const securityHeaders = [
  { key: "Content-Security-Policy", value: csp },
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
