import re
import os
import time
import html
import smtplib
from datetime import datetime
from email.message import EmailMessage
from urllib.parse import quote

import feedparser
import pandas as pd
from dotenv import load_dotenv
from google import genai   # ← 新增：今日重點用

load_dotenv()

# ===== 設定區：Google 新聞 RSS 的網址組件 =====
GN_TW = "hl=zh-TW&gl=TW&ceid=TW:zh-Hant"   # 台灣繁中
GN_EN = "hl=en-US&gl=US&ceid=US:en"         # 美國英文
GN_SEARCH = "https://news.google.com/rss/search?q="                 # 關鍵字搜尋
GN_TOPIC = "https://news.google.com/rss/headlines/section/topic/"  # 主題分類

# ===== 設定區：固定來源 =====
# 格式：(名稱, 網址, 區塊, 是否用關鍵字過濾)
# 區塊：life 生活 / work 工作 / career 求職
# 執行後若某來源一直「抓到 0 則」，直接刪掉那一行即可
FEEDS = [
    # ---- 生活：頭條與國際（會套用下方的政治排除關鍵字）----
    ("Google新聞 台灣頭條", "https://news.google.com/rss?" + GN_TW, "life", False),
    ("Google新聞 國際", GN_TOPIC + "WORLD?" + GN_TW, "life", False),
    ("BBC World", "http://feeds.bbci.co.uk/news/world/rss.xml", "life", False),

    # ---- 生活：主題新聞（政治內容較少）----
    # 可用主題：BUSINESS 財經、TECHNOLOGY 科技、HEALTH 健康、SCIENCE 科學、ENTERTAINMENT 娛樂、SPORTS 體育
    ("Google新聞 財經", GN_TOPIC + "BUSINESS?" + GN_TW, "life", False),
    ("Google新聞 科技", GN_TOPIC + "TECHNOLOGY?" + GN_TW, "life", False),
    ("Google新聞 健康", GN_TOPIC + "HEALTH?" + GN_TW, "life", False),
    ("Google新聞 科學", GN_TOPIC + "SCIENCE?" + GN_TW, "life", False),
    ("BBC Science", "http://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "life", False),

    # ---- 工作：綜合技術來源（用關鍵字過濾，只留數據相關）----
    ("Hacker News", "https://hnrss.org/frontpage", "work", True),
    ("Reddit r/dataengineering", "https://www.reddit.com/r/dataengineering/.rss", "work", True),
    ("iThome", "https://www.ithome.com.tw/rss", "work", True),
    ("KDnuggets", "https://www.kdnuggets.com/feed", "work", True),
    ("Netflix Tech Blog", "https://netflixtechblog.com/feed", "work", True),
    ("Google Cloud Blog", "https://cloudblog.withgoogle.com/rss/", "work", True),
    ("Databricks Blog", "https://www.databricks.com/feed", "work", True),

    # ---- 工作：數據專門來源（全部保留）----
    ("AWS Big Data Blog", "https://aws.amazon.com/blogs/big-data/feed/", "work", False),
    ("Seattle Data Guy", "https://seattledataguy.substack.com/feed", "work", False),
    ("Benn Stancil", "https://benn.substack.com/feed", "work", False),

    # ---- 工作：工具版本更新 ----
    ("DuckDB Releases", "https://github.com/duckdb/duckdb/releases.atom", "work", False),
    ("Airflow Releases", "https://github.com/apache/airflow/releases.atom", "work", False),
    ("dbt Releases", "https://github.com/dbt-labs/dbt-core/releases.atom", "work", False),
    ("Polars Releases", "https://github.com/pola-rs/polars/releases.atom", "work", False),
]

# ===== 設定區：關鍵字搜尋（自動產生 Google 新聞搜尋來源）=====
# 格式：(區塊, 語言 tw/en, 搜尋字詞, 時間範圍)
# 時間範圍：1d = 一天、3d = 三天、7d = 一週
# 搜尋語法：OR 表示「或」，"雙引號" 表示完整詞組，-字詞 表示排除
# 想追蹤新主題，在這裡加一行就好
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

    # ---- 求職：整體就業市場（中文）----
    ("career", "tw", "求職 OR 徵才 OR 就業市場 OR 裁員", "1d"),
    ("career", "tw", "薪資 OR 調薪 OR 人才需求 OR 缺工", "3d"),
    ("career", "tw", "熱門職缺 OR 職缺趨勢 OR 人才趨勢 OR 搶人才", "7d"),
    ("career", "tw", "科技業徵才 OR 半導體徵才 OR 金融業徵才 OR 製造業轉型", "7d"),

    # ---- 求職：數據與 AI 相關職務（廣泛，不限特定職稱）----
    ("career", "tw", "數據人才 OR 資料人才 OR AI人才 OR 數位人才", "7d"),
    ("career", "tw", "資料分析師 OR 數據分析師 OR 商業分析師 OR BI工程師", "7d"),
    ("career", "tw", "資料工程師 OR 資料科學家 OR AI工程師 OR 機器學習工程師", "7d"),
    ("career", "tw", "產業分析師 OR 數位轉型顧問 OR 產品經理 OR 專案經理", "7d"),

    # ---- 求職：技能需求與準備（中文）----
    ("career", "tw", "職場技能需求 OR 企業最想要 OR 必備技能 OR 證照", "7d"),
    ("career", "tw", "履歷 OR 面試技巧 OR 轉職 OR 職涯規劃", "7d"),

    # ---- 求職：英文 ----
    ("career", "en", "\"job market\" OR \"hiring trends\" OR layoffs", "1d"),
    ("career", "en", "\"in-demand skills\" OR \"skills gap\" OR \"most wanted skills\"", "7d"),
    ("career", "en", "\"data jobs\" OR \"analytics jobs\" OR \"AI talent\"", "7d"),
    ("career", "en", "\"data analyst\" OR \"data engineer\" OR \"data scientist\" OR \"analytics engineer\"", "7d"),
    ("career", "en", "\"future of work\" OR \"remote work\" OR \"AI jobs\"", "3d"),
]

