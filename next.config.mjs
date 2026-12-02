/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  distDir: process.env.GOVERNED_RAG_PROFILE === "operation08" ? ".next-operation08" : ".next",
  reactStrictMode: true,
};

export default nextConfig;
