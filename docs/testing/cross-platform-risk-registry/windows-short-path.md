# Windows 8.3 短路径

- **风险**：Windows 临时目录会返回 8.3 短路径（如 `RUNNER~1`），与长路径（`runneradmin`）直接比字符串会不等。
- **正确做法**：比较前对所有路径做 `realpathSync.native`（Node，`.native` 才会展开 8.3 短名；普通 `realpathSync` 不会）或 `Path.resolve()`（Python）归一化。
- **状态**：人工核对项。涉及路径比对的测试必须在两端归一化，不能只比其中一边。
- **历史事故**：PR #6 `precontract.spec.ts` 第 65 行 `RUNNER~1` vs `runneradmin`。
