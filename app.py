"""강동구 공간복지 민원 분석 대시보드.

신동윤 (2023), 거주민 공간복지 향상을 위한 공공 개방 민원 데이터 분석 모델,
한국BIM학회논문집 13(3), 39-47 의 파이프라인을 재현한다.
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from streamlit_folium import st_folium

ROOT = Path(__file__).resolve().parent
PROC = ROOT / "data" / "processed"

PIPELINE = [
    ("1. 공개 데이터 수집", "권익위 민원 빅데이터와 행정동 경계, 공원·보육·도서관 좌표를 모읍니다."),
    ("2. 정제·불용어", "키워드를 정규화하고 조사성 불용어를 걷어 냅니다."),
    ("3. 주제·키워드", "하자보수, 입주·계약, 청약·분양, 명칭 변경 같은 주제로 묶습니다."),
    ("4. 공간복지 필터", "어린이집·도서관·공원 등 커뮤니티 시설 키워드만 남깁니다."),
    ("5. GIS 시각화", "고덕1·2동, 강일동, 망월천 분절 구간과 시설을 지도에 올립니다."),
]

POLICY = [
    ("접수 단계의 좌표", "민원 접수 항목에 행정동과 위경도를 넣어, 주소 결합에서 사라지는 건수를 줄입니다."),
    ("시설 유형 코드", "어린이집, 도서관, 공원, 경로당처럼 공간복지 시설을 접수 유형으로 나누면 사후 키워드 필터에 덜 의존합니다."),
    ("주소 결측 보완", "도로명주소를 검증하고 빈 주소를 걸러, 논문 퍼널에서 가장 크게 줄어든 주소 결합 단계를 보완합니다."),
    ("신도시 분리 모니터링", "고덕·강일처럼 대규모 입주 지역은 분양·하자 민원과 커뮤니티 시설 민원을 따로 집계합니다."),
    ("선형 공간의 위치", "망월천처럼 끊긴 공공공간은 점 주소만으로는 안 보입니다. 구간 좌표가 있어야 분절을 따라갈 수 있습니다."),
]

TAG_COLORS = {
    "spatial_welfare": "#0F6E6E",
    "general_complaint": "#C4652A",
    "both": "#7C3AED",
    "other": "#5C6B73",
}
TAG_LABELS = {
    "spatial_welfare": "공간복지 시설",
    "general_complaint": "일반 불만",
    "both": "시설+불만",
    "other": "기타",
}
LAYER_COLORS = {
    "riverpark": "#9B3A2F",
    "mangwolcheon": "#C4652A",
    "district": "#1F4E5F",
    "community": "#0F6E6E",
}


def load_api_key() -> str:
    key = ""
    try:
        key = str(st.secrets.get("DATA_GO_KR_KEY", "") or "")
    except Exception:
        key = ""
    if not key:
        load_dotenv(ROOT / ".env")
        key = os.getenv("DATA_GO_KR_KEY", "") or ""
    return key.strip()


@st.cache_data(show_spinner=False)
def load_frame(name: str) -> pd.DataFrame:
    path = PROC / name
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, encoding="utf-8-sig")


@st.cache_data(show_spinner=False)
def load_json(name: str) -> dict:
    path = PROC / name
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def require_data() -> bool:
    needed = ["keywords.csv", "funnel.csv", "topics.csv", "gangdong_dong.geojson", "facilities.csv", "meta.json"]
    missing = [name for name in needed if not (PROC / name).exists()]
    if missing:
        st.error(
            "`python scripts/fetch_raw_data.py` 다음 `python scripts/preprocess.py` 를 프로젝트 루트에서 실행하세요. 없는 파일: "
            + ", ".join(missing),
            title="전처리 파일이 없습니다",
        )
        return False
    return True


def origin_banner(meta: dict) -> None:
    if meta.get("keyword_origin") == "api":
        st.success(
            f"{meta.get('date_from', '')}–{meta.get('date_to', '')} 수집분입니다. 엔드포인트: {meta.get('keyword_endpoint') or '기록 없음'}",
            title="권익위 API 키워드",
        )
    else:
        reason = meta.get("api_reason") or "API가 키워드를 반환하지 않았습니다."
        st.warning(
            "아래 키워드 차트는 신동윤(2023) Table 2·4·5의 주제 구조를 재현한 백업입니다. "
            "막대 길이는 순위 가중치이며 원표의 셀 빈도가 아닙니다. API 결과와 섞어 그리지 않습니다. "
            f"수집 로그 요약: {reason}",
            title="논문 백업 표본을 표시 중",
        )


def bar_figure(frame: pd.DataFrame, value_title: str) -> go.Figure:
    plot = frame.sort_values("count", ascending=True).tail(15)
    colors = [TAG_COLORS.get(tag, "#5C6B73") for tag in plot["tag"]]
    figure = go.Figure(
        go.Bar(
            x=plot["count"],
            y=plot["keyword"],
            orientation="h",
            marker={"color": colors},
            hovertemplate="%{y}: %{x}<extra></extra>",
        )
    )
    figure.update_layout(
        height=480,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        xaxis_title=value_title,
        yaxis_title="",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return figure


def show_bar(frame: pd.DataFrame, meta: dict, alt: str, key: str) -> None:
    if frame.empty:
        st.info("필터를 풀거나 다른 지역을 선택하세요.", title="표시할 키워드가 없습니다")
        return
    value_title = "API 건수·빈도" if meta.get("count_kind") == "api_value" else "논문 백업 순위 가중치"
    st.plotly_chart(
        bar_figure(frame, value_title),
        key=key,
        theme=None,
        on_select="ignore",
        alt=alt,
    )


def region_slice(keywords: pd.DataFrame, region: str) -> pd.DataFrame:
    subset = keywords[keywords["region"] == region].copy()
    if subset.empty:
        return subset
    subset = subset.groupby(["keyword", "tag"], as_index=False)["count"].sum()
    subset["rank"] = subset["count"].rank(ascending=False, method="first").astype(int)
    return subset.sort_values("count", ascending=False)


def tab_overview(meta: dict, funnel: pd.DataFrame) -> None:
    st.subheader("다섯 단계")
    for title, text in PIPELINE:
        with st.container(border=True):
            st.markdown(f"**{title}**")
            st.write(text)
    st.subheader("데이터 유실 퍼널")
    st.caption("신동윤(2023)에 보고된 건수입니다. 82,941 → 50,985 → 14,995 → 1,503 → 강동구 21.")
    with st.container(horizontal=True):
        for stage, count in zip(funnel["stage"], funnel["count"], strict=True):
            st.metric(label=str(stage), value=f"{int(count):,}")
    figure = go.Figure(
        go.Funnel(
            y=funnel["stage"],
            x=funnel["count"],
            textinfo="value+percent initial",
            marker={"color": ["#1F4E5F", "#0F6E6E", "#2A9D8F", "#C4652A", "#9B3A2F"]},
        )
    )
    figure.update_layout(
        height=460,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        paper_bgcolor="rgba(0,0,0,0)",
    )
    st.plotly_chart(
        figure,
        key="funnel",
        theme=None,
        on_select="ignore",
        alt="민원 82,941건이 중복 제거, 주소 결합, 커뮤니티 필터를 거쳐 강동구 21건으로 줄어드는 퍼널",
    )
    address_keep = 14995 / 50985
    st.info(
        f"중복을 뺀 50,985건 가운데 주소가 붙은 경우는 14,995건, 약 {address_keep:.0%}입니다. "
        "커뮤니티 시설로 다시 거르면 1,503건, 그중 강동구는 21건입니다. "
        "공간복지 민원이 적어서가 아니라, 비정형 텍스트와 주소 결측 때문에 지도에 올릴 수 있는 건이 사라집니다.",
        title="주소 결합이 가장 큰 병목입니다",
    )
    st.caption(f"처리 시각 {meta.get('generated_at', '')}. 키워드 {meta.get('keyword_rows', 0)}행, 시설 {meta.get('facility_rows', 0)}곳.")


def tab_topics(keywords: pd.DataFrame, topics: pd.DataFrame, meta: dict) -> None:
    region = st.segmented_control(
        "지역",
        options=["강동구", "고덕·강일"],
        default="강동구",
        key="topic_region",
    )
    subset = region_slice(keywords, region or "강동구")
    left, right = st.columns(2)
    with left:
        st.metric("키워드 수", f"{len(subset):,}")
    with right:
        spatial = int((subset["tag"] == "spatial_welfare").sum()) if not subset.empty else 0
        st.metric("공간복지 시설 키워드", f"{spatial:,}")
    show_bar(subset.head(20), meta, f"{region} 상위 민원 키워드 막대그래프", "topic-bar")
    st.subheader("논문 토픽과 현재 키워드")
    topic_col, latest_col = st.columns(2)
    with topic_col:
        st.markdown("**Table 3·5 주제 구조**")
        st.dataframe(
            topics,
            hide_index=True,
            width="stretch",
            alt="논문의 하자보수, 입주 계약, 청약 분양, 명칭 변경, 공간복지 주제와 현재 키워드 겹침",
        )
    with latest_col:
        st.markdown("**이번 수집 상위 키워드**")
        preview = subset.head(15)[["rank", "keyword", "count", "tag"]]
        st.dataframe(preview, hide_index=True, width="stretch", alt=f"{region} 상위 15개 키워드")
    st.caption("왼쪽은 논문이 제시한 주제 골격이고, 오른쪽은 지금 앱이 불러온 키워드입니다. 백업 표본이면 양쪽이 같은 주제 구조를 공유합니다.")


def tab_lab(keywords: pd.DataFrame, meta: dict) -> None:
    region = st.segmented_control(
        "지역",
        options=["강동구", "고덕·강일"],
        default="고덕·강일",
        key="lab_region",
    )
    exclude_general = st.checkbox("일반 불만(소음·흡연·주차 등) 제외", key="exclude_general")
    spatial_only = st.checkbox("공간복지 시설 키워드만 보기", key="spatial_only")
    base = region_slice(keywords, region or "고덕·강일")
    filtered = base.copy()
    if exclude_general:
        filtered = filtered[filtered["tag"] != "general_complaint"]
    if spatial_only:
        filtered = filtered[filtered["tag"].isin(["spatial_welfare", "both"])]
    before, after = st.columns(2)
    with before:
        st.metric("필터 전", f"{len(base):,}")
    with after:
        st.metric("필터 후", f"{len(filtered):,}", delta=f"{len(filtered) - len(base):+,}")
    show_bar(filtered, meta, f"{region} 공간복지 필터를 적용한 키워드 순위", "lab-bar")
    if not filtered.empty:
        st.dataframe(
            filtered[["rank", "keyword", "count", "tag"]].head(30),
            hide_index=True,
            width="stretch",
            alt="필터가 적용된 키워드 표",
        )
    st.info(
        "고덕·강일 민원은 하자·청약·입주가 앞섭니다. "
        "일반 불만을 빼고 커뮤니티 시설만 남기면 순위가 어린이집, 공원, 도서관, 육교 쪽으로 바뀌고 건수는 크게 줄어듭니다. "
        "최종적으로 강동구에서 지도에 올린 커뮤니티 민원은 21건이었습니다.",
        title="논문이 보여 준 필터의 효과",
    )


def line_latlon(geometry: dict) -> list[list[float]]:
    coords = geometry.get("coordinates") or []
    if geometry.get("type") == "LineString":
        return [[lat, lon] for lon, lat in coords]
    if geometry.get("type") == "MultiLineString":
        return [[lat, lon] for line in coords for lon, lat in line]
    return []


def build_map(boundary: dict, facilities: pd.DataFrame, river: dict, layers: dict):
    import folium

    fmap = folium.Map(location=[37.552, 127.150], zoom_start=12, control_scale=True)
    if layers["boundary"]:
        def style(feature):
            focus = (feature.get("properties") or {}).get("focus")
            if focus and layers["focus"]:
                return {"color": "#C4652A", "weight": 2.4, "fillColor": "#F4A261", "fillOpacity": 0.45}
            return {"color": "#1F4E5F", "weight": 1, "fillColor": "#8ECAE6", "fillOpacity": 0.18}

        folium.GeoJson(
            boundary,
            name="행정동",
            style_function=style,
            tooltip=folium.GeoJsonTooltip(fields=["emd_nm"], aliases=["행정동"]),
        ).add_to(fmap)
    if layers["river"]:
        for feature in river.get("features") or []:
            points = line_latlon(feature.get("geometry") or {})
            if len(points) >= 2:
                folium.PolyLine(points, color="#1D4ED8", weight=4, opacity=0.85, tooltip="망월천").add_to(fmap)
    visible = facilities.copy()
    if not layers["all_facilities"]:
        visible = visible[visible["area"] == "고덕·강일"]
    if not layers["riverpark"]:
        visible = visible[visible["layer"] != "riverpark"]
    if not layers["river"]:
        visible = visible[visible["layer"] != "mangwolcheon"]
    if not layers["community"]:
        visible = visible[~visible["layer"].isin(["community", "district"])]
    for row in visible.itertuples(index=False):
        color = LAYER_COLORS.get(row.layer, "#0F6E6E")
        popup = "<br>".join(
            html.escape(str(part))
            for part in (row.name, row.category, getattr(row, "address", ""), getattr(row, "note", ""))
            if str(part) not in {"", "nan"}
        )
        folium.CircleMarker(
            location=[row.lat, row.lon],
            radius=8 if row.layer in {"riverpark", "mangwolcheon", "district"} else 5,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.9,
            tooltip=str(row.name),
            popup=folium.Popup(popup, max_width=280),
        ).add_to(fmap)
    return fmap


def tab_map(facilities: pd.DataFrame) -> None:
    import folium  # noqa: F401

    boundary = load_json("gangdong_dong.geojson")
    river = load_json("mangwolcheon.geojson")
    with st.container(horizontal=True):
        show_boundary = st.checkbox("행정동 경계", value=True, key="layer_boundary")
        show_focus = st.checkbox("고덕1·2동·강일동 강조", value=True, key="layer_focus")
        show_river = st.checkbox("망월천 분절 구간", value=True, key="layer_river")
        show_riverpark = st.checkbox("강일 리버파크 2단지", value=True, key="layer_riverpark")
        show_community = st.checkbox("주변 커뮤니티 시설", value=True, key="layer_community")
    show_all = st.checkbox("강동구 전체 시설까지 표시", value=False, key="layer_all")
    layers = {
        "boundary": show_boundary,
        "focus": show_focus,
        "river": show_river,
        "riverpark": show_riverpark,
        "community": show_community,
        "all_facilities": show_all,
    }
    if boundary:
        fmap = build_map(boundary, facilities, river, layers)
        st_folium(fmap, height=640, width="100%", returned_objects=[], key="welfare-map")
    else:
        st.error("data/processed/gangdong_dong.geojson 을 만들지 못했습니다.", title="경계 파일이 없습니다")
    st.caption(
        "경계: 통계청 통계지리정보서비스, vuski/admdongkor (CC BY 4.0), simplify(0.0001). "
        "시설·망월천: OpenStreetMap (ODbL). 분절 구간 점은 선형의 끊김 또는 중앙 정점에 둔 실증 표시입니다."
    )
    if not facilities.empty:
        st.dataframe(
            facilities[["name", "category", "area", "layer", "lat", "lon", "source", "note"]],
            hide_index=True,
            width="stretch",
            alt="고덕 강일과 강동구 커뮤니티 시설 좌표",
        )


def tab_compare(comparison: pd.DataFrame) -> None:
    st.dataframe(comparison, hide_index=True, width="stretch", alt="한국 민원 데이터와 뉴욕 311의 구조 비교")
    st.subheader("정책 제언")
    for title, text in POLICY:
        with st.container(border=True):
            st.markdown(f"**{title}**")
            st.write(text)
    st.caption("뉴욕 311의 약 396만 건은 이 재현에서 쓰는 비교 규모입니다. 한국 쪽 건수는 논문 퍼널의 82,941건에서 21건까지입니다.")


def main() -> None:
    st.set_page_config(
        page_title="강동구 공간복지 민원 분석",
        page_icon=":material/map:",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.title("강동구 공간복지 민원 분석")
    st.caption("신동윤 (2023), 거주민 공간복지 향상을 위한 공공 개방 민원 데이터 분석 모델. 한국BIM학회논문집 13(3), 39-47.")
    if not require_data():
        return
    meta = load_json("meta.json")
    keywords = load_frame("keywords.csv")
    funnel = load_frame("funnel.csv")
    topics = load_frame("topics.csv")
    facilities = load_frame("facilities.csv")
    comparison = load_frame("comparison.csv")
    api_key = load_api_key()
    with st.sidebar:
        st.header("데이터 상태")
        if meta.get("keyword_origin") == "api":
            st.badge("API 수집", color="green")
        else:
            st.badge("논문 백업 표본", color="orange")
        st.write("인증키", "인식됨" if api_key else "없음")
        st.caption("키 값은 화면에 표시하지 않습니다. Streamlit Cloud는 Secrets의 DATA_GO_KR_KEY, 로컬은 .env 를 읽습니다.")
        if meta.get("date_from"):
            st.caption(f"검색 기간 {meta.get('date_from')} – {meta.get('date_to')}")
        focus = (meta.get("boundaries") or {}).get("focus") or []
        if focus:
            st.caption("강조 행정동: " + ", ".join(focus))
    origin_banner(meta)
    overview, topics_tab, lab, gis, compare = st.tabs(
        [
            ":material/account_tree: 연구 개요",
            ":material/bar_chart: 키워드·토픽",
            ":material/filter_alt: 공간복지 필터",
            ":material/map: GIS 지도",
            ":material/compare: 311 비교",
        ],
        on_change="rerun",
        key="main_tabs",
    )
    if overview.open is not False:
        with overview:
            tab_overview(meta, funnel)
    if topics_tab.open is not False:
        with topics_tab:
            tab_topics(keywords, topics, meta)
    if lab.open is not False:
        with lab:
            tab_lab(keywords, meta)
    if gis.open is not False:
        with gis:
            tab_map(facilities)
    if compare.open is not False:
        with compare:
            tab_compare(comparison)


main()
