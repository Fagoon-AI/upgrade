/** @type {import('next').NextConfig} */
// The desktop app (desktop/build) sets NEXT_DESKTOP_BUILD=1 to get a
// self-contained server (.next/standalone) that runs with a plain node binary.
const desktop = process.env.NEXT_DESKTOP_BUILD === "1";
// Where the Upgrade backend listens. Read when the server starts (dev) or when
// the app is built (the rewrites are written into the build).
const backend = (process.env.UPGRADE_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig = {
  ...(desktop ? { output: "standalone" } : {}),
  async rewrites() {
    return [
      {
        source: "/agent-api/:path*",
        destination: `${backend}/:path*`,
      },
      {
        source: "/api/v1/:path*",
        destination: `${backend}/api/v1/:path*`,
      },
      {
        source: "/outputs/:path*",
        destination: `${backend}/outputs/:path*`,
      },
      {
        source: "/ws-api/:path*",
        destination: `${backend}/:path*`,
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
