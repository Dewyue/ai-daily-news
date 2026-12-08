#!/usr/bin/env python3
"""
AI Daily News - 每日 AI 圈大事推送
抓取多源 AI 资讯，经大模型翻译并生成中文一句话点评，通过 Server酱 推送到微信。
"""

import argparse
import concurrent.futures
import email.utils
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

# ─── 配置 ───────────────────────────────────────────

CST = timezone(timedelta(hours=8))
MAX_RETRIES = 3
REQUEST_TIMEOUT = 20

AI_KEYWORDS = [
    "ai", "llm", "llms", "gpt", "chatgpt", "openai", "claude", "anthropic",
    "deepseek", "gemini", "llama", "mistral", "qwen", "grok", "copilot",
    "cursor", "mcp", "rag", "agent", "agents", "agentic", "reasoning",
    "machine learning", "deep learning", "artificial intelligence",
    "neural", "transformer", "diffusion", "sora", "vlm", "multimodal",
    "pytorch", "tensorflow", "vllm", "ollama", "langchain", "langgraph",
    "huggingface", "hugging face", "codex", "openclaw",
]

AI_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(kw) for kw in AI_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

SOURCE_ICONS = {
    "Hacker News": "🔥",
    "GitHub Trending": "🚀",
    "Hugging Face Papers": "📄",
    "TechCrunch AI": "🌐",
    "量子位": "🇨🇳",
}


def is_ai_related(text: str) -> bool:
    """使用词边界匹配判断文本是否与 AI 相关，避免 'ai' 误匹配 email/train/main 等词"""
    normalized = re.sub(r"[-_/]+", " ", text)
    return bool(AI_PATTERN.search(normalized))


def build_push_url(send_key: str) -> str:
    """兼容 Server酱 Turbo (SCT...) 与 Server酱³ (sctp...)"""
    m = re.match(r"^sctp(\d+)t", send_key)
    if m:
        return f"https://{m.group(1)}.push.ft07.com/send/{send_key}.send"
    return f"https://sctapi.ftqq.com/{send_key}.send"


def strip_html(raw: str) -> str:
    """清理 HTML 标签并折叠空白"""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# ─── 数据结构 ─────────────────────────────────────────

@dataclass
class NewsItem:
    title: str
    url: str = ""
    meta: str = ""         # 展示在底部的元信息（点赞/评论/今日新增 Star 等）
    context: str = ""      # 给大模型参考的原始简介/摘要
    source: str = ""
    lang: str = "en"       # "en" 或 "zh"
    keep_orig_title: bool = False  # GitHub 仓库名等保留原名
    title_zh: str = ""     # 大模型翻译后的中文标题
    comment: str = ""      # 大模型生成的中文一句话点评


# ─── 网络请求工具 ─────────────────────────────────────

def fetch_json(url: str) -> Optional[object]:
    """带重试的 JSON 请求"""
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "ai-daily-news-bot/1.0 (https://github.com/Dewyue/ai-daily-news)",
                "Accept": "application/json",
            })
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"  ⚠ 请求失败 (第{attempt + 1}次): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2)
    return None


def fetch_text(url: str) -> Optional[str]:
    """带重试的文本请求"""
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            })
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            print(f"  ⚠ 请求失败 (第{attempt + 1}次): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2)
    return None


def parse_rss_datetime(date_str: str) -> Optional[datetime]:
    """解析 RSS pubDate 或 ISO 8601 时间"""
    if not date_str:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    try:
        iso = date_str.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def fetch_rss_items(
    url: str,
    source: str,
    lang: str = "en",
    limit: int = 4,
    max_age_hours: int = 48,
) -> list[NewsItem]:
    """通用 RSS 2.0 抓取器（按时间过滤最近 48 小时，若为空则回退最新条）"""
    xml_text = fetch_text(url)
    if not xml_text:
        return []

    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as e:
        print(f"  ⚠ {source} RSS XML 解析失败: {e}")
        return []

    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=max_age_hours)

    recent: list[NewsItem] = []
    fallback: list[NewsItem] = []

    for node in root.findall(".//item"):
        title = strip_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        desc = strip_html(node.findtext("description") or "")
        pub_dt = parse_rss_datetime(node.findtext("pubDate") or "")

        if not title or not link:
            continue

        meta = ""
        if pub_dt:
            meta = pub_dt.astimezone(CST).strftime("%m-%d %H:%M")

        item = NewsItem(
            title=title,
            url=link,
            meta=meta,
            context=desc[:300],
            source=source,
            lang=lang,
        )
        fallback.append(item)
        if pub_dt is None or pub_dt >= cutoff:
            recent.append(item)

    chosen = recent if recent else fallback
    return chosen[:limit]


