import re
import os
import html
import smtplib
from datetime import datetime
from email.message import EmailMessage
from urllib.parse import quote

import feedparser
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

# ===== 設定區：Google 新聞 RSS 的語系參數 =====
GN_TW = "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"   # 台灣繁中
GN_EN = "&hl=en-US&gl=US&ceid=US:en"         # 美國英文
GN_SEARCH = "https://news.google.com/rss/search?q="

# ===== 設定區：要抓的來源 =====
# 格式：(名稱, 網址, 區塊, 是否用關鍵字過濾)
# 區塊：life 生活 / work 工作 / career 求職
FEEDS = [
    # ---- 生活：國內外新聞 ----
    ("Google新聞 台灣頭條", "https://news.google.com/rss" + "?" + GN_TW[1:], "life", False),
    ("Google新聞 國際", "https://news.google.com/rss/headlines/section/topic/WORLD?" + GN_TW[1:], "life", False),
    ("BBC World", "http://feeds.bbci.co.uk/news/world/rss.xml", "life", False),

    # ---- 工作：數據技術 ----
    ("Hacker News", "https://hnrss.org/frontpage", "work", True),
    ("Reddit r/dataengineering", "https://www.reddit.com/r/dataengineering/.rss", "work", True),
    ("Reddit r/datascience", "https://www.reddit.com/r/datascience/.rss", "work", True),
    ("Databricks Blog", "https://www.databricks.com/feed", "work", True),
    ("DuckDB Releases", "https://github.com/duckdb/duckdb/releases.atom", "work", False),
    ("Airflow Releases", "https://github.com/apache/airflow/releases.atom", "work", False),

    # ---- 工作：語言與職場能力 ----
    ("Google新聞 語言學習", GN_SEARCH + quote("英文學習 OR 多益 OR 語言學習 when:7d") + GN_TW, "work", False),
    ("Google新聞 職場技能", GN_SEARCH + quote("職場技能 OR 簡報技巧 OR 專案管理 when:7d") + GN_TW, "work", False),

    # ---- 求職：準備與趨勢 ----
    ("104職場力", "https://blog.104.com.tw/feed/", "career", False),
    ("Google新聞 求職就業", GN_SEARCH + quote("求職 OR 徵才 OR 就業市場 OR 裁員 when:1d") + GN_TW, "career", False),
    ("Google News Job Market", GN_SEARCH + quote("job market OR hiring trends OR layoffs when:1d") + GN_EN, "career", False),
]

# ===== 設定區：關鍵字搜尋（自動產生 Google 新聞搜尋來源）=====
# 格式：(區塊, 語言 tw/en, 搜尋字詞, 時間範圍)
# 時間範圍：1d = 一天、3d = 三天、7d = 一週
# 搜尋語法：OR 表示「或」，"雙引號" 表示完整詞組，-字詞 表示排除
SEARCH_TOPICS = [
    # ---- 工作：數據領域（中文）----
    ("work", "tw", "大數據 OR 資料工程 OR 資料平台", "3d"),
    ("work", "tw", "資料分析 OR 數據分析 OR 資料科學", "3d"),
    ("work", "tw", "商業智慧 OR \"Power BI\" OR Tableau OR 儀表板", "7d"),
    ("work", "tw", "數據治理 OR 資料品質 OR 資料庫", "7d"),

    # ---- 工作：數據領域（英文）----
    ("work", "en", "\"data engineering\" OR \"data pipeline\"", "3d"),
    ("work", "en", "\"data analytics\" OR \"business intelligence\"", "3d"),
    ("work", "en", "lakehouse OR \"data warehouse\" OR Snowflake OR Databricks", "3d"),
    ("work", "en", "\"Apache Spark\" OR Kafka OR Airflow OR dbt", "7d"),
    ("work", "en", "\"time series\" OR forecasting OR \"causal inference\"", "7d"),

    # ---- 工作：語言與職場能力 ----
    ("work", "tw", "英文學習 OR 多益 OR 語言學習", "7d"),
    ("work", "tw", "職場技能 OR 簡報技巧 OR 專案管理", "7d"),

    # ---- 求職：中文 ----
    ("career", "tw", "求職 OR 徵才 OR 就業市場 OR 裁員", "1d"),
    ("career", "tw", "薪資 OR 調薪 OR 人才需求 OR 缺工", "3d"),
    ("career", "tw", "資料分析師 OR 數據分析師 OR 資料工程師 OR 資料科學家", "7d"),
    ("career", "tw", "履歷 OR 面試技巧 OR 轉職", "7d"),

    # ---- 求職：英文 ----
    ("career", "en", "\"job market\" OR \"hiring trends\" OR layoffs", "1d"),
    ("career", "en", "\"data analyst\" OR \"data engineer\" jobs skills", "7d"),
    ("career", "en", "\"future of work\" OR \"remote work\" OR \"AI jobs\"", "3d"),
]

