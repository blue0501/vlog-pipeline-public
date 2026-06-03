"""
MiroFish AI对话卡片渲染器
直接用 Pillow 绘制深色科技风 PNG，展示 Agent 推演对话
用于视频中 "AI在推演" 的可视化帧
"""

import os
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont


# ── 字体 ────────────────────────────────────────────────────
# Windows 中文字体路径
_FONT_PATHS = [
    # Windows
    "C:/Windows/Fonts/msyh.ttc",       # 微软雅黑
    "C:/Windows/Fonts/simhei.ttf",     # 黑体
    "C:/Windows/Fonts/simsun.ttc",     # 宋体
    # Linux (Docker: apt install fonts-wqy-zenhei ~15MB)
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    # Fallback: noto-cjk if installed
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]

_MONO_PATHS = [
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/cour.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    paths = _MONO_PATHS if mono else _FONT_PATHS
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ── Agent 阵营配色 ──────────────────────────────────────────
FACTION_COLORS = {
    "曹魏": {"accent": (231, 76, 60),  "bg": (44, 24, 16),  "badge": "魏"},
    "蜀汉": {"accent": (46, 204, 113), "bg": (16, 44, 24),  "badge": "蜀"},
    "东吴": {"accent": (52, 152, 219), "bg": (16, 24, 44),  "badge": "吴"},
    "隐士": {"accent": (155, 89, 182), "bg": (28, 16, 44),  "badge": "隐"},
    "荆州": {"accent": (230, 126, 34), "bg": (44, 32, 16),  "badge": "荆"},
    "凉州": {"accent": (243, 156, 18), "bg": (44, 40, 16),  "badge": "凉"},
    "益州": {"accent": (26, 188, 156), "bg": (16, 44, 40),  "badge": "益"},
    "史官": {"accent": (149, 165, 166),"bg": (28, 28, 32),  "badge": "史"},
    "其他": {"accent": (127, 140, 141),"bg": (26, 26, 34),  "badge": "·"},
}

AGENT_FACTION = {
    "曹操": "曹魏", "曹军": "曹魏", "中原": "曹魏", "河北": "曹魏",
    "袁谭": "曹魏", "袁绍": "曹魏", "袁尚": "曹魏",
    "刘备": "蜀汉", "诸葛亮": "蜀汉", "蜀汉政权": "蜀汉", "新野": "蜀汉",
    "庞统": "蜀汉", "隆中": "蜀汉",
    "孙权": "东吴", "周瑜": "东吴", "鲁肃": "东吴", "张昭": "东吴",
    "孙策": "东吴", "诸葛瑾": "东吴", "江东六郡": "东吴",
    "孙刘联盟": "东吴", "长江": "东吴",
    "刘表": "荆州", "蔡瑁": "荆州", "蒯越": "荆州", "荆州": "荆州",
    "马腾": "凉州", "韩遂": "凉州", "凉州": "凉州", "关中": "凉州",
    "刘璋": "益州", "益州": "益州", "汉中": "益州", "张鲁": "益州",
    "陈寿": "史官", "裴松之": "史官", "司马光": "史官",
}


def _get_faction(agent_name: str) -> dict:
    base = agent_name.split("_")[0]
    faction_key = AGENT_FACTION.get(base, "其他")
    return FACTION_COLORS[faction_key]


def _wrap_text(draw: ImageDraw.Draw, text: str, font: ImageFont.FreeTypeFont,
               max_width: int) -> list[str]:
    """按像素宽度换行中文文本"""
    lines = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for ch in paragraph:
            test = current + ch
            bbox = draw.textbbox((0, 0), test, font=font)
            if bbox[2] > max_width:
                if current:
                    lines.append(current)
                current = ch
            else:
                current = test
        if current:
            lines.append(current)
    return lines


def _alpha_blend(bg: tuple, fg: tuple, alpha: float) -> tuple:
    """简单 alpha 混合"""
    return tuple(int(b * (1 - alpha) + f * alpha) for b, f in zip(bg, fg))


# ── 对话卡片 ────────────────────────────────────────────────

def render_debate_card(
    posts: list[dict],
    title: str = "AI 推演引擎",
    subtitle: str = "AI Agent 多角色模拟推演中...",
    width: int = 1080,
    height: int = 1920,
    output_path: Optional[str] = None,
) -> Image.Image:
    """
    渲染一张完整的 AI 推演对话帧 PNG

    posts: [{"name": "曹操", "content": "...", "round": 0,
             "comments": [{"name": "马腾", "content": "..."}]}]
    """
    # 创建深色水墨纹理背景 — 古典×AI
    img = Image.new("RGB", (width, height), (12, 12, 18))
    draw = ImageDraw.Draw(img)

    import random
    rng = random.Random(42)  # 固定种子，保证每次一致

    # 层1：大面积墨渍晕染（深浅不一的圆形渐变斑块）
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    for _ in range(15):
        cx = rng.randint(0, width)
        cy = rng.randint(0, height)
        r = rng.randint(150, 500)
        # 多层同心圆模拟晕染
        for ring in range(r, 0, -8):
            alpha = int(12 * (ring / r))
            shade = rng.randint(15, 35)
            ov_draw.ellipse(
                [(cx - ring, cy - ring), (cx + ring, cy + ring)],
                fill=(shade, shade, shade + 5, alpha),
            )
    img.paste(Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB"))
    draw = ImageDraw.Draw(img)

    # 层2：细碎光点（像AI在计算的粒子）
    for _ in range(80):
        px = rng.randint(0, width)
        py = rng.randint(0, height)
        brightness = rng.randint(30, 70)
        size = rng.randint(1, 3)
        draw.ellipse([(px, py), (px + size, py + size)],
                     fill=(brightness, brightness, brightness + 20))

    # 层3：顶部和底部渐变遮罩（营造纵深感）
    for gy in range(120):
        alpha = int(60 * (1 - gy / 120))
        draw.line([(0, gy), (width, gy)], fill=(8, 8, 14), width=1)
    for gy in range(height - 100, height):
        alpha_ratio = (gy - (height - 100)) / 100
        shade = int(8 + 4 * alpha_ratio)
        draw.line([(0, gy), (width, gy)], fill=(shade, shade, shade + 4), width=1)

    # 角标：简约古风方括号（替代科技感角标）
    corner = 40
    corner_color = (60, 80, 90)
    lw = 1
    draw.line([(8, corner), (8, 8), (corner, 8)], fill=corner_color, width=lw)
    draw.line([(width-corner, 8), (width-8, 8), (width-8, corner)], fill=corner_color, width=lw)
    draw.line([(width-8, height-corner), (width-8, height-8), (width-corner, height-8)], fill=corner_color, width=lw)
    draw.line([(corner, height-8), (8, height-8), (8, height-corner)], fill=corner_color, width=lw)

    # 字体 — 放大适配 9:16 竖屏手机阅读
    font_title = _load_font(42, bold=True)
    font_subtitle = _load_font(24)
    font_name = _load_font(32, bold=True)
    font_content = _load_font(30)
    font_comment_name = _load_font(26, bold=True)
    font_comment = _load_font(26)
    font_mono = _load_font(18, mono=True)
    font_mono_sm = _load_font(16, mono=True)

    # Header — 古铜金色调
    accent_gold = (200, 170, 110)
    accent_dim = (120, 100, 70)

    # Title
    title_text = f"– {title} –"
    bbox = draw.textbbox((0, 0), title_text, font=font_title)
    tw = bbox[2] - bbox[0]
    draw.text(((width - tw) // 2, 50), title_text, fill=accent_gold, font=font_title)

    # Subtitle
    bbox2 = draw.textbbox((0, 0), subtitle, font=font_subtitle)
    sw = bbox2[2] - bbox2[0]
    draw.text(((width - sw) // 2, 108), subtitle, fill=accent_dim, font=font_subtitle)

    # 分隔线（细横线代替进度条）
    safe_x = int(width * 0.10)
    bar_y = 152
    draw.line([(safe_x, bar_y), (width - safe_x, bar_y)], fill=(40, 36, 28), width=1)

    status_text = f"AI ENGINE ·{len(posts)} AGENTS DEBATING"
    draw.text((safe_x, bar_y + 12), status_text, fill=(70, 65, 50), font=font_mono_sm)

    # 帖子卡片 — 留足安全边距，Ken Burns 1.15x 会裁掉边缘 ~8%
    safe_margin = int(width * 0.10)  # 10% 安全区
    y = 200
    card_margin = safe_margin
    card_w = width - card_margin * 2
    content_max_w = card_w - 80

    for post in posts:
        if y > height - 120:
            break

        faction = _get_faction(post["name"])
        accent = faction["accent"]
        bg = faction["bg"]
        badge = faction["badge"]
        base_name = post["name"].split("_")[0]

        # 预计算内容高度 — 截断过长内容以适配画布
        max_content = post["content"][:300]
        content_lines = _wrap_text(draw, max_content, font_content, content_max_w)
        line_h = 44
        content_h = len(content_lines) * line_h

        # 评论（最多2条，每条截断80字）
        comments = post.get("comments", [])[:2]
        comment_data = []
        comment_total_h = 0
        for cmt in comments:
            c_lines = _wrap_text(draw, cmt["content"][:80], font_comment, content_max_w - 50)
            c_h = 44 + len(c_lines) * 38
            comment_data.append((cmt, c_lines, c_h))
            comment_total_h += c_h + 12

        card_h = 90 + content_h + comment_total_h + 30
        if y + card_h > height - 80:
            break

        # 卡片背景
        draw.rounded_rectangle(
            [(card_margin, y), (card_margin + card_w, y + card_h)],
            radius=16, fill=bg, outline=accent, width=2,
        )

        # 头像圆圈 + badge
        avatar_x = card_margin + 40
        avatar_y = y + 42
        draw.ellipse(
            [(avatar_x - 26, avatar_y - 26), (avatar_x + 26, avatar_y + 26)],
            fill=_alpha_blend((10, 10, 20), accent, 0.2),
            outline=accent, width=2,
        )
        bbox_b = draw.textbbox((0, 0), badge, font=font_name)
        bw = bbox_b[2] - bbox_b[0]
        bh = bbox_b[3] - bbox_b[1]
        draw.text((avatar_x - bw // 2, avatar_y - bh // 2 - 2), badge, fill=accent, font=font_name)

        # Agent名
        draw.text((card_margin + 78, y + 26), base_name, fill=accent, font=font_name)

        # Round number
        round_text = f"Round {post.get('round', 0)}"
        bbox_r = draw.textbbox((0, 0), round_text, font=font_mono)
        draw.text((card_margin + card_w - 20 - (bbox_r[2] - bbox_r[0]), y + 30),
                  round_text, fill=(85, 85, 85), font=font_mono)

        # 分隔线
        sep_y = y + 72
        draw.line([(card_margin + 20, sep_y), (card_margin + card_w - 20, sep_y)],
                  fill=_alpha_blend((10, 10, 20), accent, 0.3), width=1)

        # 内容文字
        text_y = y + 88
        for line in content_lines:
            draw.text((card_margin + 32, text_y), line, fill=(224, 224, 224), font=font_content)
            text_y += line_h

        # 评论
        comment_y = text_y + 16
        for cmt, c_lines, c_h in comment_data:
            c_faction = _get_faction(cmt["name"])
            c_accent = c_faction["accent"]
            c_base = cmt["name"].split("_")[0]

            draw.line([(card_margin + 60, comment_y - 2),
                       (card_margin + card_w - 60, comment_y - 2)],
                      fill=(51, 51, 51), width=1)

            draw.text((card_margin + 60, comment_y + 8),
                      f"└─ {c_base}", fill=c_accent, font=font_comment_name)

            cy = comment_y + 42
            for cl in c_lines:
                draw.text((card_margin + 80, cy), cl, fill=(170, 170, 170), font=font_comment)
                cy += 38

            comment_y += c_h + 12

        y += card_h + 24

    # 底部
    footer = "鸡翅AI史官 · 平行历史推演"
    bbox_f = draw.textbbox((0, 0), footer, font=font_mono)
    fw = bbox_f[2] - bbox_f[0]
    draw.text(((width - fw) // 2, height - 48), footer, fill=(50, 46, 38), font=font_mono)

    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")

    return img


# ── 封面/标题卡 ──────────────────────────────────────────────

_CN_NUM = ["零","一","二","三","四","五","六","七","八","九","十",
           "十一","十二","十三","十四","十五","十六","十七","十八","十九","二十"]


def render_cover(
    series: str,
    episode_num: int,
    episode_title: str,
    width: int = 1080,
    height: int = 1920,
    output_path: Optional[str] = None,
) -> Image.Image:
    """渲染视频封面/标题卡 (2-3秒静态帧)"""
    img = Image.new("RGB", (width, height), (10, 10, 16))
    draw = ImageDraw.Draw(img)

    import random
    rng = random.Random(77)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    for _ in range(10):
        cx, cy = rng.randint(0, width), rng.randint(0, height)
        r = rng.randint(200, 600)
        for ring in range(r, 0, -12):
            alpha = int(10 * (ring / r))
            shade = rng.randint(15, 30)
            ov_draw.ellipse([(cx-ring, cy-ring), (cx+ring, cy+ring)],
                           fill=(shade, shade, shade+5, alpha))
    img.paste(Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB"))
    draw = ImageDraw.Draw(img)

    for _ in range(60):
        px, py = rng.randint(0, width), rng.randint(0, height)
        b = rng.randint(30, 60)
        s = rng.randint(1, 3)
        draw.ellipse([(px, py), (px+s, py+s)], fill=(b, b, b+15))

    corner = 50
    cc = (60, 80, 90)
    draw.line([(12, corner), (12, 12), (corner, 12)], fill=cc, width=1)
    draw.line([(width-corner, 12), (width-12, 12), (width-12, corner)], fill=cc, width=1)
    draw.line([(width-12, height-corner), (width-12, height-12), (width-corner, height-12)], fill=cc, width=1)
    draw.line([(corner, height-12), (12, height-12), (12, height-corner)], fill=cc, width=1)

    accent_gold = (200, 170, 110)
    accent_dim = (120, 100, 70)
    accent_bright = (230, 200, 140)
    safe_x = int(width * 0.12)

    # 装饰线
    line_y = height // 2 - 200
    draw.line([(safe_x, line_y), (width - safe_x, line_y)], fill=(40, 36, 28), width=1)

    # 系列名（自适应字号，确保不超出画面）
    series_text = f"– {series} –"
    max_text_w = width - safe_x * 2
    font_size = 38
    while font_size >= 20:
        font_series = _load_font(font_size, bold=True)
        bbox = draw.textbbox((0, 0), series_text, font=font_series)
        if bbox[2] - bbox[0] <= max_text_w:
            break
        font_size -= 2
    draw.text(((width - bbox[2] + bbox[0]) // 2, line_y - 60),
              series_text, fill=accent_gold, font=font_series)

    # 集数
    cn = _CN_NUM[episode_num] if episode_num <= 20 else str(episode_num)
    ep_text = f"（{cn}）"
    font_ep = _load_font(72, bold=True)
    bbox_ep = draw.textbbox((0, 0), ep_text, font=font_ep)
    ep_y = height // 2 - 50
    draw.text(((width - bbox_ep[2] + bbox_ep[0]) // 2, ep_y),
              ep_text, fill=accent_bright, font=font_ep)

    # 装饰线2
    line_y2 = ep_y + 120
    draw.line([(safe_x, line_y2), (width - safe_x, line_y2)], fill=(40, 36, 28), width=1)

    # 集标题（自动换行居中）
    font_title = _load_font(32)
    max_w = width - safe_x * 2
    lines = []
    current = ""
    for ch in episode_title:
        test = current + ch
        if draw.textbbox((0, 0), test, font=font_title)[2] > max_w:
            lines.append(current)
            current = ch
        else:
            current = test
    if current:
        lines.append(current)

    title_y = line_y2 + 30
    for i, line in enumerate(lines):
        bbox_l = draw.textbbox((0, 0), line, font=font_title)
        draw.text(((width - bbox_l[2] + bbox_l[0]) // 2, title_y + i * 50),
                  line, fill=accent_dim, font=font_title)

    # 底部标签
    font_bottom = _load_font(18, mono=True)
    bottom = "鸡翅AI史官 · 平行历史推演"
    bbox_b = draw.textbbox((0, 0), bottom, font=font_bottom)
    draw.text(((width - bbox_b[2] + bbox_b[0]) // 2, height - 60),
              bottom, fill=(50, 45, 38), font=font_bottom)

    if output_path:
        img.save(output_path)
    return img


def render_series_cover(
    title: str,
    subtitle: str = "",
    episode_count: int = 20,
    width: int = 1280,
    height: int = 720,
    output_path: Optional[str] = None,
) -> Image.Image:
    """渲染系列封面（横版 16:9，给B站/小红书完整版视频用）

    布局:
      ┌──────────────────────────┐
      │   [水墨纹理背景]          │
      │                          │
      │    ┌──────────────┐      │
      │    │  AI 说 史     │      │
      │    └──────────────┘      │
      │                          │
      │    秦始皇多活十年          │
      │    ─────────────         │
      │    20集完整版              │
      │                          │
      └──────────────────────────┘
    """
    img = Image.new("RGB", (width, height), (10, 10, 16))
    draw = ImageDraw.Draw(img)

    import random
    rng = random.Random(88)

    # 水墨纹理背景
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    for _ in range(12):
        cx, cy = rng.randint(0, width), rng.randint(0, height)
        r = rng.randint(150, 400)
        for ring in range(r, 0, -10):
            alpha = int(12 * (ring / r))
            shade = rng.randint(15, 35)
            ov_draw.ellipse([(cx-ring, cy-ring), (cx+ring, cy+ring)],
                           fill=(shade, shade, shade+5, alpha))
    img.paste(Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB"))
    draw = ImageDraw.Draw(img)

    # 星点
    for _ in range(40):
        px, py = rng.randint(0, width), rng.randint(0, height)
        b = rng.randint(30, 60)
        draw.ellipse([(px, py), (px+2, py+2)], fill=(b, b, b+15))

    # 边框
    m = 8
    cc = (60, 80, 90)
    draw.rectangle([(m, m), (width-m, height-m)], outline=cc, width=1)

    accent_gold = (200, 170, 110)
    accent_bright = (230, 200, 140)
    accent_dim = (140, 120, 80)
    center_x = width // 2

    # "鸡翅AI史官" 品牌标签
    font_brand = _load_font(48, bold=True)
    brand = "鸡翅AI史官"
    bbox_brand = draw.textbbox((0, 0), brand, font=font_brand)
    brand_w = bbox_brand[2] - bbox_brand[0]
    brand_x = center_x - brand_w // 2
    brand_y = height // 2 - 160

    # 标签背景框
    pad_x, pad_y = 30, 12
    draw.rounded_rectangle(
        [(brand_x - pad_x, brand_y - pad_y),
         (brand_x + brand_w + pad_x, brand_y + bbox_brand[3] - bbox_brand[1] + pad_y)],
        radius=8, fill=(30, 28, 22), outline=accent_dim, width=1,
    )
    draw.text((brand_x, brand_y), brand, fill=accent_bright, font=font_brand)

    # 装饰线
    line_y = brand_y + 80
    safe_x = int(width * 0.15)
    draw.line([(safe_x, line_y), (width - safe_x, line_y)], fill=(40, 36, 28), width=1)

    # 系列标题
    font_title = _load_font(42, bold=True)
    # 自动换行
    max_w = width - safe_x * 2
    lines = []
    current = ""
    for ch in title:
        test = current + ch
        if draw.textbbox((0, 0), test, font=font_title)[2] > max_w:
            lines.append(current)
            current = ch
        else:
            current = test
    if current:
        lines.append(current)

    title_y = line_y + 20
    for i, line in enumerate(lines):
        bbox_l = draw.textbbox((0, 0), line, font=font_title)
        draw.text(((width - bbox_l[2] + bbox_l[0]) // 2, title_y + i * 55),
                  line, fill=accent_gold, font=font_title)

    # 副标题/集数
    font_sub = _load_font(28)
    sub_text = subtitle or f"{episode_count}集完整版"
    bbox_sub = draw.textbbox((0, 0), sub_text, font=font_sub)
    sub_y = title_y + len(lines) * 55 + 20
    draw.text(((width - bbox_sub[2] + bbox_sub[0]) // 2, sub_y),
              sub_text, fill=accent_dim, font=font_sub)

    # 底部标签
    font_bottom = _load_font(14, mono=True)
    bottom = "鸡翅AI史官 · 平行历史推演"
    bbox_b = draw.textbbox((0, 0), bottom, font=font_bottom)
    draw.text(((width - bbox_b[2] + bbox_b[0]) // 2, height - 40),
              bottom, fill=(50, 45, 38), font=font_bottom)

    if output_path:
        img.save(output_path)
    return img
