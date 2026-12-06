import type { NextConfig } from "next";

const agentBaseUrl = process.env.AIMS_AGENT_BASE_URL?.replace(/\/$/, "");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  async rewrites() {
    if (!agentBaseUrl) {
      return [];
    }

    return [
      {
        source: "/v1/agent/:path*",
        destination: `${agentBaseUrl}/v1/agent/:path*`,
      },
    ];
  },
};

export default nextConfig;