for section, lang, query, period in SEARCH_TOPICS:
    params = GN_TW if lang == "tw" else GN_EN
    url = GN_SEARCH + quote(f"{query} when:{period}") + "&" + params
    FEEDS.append((f"搜尋：{query}", url, section, False))

# ===== 設定區：各區塊的關鍵字 =====
# 用途：(1) 幫文章貼分類標籤 (2) 過濾「是否用關鍵字過濾 = True」的來源
KEYWORDS = {
    "life": {},
    "work": {
        "資料工程": ["spark", "kafka", "airflow", "flink", "etl", "elt", "streaming", "pipeline"],
        "資料平台": ["lakehouse", "iceberg", "delta lake", "data mesh", "data warehouse"],
        "雲端資料服務": ["bigquery", "snowflake", "databricks", "redshift"],
        "分析與BI": ["power bi", "tableau", "looker", "dbt", "semantic layer", "dashboard"],
        "統計與建模": ["time series", "forecast", "causal", "a/b test", "anomaly", "regression"],
        "新興工具": ["duckdb", "polars", "data quality", "data governance"],
        "AI應用": ["machine learning", "llm", "rag"],
        "語言能力": ["english", "英文", "英語", "日文", "多益", "toeic", "ielts", "雅思"],
        "職場能力": ["簡報", "溝通", "專案管理", "時間管理", "領導", "presentation", "project management", "leadership", "productivity"],
    },
    "career": {
        "求職準備": ["履歷", "面試", "自傳", "作品集", "resume", "interview", "portfolio", "linkedin"],
        "薪資福利": ["薪資", "加薪", "年終", "福利", "salary"],
        "就業市場": ["就業", "徵才", "招募", "職缺", "裁員", "失業", "hiring", "job market", "layoff", "layoffs"],
        "工作趨勢": ["遠距", "混合辦公", "轉職", "remote work", "hybrid", "upskill", "reskill"],
    },
}

# ===== 設定區：信件顯示 =====
SECTION_NAMES = {
    "life": "🌍 生活：國內外新聞",
    "work": "💼 工作：技術與專業能力",
    "career": "🎯 求職：準備與趨勢",
}
MAX_PER_SOURCE_IN_EMAIL = 10   # 信件裡每個來源最多列幾則（CSV 仍保留全部）

COLUMNS = ["抓取日期", "來源", "類型", "分類", "標題", "連結", "發布時間", "摘要"]

today = datetime.now().strftime("%Y-%m-%d")
os.makedirs("data", exist_ok=True)

