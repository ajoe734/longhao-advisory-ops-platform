import { build } from "vite";
import { fileURLToPath } from "node:url";

export async function stateBundle() {
  const [result] = await build({
    root: fileURLToPath(new URL("..", import.meta.url)),
    logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: {
      write: false, sourcemap: false,
      lib: { entry: "tests/state-fixture.tsx", formats: ["iife"], name: "StateFixture" },
    },
  });
  return {
    script: result.output.find(item => item.type === "chunk").code,
    css: result.output.find(item => item.fileName.endsWith(".css")).source,
  };
}
