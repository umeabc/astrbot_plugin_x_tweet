# X 推文解析（astrbot_plugin_x_tweet）

发送 X/Twitter 链接，插件会读取推文作者、正文、图片和 GIF 并直接发到当前会话。

支持：

- 直接发送链接，或使用 `/x 链接`
- 显示 `昵称 (@用户名)`、正文、发布时间和互动数据
- 链接后可加 `zh-cn`、`zh` 或 `中文`，用 AstrBot LLM 翻译正文
- 多张图自动缩放拼成一张图：2 张左右并排、3 张左 1 右 2/3、4 张 2x2、5 张上 2 下 3、6 张三列两行、7 张上 3 下 4、8 张四列两行、9 张九宫格
- 超过 9 张图片时，必须在链接中带 `/photo/序号` 指定单张
- GIF 推文自动转成动画 GIF 发送；多个 GIF 取首帧拼缩略图并标记 `GIF`；普通视频不抓取
- 插件内独立代理设置，不受 AstrBot 全局代理配置影响
- 可选外置鉴黄 worker：配置 worker 地址和模型名后才启用
- fxtwitter → vxtwitter → syndication 多解析源自动回退

## 效果

输入：

```text
https://x.com/Iroha_14K/status/2002542796918698349
```

或：

```text
/x https://x.com/Iroha_14K/status/2002542796918698349
```

输出（发布时间和互动数据以实际推文为准）：

```text
黒見いろは＠おうち待機中 (@Iroha_14K)
北京路駅
🕒 2025-12-21 08:53
🔁 8 ❤️ 18 👁 1.1K
```

随后发送推文中的图片。互动数字会按 `1.1K` / `1.2M` 形式缩写；解析源没有返回的项会省略。

## 安装

1. 将整个 `astrbot_plugin_x_tweet` 文件夹放到 AstrBot 的 `data/plugins/` 下。
2. 在 AstrBot WebUI 的插件管理里重载插件，或重启 AstrBot。
3. 打开插件配置，按需修改代理和图片阈值。

也可以把本目录打成 zip 后在 AstrBot 插件页安装。

依赖 `aiohttp`、`imageio-ffmpeg`（GIF 转换）和 `Pillow`（多图拼图），AstrBot 安装插件时会按 `requirements.txt` 安装；如果系统已有 ffmpeg，也可以通过 `gif_ffmpeg_path` 指定。

## 配置

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `proxy` | `""` | 插件独立代理。默认直连；例如填 `http://127.0.0.1:7890`，也支持 `http://user:pass@host:port`。 |
| `timeout_seconds` | `15` | 单次 HTTP 超时，3–120 秒。 |
| `collage_enabled` | `true` | 多张图片是否自动拼接成一张图。 |
| `collage_max_images` | `9` | 拼图上限，最大 9；超过且未指定 `/photo/序号` 时拒绝发送图片。 |
| `collage_cell_size` | `512` | 拼图单格边长，160–1024 像素。 |
| `collage_gap` | `8` | 拼图图片间距，0–32 像素。 |
| `collage_fit` | `cover` | `cover` 裁剪填满或 `contain` 完整显示。 |
| `collage_bg` | `#111111` | 拼图背景色。 |
| `providers` | `["fxtwitter","vxtwitter","syndication"]` | 解析源顺序，失败自动回退。 |
| `include_quote` | `true` | 是否附带引用推文的作者和文字。 |
| `include_source_link` | `false` | 是否在末尾附带原推文链接。 |
| `include_stats` | `true` | 是否显示 🔁 转发、❤️ 喜欢、👁 浏览数据。 |
| `include_time` | `true` | 是否显示推文发布时间。 |
| `timezone` | `Asia/Shanghai` | 发布时间使用的 IANA 时区；留空则用运行环境本地时区。 |
| `translate_provider_id` | `""` | 中文翻译使用的 AstrBot Provider ID；留空用当前会话默认 Provider。 |
| `translate_model` | `""` | 中文翻译使用的模型名；留空用所选 Provider 的默认模型。 |
| `translate_timeout_seconds` | `30` | 翻译请求超时，5–120 秒。 |
| `gif_max_width` | `640` | GIF 最大宽度，160–1280 像素。 |
| `gif_fps` | `15` | GIF 帧率，5–30。 |
| `gif_max_seconds` | `10` | GIF 最多截取秒数，1–30。 |
| `gif_max_bytes` | `31457280` | GIF 源视频下载上限，默认 30 MiB。 |
| `gif_ffmpeg_path` | `""` | ffmpeg 路径；留空用 PATH 或 imageio-ffmpeg。 |
| `gif_fallback_video` | `true` | GIF 转换失败时改为发送 MP4 视频。 |
| `nsfw_enabled` | `false` | 是否启用外置鉴黄；默认关闭。 |
| `nsfw_worker_url` | `""` | worker 完整地址，例如 `http://127.0.0.1:9000/moderate`。 |
| `nsfw_worker_token` | `""` | worker 的 Bearer Token，可选。 |
| `nsfw_worker_proxy` | `""` | 访问 worker 的代理，可选；本机 worker 通常留空。 |
| `nsfw_model` | `""` | 传给 worker 的模型名，例如 `opennsfw`。 |
| `nsfw_model_params` | `""` | JSON 对象字符串，原样传给 worker。 |
| `nsfw_threshold` | `0.8` | score 达到该值即拦截，0–1。 |
| `nsfw_timeout_seconds` | `15` | worker 超时，3–120 秒。 |
| `nsfw_fail_closed` | `true` | worker 异常时是否阻止图片发送。 |
| `nsfw_cache_ttl_seconds` | `3600` | 鉴黄结果缓存秒数，0 为不缓存。 |
| `max_response_bytes` | `2097152` | JSON 响应体上限，高级设置。 |
| `max_image_bytes` | `20971520` | 单张图片上限，高级设置。 |

