# MiroFish Driver — 推演 JSON → 短视频

## 流程

```
MiroFish Export JSON ──┐
                       ├──→ mirofish/driver.py ──→ 每集视频 (1080x1920)
manifest.json ─────────┘         │
                                 ├─ 对话卡片 PNG (Pillow 本地渲染)
                                 ├─ 水墨场景 PNG (Dreamina / 占位图)
                                 ├─ TTS 旁白 MP3 (MiniMax / Edge TTS)
                                 └─ 最终视频 MP4 (平滑推近 + 淡入淡出)
```

## 快速开始

```bash
cd app

# 1. 预览 (不生成文件)
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json --dry-run

# 2. 只生成帧 + 音频
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json --no-video

# 3. 完整生成 (帧 + TTS + 视频)
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json

# 4. 用 MiniMax 语音
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json \
  --voice "minimax:audiobook_male_1:calm:0"

# 5. 只生成某几集
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json \
  --episodes ep_mf_zhuge_01,ep_mf_zhuge_02

# 6. 指定输出目录
python -m mirofish.driver ../resources/mirofish/manifest_zhuge_liang.json \
  --output ./output/zhuge
```

## 命令行参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `manifest` | 剧本清单 JSON 路径 | (必填) |
| `--voice` | TTS 语音 | manifest 里的 `voice` 字段 |
| `--ratio` | 画面比例 | manifest 里的 `ratio` 字段 |
| `--output` | 输出目录 | `app/data/mirofish/` |
| `--episodes` | 只生成指定集 (逗号分隔) | 全部 |
| `--no-video` | 只生成帧+音频 | false |
| `--dry-run` | 不生成任何文件 | false |

## Manifest 格式

```jsonc
{
  "series": "系列名",
  "simulation_json": "sim_xxx_full_export.json",  // 相对于 manifest 的路径
  "voice": "minimax:audiobook_male_1:calm:0",     // 默认语音
  "ratio": "9:16",                                 // 9:16 竖屏 / 16:9 横屏

  "episodes": [
    {
      "id": "ep_mf_zhuge_01",                     // 唯一 ID
      "title": "标题",
      "slides": [                                  // 按顺序排列，每个 slide = 一张图 + 一段旁白
        {
          "type": "debate_card",                   // AI 对话卡片 (本地渲染)
          "post_ids": [5, 1],                      // export JSON 里的 post_id
          "card_title": "标题",
          "card_subtitle": "副标题",
          "narration": "配合这张图播放的旁白文字"
        },
        {
          "type": "graph",                         // Agent 知识图谱 (本地渲染)
          "highlight_agents": ["诸葛亮", "刘备"],  // 高亮节点
          "title": "图谱标题",
          "narration": "旁白..."
        },
        {
          "type": "ink_scene",                     // 水墨画 (目前占位图，接 Dreamina 后自动生成)
          "prompt": "水墨画描述，用于 Dreamina text2image",
          "narration": "旁白..."
        }
      ]
    }
  ]
}
```

## Slide 类型

| type | 来源 | 说明 |
|------|------|------|
| `debate_card` | 本地 Pillow | 从 JSON 提取 Agent 帖子，渲染深色对话卡片 |
| `graph` | 本地 Pillow | Agent 关系知识图谱，可高亮指定角色 |
| `ink_scene` | Dreamina API | 水墨画场景 (部署前为占位图) |

## 找 post_id

export JSON 里的帖子分两个平台 (twitter / reddit)，都用同样的 `post_id`。
driver 会优先查 reddit (有评论的长帖)，再查 twitter。

快速查看所有帖子:
```bash
python -c "
import json
with open('resources/mirofish/sim_xxx.json') as f: data = json.load(f)
agents = data['agent_names']
for p in ['twitter','reddit']:
  for post in data[p]['posts']:
    name = agents[str(post['user_id'])]
    cmts = len(post.get('comments',[]))
    print(f'#{post[\"post_id\"]} {name}: {post[\"content\"][:60]}' + (f' [{cmts}回复]' if cmts else ''))
"
```

## 迭代调试技巧

```bash
# 只改了卡片样式? 删 PNG 和 MP4，保留 MP3 缓存
rm app/data/mirofish/ep_xxx/slide_*.png app/data/mirofish/ep_xxx/*.mp4

# 重新生成 (TTS 会命中缓存，秒出)
python -m mirofish.driver manifest.json --episodes ep_xxx
```

## 新建一个推演系列

1. 在 MiroFish 里跑推演，导出 `sim_xxx_full_export.json`
2. 把 JSON 放到 `resources/mirofish/`
3. 复制 `manifest_zhuge_liang.json` 改名，修改:
   - `simulation_json` 指向新 JSON
   - 编排 `episodes` 里的 `slides`
4. 运行 driver
