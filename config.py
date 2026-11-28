import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CHAT_MODEL = 'qwen-plus'
BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'

# NetKB 检索服务（项目一）地址；未启动时工具自动降级
NETKB_API = os.getenv('NETKB_API', 'http://127.0.0.1:8001')

DATA_DIR = os.path.join(BASE_DIR, 'data')
LOGS_DIR = os.path.join(DATA_DIR, 'logs')
CONFIGS_DIR = os.path.join(DATA_DIR, 'configs')

MAX_TOOL_RETRY = 2          # 工具失败重试次数
TOOL_TIMEOUT_SECONDS = 10   # 单工具超时
PARALLEL_WORKERS = 4        # 工具并发线程数

RATE_LIMIT_PER_MIN = 20
CACHE_TTL_SECONDS = 300
CACHE_MAX_ITEMS = 128
SERVER_PORT = 8002
