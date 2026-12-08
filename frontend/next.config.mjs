/** @type {import('next').NextConfig} */
// The desktop app (desktop/build) sets NEXT_DESKTOP_BUILD=1 to get a
// self-contained server (.next/standalone) that runs with a plain node binary.
const desktop = process.env.NEXT_DESKTOP_BUILD === "1";

const nextConfig = {
  ...(desktop ? { output: "standalone" } : {}),
  async rewrites() {
    return [
      {
        source: "/agent-api/:path*",
        destination: "http://127.0.0.1:8000/:path*",
      },
      {
        source: "/api/v1/:path*",
        destination: "http://127.0.0.1:8000/api/v1/:path*",
      },
      {
        source: "/outputs/:path*",
        destination: "http://127.0.0.1:8000/outputs/:path*",
      },
      {
        source: "/ws-api/:path*",
        destination: "http://127.0.0.1:8000/:path*",
      },
    ];
  },
  images: {
    // No sharp binary is shipped with the desktop app, so skip optimization there.
    unoptimized: desktop,
    remotePatterns: [
      {
        protocol: "https",
        hostname: "**",
      },
    ],
  },
  reactStrictMode: false,
  typescript: {
    ignoreBuildErrors: true,
  },
};

export default nextConfig;
