/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  distDir: process.env.GOVERNED_RAG_UI_BUILD === "public-corpus" ? ".next-public-corpus" :
    process.env.GOVERNED_RAG_UI_BUILD === "engineering" ? ".next-engineering" :
    process.env.GOVERNED_RAG_UI_BUILD === "operation10a" ? ".next-operation10a" :
    process.env.GOVERNED_RAG_UI_BUILD === "operation09d" ? ".next-operation09d" :
    process.env.GOVERNED_RAG_UI_BUILD === "operation09" ? ".next-operation09" :
    process.env.GOVERNED_RAG_PROFILE === "operation08" ? ".next-operation08" : ".next",
  reactStrictMode: true,
};

export default nextConfig;
