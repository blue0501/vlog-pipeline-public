"""
全局常量 — 所有硬编码的数值集中管理
"""

# ── 重试 ──────────────────────────────────────
RETRY_ATTEMPTS = 3              # 通用重试次数（图片/视频/LLM）
RETRY_SLEEP_SECONDS = 5         # 重试间隔

# ── 轮询 ──────────────────────────────────────
POLL_INTERVAL_SECONDS = 60      # Dreamina 轮询间隔
NO_QUEUE_INFO_MAX = 5           # 连续多少次无 queue_info 视为任务异常

# ── Dreamina ──────────────────────────────────
DEFAULT_IMAGE_MODEL = "5.0"
DEFAULT_IMAGE_RESOLUTION = "2k"
DEFAULT_VIDEO_DURATION = 15     # 每幕视频时长（秒）— 无旁白时的默认值
MIN_VIDEO_DURATION = 5          # Dreamina 最短视频时长
MAX_VIDEO_DURATION = 15         # Dreamina 最长视频时长
DEFAULT_VIDEO_RESOLUTION = "720p"
DEFAULT_VIDEO_RATIO = "16:9"        # 横版视频

# ── 智能多帧 ──────────────────────────────────
MULTIFRAME_IDEAL_TRANSITION_SECS = 2.5  # 每段transition的理想时长
MULTIFRAME_MIN_FRAMES = 3               # 最少帧数
MULTIFRAME_MAX_FRAMES = 10              # 最多帧数（multiframe支持20，但图片生成太多会慢）
CN_CHARS_PER_SEC = 4.5                  # 中文自然语速（字/秒）
EN_WORDS_PER_SEC = 2.5                  # 英文自然语速（词/秒）

# ── 转场 ──────────────────────────────────────
XFADE_DURATION = 0.5                # 交叉溶解转场时长（秒）
XFADE_TRANSITION = "fade"           # xfade 转场类型（fade/fadewhite/fadeblack/wipeleft）

# ── 后期调色 ──────────────────────────────────
COLOR_GRADE_ENABLED = True          # 是否启用全片统一调色
COLOR_GRADE_BRIGHTNESS = 0.03       # 亮度微调
COLOR_GRADE_CONTRAST = 1.05         # 对比度
COLOR_GRADE_SATURATION = 1.15       # 饱和度（略微增加色彩鲜艳度）

# ── Dashboard ─────────────────────────────────
DEFAULT_LOG_LINES = 200
DEFAULT_EPISODE_LIMIT = 50
DEFAULT_RUN_LIMIT = 20
MAX_ACTS = 10                   # 最大幕数（用于遍历 act 缓存文件）

# ── 状态 ──────────────────────────────────────
STALE_TIMEOUT_MINUTES = 20      # 超过多久未更新视为 stale

# ── 视频错误分类关键词 ────────────────────────
MATERIAL_ERROR_KEYWORDS = ["人脸", "face", "素材", "material", "tns", "image"]
PROMPT_ERROR_KEYWORDS = ["content", "违规", "violation", "moderation", "compliance"]
# "stuck" and "timeout" are transient → just retry same submission
