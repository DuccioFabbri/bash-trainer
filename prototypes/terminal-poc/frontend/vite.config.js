import { defineConfig } from "vite";

export default defineConfig({
  build: {
    lib: {
      entry: "src/terminal.js",
      formats: ["es"],
      fileName: () => "terminal.js",
    },
    cssCodeSplit: false,
    outDir: "dist",
    emptyOutDir: true,
  },
});
