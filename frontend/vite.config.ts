import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// A build owns only index.html and assets/. Never empty the Python package.
export default defineConfig({
  plugins: [react()],
  build: {
    target: ["es2022", "safari16"],
    outDir: "../packages/va/studio",
    emptyOutDir: false,
    rollupOptions: {
      output: {
        entryFileNames: "assets/studio.js",
        assetFileNames: "assets/[name][extname]",
      },
    },
  },
  server: {
    proxy: Object.fromEntries(
      ["/api", "/p/", "/examples/"].map((key) => [
        key,
        {
          target: "http://127.0.0.1:8765",
          changeOrigin: true,
          headers: { Origin: "http://127.0.0.1:8765" },
        },
      ]),
    ),
  },
});
