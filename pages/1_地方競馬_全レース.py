import datetime
import re
import time
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import pandas as pd
import requests
import streamlit as st

# 地方競馬の競馬場コード一覧（netkeiba仕様）
PLACE_CODES = {
    "帯広(ば)": "65",
    "門別": "30",
    "盛岡": "35",
    "水沢": "36",
    "浦和": "42",
    "船橋": "43",
    "大井": "44",
    "川崎": "45",
    "金沢": "46",
    "笠松": "47",
    "名古屋": "48",
    "園田": "50",
    "姫路": "51",
    "高知": "54",
    "佐賀": "55",
}

COLUMN_ORDER = ["馬番", "馬名", "着順", "騎手"]
LONG_VOWELS = {"ー", "ｰ", "～", "〜"}
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}


def _kana_sort_key(name: str) -> list[tuple[int, str, int]]:
    """
    並び替え用キー：
    - 長音（ー/ｰ/～/〜）は最上位（一番上）
    - 「ヴ」は「ウ」と「エ」の間（アイヴウエオ順）
    画面表示の馬名自体は変更しない。
    """
    if not isinstance(name, str):
        return []

    key: list[tuple[int, str, int]] = []
    for ch in name:
        if ch in LONG_VOWELS:
            key.append((0, ch, 0))
        elif ch == "ヴ":
            key.append((1, "ウ", 1))
        else:
            key.append((1, ch, 0))
    return key


def _normalize_rank(text: str) -> str:
    """着順テキストを整形。中止/取消/除外/未確定などは空欄にする。"""
    cleaned = re.sub(r"\s+", "", text or "")
    if not cleaned:
        return ""
    m = re.match(r"^(\d+)(?:着)?$", cleaned)
    if m:
        return m.group(1)
    if any(k in cleaned for k in ("中", "取", "除", "失", "不", "降")):
        return ""
    return ""


def _fetch_ranks_by_race_id(race_id: str) -> tuple[dict[str, str], dict[str, str]]:
    """
    result.html から着順を取得する。
    戻り値: (馬番文字列 -> 着順, 馬名 -> 着順)
    """
    url = f"https://nar.netkeiba.com/race/result.html?race_id={race_id}"
    ranks_by_umaban: dict[str, str] = {}
    ranks_by_horse: dict[str, str] = {}

    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.encoding = resp.apparent_encoding
        if resp.status_code != 200:
            return ranks_by_umaban, ranks_by_horse
    except requests.RequestException:
        return ranks_by_umaban, ranks_by_horse

    soup = BeautifulSoup(resp.text, "html.parser")
    rows = soup.select("table.RaceTable01 tr, table.race_table_01 tr, tr.HorseList")

    for row in rows:
        horse_el = row.select_one("td.Horse_Info a, span.HorseName a, a[href*='/horse/']")
        if not horse_el:
            continue
        horse_name = horse_el.get_text(strip=True)

        rank_el = row.select_one("td.Result_Num div, td.Result_Num, td.Rank, div.Rank")
        rank_text = rank_el.get_text(strip=True) if rank_el else ""
        if not rank_text:
            tds = row.find_all("td")
            if tds:
                rank_text = tds[0].get_text(strip=True)
        rank = _normalize_rank(rank_text)

        umaban_el = row.select_one("td.Num div, td.Num, td[class^='Umaban'], td.Umaban")
        umaban = umaban_el.get_text(strip=True) if umaban_el else ""
        if not umaban:
            for td in row.find_all("td"):
                txt = td.get_text(strip=True)
                if txt.isdigit() and 1 <= int(txt) <= 18:
                    umaban = txt
                    break

        if rank:
            if umaban:
                ranks_by_umaban[str(int(umaban)) if umaban.isdigit() else umaban] = rank
            if horse_name:
                ranks_by_horse[horse_name] = rank

    return ranks_by_umaban, ranks_by_horse