# ===== 抓取與比對 =====
rows = []
for source_name, url, section, use_filter in FEEDS:
    feed = feedparser.parse(url, agent="daily-digest/0.2")
    print(f"[{section}] {source_name}: 抓到 {len(feed.entries)} 則")

    section_keywords = KEYWORDS.get(section, {})

    for entry in feed.entries:
        title = entry.get("title", "")
        summary = entry.get("summary", "")
        summary = re.sub(r"<[^>]+>", "", summary)
        summary = re.sub(r"\s+", " ", summary).strip()
        summary = summary[:300]
        link = entry.get("link", "")
        published = entry.get("published", entry.get("updated", ""))
        text = (title + " " + summary).lower()

        matched_categories = []
        for category, words in section_keywords.items():
            for word in words:
                if word.isascii():
                    # 英文：完整單字比對，避免 rag 誤中 storage
                    hit = re.search(r"\b" + re.escape(word) + r"\b", text) is not None
                else:
                    # 中文：直接比對是否包含
                    hit = word in text
                if hit:
                    matched_categories.append(category)
                    break

        if use_filter and len(matched_categories) == 0:
            continue

        rows.append({
            "抓取日期": today,
            "來源": source_name,
            "類型": section,
            "分類": "、".join(matched_categories),
            "標題": title,
            "連結": link,
            "發布時間": published,
            "摘要": summary,
        })

new_df = pd.DataFrame(rows, columns=COLUMNS)
print(f"\n本次符合條件：{len(new_df)} 則")

# ===== 和歷史資料合併、去除重複 =====
all_path = "data/all_articles.csv"
if os.path.exists(all_path):
    old_df = pd.read_csv(all_path)
    old_df["類型"] = old_df["類型"].replace({"news": "life", "tech": "work"})   # 舊資料轉成新區塊名稱
    old_links = set(old_df["連結"])
    new_df = new_df[~new_df["連結"].isin(old_links)]
    new_df = new_df.drop_duplicates(subset="連結")
    all_df = pd.concat([old_df, new_df], ignore_index=True)
else:
    new_df = new_df.drop_duplicates(subset="連結")
    all_df = new_df

print(f"其中新文章：{len(new_df)} 則")
for section in SECTION_NAMES:
    print(f"  {section}: {len(new_df[new_df['類型'] == section])} 則")

# ===== 存檔 =====
all_df.to_csv(all_path, index=False, encoding="utf-8-sig")
new_df.to_csv(f"data/digest_{today}.csv", index=False, encoding="utf-8-sig")
print(f"已存檔：data/digest_{today}.csv")

# ===== 寄送 Email =====
gmail_user = os.environ.get("GMAIL_USER")
gmail_password = os.environ.get("GMAIL_APP_PASSWORD")
mail_to = os.environ.get("MAIL_TO", gmail_user)

if gmail_user and gmail_password:
    body = f"<h2>📰 {today} 每日摘要（共 {len(new_df)} 則新文章）</h2>"

    if len(new_df) == 0:
        body += "<p>今天沒有新文章。</p>"

    for section, section_name in SECTION_NAMES.items():
        part = new_df[new_df["類型"] == section]
        if len(part) == 0:
            continue

        shown = part.groupby("來源").head(MAX_PER_SOURCE_IN_EMAIL)
        body += f"<h3>{section_name}（{len(part)} 則，顯示 {len(shown)} 則）</h3>"

        for source_name in shown["來源"].unique():
            source_part = shown[shown["來源"] == source_name]
            body += f'<p style="margin:12px 0 4px;color:#888;font-size:12px">— {html.escape(source_name)} —</p><ul>'
            for _, row in source_part.iterrows():
                title = html.escape(str(row["標題"]))
                summary = html.escape(str(row["摘要"]))[:200]
                label = f"[{row['分類']}] " if row["分類"] else ""
                body += (
                    f'<li style="margin-bottom:10px">'
                    f'<b>{label}</b><a href="{row["連結"]}">{title}</a><br>'
                    f'<span style="color:#666;font-size:13px">{summary}</span>'
                    f'</li>'
                )
            body += "</ul>"

    msg = EmailMessage()
    msg["Subject"] = f"每日摘要 {today}"
    msg["From"] = gmail_user
    msg["To"] = mail_to
    msg.set_content("請使用支援 HTML 的信箱檢視此信件。")
    msg.add_alternative(body, subtype="html")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_password)
        server.send_message(msg)
    print("Email 已寄出")
else:
    print("未設定 Email，略過寄送")