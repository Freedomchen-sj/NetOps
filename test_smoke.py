# -*- coding: utf-8 -*-
"""NetOps 冒烟测试：python test_smoke.py
覆盖：日志签名 / 配置审计 / 参数校验 / 降级 / 跨项目检索 / 端到端诊断
端到端约30秒并调用LLM；kb_search 需要项目一的 8001 服务，没开会显示降级（降级本身也算通过）
"""
results = []

def check(name, ok, detail=''):
    results.append(ok)
    print(('✅ PASS' if ok else '❌ FAIL'), '|', name, ('| ' + detail if detail else ''))

# ---------- 1. 日志分析：两个故障签名都要命中 ----------
from tools import log_analysis, config_audit, connectivity_check, kb_search
la1 = log_analysis('CORE-S5755-01')
check('核心日志命中中继告警', any(f['code'] == 'dhcp_relay_no_route' for f in la1['findings']))
la2 = log_analysis('ACC-S5735-01')
check('接入日志命中Snooping告警', any(f['code'] == 'dhcp_snooping_untrusted' for f in la2['findings']))

# ---------- 2. 配置审计：两个埋入的违规都要抓到 ----------
ca1 = config_audit('CORE-S5755-01')
check('核心配置抓到中继缺server-ip', any(v['rule'] == 'relay_missing_server' for v in ca1['violations']))
ca2 = config_audit('ACC-S5735-01')
check('接入配置抓到Snooping未trust', any(v['rule'] == 'dhcp_snooping_enabled' for v in ca2['violations']))

# ---------- 3. 参数校验：非法目标应被拒并降级（不抛异常） ----------
bad = connectivity_check('1.2.3.4;rm -rf')
check('非法探测目标被拦截', bad.get('degraded') is True, str(bad.get('error'))[:40])

# ---------- 4. 跨项目检索 ----------
kb = kb_search('DHCP中继没配server-ip怎么办')
if kb.get('degraded'):
    check('NetKB检索（服务未开→降级不中断）', True, 'degraded 演示模式')
else:
    check('NetKB检索实联命中', len(kb.get('docs', [])) > 0, f"{len(kb.get('docs', []))}篇")

# ---------- 5. 端到端：规划→执行→报告 ----------
from agents import diagnose
out = diagnose('新建的访客VLAN 20下终端全部获取不到IP地址，核心交换机是DHCP服务器，接入设备有ACC-S5735-01',
               devices=['CORE-S5755-01', 'ACC-S5735-01'])
check('规划产出≥3步', len(out.get('plan', [])) >= 3, f"{len(out.get('plan', []))}步")
tools_used = {e['tool'] for e in out.get('evidence', [])}
check('执行覆盖4类工具', {'connectivity_check', 'log_analysis', 'config_audit', 'kb_search'} <= tools_used, str(tools_used))
rep = out.get('report', '')
check('报告定位双根因', ('server-ip' in rep or '中继' in rep) and ('trust' in rep or 'Snooping' in rep), f"耗时{out.get('latency')}s")

print(f'\n===== NetOps 冒烟结果：{sum(results)}/{len(results)} 通过 =====')
