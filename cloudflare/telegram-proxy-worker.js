/**
 * Cloudflare Worker — Telegram API 反代（带密钥验证）
 *
 * 部署方法:
 * 1. Workers & Pages → Create Worker → 粘贴此代码 → Deploy
 * 2. Settings → Variables → 添加 SECRET_KEY (加密) → 设一个随机字符串
 * 3. Settings -> Triggers -> Custom Domains -> tg-proxy.example.com
 *
 * 调用时必须带 header: X-Proxy-Key: <你的SECRET_KEY>
 * 没有 key 或 key 错误 → 403
 */

export default {
  async fetch(request, env) {
    // 验证密钥
    const key = request.headers.get("X-Proxy-Key");
    if (!key || key !== env.TG_PROXY_KEY) {
      return new Response("Forbidden", { status: 403 });
    }

    // 转发到 Telegram API
    const url = new URL(request.url);
    url.host = "api.telegram.org";
    url.protocol = "https:";

    const newRequest = new Request(url.toString(), {
      method: request.method,
      headers: request.headers,
      body: request.body,
    });

    return fetch(newRequest);
  },
};