for section, lang, query, period in SEARCH_TOPICS:
    params = GN_TW if lang == "tw" else GN_EN
    url = GN_SEARCH + quote(f"{query} when:{period}") + "&" + params
    source_name = "搜尋：" + query.replace('"', "")
    FEEDS.append((source_name, url, section, False))

# ===== 設定區：各區塊的分類關鍵字 =====
# 用途：(1) 幫文章貼分類標籤 (2) 過濾「是否用關鍵字過濾 = True」的來源
KEYWORDS = {
    "life": {},
    "work": {
        "資料工程": ["spark", "kafka", "airflow", "flink", "etl", "elt", "streaming", "pipeline", "資料工程"],
        "資料平台": ["lakehouse", "iceberg", "delta lake", "data mesh", "data warehouse", "資料倉儲", "資料平台"],
        "雲端資料服務": ["bigquery", "snowflake", "databricks", "redshift"],
        "分析與BI": ["power bi", "tableau", "looker", "dbt", "semantic layer", "dashboard", "商業智慧", "儀表板", "數據分析", "資料分析"],
        "統計與建模": ["time series", "forecast", "forecasting", "causal", "a/b test", "anomaly", "regression", "時間序列", "預測"],
        "新興工具": ["duckdb", "polars", "data quality", "data governance", "資料品質", "數據治理"],
        "AI應用": ["machine learning", "llm", "rag", "機器學習"],
        "語言能力": ["english", "英文", "英語", "日文", "多益", "toeic", "ielts", "雅思"],
        "職場能力": ["簡報", "溝通", "專案管理", "時間管理", "領導", "presentation", "project management", "leadership", "productivity"],
    },
    "career": {
        "求職準備": ["履歷", "面試", "自傳", "作品集", "resume", "interview", "portfolio", "linkedin"],
        "薪資福利": ["薪資", "加薪", "調薪", "年終", "福利", "salary"],
        "就業市場": ["就業", "徵才", "招募", "職缺", "裁員", "失業", "缺工", "hiring", "job market", "layoff", "layoffs"],
        "工作趨勢": ["遠距", "混合辦公", "轉職", "remote work", "hybrid", "upskill", "reskill", "future of work"],
        "技能需求": ["技能", "證照", "人才", "skills", "skills gap", "in-demand", "talent"],
    },
}

