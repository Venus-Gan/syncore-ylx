// Vite 配置在 Node 中运行；前端构建只读取少量环境变量，不引入完整 Node 类型。
declare const process: {
  env: Record<string, string | undefined>;
};
