# 강동구 공간복지 민원 분석

신동윤 (2023), 〈거주민 공간복지 향상을 위한 공공 개방 민원 데이터 분석 모델 – 강동구 공간복지 분석 사례를 중심으로〉, 한국BIM학회논문집 13(3), 39-47 의 분석 흐름을 재현한 Streamlit 앱입니다.

1. 공개 데이터 수집
2. 정제·키워드/불용어 처리
3. 주제/키워드 분석
4. 공간복지(커뮤니티 시설) 필터
5. 강동구(고덕·강일·망월천) GIS 시각화

형태소 분석은 Kiwi(`kiwipiepy`)를 사용합니다. Java가 필요한 KoNLPy는 쓰지 않습니다.

## 로컬 실행

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python scripts/fetch_raw_data.py
python scripts/preprocess.py
streamlit run app.py
```

인증키는 저장소에 올리지 않습니다. 로컬에서는 프로젝트 루트의 `.env`에 둡니다.

```text
DATA_GO_KR_KEY=발급받은_디코딩_인증키
```

`.env`는 `.gitignore`에 포함되어 있습니다.

## Streamlit Community Cloud

1. 이 저장소를 연결하고 엔트리포인트를 `app.py`로 지정합니다.
2. Python 버전은 `runtime.txt`의 3.12입니다.
3. Settings → Secrets에 아래를 넣습니다. 따옴표를 유지하세요.

```toml
DATA_GO_KR_KEY = "발급받은_디코딩_인증키"
```

앱은 `st.secrets`의 `DATA_GO_KR_KEY`를 먼저 읽고, 없으면 `.env`를 읽습니다. 화면에는 키를 출력하지 않습니다. 키워드·경계·시설은 `data/processed`에 있으므로, Secrets가 비어 있어도 이미 전처리된 데이터로 화면은 열립니다. 키를 바꿔 다시 수집하려면 로컬에서 두 스크립트를 실행한 뒤 산출물을 함께 배포하세요.

## 데이터 출처

- 국민권익위원회 민원빅데이터 분석정보 API (공공데이터포털). 호출이 실패하면 `data/raw/api_fetch_log.txt`에 남고, 키워드 화면은 논문 Table 2·4·5의 주제 구조를 재현한 백업 표본으로 전환됩니다. 백업의 막대 길이는 순위 가중치이며 원표의 셀 빈도가 아닙니다.
- 행정동 경계: 통계청 통계지리정보서비스(SGIS)를 가공한 [vuski/admdongkor](https://github.com/vuski/admdongkor), CC BY 4.0. 앱에는 강동구만 남기고 `simplify(0.0001)`한 파일을 넣습니다.
- 공원·어린이집·도서관·학교·망월천: OpenStreetMap Overpass / Nominatim (ODbL).

논문 퍼널(82,941 → 50,985 → 14,995 → 1,503 → 강동구 21)과 뉴욕 311 비교 규모(약 396만 건)는 재현용으로 앱에 고정되어 있습니다.