# ─── 新闻源 ─────────────────────────────────────────

def fetch_hackernews_ai(limit: int = 6) -> list[NewsItem]:
    """从 Hacker News 获取 AI 相关热门文章"""
    print("  📥 Hacker News...")
    items: list[NewsItem] = []

    data = fetch_json("https://hacker-news.firebaseio.com/v0/topstories.json")
    if not isinstance(data, list):
        return items

    story_ids = data[:80]

    def _get_story(sid: int) -> Optional[dict]:
        res = fetch_json(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")
        return res if isinstance(res, dict) else None

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        stories = list(pool.map(_get_story, story_ids))

    for story in stories:
        if len(items) >= limit:
            break
        if not story or not story.get("title"):
            continue

        title = html.unescape(story["title"]).strip()
        if not is_ai_related(title):
            continue

        sid = story.get("id")
        url = story.get("url") or f"https://news.ycombinator.com/item?id={sid}"
        score = story.get("score", 0)
        comments = story.get("descendants", 0)
        meta_parts = []
        if score:
            meta_parts.append(f"⬆ {score} 分")
        if comments:
            meta_parts.append(f"💬 {comments} 评论")

        items.append(NewsItem(
            title=title,
            url=url,
            meta=" · ".join(meta_parts),
            context=strip_html(story.get("text") or "")[:240],
            source="Hacker News",
            lang="en",
        ))

    return items


def fetch_github_trending_ai(limit: int = 5) -> list[NewsItem]:
    """从 GitHub Trending 获取 AI 热门仓库"""
    print("  📥 GitHub Trending AI...")
    items: list[NewsItem] = []

    html_content = fetch_text("https://github.com/trending?since=daily")
    if not html_content:
        return items

    articles = re.findall(
        r'<article\b[^>]*class="[^"]*Box-row[^"]*"[^>]*>(.*?)</article>',
        html_content,
        re.DOTALL,
    )

    for block in articles:
        if len(items) >= limit:
            break

        h2_match = re.search(
            r'<h2[^>]*>.*?href="/([^/"?#]+/[^/"?#]+)"[^>]*>.*?</h2>',
            block,
            re.DOTALL,
        )
        if not h2_match:
            continue
        repo_full = h2_match.group(1).strip()

        desc_match = re.search(
            r'<p\b[^>]*class="[^"]*col-9[^"]*"[^>]*>(.*?)</p>',
            block,
            re.DOTALL,
        )
        desc = strip_html(desc_match.group(1)) if desc_match else ""

        if not (is_ai_related(repo_full) or is_ai_related(desc)):
            continue

        stars_today_match = re.search(r"([\d,]+)\s+stars\s+today", block, re.IGNORECASE)
        stars_today = f"⭐ +{stars_today_match.group(1)} today" if stars_today_match else ""

        items.append(NewsItem(
            title=repo_full,
            url=f"https://github.com/{repo_full}",
            meta=stars_today,
            context=desc[:260],
            source="GitHub Trending",
            lang="en",
            keep_orig_title=True,
        ))

    return items


def fetch_hf_daily_papers(limit: int = 4) -> list[NewsItem]:
    """从 Hugging Face Daily Papers 获取当日最热 AI 论文"""
    print("  📥 Hugging Face Daily Papers...")
    data = fetch_json("https://huggingface.co/api/daily_papers")
    if not isinstance(data, list):
        return []

    # 按点赞数倒序，优先高关注论文
    sorted_papers = sorted(
        data,
        key=lambda x: (x.get("paper", {}).get("upvotes") or 0),
        reverse=True,
    )

    items: list[NewsItem] = []
    for entry in sorted_papers[:limit]:
        paper = entry.get("paper") or {}
        title = (entry.get("title") or paper.get("title") or "").strip()
        paper_id = (paper.get("id") or "").strip()
        if not title or not paper_id:
            continue

        upvotes = paper.get("upvotes") or 0
        summary = strip_html(paper.get("summary") or entry.get("summary") or "")
        meta = f"👍 {upvotes} 赞 · arXiv:{paper_id}" if upvotes else f"arXiv:{paper_id}"

        items.append(NewsItem(
            title=title,
            url=f"https://huggingface.co/papers/{paper_id}",
            meta=meta,
            context=summary[:360],
            source="Hugging Face Papers",
            lang="en",
        ))

    return items


def fetch_techcrunch_ai(limit: int = 4) -> list[NewsItem]:
    """从 TechCrunch AI RSS 获取海外产业资讯"""
    print("  📥 TechCrunch AI...")
    return fetch_rss_items(
        url="https://techcrunch.com/category/artificial-intelligence/feed/",
        source="TechCrunch AI",
        lang="en",
        limit=limit,
        max_age_hours=48,
    )


def fetch_qbitai(limit: int = 4) -> list[NewsItem]:
    """从量子位 RSS 获取中文 AI 资讯"""
    print("  📥 量子位 RSS...")
    return fetch_rss_items(
        url="https://www.qbitai.com/feed",
        source="量子位",
        lang="zh",
        limit=limit,
        max_age_hours=48,
    )


def fetch_all_news() -> list[NewsItem]:
    """聚合所有来源的新闻"""
    all_items: list[NewsItem] = []

    sources = [
        ("Hacker News", fetch_hackernews_ai),
        ("GitHub Trending", fetch_github_trending_ai),
        ("Hugging Face Papers", fetch_hf_daily_papers),
        ("TechCrunch AI", fetch_techcrunch_ai),
        ("量子位", fetch_qbitai),
    ]

    for name, fetcher in sources:
        try:
            items = fetcher()
            print(f"    → 获取到 {len(items)} 条")
            all_items.extend(items)
        except Exception as e:
            print(f"  ❌ {name} 抓取失败: {e}")

    return all_items


# ─── 大模型翻译与一句话点评 ─────────────────────────────

def resolve_llm_config() -> Optional[tuple[str, str, str]]:
    """
    解析大模型配置，返回 (endpoint_url, api_key, model)。
    支持任意 OpenAI 兼容接口（DeepSeek / 智谱 / 硅基流动 / Gemini / OpenAI / OpenRouter / Groq 等）。
    """
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        return None

    base_url = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("LLM_MODEL", "").strip()

    if not base_url:
        if api_key.startswith(("AIza", "AQ.")):
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
            model = model or "gemini-3.5-flash-lite"
        elif api_key.startswith("gsk_"):
            base_url = "https://api.groq.com/openai/v1"
            model = model or "llama-3.3-70b-versatile"
        elif api_key.startswith("sk-or-"):
            base_url = "https://openrouter.ai/api/v1"
            model = model or "google/gemini-2.5-flash"
        else:
            base_url = "https://api.openai.com/v1"
            model = model or "gpt-4o-mini"
    else:
        model = model or "gpt-4o-mini"

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    return endpoint, api_key, model


def _call_chat_completions(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    use_json_mode: bool = True,
) -> str:
    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 8192,
    }
    if use_json_mode:
        payload["response_format"] = {"type": "json_object"}

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "ai-daily-news-bot/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]


