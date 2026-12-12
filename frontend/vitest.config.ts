import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// 与 tsconfig 的 "@/*": ["./*"] 对齐，让组件测试能解析 @/ 别名导入。
export default defineConfig({
  resolve: {
    alias: {
      "@": fileURLToPath(new URL(".", import.meta.url)),
    },
  },
});
