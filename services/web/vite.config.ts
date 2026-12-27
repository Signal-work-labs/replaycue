import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { LandingPage } from "./src/pages/LandingPage";
import { PublicShell } from "./src/components/PublicShell";

// Generate real, visible landing content from the same components the browser
// renders. Never render App/AuthProvider here: no workspace/session information
// can enter the static output. The existing createRoot replaces it when the
// hash-routed app starts (regardless of route or authentication state).
const prerenderPublicLanding = {
  name: "prerender-public-landing",
  transformIndexHtml: {
    order: "pre" as const,
    handler(html: string) {
      const brand = createElement(
        "a",
        { className: "brand", href: "#/" },
        createElement("img", {
          className: "brand-mark",
          src: "/src/assets/replaycue-mark.svg?no-inline",
          alt: "",
          width: 34,
          height: 34,
        }),
        "ReplayCue",
      );
      const markup = renderToStaticMarkup(
        createElement(PublicShell, { brand, children: createElement(LandingPage) }),
      );
      const marker = '<div id="root"></div>';
      if (!html.includes(marker)) throw new Error("Missing ReplayCue prerender root");
      return html.replace(marker, `<div id="root">${markup}<noscript><p class="meta">JavaScript is required to sign in to a workspace.</p></noscript></div>`);
    },
  },
};

const apiTarget = process.env.VITE_API_ORIGIN || "http://localhost:8000";

export default defineConfig({
  plugins: [react(), prerenderPublicLanding],
  server: {
    port: 5173,
    proxy: {
      "/v1": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/auth": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/health": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "../api/src/callsight/static",
    emptyOutDir: true,
  },
});