def _extract_rows_from_table(table) -> list[dict]:
    records = []
    for row in table.select("tr.HorseList"):
        if row.select_one("td.Horse_Info") and not row.select_one("td.Jockey, a[href*='/jockey/']"):
            continue

        umaban_el = row.select_one(
            "td[class^='Umaban'], td.Umaban, td.Umaban_Num, td.Num div, td.Num"
        )
        umaban_text = umaban_el.get_text(strip=True) if umaban_el else ""

        horse_el = row.select_one(
            "span.HorseName a, td.HorseInfo a, td.Horse_Info a, a[href*='/horse/'], span.HorseName"
        )
        horse_name = horse_el.get_text(strip=True) if horse_el else ""

        jockey_el = row.select_one("td.Jockey a, td.Jockey, a[href*='/jockey/']")
        jockey = jockey_el.get_text(strip=True) if jockey_el else ""

        if horse_name:
            records.append(
                {
                    "馬番": int(umaban_text) if umaban_text.isdigit() else umaban_text,
                    "馬名": horse_name,
                    "着順": "",
                    "騎手": jockey,
                }
            )
    return records


def _fetch_single_race(year: int, month: int, day: int, place_name: str, race_num: int):
    place_code = PLACE_CODES[place_name]
    race_id = f"{year:04d}{place_code}{month:02d}{day:02d}{race_num:02d}"
    url = f"https://nar.netkeiba.com/race/shutuba.html?race_id={race_id}"

    response = requests.get(url, headers=HEADERS, timeout=10)
    response.encoding = response.apparent_encoding

    if response.status_code != 200:
        return None, url, f"HTTP {response.status_code}"

    soup = BeautifulSoup(response.text, "html.parser")

    tables = soup.select("table.Shutuba_Table, table")
    data = []
    for tbl in tables:
        if tbl.select_one("tr.HorseList") and tbl.select_one("a[href*='/jockey/']"):
            data = _extract_rows_from_table(tbl)
            if data:
                break

    if not data:
        rows = soup.select("tr.HorseList")
        if not rows:
            return None, url, "出馬表なし"
        for row in rows:
            umaban_el = row.select_one("td[class^='Umaban'], td.Umaban, td.Num div, td.Num")
            umaban_text = umaban_el.get_text(strip=True) if umaban_el else ""
            horse_el = row.select_one("span.HorseName a, td.HorseInfo a, td.Horse_Info a, a[href*='/horse/']")
            horse_name = horse_el.get_text(strip=True) if horse_el else ""
            jockey_el = row.select_one("td.Jockey a, td.Jockey, a[href*='/jockey/']")
            jockey = jockey_el.get_text(strip=True) if jockey_el else ""
            if horse_name:
                data.append(
                    {
                        "馬番": int(umaban_text) if umaban_text.isdigit() else umaban_text,
                        "馬名": horse_name,
                        "着順": "",
                        "騎手": jockey,
                    }
                )

    if not data:
        return None, url, "馬名データなし"

    # 結果ページから着順を突合（未発走・中止などは空欄のまま）
    ranks_by_umaban, ranks_by_horse = _fetch_ranks_by_race_id(race_id)
    for row in data:
        uma_key = str(row["馬番"])
        if uma_key in ranks_by_umaban:
            row["着順"] = ranks_by_umaban[uma_key]
        elif row["馬名"] in ranks_by_horse:
            row["着順"] = ranks_by_horse[row["馬名"]]

    df = pd.DataFrame(data).drop_duplicates(subset=["馬名"], keep="first").reset_index(drop=True)
    df = df[[c for c in COLUMN_ORDER if c in df.columns]]
    return df, url, None


@st.cache_data(ttl=600)
def fetch_all_races_for_place(
    year: int,
    month: int,
    day: int,
    place_name: str,
    max_race: int = 12,
    sleep_sec: float = 0.8,
    stop_after_misses: int = 2,
):
    results = []
    consecutive_misses = 0

    for r in range(1, max_race + 1):
        df, url, err = _fetch_single_race(year, month, day, place_name, r)
        if df is not None and not df.empty:
            results.append({"race_num": r, "df": df, "url": url, "error": None})
            consecutive_misses = 0
        else:
            results.append({"race_num": r, "df": None, "url": url, "error": err})
            consecutive_misses += 1
            if r >= 4 and consecutive_misses >= stop_after_misses:
                break

        if r < max_race:
            time.sleep(sleep_sec)

    return results


