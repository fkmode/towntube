import type { NextConfig } from "next";

const backendUrl = (process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
// Static export (NEXT_STATIC_EXPORT=1): the UI is served by FastAPI on the same origin
// (single-service hosting such as Render free). No Next server, no /api rewrite.
const isStaticExport = process.env.NEXT_STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  ...(isStaticExport
    ? { output: "export" as const, images: { unoptimized: true } }
    : {
        // Standalone output is enabled in Docker builds (NEXT_STANDALONE=1). Local `npm run start` keeps the standard server.
        ...(process.env.NEXT_STANDALONE === "1" ? { output: "standalone" as const } : {}),
        async rewrites() {
          // Local dev: the browser only talks to localhost:3000, Next proxies /api to FastAPI.
          // Production behind Caddy: Caddy routes /api/* straight to the backend (this rewrite is unused).
          return [
            {
              source: "/api/:path*",
              destination: `${backendUrl}/api/:path*`,
            },
          ];
        },
      }),
};

export default nextConfig;
