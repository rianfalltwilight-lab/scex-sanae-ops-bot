$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'

$env:LLBOT_API = 'http://127.0.0.1:3000'
$env:LLBOT_GROUP = 'YOUR_GROUP_ID'
$env:LLBOT_MANAGEMENT_GROUP = 'YOUR_MANAGEMENT_GROUP_ID'
$env:SANAE_BOT_QQ = 'YOUR_BOT_QQ'
$env:SANAE_GROUPS = $env:LLBOT_GROUP # 多群用逗号分隔
$env:SANAE_RELAY_GROUPS = $env:LLBOT_GROUP # 允许转发到服务器的群
# $env:SANAE_HISTORICAL_BOT_QQ = 'OLD_BOT_ID,OTHER_OLD_BOT_ID'
# 如 OneBot 启用鉴权，在本机私有配置中设置 LLBOT_API_TOKEN / LLBOT_CALLBACK_TOKEN。
$env:LLBOT_SOURCE_IPS = '127.0.0.1'
$env:SCE_SERVER_REGISTRY = Join-Path $PSScriptRoot 'servers.json'
$env:SANAE_BRIDGE_PORT = '18790'

$env:SANAE_MENTION_ONLY = '1'
$env:SANAE_NAME_CALL_ENABLED = '0'
$env:SANAE_SILENT_VISION = '0'
$env:SANAE_LOG_AUTO = '0' # 在 BUG_REPORT_GROUPS 中自动解析明显的崩溃/诊断文件；示例默认关闭
$env:SANAE_LOG_AUTO_DELAY = '40' # 自动解析等待秒数；仍可引用文件主动要求解析
$env:SANAE_STARTUP_CATCHUP = '0' # 按需开启：启动后补查最近 240 秒内尚未回应的点名
$env:SANAE_ENABLE_BACKUP_WATCH = '0'
$env:SANAE_ENABLE_NAST_SYNC = '0'
$env:SANAE_ENABLE_LEGACY_MONITOR = '0'
$env:SANAE_EXPRESSION_LEARNING = '0'
$env:SANAE_PRIVATE_FORWARD = '0'
$env:FUN_MUTE_AI = '0'

$env:SOCIAL_LITE_ENABLED = '1'
$env:SOCIAL_LITE_GROUP = $env:LLBOT_GROUP
$env:SOCIAL_LITE_COOLDOWN = '12'
$env:SOCIAL_LITE_SPONTANEOUS = '0'
$env:SOCIAL_LITE_AMBIENT_WEIGHT = '0.1'
$env:SOCIAL_STICKER_MODE = 'auto'
$env:SOCIAL_STICKER_COOLDOWN = '45'

$env:DEEPSEEK_TEXT_MODEL = 'deepseek-flash'
$env:DEEPSEEK_REASONING_EFFORT = 'low'
$env:SANAE_TEXT_PROVIDER = 'deepseek' # deepseek / gemini / gpt6luna
$env:GOOGLE_GEMINI_BASE_URL = 'https://generativelanguage.googleapis.com'
$env:GEMINI_MODEL = 'YOUR_GEMINI_MODEL'
$env:GEMINI_THINKING_LEVEL = 'high'
$env:GEMINI_STREAM = '1'
$env:GEMINI_RETRIES = '2' # 瞬时服务错误的额外重试，仍受整轮超时限制
$env:SANAE_INTERIM_DELAY = '20' # 较慢请求才发中间等待提示（秒）
$env:SANAE_WRAP_UP_SECONDS = '90' # 部分只读查询用已有结果收尾；不是整轮硬超时
# Optional cross-provider fallback; requires a separately configured DeepSeek key.
# $env:SANAE_TEXT_FALLBACK = 'deepseek'
# GEMINI_API_KEY 不要写入此文件；生产环境请存入私有 secrets.json 的 gemini_api_key。
# OpenAI 兼容适配：使用你的服务实际支持的模型；密钥放 secrets.json 的 gpt6luna_api_key。
# $env:GPT6LUNA_BASE_URL = 'https://api.openai.com'
# $env:GPT6LUNA_MODEL = 'YOUR_MODEL_ID'
$env:SANAE_VISION_PROVIDER = 'zhipu' # zhipu / deepseek
$env:ZHIPU_VISION_MODEL = 'glm-5.3-flash'
$env:RELAY_G2S = '0' # 状态/TPS 查询仍可用；按需显式开启聊天转发

