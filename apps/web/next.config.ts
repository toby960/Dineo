import type { NextConfig } from "next";

const API_ORIGIN = process.env.SMARTSERVE_API_ORIGIN ?? "http://127.0.0.1:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  // Live operational UI: data is fetched client-side and refreshed via SSE hints.
  cacheComponents: false,
  // SSE (text/event-stream) is proxied through /api/*; gzip buffers the stream so
  // EventSource never sees events. Compression belongs to the reverse proxy/CDN anyway.
  compress: false,
  // Same-origin proxy so httpOnly cookies + CSRF double-submit work without CORS.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
