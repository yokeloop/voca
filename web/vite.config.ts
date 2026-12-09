import { defineConfig } from "vite";

export default defineConfig({
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rolldownOptions: { input: { main: "index.html", lab: "lab.html" } },
  },
});
