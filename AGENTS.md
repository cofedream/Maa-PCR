# 代理工作约束（Maa-PCR）

- 测试节奏见 [docs/TESTING_POLICY.md](docs/TESTING_POLICY.md)：**功能未完成时禁止全量测试；功能完成期间只跑功能点测试和必要构建。**
- 除非用户明确要求，不要启动 `scripts/verify.py public|gui|all`、完整 `tests/` 的 pytest、GUI 测试工程或性能／网络／发布验收测试。
- 功能点测试与必要构建通过后直接交付；不要追加额外的全量校验、重复测试或长时间后台任务。