def enrich_with_llm(items: list[NewsItem]) -> list[str]:
    """
    批量调用大模型：
    1. 为所有英文条目翻译中文标题（GitHub 仓库保留 owner/repo 原名）
    2. 为每条资讯生成 20~45 字中文一句话点评
    3. 生成顶部 3 句话「今日速览」
    若未配置密钥或调用失败，则平滑降级返回空速览，不影响正常推送。
    """
    if not items:
        return []

    cfg = resolve_llm_config()
    if not cfg:
        print("  ℹ 未配置 LLM_API_KEY，跳过大模型翻译与点评（使用原文推送）")
        return []

    endpoint, api_key, model = cfg
    print(f"🤖 正在调用大模型生成中文翻译与点评 ({model})...")

    payload_items = []
    for idx, item in enumerate(items):
        payload_items.append({
            "id": idx,
            "source": item.source,
            "lang": item.lang,
            "keep_orig_title": item.keep_orig_title,
            "title": item.title,
            "context": item.context,
        })

    system_prompt = (
        "你是一位资深 AI 行业与开源技术编辑，正在把今日抓取的 AI 资讯整理成微信移动端日报。\n"
        "请严格输出合法的 JSON 对象，不要输出任何额外说明或 Markdown 围栏，结构如下：\n"
        "{\n"
        '  "overview": ["今日最核心动态/趋势 1（25~45字）", "动态 2", "动态 3"],\n'
        '  "items": [\n'
        '    {"id": 0, "title_zh": "中文标题", "comment": "20~45字中文一句话点评"}\n'
        "  ]\n"
        "}\n"
        "规则：\n"
        "1. 保留 OpenAI、Claude、Anthropic、DeepSeek、Qwen、Gemini、LLM、MCP、Agent、Cursor 等专有名词不强行意译。\n"
        "2. 若 keep_orig_title 为 true（如 GitHub 仓库名），title_zh 直接保留原仓库名；若 lang 为 zh，title_zh 可直接保留或微调得更精炼。\n"
        "3. comment 必须言之有物：讲清「它是什么 / 解决了什么问题 / 为什么值得关注」，禁用「引发广泛关注」「值得持续跟踪」等空话。\n"
        "4. items 必须完整覆盖输入的每一个 id。"
    )

    user_prompt = json.dumps(payload_items, ensure_ascii=False)

    raw_reply = ""
    try:
        raw_reply = _call_chat_completions(endpoint, api_key, model, system_prompt, user_prompt, use_json_mode=True)
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        if e.code == 400:
            print(f"  ⚠ JSON 模式返回 400，回退普通模式重试: {err_body}")
            try:
                raw_reply = _call_chat_completions(endpoint, api_key, model, system_prompt, user_prompt, use_json_mode=False)
            except Exception as e2:
                print(f"  ⚠ 大模型调用失败，降级为原文推送: {e2}")
                return []
        else:
            print(f"  ⚠ 大模型调用失败 (HTTP {e.code})，降级为原文推送: {err_body}")
            return []
    except Exception as e:
        print(f"  ⚠ 大模型调用失败，降级为原文推送: {e}")
        return []

    # 清理可能包裹的代码块并解析 JSON
    cleaned = raw_reply.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as e:
        print(f"  ⚠ 大模型输出 JSON 解析失败，降级为原文推送: {e}")
        return []

    enriched_count = 0
    for entry in parsed.get("items", []):
        idx = entry.get("id")
        if isinstance(idx, int) and 0 <= idx < len(items):
            title_zh = (entry.get("title_zh") or "").strip()
            comment = (entry.get("comment") or "").strip()
            if title_zh and not items[idx].keep_orig_title:
                items[idx].title_zh = title_zh
            if comment:
                items[idx].comment = comment
            enriched_count += 1

    overview = [str(line).strip() for line in parsed.get("overview", []) if str(line).strip()]
    print(f"  ✅ 已完成 {enriched_count}/{len(items)} 条中文翻译与点评")
    return overview[:3]


