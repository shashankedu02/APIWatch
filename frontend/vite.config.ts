import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// A strict Content-Security-Policy is added to the BUILT page only: the dev server needs inline scripts for hot reload.
const csp = (): Plugin => ({
  name: "csp-meta",
  apply: "build",
  transformIndexHtml: (html) =>
    html.replace(
      "<head>",
      `<head><meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'" />`,
    ),
});

export default defineConfig({
  plugins: [react(), csp()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
