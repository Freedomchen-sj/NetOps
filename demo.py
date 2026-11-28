"""
NetOps 分阶段演示：python demo.py
展示 规划Agent → 执行Agent(并发) → 报告Agent 的接力过程
提示：先在 D:\项目一 启动 python -m uvicorn api:app --port 8001，kb_search 才会实联
"""
import json
import time

from agents import planner_node, executor_node, reporter_node
from tools import TOOL_REGISTRY

SYMPTOM = '新建的访客VLAN 20下终端全部获取不到IP地址，核心交换机是DHCP服务器，接入设备有ACC-S5735-01'
DEVICES = ['CORE-S5755-01', 'ACC-S5735-01']

state = {'symptom': SYMPTOM, 'devices': DEVICES}

print('=' * 62)
print('【故障现象】', SYMPTOM)
print('=' * 62)

t0 = time.perf_counter()
state.update(planner_node(state))
print(f'\n▶ 规划Agent（{time.perf_counter()-t0:.1f}s）输出排查计划：')
for s in state['plan']:
    dep = f"（依赖步骤{s['depends_on']}）" if s.get('depends_on') else '（可并发）'
    print(f"  step{s['step']} [{s['tool']}] {json.dumps(s['args'], ensure_ascii=False)} {dep}")

t0 = time.perf_counter()
state.update(executor_node(state))
print(f'\n▶ 执行Agent（{time.perf_counter()-t0:.1f}s）并发执行4个工具，结果：')
for e in sorted(state['evidence'], key=lambda x: x['step']):
    d = e['data'] if isinstance(e['data'], dict) else {}
    flag = '⚠降级' if d.get('degraded') else '✓实联'
    brief = ''
    if e['tool'] == 'log_analysis':
        brief = f"命中{len(d.get('findings', []))}个故障签名" + (f": {[f['code'] for f in d.get('findings', [])]}" if d.get('findings') else '')
    elif e['tool'] == 'config_audit':
        brief = f"违规{len(d.get('violations', []))}项" + (f": {[v['rule'] for v in d.get('violations', [])]}" if d.get('violations') else '')
    elif e['tool'] == 'connectivity_check':
        brief = f"reachable={d.get('reachable')}"
    elif e['tool'] == 'kb_search':
        brief = f"命中{len(d.get('docs', []) or [])}篇NetKB文档" + (f": {[x['doc'][:14] for x in d.get('docs', [])]}" if d.get('docs') else '')
    print(f"  step{e['step']} [{e['tool']}] {flag}  {brief}")

t0 = time.perf_counter()
state.update(reporter_node(state))
print(f'\n▶ 报告Agent（{time.perf_counter()-t0:.1f}s）最终诊断：')
print('-' * 62)
print(state['report'])
print('-' * 62)
print('\n提示：规划与报告由LLM生成，执行层零LLM调用；步骤同层并发、失败自动降级不中断链路。')
