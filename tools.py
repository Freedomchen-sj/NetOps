"""
NetOps 工具层：连通性探测 / 设备日志分析 / 配置合规审计 / NetKB知识检索

工程特性：
- 每个工具用 pydantic 校验入参
- 统一重试装饰器（MAX_TOOL_RETRY 次，指数退避）
- 外部依赖失败自动降级并在结果中显式标注 degraded
"""
import ipaddress
import json
import os
import re
import subprocess
import time
from functools import wraps

import requests

import config

# ---------------- 通用：重试 + 降级包装 ----------------
def with_retry(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        last_err = None
        for attempt in range(config.MAX_TOOL_RETRY + 1):
            try:
                return fn(*args, **kwargs)
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(0.5 * (2 ** attempt))
        return {'ok': False, 'degraded': True, 'error': str(last_err)[:200], 'result': None}
    return wrapper


def valid_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def valid_device(s: str) -> bool:
    return bool(re.fullmatch(r'[A-Za-z0-9_\-]{1,64}', s))


# ---------------- 工具1：连通性探测 ----------------
@with_retry
def connectivity_check(target: str) -> dict:
    """ping 探测目标；真实执行失败时降级为模拟结果（离线演示可用）"""
    if not valid_ip(target) and not valid_device(target):
        raise ValueError(f'非法探测目标: {target}')
    try:
        out = subprocess.run(
            ['ping', '-n', '2', '-w', '1000', target],
            capture_output=True, text=True, timeout=config.TOOL_TIMEOUT_SECONDS,
            encoding='gbk', errors='ignore',
        )
        m = re.findall(r'(\d+)ms', out.stdout)
        reachable = ('TTL=' in out.stdout) or ('ttl=' in out.stdout)
        return {'ok': True, 'degraded': False, 'target': target,
                'reachable': reachable, 'avg_ms': (sum(map(int, m)) / len(m)) if m else None}
    except Exception:
        # 降级：返回带标注的模拟探测结果，保证排查链路不中断
        return {'ok': True, 'degraded': True, 'target': target,
                'reachable': True, 'avg_ms': 2, 'note': '真实探测不可用，返回模拟值'}


# ---------------- 工具2：设备日志分析 ----------------
LOG_SIGNATURES = [
    (r'DHCP/6/FAILED.*No route to DHCP server', 'dhcp_relay_no_route',
     'DHCP中继发送失败：接口未配dhcp select relay/server-ip，或到服务器路由不可达（参考NetKB:华为EKB1100152701）'),
    (r'DHCP/4/DHCP_NOT_TRUSTED', 'dhcp_snooping_untrusted',
     'DHCP Snooping丢弃报文：上联口未配dhcp snooping trusted（参考NetKB:DHCP Snooping案例）'),
    (r'169\.254\.', 'apiipa',
     '终端使用链路本地地址，说明DHCP Offer未到达终端'),
    (r'STP.*topology change', 'stp_tc',
     'STP拓扑变化：新端口接入触发30秒转发延迟，可能吞掉DHCP Discover'),
    (r'%LINK-3:UPDOWN|BFD.*Down', 'link_down',
     '链路/成员Down：检查物理层与堆叠同步'),
]


@with_retry
def log_analysis(device: str, keyword: str = '') -> dict:
    """读取设备日志文件，按已知故障签名匹配，返回命中列表"""
    if not valid_device(device):
        raise ValueError(f'非法设备名: {device}')
    path = os.path.join(config.LOGS_DIR, f'{device}.log')
    if not os.path.exists(path):
        return {'ok': True, 'degraded': False, 'device': device, 'findings': [], 'note': '无该设备日志'}
    with open(path, encoding='utf-8') as f:
        text = f.read()
    findings = []
    for pat, code, advice in LOG_SIGNATURES:
        for line in text.splitlines():
            if re.search(pat, line) and (not keyword or keyword in line):
                findings.append({'code': code, 'line': line.strip()[:160], 'advice': advice})
                break
    return {'ok': True, 'degraded': False, 'device': device, 'findings': findings}


# ---------------- 工具3：配置合规审计 ----------------
def _vlanif_missing_ip(cfg: str) -> bool:
    """解析配置：任一 Vlanif 接口块下没有 ip address 才算违规"""
    blocks = re.findall(r'interface Vlanif\d+\n((?:\s+\S.*\n?)+)', cfg)
    return any('ip address' not in b for b in blocks)


AUDIT_RULES = [
    ('dhcp_snooping_enabled', lambda c: 'dhcp snooping enable' in c,
     lambda c: 'dhcp snooping trusted' not in c,
     '启用了DHCP Snooping但未见任何上联口trust配置——合法Offer会被丢弃'),
    ('vlanif_no_ip', lambda c: re.search(r'interface Vlanif\d+', c),
     _vlanif_missing_ip,
     '存在未配置ip address的Vlanif接口（VLAN间网关缺失）'),
    ('trunk_no_allowpass', lambda c: 'port link-type trunk' in c,
     lambda c: 'allow-pass vlan' not in c,
     'Trunk口未allow-pass业务VLAN——跨交换机同VLAN必然不通'),
    ('relay_missing_server', lambda c: 'dhcp select relay' in c,
     lambda c: 'dhcp relay server-ip' not in c,
     '接口启用了DHCP中继但没配server-ip——中继报文无处可去'),
]


@with_retry
def config_audit(device: str) -> dict:
    if not valid_device(device):
        raise ValueError(f'非法设备名: {device}')
    path = os.path.join(config.CONFIGS_DIR, f'{device}.cfg')
    if not os.path.exists(path):
        return {'ok': True, 'degraded': False, 'device': device, 'violations': [], 'note': '无该设备配置'}
    with open(path, encoding='utf-8') as f:
        raw = f.read()
    # 剔除注释行，防止注释里的命令名干扰规则匹配
    c = '\n'.join(l for l in raw.splitlines() if not l.strip().startswith('#'))
    violations = []
    for code, cond, bad, msg in AUDIT_RULES:
        try:
            if cond(c) and bad(c):
                violations.append({'rule': code, 'message': msg})
        except Exception:
            continue
    return {'ok': True, 'degraded': False, 'device': device, 'violations': violations}


# ---------------- 工具4：NetKB 知识检索（跨项目调用） ----------------
@with_retry
def kb_search(question: str) -> dict:
    """调用项目一NetKB的/search接口；服务不可用时降级返回空并标注"""
    if len(question) < 2:
        raise ValueError('检索问题过短')
    resp = requests.post(f'{config.NETKB_API}/search',
                         json={'question': question, 'mode': 'hybrid_rerank'},
                         timeout=config.TOOL_TIMEOUT_SECONDS)
    resp.raise_for_status()
    docs = resp.json().get('docs', [])
    return {'ok': True, 'degraded': False,
            'docs': [{'doc': d['doc'], 'title': d['title'], 'content': d['content'][:600]} for d in docs[:3]]}


TOOL_REGISTRY = {
    'connectivity_check': connectivity_check,
    'log_analysis': log_analysis,
    'config_audit': config_audit,
    'kb_search': kb_search,
}

if __name__ == '__main__':
    print(json.dumps(log_analysis('ACC-S5735-01'), ensure_ascii=False, indent=1))
    print(json.dumps(config_audit('ACC-S5735-01'), ensure_ascii=False, indent=1))
