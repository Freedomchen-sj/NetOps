# NetOps — 网络故障排查多 Agent 系统

输入故障现象，三个 Agent 接力完成排查：

```
故障现象 → 规划Agent(LLM输出结构化步骤DAG,含工具名/参数/依赖)
        → 执行Agent(按依赖分层、线程池并发调用工具,带重试/降级/参数校验)
        → 报告Agent(仅基于证据生成根因+修复命令,禁止编造)
```

## 工具集（tools.py）

| 工具 | 能力 | 容错 |
|---|---|---|
| connectivity_check | 真实 ping 探测 | 失败自动降级模拟值并标注 degraded |
| log_analysis | 设备日志按故障签名匹配（DHCP_NOT_TRUSTED / relay failed / STP TC…） | 文件缺失返回空结果不中断 |
| config_audit | 配置合规规则引擎（Snooping无trust、中继无server-ip、trunk未放行…） | 同上 |
| kb_search | **调用项目一 NetKB 的 /search 接口**（跨项目微服务） | 服务不可用降级+标注 |

## 设计要点

- 规划/执行/报告职责分离，执行层零 LLM 成本、无死循环
- 同层步骤并发执行（ThreadPoolExecutor），非串行
- 步骤与参数在 planner 输出后做白名单校验，非法步骤剔除

## 运行

```bash
# 先启动项目一（可选，未启动时kb_search自动降级）
uvicorn api:app --port 8001   # in D:\项目一

# 本服务
uvicorn api:app --port 8002   # in D:\项目二
# 或直接CLI演示：
python agents.py
```

演示故障场景（data/ 下日志与配置即为此设计）：
"新建的访客VLAN 20下终端全部获取不到IP地址，核心交换机是DHCP服务器"
→ 应命中：CORE-S5755-01.log 的 relay failed + ACC-S5735-01.log 的 DHCP_NOT_TRUSTED + 两份配置的合规违规项。

## 示例输出

以访客VLAN故障场景运行 demo.py：planner 输出 6 步计划，executor 并发执行 4 个工具，kb_search 命中华为 EKB 文档（NetKB 服务离线时自动降级、链路不中断），报告定位双根因（中继缺 server-ip + Snooping 未 trust）并主动剔除 ping 误报的干扰证据，端到端约 27s。
