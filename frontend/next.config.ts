import type { NextConfig } from "next";

// Built into plain files that FastAPI serves, so normal use needs one program.
// "npm run dev" passes API calls on to FastAPI instead.
const config: NextConfig =
  process.env.NODE_ENV === "development"
    ? {
        compress: false, // compression would hold back the live progress
        skipTrailingSlashRedirect: true,
        rewrites: async () => [{ source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" }],
      }
    : { output: "export", trailingSlash: true };

export default config;
