"""국민권익위 민원 분석 API, 강동구 행정동 경계, 커뮤니티 시설을 수집한다."""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from paper_samples import paper_keyword_rows  # noqa: E402

RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)
LOG_PATH = RAW / "api_fetch_log.txt"

load_dotenv(ROOT / ".env")
API_KEY = os.getenv("DATA_GO_KR_KEY", "").strip()

TODAY = datetime.now().date()
DATE_TO = TODAY.strftime("%Y%m%d")
DATE_FROM = (TODAY - timedelta(days=365)).strftime("%Y%m%d")
ANALYSIS_TIME = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d") + "09"

USER_AGENT = "gangdong-spatial-welfare/1.0 (academic reproduction)"
MAX_CALLS = 24
GANGDONG_ORG = "3240000"

GEO_URLS = [
    "https://raw.githubusercontent.com/vuski/admdongkor/master/ver20261001/HangJeongDong_ver20261001.geojson",
    "https://cdn.jsdelivr.net/gh/vuski/admdongkor@master/ver20261001/HangJeongDong_ver20261001.geojson",
    "https://raw.githubusercontent.com/vuski/admdongkor/master/ver20260701/HangJeongDong_ver20260701.geojson",
]

VIEWS = [
    (
        "minAnalsInfoView8",
        [
            ("minRelatedWord8", "related"),
            ("minTopNKeyword8", "topn"),
            ("minPrcsInstInfo", "inst"),
        ],
    ),
    (
        "minAnalsInfoView7",
        [
            ("minRelatedWord7", "related"),
            ("minTopNKeyword7", "topn"),
            ("minRisingKeyword7", "rising"),
            ("minPttnStstAddrInfo", "addr"),
        ],
    ),
    (
        "minAnalsInfoView6",
        [
            ("minRelatedWord6", "related"),
            ("minTopNKeyword6", "topn"),
            ("minRisingKeyword6", "rising"),
        ],
    ),
    (
        "minAnalsInfoView5",
        [
            ("minRelatedWord5", "related"),
            ("minSimilarInfo5", "similar"),
            ("minTopNKeyword5", "topn"),
            ("minRisingKeyword5", "rising"),
        ],
    ),
]

KEY_FIELDS = (
    "keyword",
    "corekeyword",
    "word",
    "label",
    "relatedword",
    "relword",
    "searchword",
    "term",
    "name",
)
COUNT_FIELDS = ("freq", "frequency", "count", "cnt", "value", "hits", "score", "doccnt", "pttncnt")
TEXT_FIELDS = ("title", "pttntitle", "ancsj", "subject", "content", "anccontent", "summary", "text")

_KIWI = None
_CALLS = 0


def redact(text: str) -> str:
    if not text:
        return text
    if API_KEY:
        text = text.replace(API_KEY, "***")
        text = text.replace(quote(API_KEY, safe=""), "***")
    return text


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {redact(message)}"
    print(line)
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def params_for(kind: str, searchword: str, minimal: bool = False) -> dict:
    base = {"serviceKey": API_KEY, "dataType": "json"}
    if kind == "related":
        full = {
            **base,
            "target": "pttn",
            "searchword": searchword,
            "dateFrom": DATE_FROM,
            "dateTo": DATE_TO,
            "resultCount": "50",
        }
        if minimal:
            full.pop("resultCount", None)
        return full
    if kind == "similar":
        return {
            **base,
            "target": "pttn",
            "searchword": searchword,
            "startPos": "1",
            "retCount": "40",
        }
    if kind == "topn":
        if minimal:
            return {
                **base,
                "target": "pttn",
                "dateFrom": DATE_FROM,
                "dateTo": DATE_TO,
                "resultCount": "50",
            }
        return {
            **base,
            "target": "pttn",
            "dateFrom": DATE_FROM,
            "dateTo": DATE_TO,
            "resultCount": "50",
            "mainSubCode": GANGDONG_ORG,
            "searchword": searchword,
        }
    if kind == "rising":
        full = {
            **base,
            "target": "pttn",
            "analysisTime": ANALYSIS_TIME,
            "maxResult": "50",
            "brtcNameAKeyword": searchword,
        }
        if minimal:
            full.pop("brtcNameAKeyword", None)
        return full
    if kind in {"addr", "inst"}:
        full = {
            **base,
            "target": "pttn",
            "searchword": searchword,
            "dateFrom": DATE_FROM,
            "dateTo": DATE_TO,
            "mainSubCode": GANGDONG_ORG,
            "searchOption": "B0060005",
            "omitDuplicate": "false",
        }
        if minimal:
            return {
                **base,
                "target": "pttn",
                "searchword": searchword,
                "dateFrom": DATE_FROM,
                "dateTo": DATE_TO,
                "mainSubCode": GANGDONG_ORG,
            }
        return full
    return base


