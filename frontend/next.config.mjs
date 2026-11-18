/** @type {import('next').NextConfig} */
const nextConfig = {
  // ZAP 10037: don't advertise the framework.
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" }, // ZAP 10021
          { key: "X-Frame-Options", value: "DENY" }, // ZAP 10020, for browsers without frame-ancestors
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
