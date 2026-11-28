"""원천 파일을 앱 로딩용 키워드·경계·시설 파일로 정리한다."""

from __future__ import annotations

import json
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from paper_samples import (  # noqa: E402
    COMPARISON,
    COMPLAINT_TERMS,
    FUNNEL,
    SPATIAL_TERMS,
    STOPWORDS,
    TOPICS,
    paper_keyword_rows,
)

RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
PROC.mkdir(parents=True, exist_ok=True)

_KIWI = None


def kiwi():
    global _KIWI
    if _KIWI is None:
        from kiwipiepy import Kiwi

        _KIWI = Kiwi()
    return _KIWI


def normalize_keyword(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", str(text)).strip().lower()
    cleaned = "".join(ch for ch in cleaned if ch.isalnum() or ch in {"·", " "})
    cleaned = " ".join(cleaned.split())
    if not cleaned or cleaned in STOPWORDS:
        return ""
    if len(cleaned) > 12 or " " in cleaned:
        try:
            nouns = [token.form for token in kiwi().tokenize(cleaned) if token.tag in {"NNG", "NNP"} and len(token.form) >= 2]
            nouns = [noun for noun in nouns if noun not in STOPWORDS]
            if nouns:
                return nouns[0]
        except Exception:
            pass
    if len(cleaned) < 2:
        return ""
    return cleaned


def tag_keyword(keyword: str) -> str:
    spatial = any(term in keyword for term in SPATIAL_TERMS)
    complaint = any(term in keyword for term in COMPLAINT_TERMS)
    if spatial and complaint:
        return "both"
    if spatial:
        return "spatial_welfare"
    if complaint:
        return "general_complaint"
    return "other"


def load_api_keywords() -> pd.DataFrame:
    frames = []
    for name in ("gangdong_keywords_raw.csv", "godeok_gangil_keywords_raw.csv"):
        path = RAW / name
        if not path.exists():
            continue
        try:
            frame = pd.read_csv(path, encoding="utf-8-sig")
        except pd.errors.EmptyDataError:
            continue
        if frame.empty or "keyword" not in frame.columns:
            continue
        frame["data_origin"] = "api"
        frames.append(frame)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def build_keywords() -> tuple[pd.DataFrame, str]:
    api = load_api_keywords()
    backup = pd.DataFrame(paper_keyword_rows())
    if api.empty:
        active = backup.copy()
        origin = "paper_backup"
    else:
        active = api.copy()
        origin = "api"
        if "count" not in active.columns:
            active["count"] = 1
        active["count_kind"] = active.get("count_kind", "api_value")
        active["note"] = active.get("note", "")
    for column, default in {
        "topic": "",
        "table_ref": "",
        "count_kind": "api_value" if origin == "api" else "ordinal_weight",
        "endpoint": "",
        "note": "",
        "query": "",
        "region": "",
    }.items():
        if column not in active.columns:
            active[column] = default
    active["keyword"] = active["keyword"].map(normalize_keyword)
    active = active[active["keyword"] != ""].copy()
    active["count"] = pd.to_numeric(active["count"], errors="coerce").fillna(1)
    grouped = (
        active.groupby(["keyword", "region", "query", "data_origin"], dropna=False)
        .agg(
            count=("count", "sum"),
            topic=("topic", "first"),
            table_ref=("table_ref", "first"),
            count_kind=("count_kind", "first"),
            endpoint=("endpoint", "first"),
            note=("note", "first"),
        )
        .reset_index()
    )
    grouped["tag"] = grouped["keyword"].map(tag_keyword)
    grouped["rank"] = grouped.groupby(["region", "query"])["count"].rank(ascending=False, method="first").astype(int)
    grouped = grouped.sort_values(["region", "query", "rank"])
    return grouped, origin


def build_topics(keywords: pd.DataFrame) -> pd.DataFrame:
    latest = set(keywords["keyword"].astype(str))
    rows = []
    for topic in TOPICS:
        words = [word.strip() for word in topic["keywords"].split(",") if word.strip()]
        overlap = [word for word in words if word in latest]
        rows.append(
            {
                "topic": topic["topic"],
                "keywords": topic["keywords"],
                "table_ref": topic["table_ref"],
                "summary": topic["summary"],
                "latest_overlap_count": len(overlap),
                "latest_examples": ", ".join(overlap),
            }
        )
    return pd.DataFrame(rows)


def simplify_boundaries() -> dict:
    import geopandas as gpd

    source = RAW / "gangdong_dong.geojson"
    if not source.exists():
        raise FileNotFoundError(source)
    frame = gpd.read_file(source)
    if frame.crs is None:
        frame = frame.set_crs("EPSG:4326")
    else:
        frame = frame.to_crs("EPSG:4326")
    frame["geometry"] = frame.geometry.simplify(0.0001, preserve_topology=True)
    frame["emd_nm"] = frame["adm_nm"].astype(str).str.split().str[-1]
    frame["focus"] = frame["emd_nm"].isin(["고덕1동", "고덕2동", "강일동"])
    destination = PROC / "gangdong_dong.geojson"
    frame.to_file(destination, driver="GeoJSON")
    return {
        "dongs": int(len(frame)),
        "focus": frame.loc[frame["focus"], "emd_nm"].tolist(),
        "path": str(destination),
    }


def facilities_within_focus(boundary_info: dict) -> pd.DataFrame:
    import geopandas as gpd
    from shapely.geometry import Point

    source = RAW / "godeok_gangil_facilities.csv"
    frame = pd.read_csv(source, encoding="utf-8-sig") if source.exists() else pd.DataFrame()
    if frame.empty:
        return frame
    frame["lat"] = pd.to_numeric(frame["lat"], errors="coerce")
    frame["lon"] = pd.to_numeric(frame["lon"], errors="coerce")
    frame = frame.dropna(subset=["lat", "lon"]).copy()
    boundary = gpd.read_file(PROC / "gangdong_dong.geojson")
    gangdong = boundary.union_all()
    focus = boundary.loc[boundary["focus"]].union_all() if boundary["focus"].any() else gangdong
    inside_gu = []
    inside_focus = []
    for lon, lat in zip(frame["lon"], frame["lat"], strict=True):
        point = Point(float(lon), float(lat))
        inside_gu.append(bool(gangdong.buffer(0.0008).covers(point)))
        inside_focus.append(bool(focus.buffer(0.0015).covers(point)))
    frame["in_gangdong"] = inside_gu
    frame["in_focus"] = inside_focus
    keep = frame["in_gangdong"] | frame["layer"].isin(["riverpark", "mangwolcheon", "district"])
    frame = frame.loc[keep].copy()
    frame["area"] = frame["in_focus"].map(lambda flag: "고덕·강일" if flag else "강동구")
    frame.loc[frame["layer"].isin(["riverpark", "mangwolcheon", "district"]), "area"] = "고덕·강일"
    if "district" not in set(frame["layer"].astype(str)):
        centroid = focus.centroid
        frame = pd.concat(
            [
                frame,
                pd.DataFrame(
                    [
                        {
                            "name": "고덕강일지구",
                            "category": "공공주택지구",
                            "lat": float(centroid.y),
                            "lon": float(centroid.x),
                            "address": "고덕1동·고덕2동·강일동",
                            "source": "행정동 경계 중심",
                            "layer": "district",
                            "area": "고덕·강일",
                            "note": "고덕1동·고덕2동·강일동 경계의 중심점",
                            "in_gangdong": True,
                            "in_focus": True,
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    return frame


def copy_river() -> int:
    source = RAW / "mangwolcheon.geojson"
    if not source.exists():
        return 0
    payload = json.loads(source.read_text(encoding="utf-8"))
    (PROC / "mangwolcheon.geojson").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return len(payload.get("features") or [])


def main() -> int:
    keywords, origin = build_keywords()
    keywords.to_csv(PROC / "keywords.csv", index=False, encoding="utf-8-sig")
    keywords.to_parquet(PROC / "keywords.parquet", index=False)
    topics = build_topics(keywords)
    topics.to_csv(PROC / "topics.csv", index=False, encoding="utf-8-sig")
    funnel = pd.DataFrame(FUNNEL, columns=["stage", "count"])
    funnel["share_of_initial"] = funnel["count"] / funnel["count"].iloc[0]
    funnel.to_csv(PROC / "funnel.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(COMPARISON).to_csv(PROC / "comparison.csv", index=False, encoding="utf-8-sig")
    boundaries = simplify_boundaries()
    facilities = facilities_within_focus(boundaries)
    facilities.to_csv(PROC / "facilities.csv", index=False, encoding="utf-8-sig")
    river_count = copy_river()
    status_path = RAW / "collection_status.json"
    status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
    meta = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "keyword_origin": origin,
        "keyword_rows": int(len(keywords)),
        "api_success": bool(status.get("api_success")),
        "api_reason": status.get("api_reason", ""),
        "keyword_endpoint": status.get("keyword_endpoint", ""),
        "date_from": status.get("date_from", ""),
        "date_to": status.get("date_to", ""),
        "boundaries": boundaries,
        "facility_rows": int(len(facilities)),
        "river_features": river_count,
        "count_kind": "api_value" if origin == "api" else "ordinal_weight",
    }
    (PROC / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
