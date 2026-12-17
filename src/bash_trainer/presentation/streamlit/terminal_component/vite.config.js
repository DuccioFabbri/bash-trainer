import { defineConfig } from "vite";
export default defineConfig({
  build: {
    lib: {
      entry: "src/terminal.js",
      formats: ["es"],
      // Return the complete asset name; Vite appends extensions to string names.
      fileName: () => "terminal.js",
      cssFileName: "terminal",
    },
    cssCodeSplit: false,
    outDir: ".",
    emptyOutDir: false,
  },
});