def xml_to_obj(element: ET.Element):
    children = list(element)
    if not children:
        return (element.text or "").strip()
    grouped: dict = {}
    for child in children:
        value = xml_to_obj(child)
        tag = child.tag.split("}")[-1]
        if tag in grouped:
            if not isinstance(grouped[tag], list):
                grouped[tag] = [grouped[tag]]
            grouped[tag].append(value)
        else:
            grouped[tag] = value
    return grouped


def parse_payload(text: str):
    stripped = text.strip()
    if not stripped:
        return {}
    if stripped[0] in "{[":
        return json.loads(stripped)
    if stripped[0] == "<":
        return xml_to_obj(ET.fromstring(stripped))
    return {"raw": stripped[:500]}


def find_value(obj, key: str):
    target = key.lower()
    if isinstance(obj, dict):
        for item_key, item_value in obj.items():
            if str(item_key).lower() == target:
                return item_value
            found = find_value(item_value, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_value(item, key)
            if found is not None:
                return found
    return None


def extract_records(obj, depth: int = 0) -> list[dict]:
    if depth > 8 or obj is None:
        return []
    found: list[dict] = []
    if isinstance(obj, dict):
        for item_key, item_value in obj.items():
            name = str(item_key).lower()
            if name == "item":
                if isinstance(item_value, list):
                    found.extend(row for row in item_value if isinstance(row, dict))
                elif isinstance(item_value, dict):
                    found.append(item_value)
                continue
            found.extend(extract_records(item_value, depth + 1))
    elif isinstance(obj, list):
        dicts = [row for row in obj if isinstance(row, dict)]
        if dicts and len(dicts) == len(obj) and _looks_like_record(dicts[0]):
            found.extend(dicts)
        else:
            for item in obj:
                found.extend(extract_records(item, depth + 1))
    return found


def _looks_like_record(row: dict) -> bool:
    keys = {str(key).lower() for key in row}
    return bool(keys & set(KEY_FIELDS + TEXT_FIELDS + COUNT_FIELDS))


def classify(status: int, code: str, message: str) -> str:
    msg = (message or "").upper()
    if status == 404 or code in {"12"} or "NO_OPENAPI_SERVICE" in msg:
        return "missing"
    if code in {"20", "30", "31", "32"} or "SERVICE_KEY" in msg or "UNAUTHORIZED" in msg:
        return "auth"
    if code in {"10", "11"} or "PARAMETER" in msg:
        return "params"
    if status == 200 and code in {"00", "0", "200", ""} and "제한" not in (message or ""):
        return "ok"
    if status >= 500:
        return "server"
    return "error"


def request_api(url: str, params: dict) -> dict:
    global _CALLS
    if _CALLS >= MAX_CALLS:
        return {"ok": False, "reason": "call budget exhausted", "records": [], "status": 0, "code": "", "message": "budget"}
    _CALLS += 1
    safe_params = {key: value for key, value in params.items() if key.lower() != "servicekey"}
    log(f"GET {url} params={safe_params}")
    try:
        response = requests.get(url, params=params, timeout=40, headers={"User-Agent": USER_AGENT})
    except requests.RequestException as exc:
        log(f"요청 실패: {exc}")
        return {"ok": False, "reason": "network", "records": [], "status": 0, "code": "", "message": str(exc)}
    text = response.text or ""
    try:
        payload = parse_payload(text)
    except (json.JSONDecodeError, ET.ParseError) as exc:
        log(f"파싱 실패 HTTP {response.status_code}: {exc}; body={text[:240]}")
        return {
            "ok": False,
            "reason": "parse",
            "records": [],
            "status": response.status_code,
            "code": "",
            "message": str(exc),
            "body": text[:400],
        }
    code = str(find_value(payload, "resultCode") or find_value(payload, "returnReasonCode") or "")
    message = str(find_value(payload, "resultMsg") or find_value(payload, "returnAuthMsg") or find_value(payload, "errMsg") or "")
    records = extract_records(payload)
    kind = classify(response.status_code, code, message)
    log(
        f"HTTP {response.status_code} resultCode={code or '-'} class={kind} "
        f"records={len(records)} msg={message[:180]}"
    )
    return {
        "ok": kind == "ok" and len(records) > 0,
        "class": kind,
        "records": records,
        "status": response.status_code,
        "code": code,
        "message": message,
        "body": redact(text[:500]),
    }


def call_with_retry(url: str, kind: str, searchword: str) -> dict:
    first = request_api(url, params_for(kind, searchword, minimal=False))
    if first.get("class") == "params":
        log(f"파라미터 오류로 최소 파라미터 재시도: {url}")
        second = request_api(url, params_for(kind, searchword, minimal=True))
        second["retried_minimal"] = True
        return second
    if first.get("class") == "auth" and quote(API_KEY, safe="") != API_KEY:
        encoded = params_for(kind, searchword, minimal=False)
        encoded["serviceKey"] = quote(API_KEY, safe="")
        log("인증키 인코딩 형태를 바꿔 한 번 더 호출")
        return request_api(url, encoded)
    if first.get("class") == "auth":
        log("인증키에 예약문자가 없어 인코딩/디코딩 문자열은 동일합니다. 인코딩 차이로 보지 않습니다.")
    return first


def extract_nouns(text: str) -> list[str]:
    global _KIWI
    try:
        from kiwipiepy import Kiwi

        if _KIWI is None:
            _KIWI = Kiwi()
        nouns = []
        for token in _KIWI.tokenize(text):
            if token.tag in {"NNG", "NNP"} and len(token.form) >= 2:
                nouns.append(token.form)
        return nouns
    except Exception as exc:  # noqa: BLE001
        log(f"Kiwi 명사 추출 실패, 정규식 폴백: {exc}")
        import re

        return re.findall(r"[가-힣A-Za-z]{2,}", text)


def records_to_keywords(records: list[dict]) -> tuple[list[dict], str]:
    counter: Counter[str] = Counter()
    texts: list[str] = []
    for record in records:
        norm = {str(key).lower(): value for key, value in record.items()}
        word = next((norm.get(field) for field in KEY_FIELDS if isinstance(norm.get(field), str) and norm.get(field).strip()), "")
        word = str(word).strip()
        if 1 < len(word) <= 20:
            raw_count = next((norm.get(field) for field in COUNT_FIELDS if norm.get(field) not in (None, "")), 1)
            try:
                count = float(str(raw_count).replace(",", ""))
            except ValueError:
                count = 1.0
            counter[word] += count
            continue
        text = next((norm.get(field) for field in TEXT_FIELDS if isinstance(norm.get(field), str) and len(str(norm.get(field))) > 4), "")
        if text:
            texts.append(str(text))
    method = "keyword_field"
    if not counter and texts:
        method = "nouns_from_text"
        for text in texts:
            for noun in extract_nouns(text):
                counter[noun] += 1
    ranked = counter.most_common(50)
    rows = []
    for index, (keyword, count) in enumerate(ranked, start=1):
        rows.append({"keyword": keyword, "count": count, "rank": index})
    return rows, method if rows else "empty"


def discover() -> dict | None:
    if not API_KEY:
        log("DATA_GO_KR_KEY가 비어 있습니다.")
        return None
    auth_views = 0
    attempts = []
    for view, operations in VIEWS:
        view_auth_failed = False
        for operation, kind in operations:
            if view_auth_failed:
                break
            url = f"https://apis.data.go.kr/1140100/{view}/{operation}"
            result = call_with_retry(url, kind, "강동구")
            attempts.append(
                {
                    "url": url,
                    "kind": kind,
                    "class": result.get("class"),
                    "code": result.get("code"),
                    "message": result.get("message", "")[:180],
                    "records": len(result.get("records") or []),
                }
            )
            if result.get("class") == "auth":
                view_auth_failed = True
                auth_views += 1
                log(f"{view} 는 이 인증키로 승인되지 않았거나 키가 거절되었습니다. 같은 서비스의 나머지 오퍼레이션은 건너뜁니다.")
                continue
            if result.get("ok"):
                keywords, method = records_to_keywords(result["records"])
                if keywords:
                    log(f"사용 가능한 엔드포인트: {url} ({method}, {len(keywords)}개)")
                    return {
                        "url": url,
                        "kind": kind,
                        "method": method,
                        "attempts": attempts,
                        "sample_keywords": keywords,
                        "sample_records": result["records"],
                    }
            if result.get("class") == "ok" and not result.get("records"):
                log(f"{url} 는 정상 코드이나 항목이 비어 다음 후보로 넘어갑니다.")
        if auth_views >= 3 and not any(item.get("class") == "ok" for item in attempts):
            log("서로 다른 서비스 3곳에서 인증 오류가 반복되어 키워드 탐색을 중단합니다.")
            break
    log("검색어 기준 키워드를 돌려주는 엔드포인트를 찾지 못했습니다.")
    return {"url": "", "kind": "", "method": "", "attempts": attempts, "sample_keywords": [], "sample_records": []}


def fetch_query(spec: dict, searchword: str) -> list[dict]:
    if not spec.get("url"):
        return []
    result = call_with_retry(spec["url"], spec["kind"], searchword)
    if not result.get("ok"):
        log(f"검색어 {searchword} 수집 실패: {result.get('code')} {result.get('message', '')[:160]}")
        return []
    keywords, method = records_to_keywords(result["records"])
    region = "강동구" if searchword == "강동구" else "고덕·강일"
    rows = []
    for item in keywords:
        rows.append(
            {
                **item,
                "query": searchword,
                "region": region,
                "count_kind": "api_value" if method == "keyword_field" else "noun_frequency",
                "topic": "",
                "table_ref": "",
                "data_origin": "api",
                "endpoint": spec["url"],
                "extract_method": method,
                "note": "",
            }
        )
    return rows


def keywords_signature(rows: list[dict]) -> list[str]:
    return [row["keyword"] for row in rows[:10]]


def save_table(path_stem: str, rows: list[dict], extra: dict | None = None) -> None:
    frame = pd.DataFrame(rows)
    frame.to_csv(RAW / f"{path_stem}.csv", index=False, encoding="utf-8-sig")
    payload = {"rows": rows, **(extra or {})}
    (RAW / f"{path_stem}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"저장 {path_stem}: {len(rows)}행")


def write_paper_backup() -> None:
    rows = paper_keyword_rows()
    frame = pd.DataFrame(rows)
    frame.to_csv(RAW / "fallback_paper_keywords.csv", index=False, encoding="utf-8-sig")
    log(f"논문 백업 표본 저장 fallback_paper_keywords.csv: {len(rows)}행")


def download_boundaries() -> dict:
    temp_path = RAW / "_national_hjd.geojson"
    last_error = ""
    for url in GEO_URLS:
        log(f"행정동 경계 다운로드: {url}")
        try:
            with requests.get(url, timeout=180, stream=True, headers={"User-Agent": USER_AGENT}) as response:
                response.raise_for_status()
                with temp_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            handle.write(chunk)
        except requests.RequestException as exc:
            last_error = str(exc)
            log(f"경계 다운로드 실패: {exc}")
            continue
        try:
            payload = json.loads(temp_path.read_text(encoding="utf-8"))
            features = payload.get("features") or []
            selected = [feature for feature in features if (feature.get("properties") or {}).get("sggnm") == "강동구"]
            if not selected:
                selected = [
                    feature
                    for feature in features
                    if "강동구" in str((feature.get("properties") or {}).get("adm_nm", ""))
                ]
            names = [((feature.get("properties") or {}).get("adm_nm")) for feature in selected]
            collection = {
                "type": "FeatureCollection",
                "name": "gangdong_dong",
                "source": url,
                "license": "Statistics Korea SGIS via vuski/admdongkor (CC BY 4.0). 출처: 통계청 통계지리정보서비스, vuski/admdongkor",
                "features": selected,
            }
            (RAW / "gangdong_dong.geojson").write_text(
                json.dumps(collection, ensure_ascii=False),
                encoding="utf-8",
            )
            log(f"강동구 행정동 {len(selected)}개 저장: {', '.join(str(name) for name in names)}")
            return {"ok": bool(selected), "count": len(selected), "source": url, "names": names}
        except (OSError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            log(f"경계 파싱 실패: {exc}")
        finally:
            if temp_path.exists():
                temp_path.unlink()
    log(f"행정동 경계를 받지 못했습니다: {last_error}")
    return {"ok": False, "count": 0, "source": "", "error": last_error}


def _category(tags: dict) -> str | None:
    name = tags.get("name", "")
    amenity = tags.get("amenity", "")
    leisure = tags.get("leisure", "")
    waterway = tags.get("waterway", "")
    if "리버파크" in name:
        return "공동주택"
    if "망월" in name or waterway:
        return "하천"
    if leisure == "park":
        return "공원"
    if amenity in {"kindergarten", "childcare"}:
        return "어린이집"
    if amenity == "library":
        return "도서관"
    if amenity == "school":
        return "학교"
    return None


def _layer(category: str, name: str) -> str:
    if "리버파크" in name:
        return "riverpark"
    if category == "하천" or "망월" in name:
        return "mangwolcheon"
    if "고덕강일" in name:
        return "district"
    return "community"


def fetch_overpass() -> tuple[list[dict], dict]:
    facilities_query = """
[out:json][timeout:90];
(
  node["leisure"="park"](37.520,127.100,37.590,127.190);
  way["leisure"="park"](37.520,127.100,37.590,127.190);
  node["amenity"~"kindergarten|childcare|library|school"](37.520,127.100,37.590,127.190);
  way["amenity"~"kindergarten|childcare|library|school"](37.520,127.100,37.590,127.190);
  node["name"~"리버파크|고덕강일"](37.520,127.100,37.590,127.190);
  way["name"~"리버파크|고덕강일"](37.520,127.100,37.590,127.190);
);
out center tags;
""".strip()
    river_query = """
[out:json][timeout:60];
(
  way["waterway"~"river|stream"]["name"~"망월"](37.520,127.100,37.590,127.190);
  way["name"~"망월천"](37.520,127.100,37.590,127.190);
);
out geom tags;
""".strip()
    points: list[dict] = []
    river = {"type": "FeatureCollection", "features": []}
    try:
        response = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": facilities_query},
            timeout=120,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
        for element in response.json().get("elements", []):
            tags = element.get("tags") or {}
            category = _category(tags)
            if not category or category == "하천":
                continue
            lat = element.get("lat") or (element.get("center") or {}).get("lat")
            lon = element.get("lon") or (element.get("center") or {}).get("lon")
            if lat is None or lon is None:
                continue
            name = tags.get("name") or f"무명 {category}"
            points.append(
                {
                    "name": name,
                    "category": category,
                    "lat": lat,
                    "lon": lon,
                    "address": tags.get("addr:full") or "",
                    "source": "OpenStreetMap Overpass",
                    "layer": _layer(category, name),
                    "area": "",
                    "note": "",
                }
            )
        log(f"Overpass 시설 {len(points)}건")
    except requests.RequestException as exc:
        log(f"Overpass 시설 조회 실패: {exc}")
    time.sleep(1)
    try:
        response = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": river_query},
            timeout=90,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
        for element in response.json().get("elements", []):
            geometry = element.get("geometry") or []
            if len(geometry) < 2:
                continue
            coordinates = [[point["lon"], point["lat"]] for point in geometry if "lon" in point and "lat" in point]
            if len(coordinates) < 2:
                continue
            river["features"].append(
                {
                    "type": "Feature",
                    "properties": {
                        "name": (element.get("tags") or {}).get("name") or "망월천",
                        "layer": "mangwolcheon",
                        "source": "OpenStreetMap Overpass",
                    },
                    "geometry": {"type": "LineString", "coordinates": coordinates},
                }
            )
        log(f"망월천 선형 {len(river['features'])}개")
    except requests.RequestException as exc:
        log(f"Overpass 망월천 조회 실패: {exc}")
    return points, river


def nominatim(query: str) -> dict | None:
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "kr"},
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
        rows = response.json()
    except requests.RequestException as exc:
        log(f"Nominatim 실패 ({query}): {exc}")
        return None
    time.sleep(1)
    if not rows:
        log(f"Nominatim 결과 없음: {query}")
        return None
    hit = rows[0]
    return {
        "lat": float(hit["lat"]),
        "lon": float(hit["lon"]),
        "address": hit.get("display_name", ""),
    }


def ensure_study_sites(points: list[dict], river: dict) -> list[dict]:
    wanted = [
        {
            "name": "강일 리버파크 2단지",
            "category": "공동주택",
            "layer": "riverpark",
            "queries": ["강일리버파크2단지 강동구", "강일 리버파크 2단지", "강일리버파크 강동구"],
            "match": "리버파크",
            "note": "논문 실증 대상 공동주택",
        },
        {
            "name": "고덕강일지구",
            "category": "공공주택지구",
            "layer": "district",
            "queries": ["고덕강일 공공주택지구", "고덕강일지구 강동구"],
            "match": "고덕강일",
            "note": "논문 실증 대상 공공주택지구",
        },
    ]
    existing_names = " ".join(point["name"] for point in points)
    for site in wanted:
        if site["match"] in existing_names and site["layer"] != "district":
            for point in points:
                if site["match"] in point["name"] and "2" in point["name"]:
                    point["layer"] = site["layer"]
                    point["note"] = site["note"]
                    break
            continue
        located = None
        for query in site["queries"]:
            located = nominatim(query)
            if located:
                break
        if not located and site["layer"] == "riverpark":
            located = nominatim("강일역 강동구")
            note = site["note"] + " (단지 좌표 미확인, 강일역 좌표로 대체)"
        else:
            note = site["note"]
        if not located:
            log(f"실증 좌표를 확정하지 못함: {site['name']}")
            continue
        points.append(
            {
                "name": site["name"],
                "category": site["category"],
                "lat": located["lat"],
                "lon": located["lon"],
                "address": located["address"],
                "source": "OpenStreetMap Nominatim",
                "layer": site["layer"],
                "area": "고덕·강일",
                "note": note,
            }
        )
    if river.get("features"):
        gap = largest_gap(river["features"])
        points.append(
            {
                "name": "망월천 분절 구간",
                "category": "하천",
                "lat": gap["lat"],
                "lon": gap["lon"],
                "address": "",
                "source": "OpenStreetMap Overpass",
                "layer": "mangwolcheon",
                "area": "고덕·강일",
                "note": gap["note"],
            }
        )
    else:
        located = nominatim("망월천 강동구")
        if located:
            points.append(
                {
                    "name": "망월천 분절 구간",
                    "category": "하천",
                    "lat": located["lat"],
                    "lon": located["lon"],
                    "address": located["address"],
                    "source": "OpenStreetMap Nominatim",
                    "layer": "mangwolcheon",
                    "area": "고덕·강일",
                    "note": "선형 경계를 받지 못해 지명 좌표에 실증 구간을 표시",
                }
            )
    return points


def largest_gap(features: list[dict]) -> dict:
    endpoints = []
    all_points = []
    for feature in features:
        coords = feature["geometry"]["coordinates"]
        if len(coords) < 2:
            continue
        endpoints.append((coords[0][1], coords[0][0]))
        endpoints.append((coords[-1][1], coords[-1][0]))
        all_points.extend((lat, lon) for lon, lat in coords)
    if len(features) >= 2 and len(endpoints) >= 4:
        best = None
        for index, left in enumerate(endpoints):
            for right in endpoints[index + 1 :]:
                dist = (left[0] - right[0]) ** 2 + (left[1] - right[1]) ** 2
                if best is None or dist > best[0]:
                    best = (dist, left, right)
        if best and best[0] > 1e-8:
            lat = (best[1][0] + best[2][0]) / 2
            lon = (best[1][1] + best[2][1]) / 2
            return {
                "lat": lat,
                "lon": lon,
                "note": "OSM 망월천 선형이 둘 이상이라, 끝점 사이가 가장 먼 지점을 분절 관찰점으로 표시",
            }
    if all_points:
        mid = all_points[len(all_points) // 2]
        return {
            "lat": mid[0],
            "lon": mid[1],
            "note": "OSM 망월천 선형을 받았고, 중앙 정점을 논문의 분절 실증 구간 표시점으로 사용",
        }
    return {"lat": 37.57, "lon": 127.175, "note": "좌표 폴백"}


def dedupe_facilities(points: list[dict]) -> list[dict]:
    seen = set()
    rows = []
    for point in points:
        key = (point["name"], round(float(point["lat"]), 4), round(float(point["lon"]), 4))
        if key in seen:
            continue
        seen.add(key)
        rows.append(point)
    return rows


def save_facilities(points: list[dict], river: dict) -> dict:
    frame = pd.DataFrame(points)
    if frame.empty:
        frame = pd.DataFrame(
            columns=["name", "category", "lat", "lon", "address", "source", "layer", "area", "note"]
        )
    path = RAW / "godeok_gangil_facilities.csv"
    frame.to_csv(path, index=False, encoding="utf-8-sig")
    (RAW / "mangwolcheon.geojson").write_text(json.dumps(river, ensure_ascii=False), encoding="utf-8")
    log(f"시설 {len(frame)}행, 망월천 피처 {len(river.get('features', []))}개 저장")
    return {"facilities": int(len(frame)), "river_features": len(river.get("features", []))}


def main() -> int:
    LOG_PATH.write_text("", encoding="utf-8")
    log(f"수집 시작. 검색 기간 {DATE_FROM}~{DATE_TO}. 호출 상한 {MAX_CALLS}.")
    if quote(API_KEY, safe="") == API_KEY:
        log("인증키는 퍼센트 인코딩이 필요 없는 형태입니다.")
    status: dict = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "date_from": DATE_FROM,
        "date_to": DATE_TO,
        "api_success": False,
        "api_reason": "",
        "keyword_endpoint": "",
        "attempts": [],
    }
    try:
        spec = discover() or {"url": "", "attempts": [], "sample_keywords": []}
        status["attempts"] = spec.get("attempts", [])
        gangdong_rows = fetch_query(spec, "강동구") if spec.get("url") else []
        godeok_rows = fetch_query(spec, "고덕") if spec.get("url") else []
        gangil_rows = fetch_query(spec, "강일") if spec.get("url") else []
        focus_rows = godeok_rows + gangil_rows
        if gangdong_rows and focus_rows and keywords_signature(gangdong_rows) == keywords_signature(focus_rows):
            log("검색어를 바꿔도 상위 키워드가 같아 지역 필터가 동작하지 않는 응답으로 판단하고 버립니다.")
            save_table(
                "unfiltered_keywords_raw",
                gangdong_rows,
                {"reason": "search word did not change the ranking"},
            )
            gangdong_rows = []
            focus_rows = []
        if gangdong_rows:
            save_table("gangdong_keywords_raw", gangdong_rows, {"endpoint": spec.get("url"), "query": "강동구"})
        else:
            save_table("gangdong_keywords_raw", [], {"endpoint": spec.get("url"), "query": "강동구"})
        if focus_rows:
            save_table(
                "godeok_gangil_keywords_raw",
                focus_rows,
                {"endpoint": spec.get("url"), "query": ["고덕", "강일"]},
            )
        else:
            save_table("godeok_gangil_keywords_raw", [], {"endpoint": spec.get("url"), "query": ["고덕", "강일"]})
        if spec.get("url") and spec.get("kind") != "rising":
            rising_url = "https://apis.data.go.kr/1140100/minAnalsInfoView5/minRisingKeyword5"
            rising = call_with_retry(rising_url, "rising", "강동구")
            if rising.get("ok"):
                keywords, method = records_to_keywords(rising["records"])
                save_table("rising_keywords_raw", keywords, {"endpoint": rising_url, "method": method})
        if spec.get("url") and spec.get("kind") != "related":
            related_url = "https://apis.data.go.kr/1140100/minAnalsInfoView5/minRelatedWord5"
            related = call_with_retry(related_url, "related", "강동구")
            if related.get("ok"):
                keywords, method = records_to_keywords(related["records"])
                save_table("related_words_raw", keywords, {"endpoint": related_url, "method": method})
        status["api_success"] = bool(gangdong_rows or focus_rows)
        status["keyword_endpoint"] = spec.get("url") or ""
        if status["api_success"]:
            status["api_reason"] = f"{spec.get('url')} 에서 키워드 {len(gangdong_rows) + len(focus_rows)}행"
        else:
            codes = {item.get("class") for item in status["attempts"]}
            if "auth" in codes and "ok" not in codes:
                status["api_reason"] = "인증키가 해당 오퍼레이션에 승인되지 않았거나 거절되었습니다 (resultCode 30 계열)."
            elif not status["attempts"]:
                status["api_reason"] = "API 키 부재 또는 호출 전 중단"
            else:
                status["api_reason"] = "엔드포인트가 없거나 빈 응답, 파라미터 오류로 키워드를 만들지 못했습니다."
            log("API 키워드 수집 실패. 논문 백업 표본을 사용합니다. 원인: " + status["api_reason"])
    except Exception as exc:  # noqa: BLE001
        status["api_success"] = False
        status["api_reason"] = f"수집 중 예외: {exc}"
        log(status["api_reason"])
        log(traceback.format_exc())
    write_paper_backup()
    try:
        status["boundaries"] = download_boundaries()
    except Exception as exc:  # noqa: BLE001
        status["boundaries"] = {"ok": False, "error": str(exc)}
        log(f"경계 수집 예외: {exc}")
    try:
        points, river = fetch_overpass()
        points = ensure_study_sites(points, river)
        points = dedupe_facilities(points)
        status["facilities"] = save_facilities(points, river)
    except Exception as exc:  # noqa: BLE001
        status["facilities"] = {"ok": False, "error": str(exc)}
        log(f"시설 수집 예외: {exc}")
        log(traceback.format_exc())
    (RAW / "collection_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"수집 종료. API 성공={status['api_success']} 호출수={_CALLS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
