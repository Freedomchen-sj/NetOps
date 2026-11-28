"""
NetOps 多Agent编排（LangGraph StateGraph）：

  规划Agent(planner)  →  执行Agent(executor)  →  报告Agent(reporter)
  故障现象→排查步骤DAG    并发调用工具+结果收集     汇总结论与修复建议

设计要点：
- 规划与执行分离：planner输出结构化步骤（含工具名与参数），executor按依赖分层并发执行
- 执行层无LLM参与：步骤有限、结果确定，成本可控
- 报告层引用工具证据，禁止编造（幻觉控制）
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TypedDict

from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, START, END

import config
from tools import TOOL_REGISTRY


class OpsState(TypedDict, total=False):
    symptom: str            # 用户描述的故障现象
    devices: list           # 涉及设备
    plan: list              # planner输出的步骤 [{step, tool, args, depends_on}]
    evidence: list          # executor收集的证据 [{step, tool, ok, degraded, data}]
    report: str             # 最终诊断报告


_llm = ChatOpenAI(model=config.CHAT_MODEL, base_url=config.BASE_URL,
                  api_key=os.environ.get('DASHSCOPE_API_KEY'), temperature=0)


PLANNER_PROMPT = """你是网络故障排查规划专家。根据故障现象输出排查计划，严格JSON数组，每个元素：
{{"step": 序号, "tool": "工具名", "args": {{参数键值}}, "depends_on": [前置step序号]}}

可用工具与参数：
- connectivity_check(target: IP或设备名)
- log_analysis(device: 设备名, keyword: 可选关键词)
- config_audit(device: 设备名)
- kb_search(question: 检索问题)

规则：无依赖关系的步骤放同一层；最多6步；只输出JSON。

故障现象：{symptom}
涉及设备：{devices}"""


def planner_node(state: OpsState) -> dict:
    raw = _llm.invoke(PLANNER_PROMPT.format(
        symptom=state['symptom'],
        devices=json.dumps(state.get('devices', []), ensure_ascii=False),
    )).content.strip().strip('`json\n')
    try:
        plan = json.loads(raw)
    except json.JSONDecodeError:
        plan = [{'step': 1, 'tool': 'kb_search', 'args': {'question': state['symptom']}, 'depends_on': []}]
    # 参数/工具名校验：不合法的步骤直接剔除，防止执行层炸
    valid = [s for s in plan if s.get('tool') in TOOL_REGISTRY and isinstance(s.get('args'), dict)]
    return {'plan': valid}


def executor_node(state: OpsState) -> dict:
    """按依赖分层执行：同层步骤用线程池并发"""
    plan = state.get('plan', [])
    done, evidence = set(), []
    with ThreadPoolExecutor(max_workers=config.PARALLEL_WORKERS) as pool:
        while len(done) < len(plan):
            ready = [s for s in plan
                     if s['step'] not in done
                     and all(d in done for d in s.get('depends_on', []))]
            if not ready:  # 依赖成环，剩余全部跳过
                break
            futures = {}
            for s in ready:
                fn = TOOL_REGISTRY[s['tool']]
                futures[pool.submit(fn, **s['args'])] = s
            for fut in as_completed(futures):
                s = futures[fut]
                try:
                    data = fut.result()
                except Exception as e:  # noqa: BLE001
                    data = {'ok': False, 'degraded': True, 'error': str(e)[:200]}
                evidence.append({'step': s['step'], 'tool': s['tool'], **({'data': data} if isinstance(data, dict) else {'data': str(data)[:500]})})
                done.add(s['step'])
    return {'evidence': evidence}


REPORTER_PROMPT = """你是网络故障诊断报告专家。仅根据【排查证据】给出结论，禁止编造证据中没有的内容。
输出：1.根因判断 2.证据链（引用具体发现） 3.修复命令（华为风格，保留原始命令原文） 4.若证据不足，明确说明缺什么。

【故障现象】{symptom}
【排查证据】{evidence}"""


def reporter_node(state: OpsState) -> dict:
    report = _llm.invoke(REPORTER_PROMPT.format(
        symptom=state['symptom'],
        evidence=json.dumps(state.get('evidence', []), ensure_ascii=False)[:6000],
    )).content
    return {'report': report}


def build_graph():
    g = StateGraph(OpsState)
    g.add_node('planner', planner_node)
    g.add_node('executor', executor_node)
    g.add_node('reporter', reporter_node)
    g.add_edge(START, 'planner')
    g.add_edge('planner', 'executor')
    g.add_edge('executor', 'reporter')
    g.add_edge('reporter', END)
    return g.compile()


_graph = None


def diagnose(symptom: str, devices: list | None = None) -> dict:
    global _graph
    if _graph is None:
        _graph = build_graph()
    t0 = time.perf_counter()
    final = _graph.invoke({'symptom': symptom, 'devices': devices or []})
    return {'symptom': symptom, 'plan': final.get('plan'), 'evidence': final.get('evidence'),
            'report': final.get('report'), 'latency': round(time.perf_counter() - t0, 2)}


if __name__ == '__main__':
    out = diagnose('新建的访客VLAN 20下终端全部获取不到IP地址，核心交换机是DHCP服务器，接入设备有ACC-S5735-01',
                   devices=['CORE-S5755-01', 'ACC-S5735-01'])
    print(json.dumps(out, ensure_ascii=False, indent=1)[:3000])
