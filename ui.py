"""
NetOps Streamlit 前端：streamlit run ui.py
把 规划Agent → 执行Agent(并发) → 报告Agent 的接力过程可视化
（文件名用 ui.py 避免与 api.py 的 FastAPI app 变量混淆）
"""
import json

import streamlit as st

from agents import planner_node, executor_node, reporter_node

st.set_page_config(page_title='NetOps 网络故障排查多Agent', layout='wide')
st.title('NetOps · 网络故障排查多 Agent 系统')
st.caption('规划Agent(LLM) → 执行Agent(并发调用4工具,零LLM) → 报告Agent(LLM,仅基于证据)')

DEMO_SYMPTOM = '新建的访客VLAN 20下终端全部获取不到IP地址，核心交换机是DHCP服务器，接入设备有ACC-S5735-01'
symptom = st.text_area('故障现象', DEMO_SYMPTOM, height=80)
devices = st.multiselect('涉及设备', ['CORE-S5755-01', 'ACC-S5735-01'],
                         default=['CORE-S5755-01', 'ACC-S5735-01'])

if st.button('开始排查', type='primary'):
    state = {'symptom': symptom, 'devices': devices}

    c1, c2, c3 = st.columns(3)
    with c1.status('① 规划Agent：拆解排查步骤...', expanded=True) as s1:
        state.update(planner_node(state))
        rows = [{'步骤': s['step'], '工具': s['tool'],
                 '参数': json.dumps(s['args'], ensure_ascii=False),
                 '依赖': str(s.get('depends_on') or '无(可并发)')} for s in state['plan']]
        st.dataframe(rows, use_container_width=True, hide_index=True)
        s1.update(label='① 规划Agent 完成', state='complete', expanded=False)

    with c2.status('② 执行Agent：按依赖分层并发执行...'):
        state.update(executor_node(state))
        for e in sorted(state['evidence'], key=lambda x: x['step']):
            d = e['data'] if isinstance(e['data'], dict) else {}
            if e['tool'] == 'log_analysis':
                brief = f"命中故障签名 {len(d.get('findings', []))} 个"
            elif e['tool'] == 'config_audit':
                brief = f"配置违规 {len(d.get('violations', []))} 项: {[v['rule'] for v in d.get('violations', [])]}"
            elif e['tool'] == 'connectivity_check':
                brief = f"reachable={d.get('reachable')}"
            else:
                hits = [x['doc'].split('_', 1)[-1].replace('.txt', '') for x in (d.get('docs') or [])]
                brief = f"NetKB命中 {len(hits)} 篇: {'、'.join(h[:18] for h in hits)}" if hits else 'NetKB命中 0 篇'
            icon = '⚠️ 降级' if d.get('degraded') else '✅ 实联'
            st.markdown(f"**step{e['step']}** `{e['tool']}` {icon} — {brief}")
        st.status('② 执行Agent 完成', state='complete')

    with c3.status('③ 报告Agent：基于证据生成诊断报告...'):
        state.update(reporter_node(state))
        st.status('③ 报告Agent 完成', state='complete')

    st.subheader('诊断报告')
    st.markdown(state['report'])

    with st.expander('原始证据 JSON'):
        st.json(state['evidence'])