# ─── 格式化与推送 ─────────────────────────────────────

def format_message(items: list[NewsItem], overview: list[str]) -> tuple[str, str]:
    """格式化为 Server酱 消息 (title, content)"""
    today = datetime.now(CST).strftime("%Y-%m-%d")
    title = f"🤖 AI 圈大事日报 - {today}"

    lines = [f"# 🤖 AI 圈大事日报 · {today}\n"]

    if overview:
        lines.append("> **💡 今日 3 句话速览**")
        for point in overview:
            lines.append(f"> - {point}")
        lines.append("")

    if not items:
        lines.append("😴 今天暂无 AI 大事件，休息一下～\n")
    else:
        grouped: dict[str, list[NewsItem]] = {}
        for item in items:
            grouped.setdefault(item.source, []).append(item)

        for src, src_items in grouped.items():
            icon = SOURCE_ICONS.get(src, "📌")
            lines.append(f"---\n### {icon} {src}\n")
            for i, item in enumerate(src_items, 1):
                display_title = (item.title_zh or item.title).strip()
                if item.url:
                    lines.append(f"{i}. **[{display_title}]({item.url})**")
                else:
                    lines.append(f"{i}. **{display_title}**")

                # 优先展示大模型一句话点评；降级时展示原始简介截断
                if item.comment:
                    lines.append(f"   💬 {item.comment}")
                elif item.context:
                    snippet = item.context[:110] + ("…" if len(item.context) > 110 else "")
                    lines.append(f"   {snippet}")

                meta_parts = []
                if item.meta:
                    meta_parts.append(item.meta)
                if item.title_zh and item.lang == "en" and item.title_zh != item.title:
                    short_orig = item.title[:70] + ("…" if len(item.title) > 70 else "")
                    meta_parts.append(f"原题：{short_orig}")
                if meta_parts:
                    lines.append(f"   _{' · '.join(meta_parts)}_")
                lines.append("")

    content = "\n".join(lines)
    short_title = title[:200]
    summary = f"共 {len(items)} 条精选 · 含中文翻译与点评" if overview else f"共 {len(items)} 条资讯"
    push_content = f"{summary}\n\n{content}"

    return short_title, push_content


