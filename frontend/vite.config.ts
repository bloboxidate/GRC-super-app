import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// VITE_API_TARGET lets a second dev server talk to a different backend (used for isolated browser tests).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": process.env.VITE_API_TARGET ?? "http://localhost:8000" },
  },
});