# ===== 設定區：排除關鍵字（標題或摘要命中就跳過）=====
# 目前只對生活區排除政治新聞；排除太多或太少可自行增減
EXCLUDE_KEYWORDS = {
    "life": [
        # 中文
        "政治", "政黨", "民進黨", "國民黨", "民眾黨", "藍白", "藍營", "綠營",
        "立委", "立法院", "議員", "國會", "朝野", "黨主席", "黨團",
        "選舉", "選戰", "罷免", "公投", "總統府",
        # 英文
        "politics", "political", "election", "elections", "parliament",
        "senate", "congress", "lawmakers", "republican", "republicans",
        "democrat", "democrats", "prime minister", "voters",
    ],
    "work": [],
    "career": [],
}

# ===== 設定區：信件顯示 =====
SECTION_NAMES = {
    "life": "🌍 生活：國內外新聞",
    "work": "💼 工作：技術與專業能力",
    "career": "🎯 求職：準備與趨勢",
}
MAX_PER_SOURCE_IN_EMAIL = 5   # 信件裡每個來源最多列幾則（CSV 仍保留全部）

# ===== 設定區：今日重點（Gemini）=====
GEMINI_MODEL = "gemini-flash-latest"   # 若出現找不到模型的錯誤，改成 AI Studio 上顯示的 Flash 模型名稱
MAX_ARTICLES_FOR_AI = 60               # 每個區塊最多交給 AI 讀幾則（控制用量）

COLUMNS = ["抓取日期", "來源", "類型", "分類", "標題", "連結", "發布時間", "摘要"]

today = datetime.now().strftime("%Y-%m-%d")
os.makedirs("data", exist_ok=True)

# ===== 抓取與比對 =====
rows = []
for source_name, url, section, use_filter in FEEDS:
    time.sleep(1)   # 每個來源間隔 1 秒，避免請求太密集被擋
    feed = feedparser.parse(url, agent="daily-digest/0.3")

    section_keywords = KEYWORDS.get(section, {})
    exclude_words = EXCLUDE_KEYWORDS.get(section, [])
    excluded_count = 0
    kept_count = 0

    for entry in feed.entries:
        title = entry.get("title", "")
        summary = entry.get("summary", "")
        summary = re.sub(r"<[^>]+>", "", summary)
        summary = re.sub(r"\s+", " ", summary).strip()
        summary = summary[:300]
        link = entry.get("link", "")
        published = entry.get("published", entry.get("updated", ""))
        text = (title + " " + summary).lower()

        # ---- 先檢查排除關鍵字 ----
        is_excluded = False
        for word in exclude_words:
            if word.isascii():
                # 英文：完整單字比對
                hit = re.search(r"\b" + re.escape(word) + r"\b", text) is not None
            else:
                # 中文：直接比對是否包含
                hit = word in text
            if hit:
                is_excluded = True
                break
        if is_excluded:
            excluded_count += 1
            continue

        # ---- 再比對分類關鍵字 ----
        matched_categories = []
        for category, words in section_keywords.items():
            for word in words:
                if word.isascii():
                    # 英文：完整單字比對，避免 rag 誤中 storage
                    hit = re.search(r"\b" + re.escape(word) + r"\b", text) is not None
                else:
                    hit = word in text
                if hit:
                    matched_categories.append(category)
                    break

        if use_filter and len(matched_categories) == 0:
            continue

        kept_count += 1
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

    print(f"[{section}] {source_name}: 抓到 {len(feed.entries)} 則，排除 {excluded_count} 則，保留 {kept_count} 則")

new_df = pd.DataFrame(rows, columns=COLUMNS)
print(f"\n本次符合條件：{len(new_df)} 則")

# ===== 和歷史資料合併、去除重複 =====
# 同一則新聞可能被好幾個搜尋抓到，用「連結」和「標題」都去重
new_df = new_df.drop_duplicates(subset="連結")
new_df = new_df.drop_duplicates(subset="標題")

all_path = "data/all_articles.csv"
if os.path.exists(all_path):
    old_df = pd.read_csv(all_path)
    old_df["類型"] = old_df["類型"].replace({"news": "life", "tech": "work"})   # 舊資料轉成新區塊名稱
    old_links = set(old_df["連結"])
    old_titles = set(old_df["標題"])
    new_df = new_df[~new_df["連結"].isin(old_links)]
    new_df = new_df[~new_df["標題"].isin(old_titles)]
    all_df = pd.concat([old_df, new_df], ignore_index=True)
