import re
import os
import html
import smtplib
from datetime import datetime
from email.message import EmailMessage

import feedparser
import pandas as pd

from dotenv import load_dotenv   # ← 新增

load_dotenv()                     # ← 新增：讀取 .env 裡的設定


# ===== 設定區：要抓的來源 =====
# 類型 "news"：全部保留；類型 "tech"：只保留有命中關鍵字的
FEEDS = [
    ("BBC World", "http://feeds.bbci.co.uk/news/world/rss.xml", "news"),
    ("Hacker News", "https://hnrss.org/frontpage", "tech"),
    ("Reddit r/dataengineering", "https://www.reddit.com/r/dataengineering/.rss", "tech"),
    ("Reddit r/datascience", "https://www.reddit.com/r/datascience/.rss", "tech"),
    ("Databricks Blog", "https://www.databricks.com/feed", "tech"),
    ("DuckDB Releases", "https://github.com/duckdb/duckdb/releases.atom", "tech"),
    ("Airflow Releases", "https://github.com/apache/airflow/releases.atom", "tech"),
]

# ===== 設定區：領域關鍵字 =====
KEYWORDS = {
    "資料工程": ["spark", "kafka", "airflow", "flink", "etl", "elt", "streaming", "pipeline"],
    "資料平台": ["lakehouse", "iceberg", "delta lake", "data mesh", "data warehouse"],
    "雲端資料服務": ["bigquery", "snowflake", "databricks", "redshift"],
    "分析與BI": ["power bi", "tableau", "looker", "dbt", "semantic layer", "dashboard"],
    "統計與建模": ["time series", "forecast", "causal", "a/b test", "anomaly", "regression"],
    "新興工具": ["duckdb", "polars", "data quality", "data governance"],
    "AI應用": ["machine learning", "llm", "rag"],
}

today = datetime.now().strftime("%Y-%m-%d")
os.makedirs("data", exist_ok=True)

# ===== 抓取與比對 =====
rows = []
for source_name, url, source_type in FEEDS:
    feed = feedparser.parse(url, agent="daily-digest/0.1")
    print(f"{source_name}: 抓到 {len(feed.entries)} 則")

    for entry in feed.entries:
        title = entry.get("title", "")
        summary = entry.get("summary", "")
        summary = re.sub(r"<[^>]+>", "", summary)   # ← 新增：移除 HTML 標籤
        summary = re.sub(r"\s+", " ", summary).strip()  # ← 新增：整理空白
        summary = summary[:300]                      # ← 新增：最多保留 300 字
        link = entry.get("link", "")
        published = entry.get("published", entry.get("updated", ""))
        text = (title + " " + summary).lower()

        matched_categories = []
        for category, words in KEYWORDS.items():
            for word in words:
                if word in text:
                    matched_categories.append(category)
                    break

        if source_type == "tech" and len(matched_categories) == 0:
            continue

        rows.append({
            "抓取日期": today,
            "來源": source_name,
            "類型": source_type,
            "分類": "、".join(matched_categories),
            "標題": title,
            "連結": link,
            "發布時間": published,
            "摘要": summary,
        })

new_df = pd.DataFrame(rows)
print(f"\n本次符合條件：{len(new_df)} 則")

# ===== 和歷史資料合併、去除重複 =====
all_path = "data/all_articles.csv"
if os.path.exists(all_path):
    old_df = pd.read_csv(all_path)
    old_links = set(old_df["連結"])
    new_df = new_df[~new_df["連結"].isin(old_links)]
    all_df = pd.concat([old_df, new_df], ignore_index=True)
else:
    all_df = new_df

print(f"其中新文章：{len(new_df)} 則")

# ===== 存檔 =====
# utf-8-sig 讓 Excel 打開時中文不會亂碼
all_df.to_csv(all_path, index=False, encoding="utf-8-sig")
new_df.to_csv(f"data/digest_{today}.csv", index=False, encoding="utf-8-sig")
print(f"已存檔：data/digest_{today}.csv")


# ===== 寄送 Email =====
gmail_user = os.environ.get("GMAIL_USER")
gmail_password = os.environ.get("GMAIL_APP_PASSWORD")
mail_to = os.environ.get("MAIL_TO", gmail_user)   # 沒設定就寄給自己

if gmail_user and gmail_password:
    body = f"<h2>📰 {today} 每日摘要（共 {len(new_df)} 則新文章）</h2>"

    if len(new_df) == 0:
        body += "<p>今天沒有新文章。</p>"

    for source_type in ["news", "tech"]:
        part = new_df[new_df["類型"] == source_type]
        if len(part) == 0:
            continue
        header = "🌍 國際新聞" if source_type == "news" else "💻 數據與技術"
        body += f"<h3>{header}</h3><ul>"
        for _, row in part.iterrows():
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