# Optional local media tools; leave unset when unused.
# $env:LLBOT_BIN = "<LLBot bin directory>"
# $env:SANAE_FFMPEG = "<ffmpeg executable>"
# $env:SANAE_NODE = "<Node executable>"
# $env:SANAE_SILK_MODULE = "<silk-wasm entry module>"
# $env:SANAE_LLBOT_DATA = '<LLBot local data directory>' # 日志附件只允许读取已配置缓存目录
# $env:SANAE_MEDIA_CACHE_ROOTS = '<additional cache directory>' # 多目录按平台路径分隔符连接

# Optional server routing and service adapters; see docs/UPDATE-20261025.md.
# $env:SCE_SERVER_EXTRA_REGISTRY = Join-Path $PSScriptRoot 'servers-extra.json'
# $env:SCE_SERVER_GROUP_DEFAULTS = 'YOUR_GROUP_ID:legacy,OTHER_GROUP_ID:remote'
# $env:LEGACY_MONITOR_GROUPS = $env:LLBOT_GROUP
# $env:SANAE_LEGACY_BACKUP_PIPELINE = '<backup pipeline script>'
# $env:SANAE_MSLX_CONTROL_SCRIPT = '<MSLX control script>'
# $env:SANAE_MSLX_AUDIT_PATH = '<local fleet-actions.jsonl path>'
# $env:SANAE_SHOP_MONITOR_ROOT = '<shop monitor data directory>'
# $env:LEGACY_BACKUP_TOOL_DIR = '<backup tool state directory>'

# Player names/coordinates remain private local state; collection is opt-in.
$env:PLAYER_TRAIL_ENABLED = '0'
# $env:PLAYER_TRAIL_SERVER = 'legacy' # 必须是已配置的服务器 ID
# $env:PLAYER_BINDINGS_SERVER = 'legacy'

# Private archives: successful bot replies and incoming messages remain local.
# $env:SOCIAL_REPLY_ARCHIVE = Join-Path $PSScriptRoot 'logs/reply-archive'
$env:SOCIAL_REPLY_ARCHIVE_DAYS = '365'
$env:SOCIAL_ARCHIVE_DAYS = '365'
# Optional monitor destinations (empty/unset means no corresponding notification).
# $env:LEGACY_CRASH_NOTIFY_GROUPS = $env:LLBOT_MANAGEMENT_GROUP
# $env:LEGACY_LAG_ALERT_GROUPS = $env:LLBOT_MANAGEMENT_GROUP
# $env:LEGACY_UPDATE_NOTIFY_GROUPS = $env:LLBOT_MANAGEMENT_GROUP

# 公共公告索引：指定群的公告在部署内共享，只加入可跨群公开的来源。
$env:SANAE_ANNOUNCEMENT_LOG = '0'
$env:SANAE_ANNOUNCEMENT_GROUPS = '' # 需要时填公共公告群 ID，逗号分隔
# $env:ANNOUNCEMENT_LOG_PATH = Join-Path $PSScriptRoot 'state/announcements.json'

# 仅 Gemini + 显式 DeepSeek 回落时生效；0 关闭对应类别，长材料等默认继续等待。
$env:SANAE_SLOW_CUTOFF = 'ambient=40,chat=45,tool=55'

# 日语女声：文字为主，每次最多一条，与自动表情包互斥。
# 需要 secrets.json 中的 deepseek_api_key，以及 LLBot 的音频转换和发送支持。
$env:SANAE_VOICE_ENABLED = '0'
$env:SANAE_VOICE_GROUPS = '' # 需要时填允许群 ID，逗号分隔
$env:SANAE_VOICE_MODE = 'occasional' # explicit = 仅明确请求
$env:SANAE_VOICE_CHANCE = '0.12'
$env:SANAE_VOICE_COOLDOWN = '300'
# $env:SANAE_VOICE_CACHE = Join-Path $PSScriptRoot 'state/voice'
