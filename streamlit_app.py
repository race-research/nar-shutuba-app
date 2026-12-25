import streamlit as st

st.set_page_config(page_title="出馬表ツール（地方・JRA）", layout="centered")
st.title("出馬表ツール（地方・JRA）")
st.write("左上のメニュー（サイドバー）から使用するページを選択してください。")
st.markdown(
    """
### 利用できる機能
* **地方競馬 全レース**：開催日（JST当日デフォルト）・競馬場から全レースを一括取得
* **JRA 全レース**：開催年・競馬場・回次・日次から全レースを一括取得

*※ 各ページとも「馬番・馬名・着順・騎手」の列順、並び替え、CSVダウンロードに対応しています。*
"""
)
