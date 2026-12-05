"""Shared by the settings validator, administration UI and provider client.

Fields: label, base URL, editable model suggestion, wire protocol, vision default.
"""
PROVIDERS = {
    "deepseek": ("DeepSeek", "https://api.deepseek.com", "deepseek-flash", "chat", True),
    "qwen": ("通义千问 · 阿里云百炼", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3-vl-plus", "chat", True),
    "kimi": ("Kimi · 月之暗面", "https://api.moonshot.cn/v1", "", "chat", True),
    "glm": ("GLM · 智谱", "https://open.bigmodel.cn/api/paas/v4", "glm-4.6v", "chat", True),
    "hy": ("Hy · 腾讯混元 TokenHub", "https://tokenhub.tencentmaas.com/v1", "hy4-flash", "chat", False),
    "mimo": ("MiMo · 小米", "https://api.xiaomimimo.com/v1", "", "chat", True),
    "doubao": ("豆包 · 火山方舟", "https://ark.cn-beijing.volces.com/api/v3", "", "chat", False),
    "qianfan": ("文心 · 百度千帆", "https://qianfan.baidubce.com/v2", "", "chat", False),
    "minimax": ("MiniMax", "https://api.minimaxi.com/v1", "", "chat", False),
    "siliconflow": ("硅基流动", "https://api.siliconflow.cn/v1", "", "chat", False),
    "openai": ("OpenAI · GPT（ChatGPT）", "https://api.openai.com/v1", "", "responses", True),
    "claude": ("Claude · Anthropic", "https://api.anthropic.com/v1", "claude-sonnet-4-6", "messages", True),
    "gemini": ("Gemini · Google AI Studio", "https://generativelanguage.googleapis.com/v1beta", "", "generateContent", True),
    "grok": ("Grok · xAI", "https://api.x.ai/v1", "", "responses", True),
    "mistral": ("Mistral AI", "https://api.mistral.ai/v1", "mistral-large-latest", "chat", False),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "", "chat", False),
    "compatible": ("自定义 Chat Completions", "", "", "chat", False),
}
