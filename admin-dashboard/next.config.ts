import type { NextConfig } from "next";

const nextConfig: NextConfig = {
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
        source: "/orders",
        destination: "/market/orders",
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