> 插件默认直连。需要代理时填写实际地址，例如 `http://127.0.0.1:7890`。
>
> 如果 AstrBot 跑在 Docker 中，容器里的 `127.0.0.1` 不是宿主机，通常需要改成 `http://host.docker.internal:7890`（Windows/macOS）或宿主机局域网 IP。

## 多图拼接与单张抓取

不再询问「是否发送全部图片」，而是自动拼图：

| 图片数 | 布局 |
| --- | --- |
| 1 | 原图直接发送 |
| 2 | 左右并排 |
| 3 | 左边第 1 张，右边第 2、3 张上下排列 |
| 4 | 2x2 网格（1 2 / 3 4） |
| 5 | 上 2 张、下 3 张 |
| 6 | 3 列 x 2 行 |
| 7 | 上 3 张、下 4 张 |
| 8 | 4 列 x 2 行 |
| 9 | 3x3 网格（九宫格） |

拼图图片按顺序编号，超出 `collage_max_images` 的部分不会进入拼图。

如果推文超过 9 张图片，链接里**必须**带 `/photo/序号`，只抓取指定的一张，例如：

```text
https://x.com/user/status/123/photo/2
https://x.com/user/status/123/zh-cn/photo/2
```

不带 `/photo/序号` 时会直接提示改用带序号的链接，不会发送图片。序号从 1 开始；序号超出图片总数会报错。图片和 GIF 一起计数时，图片在前、GIF 在后。

拼图默认使用 Pillow 裁剪填满单元格（`collage_fit: cover`）；改成 `contain` 可完整显示原图并保留背景边。拼图失败时会回退为分别发送图片并提示。

## GIF 支持

只处理解析结果里 `type: "gif"` 的媒体（X 的“GIF”左下角标识），普通视频（左下角有倒计时）不会下载。

X 的 GIF 实际以 MP4 存储，插件会：

1. 通过代理下载该 MP4
2. 用 ffmpeg 转成循环播放的 GIF（默认 640 宽、15fps、最多 10 秒）
3. 以 AstrBot 图片组件发送 GIF

`requirements.txt` 已包含 `imageio-ffmpeg`，通常无需手动装 ffmpeg；也可设置 `gif_ffmpeg_path` 使用系统 ffmpeg。

如果转换失败且 `gif_fallback_video: true`，会改为发送 MP4 视频并提示；设为 `false` 则跳过该 GIF。

如果一条推文里有多个 GIF，会截取每个 GIF 的首帧拼成缩略图，并在缩略图左下角标记 `GIF`；单个 GIF 仍发送动画 GIF。GIF 计入 `/photo/序号` 的图片总数（图片在前、GIF 在后）。

GIF 转换出的字节在启用外置鉴黄时会作为 `.gif` 图片一起送检。

## 中文翻译

参照 fxtwitter 在链接后加语言代码的方式，支持：

```text
https://x.com/user/status/123/zh-cn
https://x.com/user/status/123/zh
https://x.com/user/status/123/中文
https://x.com/user/status/123?lang=zh-cn
```

输出示例：

```text
黒見いろは＠おうち待機中 (@Iroha_14K)
📑 中文翻译
北京路站
🕒 2025-12-21 08:53
🔁 0 ❤️ 0 👁 57
```

翻译使用 AstrBot 的 LLM Provider，不需要额外 API Key：

- `translate_provider_id` 留空：使用当前会话的默认 Provider。
- 填写 Provider ID：固定使用该 Provider；ID 可在 AstrBot 的模型提供商配置中查看。
- `translate_model` 留空：使用所选 Provider 的默认模型。
- 想固定模型时填写模型名，例如 `gpt-4o-mini`、`gemini-2.5-flash`（以你的 Provider 支持为准）。
- 指定模型失败时，先回退到该 Provider 的默认模型；仍失败再回退到当前默认 Provider 的默认模型。
- 所有回退都失败时，发送原文并提示“自动翻译失败”。
- 翻译结果只显示中文译文，不再重复显示原文。
- 原文本身已经是中文时跳过翻译。
- 翻译只处理主贴正文，不翻译引用推文。
- 每次带中文选项的请求都会调用一次 LLM，可能产生 token 消耗。

## 可选：外置鉴黄