def save_archive(content: str, archive_dir: str = "archive") -> str:
    """将当日日报归档为 Markdown 文件，方便回查并保持仓库活跃防止定时任务自动停用"""
    today = datetime.now(CST).strftime("%Y-%m-%d")
    os.makedirs(archive_dir, exist_ok=True)
    path = os.path.join(archive_dir, f"{today}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(content.rstrip() + "\n")
    print(f"  📁 已归档日报: {path}")
    return path


def push_to_wechat(send_key: str, title: str, content: str) -> bool:
    """通过 Server酱 推送消息到微信"""
    push_url = build_push_url(send_key)
    data = urllib.parse.urlencode({
        "title": title,
        "desp": content,
    }).encode("utf-8")

    try:
        req = urllib.request.Request(push_url, data=data, headers={
            "Content-Type": "application/x-www-form-urlencoded",
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if result.get("code") == 0:
                print(f"  ✅ 推送成功: {title}")
                return True
            else:
                print(f"  ❌ 推送失败: {result}")
                return False
    except Exception as e:
        print(f"  ❌ 推送异常: {e}")
        return False


# ─── 主流程 ─────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="AI Daily News fetcher, summarizer, and pusher")
    parser.add_argument("--dry-run", action="store_true", help="仅抓取与总结并打印预览，不推送微信")
    args = parser.parse_args()

    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    send_key = os.environ.get("SERVER_CHAN_KEY", "").strip()

    if not dry_run and not send_key:
        print("❌ 请设置环境变量 SERVER_CHAN_KEY（或使用 --dry-run 本地预览）")
        sys.exit(1)

    now_str = datetime.now(CST).strftime("%Y-%m-%d %H:%M")
    print(f"\n{'=' * 50}")
    print(f"  🤖 AI Daily News - {now_str} (UTC+8)")
    print(f"{'=' * 50}\n")

    print("📡 正在抓取多源 AI 资讯...\n")
    items = fetch_all_news()
    print(f"\n📊 共获取 {len(items)} 条 AI 相关资讯\n")

    overview = enrich_with_llm(items)
    title, content = format_message(items, overview)

    if dry_run:
        print("\n🧪 [DRY RUN] 推送预览：\n")
        print(f"标题: {title}\n")
        print(content)
        return

    ok = push_to_wechat(send_key, title, content)
    if not ok:
        sys.exit(1)

    save_archive(content)

    print(f"\n{'=' * 50}")
    print("  ✅ 完成！")
    print(f"{'=' * 50}\n")


if __name__ == "__main__":
    main()