def _sort_df(df: pd.DataFrame, sort_mode: str) -> pd.DataFrame:
    if sort_mode == "馬名（アイウエオ順）":
        order = sorted(
            range(len(df)),
            key=lambda i: (_kana_sort_key(df.loc[i, "馬名"]), df.loc[i, "馬番"]),
        )
        sorted_df = df.iloc[order].reset_index(drop=True)
    else:
        sorted_df = df.sort_values(by="馬番", ascending=True, kind="mergesort").reset_index(drop=True)

    return sorted_df[[c for c in COLUMN_ORDER if c in sorted_df.columns]]


# --- 画面UI ---
st.set_page_config(page_title="地方競馬 全レース出馬表（五十音順）", layout="wide")
st.title("地方競馬 全レース出馬表（レースごと）")

jst_today = datetime.datetime.now(ZoneInfo("Asia/Tokyo")).date()

col1, col2, col3, col4 = st.columns([2, 2, 1, 2])
with col1:
    selected_date = st.date_input("開催日", value=jst_today)
with col2:
    place_list = list(PLACE_CODES.keys())
    place_name = st.selectbox("競馬場", place_list, index=place_list.index("浦和"))
with col3:
    max_race = st.number_input("最大R", min_value=1, max_value=16, value=12, step=1)
with col4:
    sleep_sec = st.slider("取得間隔(秒)", min_value=0.3, max_value=2.5, value=0.8, step=0.1)

col_sort, col_view = st.columns([2, 2])
with col_sort:
    sort_mode = st.radio("並び順", ["馬名（アイウエオ順）", "馬番順"], horizontal=True)
with col_view:
    expand_all = st.checkbox("全レースを展開表示する", value=True)

if st.button("その場の全レースを取得", type="primary"):
    progress = st.progress(0, text="1Rから順次取得中...")
    with st.spinner("全レースを取得中..."):
        raw_results = fetch_all_races_for_place(
            selected_date.year,
            selected_date.month,
            selected_date.day,
            place_name,
            max_race=int(max_race),
            sleep_sec=float(sleep_sec),
        )
    progress.progress(100, text="完了")

    valid_races = [item for item in raw_results if item["df"] is not None]
    if not valid_races:
        st.error("取得できたレースがありませんでした。開催日や競馬場を確認してください。")
    else:
        st.success(f"{selected_date.strftime('%Y/%m/%d')} {place_name}：{len(valid_races)}レース取得")

        combined_frames = []
        for item in valid_races:
            sorted_df = _sort_df(item["df"], sort_mode).copy()
            sorted_df.insert(0, "R", f"{item['race_num']}R")
            combined_frames.append(sorted_df)

        combined_df = pd.concat(combined_frames, ignore_index=True)
        combined_cols = ["R"] + [c for c in COLUMN_ORDER if c in combined_df.columns]
        combined_df = combined_df[combined_cols]

        csv_bytes = combined_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            label="全レースまとめてCSVダウンロード",
            data=csv_bytes,
            file_name=f"{selected_date.strftime('%Y%m%d')}_{place_name}_全レース.csv",
            mime="text/csv",
        )

        st.divider()

        for item in raw_results:
            r_num = item["race_num"]
            df = item["df"]
            url = item["url"]
            err = item["error"]

            if df is None:
                with st.expander(f"{r_num}R（未取得: {err}）", expanded=False):
                    st.caption(f"確認URL: {url}")
                continue

            sorted_df = _sort_df(df, sort_mode)
            with st.expander(f"{r_num}R（{len(sorted_df)}頭）", expanded=expand_all):
                st.dataframe(sorted_df, use_container_width=True, hide_index=True)
                st.caption(f"データ元: [netkeiba]({url})")