# AI Daily News - 每日 AI 圈大事推送

每天 **北京时间 08:55** 自动抓取多源 AI 热门资讯，由大模型翻译英文标题并生成**中文一句话点评 + 今日 3 句话速览**，通过 **Server酱** 推送到微信，并自动归档到 `archive/YYYY-MM-DD.md`。

> 灵感与初始框架源自 [hyxhhh1013/ai-daily](https://github.com/hyxhhh1013/ai-daily)，在此基础上重构为独立非 Fork 仓库并扩展了多信息源、大模型中文点评与自动归档保活。

## 数据来源

- 🔥 **Hacker News** — 全球技术社区 AI/LLM 热门讨论（词边界精准过滤）
- 🚀 **GitHub Trending** — 每日热门 AI 开源项目（含今日新增 Star）
- 📄 **Hugging Face Daily Papers** — 当日高赞前沿 AI 论文
- 🌐 **TechCrunch AI** — 海外 AI 产业与融资动态
- 🇨🇳 **量子位** — 中文 AI 圈热门资讯

## Secrets 配置

在仓库 **Settings → Secrets and variables → Actions** 中配置：

| Name | 必填 | 说明 |
|------|------|------|
| `SERVER_CHAN_KEY` | ✅ | Server酱 SendKey（兼容 Turbo `SCT...` 与 Server酱³ `sctp...`） |
| `LLM_API_KEY` | 推荐 | 大模型 API Key（未填则自动降级为原文推送） |
| `LLM_BASE_URL` | 按需 | OpenAI 兼容地址（Gemini / Groq / OpenRouter / OpenAI 可自动识别，DeepSeek/智谱/硅基流动需填写） |
| `LLM_MODEL` | 按需 | 模型名称（如 `gemini-3.5-flash-lite`、`deepseek-chat`、`glm-4-flash` 等） |

## 历史归档

每日推送成功后会自动保存到 [`archive/`](./archive/) 目录，既方便随时回查历史日报，也能避免仓库 60 天无提交导致 GitHub Actions 定时任务自动停用。

## 本地预览（不推送微信）

```bash
python3 fetch_news.py --dry-run
```