插件本身不内置模型，也不下载模型；默认完全不检测。只有同时满足以下条件才会启用：

- `nsfw_enabled: true`
- `nsfw_worker_url` 填写完整地址
- `nsfw_model` 填写 worker 支持的模型名

启用后的流程：

- 图片先下载，再逐张发送给 worker 检测，全部通过后才拼图/发送。
- 任一图片未通过或 worker 异常，则不发送图片。
- 未通过时仍会保留正文/时间/互动数据，并追加提示：
  - 未通过：`🚫 图片未通过内容安全检查，已取消发送。`
  - 服务异常且 `nsfw_fail_closed: true`：`⚠️ 图片内容安全检查失败，已取消发送。`
- `nsfw_fail_closed: false` 时，worker 异常会放行图片并追加“未完成安全检查”的提示；不建议用于严格场景。
- 图片 SHA-256 结果会按 `nsfw_cache_ttl_seconds` 缓存，避免重复请求。

worker 请求体：

```json
{
  "image_base64": "....",
  "mime_type": "image/jpeg",
  "model": "opennsfw",
  "parameters": {"providers": ["CPUExecutionProvider"]},
  "threshold": 0.8,
  "tweet_id": "2002542796918698349"
}
```

worker 返回 `safe`、`score`、`labels` 等字段即可；`score >= threshold`、`safe: false` 或标签命中 `nsfw/explicit/porn/hentai/sexual/adult` 都会拦截。

仓库内提供了一个基于 OpenNSFW ONNX 的轻量示例 worker：

- [nsfw_worker/README.md](https://github.com/umeabc/astrbot_plugin_x_tweet/tree/main/nsfw_worker)
- 启动后把 `nsfw_worker_url` 填成 `http://127.0.0.1:9000/moderate`
- 图片会以 base64 发给 worker；建议部署在本机/内网，不要暴露到公网

OpenNSFW 对写实图片更有效，二次元插画可能误判/漏判，请用自己的图片集校准阈值；自动鉴黄不构成法律意义上的内容安全保证。

## 代理与网络

插件使用自己的 `aiohttp.ClientSession(trust_env=False)`，因此：

- 不会读取系统环境变量里的 `HTTP_PROXY` / `HTTPS_PROXY`；
- 不会被 AstrBot 的全局网络设置覆盖；
- 推文 JSON 和图片下载都走 `proxy`。

解析源：

- `fxtwitter`：`https://api.fxtwitter.com/status/<id>`
- `vxtwitter`：`https://api.vxtwitter.com/status/<id>`
- `syndication`：`https://cdn.syndication.twimg.com/tweet-result?id=<id>&token=a`

这些是公开的第三方/官方嵌入接口，不是 X 私有 API。若某个源临时不可用，插件会按配置顺序尝试下一个。

## 说明与边界

- 只处理推文主贴的图片；引用推文只附带作者和文字，不下载引用推文的图片。
- 视频/GIF 不下载，避免大文件和平台视频兼容问题；正文仍会正常显示。
- 不同解析源返回的字段不完全一致：fxtwitter 通常有转发/喜欢/浏览，vxtwitter 可能没有浏览量，syndication 可能只有喜欢数；缺失项不会显示。
- 受保护账号、已删除推文、被限制的内容会返回失败提示。
- 图片会先通过插件代理下载，再以 AstrBot 图片组件发送；临时文件在事件结束后由 AstrBot 清理。
- 只接受 `pbs.twimg.com` / `video.twimg.com` 的图片地址，避免把任意 URL 当作图片下载。
- 链接中的用户名可以是任意值，实际解析以 status id 为准；`/i/status/...`、`/photo/1`、`?s=20` 等后缀都可以处理。

## 开发与测试

```bash
# 单元测试（无需 AstrBot，测试纯解析/格式化逻辑）
python -m pytest -q

# 真实接口检查（需要代理时设置 X_PROXY）
python tools/live_check.py "https://x.com/Iroha_14K/status/2002542796918698349"
```

`tools/live_check.py` 会读取 `X_PROXY` 环境变量；不设置则直连，打印解析结果并下载图片到临时目录。

## 常见问题

**发送后提示连接失败/超时**

检查 `proxy` 是否可从 AstrBot 所在机器访问。先在 AstrBot 机器上执行：

```bash
curl -x http://127.0.0.1:7890 https://api.fxtwitter.com/status/20
```

能返回 JSON 才说明代理可用。

**能看到文字但图片失败**

图片走 `pbs.twimg.com`，有些代理只允许 API 域名。请确认代理支持该域名；失败时插件会提示“X 张图片下载失败”，不会影响正文。

**超过 9 张图时没有发送图片**

超过 9 张图片必须在链接中加 `/photo/序号` 指定单张，例如 `.../photo/1`；不带序号时插件会提示而不发送图片。

**群里任何人发 X 链接都会触发**

这是直接发送链接的预期行为。插件使用正则过滤器，不依赖 AstrBot 唤醒前缀；如果不想在群内自动响应，可在 AstrBot 的插件/会话配置中限制插件作用范围。
