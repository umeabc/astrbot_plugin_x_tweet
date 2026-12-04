# 外置鉴黄 worker

这是 `astrbot_plugin_x_tweet` 的可选外置 worker 示例，使用轻量的
[OpenNSFW ONNX](https://pypi.org/project/opennsfw-onnx/) 模型。插件本身不
依赖模型，也不下载模型；只有配置了 worker 地址和模型名才会发起鉴黄请求。

## 启动

```bash
cd nsfw_worker
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 建议只监听本机；生产环境放在内网并加 token
export NSFW_WORKER_TOKEN='change-me'   # Windows: set NSFW_WORKER_TOKEN=change-me
uvicorn worker:app --host 127.0.0.1 --port 9000
```

也可以构建 Docker 镜像：

```bash
docker build -t astrbot-x-nsfw .
docker run --rm -p 9000:9000 -e NSFW_WORKER_TOKEN=change-me astrbot-x-nsfw
```

`NSFW_WORKER_TOKEN` 留空则不校验 `Authorization`，不建议在公网这样运行。

## 插件配置

```text
nsfw_enabled: true
nsfw_worker_url: http://127.0.0.1:9000/moderate
nsfw_worker_token: change-me
nsfw_worker_proxy: （留空）
nsfw_model: opennsfw
nsfw_model_params: {"providers":["CPUExecutionProvider"],"jpeg_reencode":true}
nsfw_threshold: 0.8
nsfw_timeout_seconds: 15
nsfw_fail_closed: true
nsfw_cache_ttl_seconds: 3600
```

`nsfw_model_params` 会原样传给 worker，支持：

| 参数 | 说明 |
| --- | --- |
| `model_path` | 可选，显式 ONNX 模型路径；不填使用包内置模型 |
| `providers` | ONNX Runtime 执行提供者列表，例如 `["CPUExecutionProvider"]` |
| `jpeg_reencode` | 是否按 OpenNSFW 参考实现做 JPEG 重编码，默认 `true` |
| `intra_op_num_threads` | 可选，CPU 线程数 |

## HTTP 契约

插件向 `nsfw_worker_url` 发送 `POST application/json`：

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

worker 返回：

```json
{
  "safe": false,
  "score": 0.93,
  "sfw": 0.07,
  "labels": ["nsfw"],
  "model": "opennsfw",
  "threshold": 0.8,
  "reason": "nsfw"
}
```

插件接受 `safe`、`nsfw`、`blocked`、`score` / `nsfw_score`、`labels` 等常见字段；
`score >= threshold` 或 `labels` 命中 `nsfw/explicit/porn/hentai/sexual/adult`
都会拦截。返回无法判断的结果时，默认按 `fail_closed` 处理，不发送图片。

## 注意

- OpenNSFW 主要针对写实图片训练，对二次元插画可能出现误判或漏判。上线前请用自己的图片集校准阈值，必要时替换成更适合你内容形态的模型。
- 图片会以 base64 发送给 worker；推荐部署在本机/内网，避免把用户图片发送到不可信第三方。
- 这不是法律意义上的内容安全保证，只是发送前的自动过滤层。