else:
    all_df = new_df

print(f"其中新文章：{len(new_df)} 則")
for section in SECTION_NAMES:
    print(f"  {section}: {len(new_df[new_df['類型'] == section])} 則")

# ===== 存檔 =====
# utf-8-sig 讓 Excel 打開時中文不會亂碼
all_df.to_csv(all_path, index=False, encoding="utf-8-sig")
new_df.to_csv(f"data/digest_{today}.csv", index=False, encoding="utf-8-sig")
print(f"已存檔：data/digest_{today}.csv")

# ===== 今日重點：交給 Gemini 彙整（沒設定金鑰或出錯就略過）=====
gemini_key = os.environ.get("GEMINI_API_KEY")
highlight_html = ""

if gemini_key and len(new_df) > 0:
    # 1. 把今天的文章編號，整理成一份清單給 AI 讀
    article_list = ""
    link_map = {}
    number = 1
    for section, section_name in SECTION_NAMES.items():
        part = new_df[new_df["類型"] == section].head(MAX_ARTICLES_FOR_AI)
        if len(part) == 0:
            continue
        article_list += f"\n# {section_name}\n"
        for _, row in part.iterrows():
            short_summary = str(row["摘要"])[:100] if pd.notna(row["摘要"]) else ""
            article_list += f"[{number}] {row['標題']}｜{short_summary}\n"
            link_map[number] = row["連結"]
            number += 1

    # 2. 告訴 AI 要怎麼彙整
    prompt = f"""你是我的每日資訊助理。以下是今天抓到的文章，分成三個區塊，每則前面有編號。
請依區塊整理「今日重點」，規則如下：
1. 每個區塊整理 3 到 5 個重點，把講同一件事的文章合併成一個重點。
2. 每個重點用一到兩句繁體中文說明，句尾標出相關文章編號，例如 [3][15]。
3. 只能根據清單內容，不要補充清單以外的資訊，也不要編造編號。
4. 輸出純文字，格式如下（不要用 Markdown 符號）：
【區塊名稱】
・重點說明 [編號]
・重點說明 [編號]

文章清單：
{article_list}"""

    # 3. 呼叫 Gemini，並把編號換成可點擊的連結
    print(f"\n開始彙整今日重點（共 {len(link_map)} 則交給 Gemini 閱讀），請稍候...")   # ← 新增
    start_time = time.time()                                                       # ← 新增
    
    try:
        client = genai.Client(api_key=gemini_key)
        response = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
        
        print(f"彙整完成，耗時 {time.time() - start_time:.0f} 秒")    # ← 新增

        highlight_text = response.text.strip()

        with open(f"data/highlight_{today}.txt", "w", encoding="utf-8") as f:
            f.write(highlight_text)
        print(f"已產生今日重點：data/highlight_{today}.txt")

        highlight_html = html.escape(highlight_text)
        for n, link in link_map.items():
            highlight_html = highlight_html.replace(f"[{n}]", f'<a href="{link}">[{n}]</a>')
        highlight_html = highlight_html.replace("\n", "<br>")
        highlight_html = (
            '<div style="background:#f5f7fa;border-left:4px solid #4a76d4;'
            'padding:12px 16px;margin:12px 0 24px;line-height:1.7">'
            f'<h3 style="margin-top:0">✨ 今日重點</h3>{highlight_html}</div>'
        )
    except Exception as e:
        print(f"今日重點產生失敗，略過：{e}")
else:
    print("未設定 GEMINI_API_KEY 或今天沒有新文章，略過今日重點")

# ===== 寄送 Email =====
gmail_user = os.environ.get("GMAIL_USER")
gmail_password = os.environ.get("GMAIL_APP_PASSWORD")
mail_to = os.environ.get("MAIL_TO", gmail_user)   # 沒設定就寄給自己

if gmail_user and gmail_password:
    body = f"<h2>📰 {today} 每日摘要（共 {len(new_df)} 則新文章）</h2>"
    body += highlight_html   # ← 新增：把今日重點放在信件最上方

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