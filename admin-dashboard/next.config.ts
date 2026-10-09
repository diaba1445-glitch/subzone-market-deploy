import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "images.unsplash.com",
      },
      {
        protocol: "https",
        hostname: "*.telegram.org",
      },
      {
        protocol: "https",
        hostname: "t.me",
      },
    ],
  },
  async redirects() {
    return [
      {
        source: "/wallet",
        destination: "/market/wallet",
        permanent: false,
      },
      {
        source: "/rewards",
        destination: "/market/account",
        permanent: false,
      },
      {
        source: "/account",
        destination: "/market/account",
        permanent: false,
      },
      {
        source: "/tickets",
        destination: "/market/tickets",
        permanent: false,
      },
    ];
  },
};

export default nextConfig;
