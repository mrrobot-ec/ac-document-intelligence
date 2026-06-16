import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Emit a minimal standalone server bundle (.next/standalone/server.js) with only
  // the traced node_modules, so the production Docker image stays small.
  output: "standalone",
};

export default nextConfig;
