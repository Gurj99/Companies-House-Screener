import streamlit as st
import requests
import pandas as pd
import time
import re
from requests.auth import HTTPBasicAuth
from io import BytesIO
import io

KEYWORDS = [
    "foreign currency", "foreign exchange", "fx risk", "currency risk",
    "currency exposure", "exchange rate", "hedging", "hedge",
    "forward contract", "currency swap", "functional currency",
    "translation risk", "transaction risk", "denominated in",
    "currency fluctuation", "revaluation", "spot rate",
    "currency gain", "currency loss", "monetary assets",
    "monetary liabilities", "overseas operations",
    "international operations", "cross-border",
    "dollar", "euro", "yen", "usd", "eur", "jpy",
    "foreign currency translation", "currency translation",
    "translation adjustment", "translation difference",
]

BASE = "https://api.company-information.service.gov.uk"

def pad(n):
    n = str(n).strip().upper().replace(" ", "")
    match = re.match(r'^([A-Z]+)(\d+)$', n)
    if match:
        prefix, digits = match.groups()
        return prefix + digits.zfill(6)
    return n.zfill(8)

def ch_get(path, api_key, retries=3):
    auth = HTTPBasicAuth(api_key, "")
    for attempt in range(retries):
        try:
            r = requests.get(BASE + path, auth=auth, timeout=15)
            if r.status_code == 200:
                return r
            elif r.status_code == 429:
                time.sleep(10 * (attempt + 1))
            elif r.status_code == 404:
                return r
            else:
                time.sleep(2)
        except:
            time.sleep(3)
    return None

def get_text(doc_meta_url, api_key):
    auth = HTTPBasicAuth(api_key, "")
    try:
        meta_r = requests.get(doc_meta_url, auth=auth, timeout=15)
        if meta_r.status_code != 200:
            return ""
        resources = meta_r.json().get("resources", {})
        for mime in ["application/xhtml+xml", "text/html"]:
            if mime in resources:
                r = requests.get(doc_meta_url + "/content", auth=auth,
                                 headers={"Accept": mime}, timeout=30)
                if r.status_code == 200:
                    text = re.sub(r"<[^>]+>", " ", r.text)
                    return re.sub(r"\s+", " ", text).lower()
        if "application/pdf" in resources:
            r = requests.get(doc_meta_url + "/content", auth=auth,
                             headers={"Accept": "application/pdf"}, timeout=30)
            if r.status_code == 200:
                import pdfplumber
                with pdfplumber.open(io.BytesIO(r.content)) as pdf:
                    text = " ".join(page.extract_text() or "" for page in pdf.pages)
                return re.sub(r"\s+", " ", text).lower()
    except:
        pass
    return ""

def scan(text):
    return [kw for kw in KEYWORDS if kw in text]

def load_csv(file):
    lines = file.read().decode("utf-8").splitlines()
    header = lines[0].strip().split(',')
    name_idx   = next((i for i, h in enumerate(header) if 'company_name' in h.lower()), None)
    number_idx = next((i for i, h in enumerate(header) if 'company_number' in h.lower()), None)
    rows = []
    for line in lines[1:]:
        parts = line.strip().split(',')
        if name_idx is not None and number_idx is not None and len(parts) > max(name_idx, number_idx):
            rows.append({
                'company_name':   parts[name_idx].strip(),
                'company_number': parts[number_idx].strip(),
            })
    return pd.DataFrame(rows), number_idx

# ── UI ────────────────────────────────────────────────────────
st.set_page_config(page_title="FX Screener", page_icon="💱", layout="centered")
st.title("💱 Companies House FX Screener")
st.markdown("Upload a Companies House CSV to find companies with foreign currency exposure in their accounts.")

api_key = st.text_input("Companies House API Key", type="password", placeholder="Paste your API key here...")
uploaded_file = st.file_uploader("Upload Companies House CSV", type=["csv"])

if uploaded_file and api_key:
    df, number_idx = load_csv(uploaded_file)
    st.success(f"✓ {len(df)} companies loaded")

    if st.button("🔍 Start Scanning", type="primary"):
        results = []
        skipped = 0
        total = len(df)

        progress_bar = st.progress(0)
        status_text  = st.empty()
        log_box      = st.empty()
        log_lines    = []

        for i, (_, row) in enumerate(df.iterrows()):
            num  = pad(row['company_number'])
            name = row['company_name']

            status_text.markdown(f"**Scanning {i+1} of {total}:** {name}")
            progress_bar.progress((i + 1) / total)

            pr = ch_get(f"/company/{num}", api_key)
            if not pr or pr.status_code != 200:
                log_lines.append(f"❌ {name} — not found")
                skipped += 1
                time.sleep(0.5)
                log_box.text("\n".join(log_lines[-20:]))
                continue

            profile = pr.json()
            co_name = profile.get("company_name", name)
            status  = profile.get("company_status", "unknown")

            fh = ch_get(f"/company/{num}/filing-history?category=accounts&items_per_page=5", api_key)
            if not fh or fh.status_code != 200 or not fh.json().get("items"):
                log_lines.append(f"📂 {co_name} — no accounts found")
                skipped += 1
                time.sleep(0.5)
                log_box.text("\n".join(log_lines[-20:]))
                continue

            filing   = fh.json()["items"][0]
            desc     = filing.get("description", "")
            meta_url = (filing.get("links") or {}).get("document_metadata")

            account_text = get_text(meta_url, api_key) if meta_url else ""
            if not account_text:
                account_text = " ".join([co_name, desc, filing.get("type", ""),
                                         " ".join(profile.get("sic_codes", []))]).lower()

            matched = scan(account_text)

            if matched:
                results.append({
                    "Company name":     co_name,
                    "Company number":   num,
                    "Status":           status,
                    "Accounts period":  desc,
                    "Matched keywords": "; ".join(matched),
                    "Keyword count":    len(matched),
                })
                log_lines.append(f"✅ {co_name} — {', '.join(matched[:3])}")
            else:
                log_lines.append(f"➖ {co_name} — no FX mentions")

            time.sleep(0.5)
            log_box.text("\n".join(log_lines[-20:]))

        progress_bar.progress(1.0)
        status_text.markdown(f"**Done!** Scanned: {total} | Matches: {len(results)} | Skipped: {skipped}")

        if results:
            out = pd.DataFrame(results).sort_values("Keyword count", ascending=False)
            st.success(f"🎉 Found {len(results)} FX prospects!")
            st.dataframe(out, use_container_width=True)

            csv_out = out.to_csv(index=False).encode("utf-8")
            st.download_button(
                label="⬇️ Download fx_prospects.csv",
                data=csv_out,
                file_name="fx_prospects.csv",
                mime="text/csv"
            )
        else:
            st.warning("No FX matches found in this CSV.")

elif uploaded_file and not api_key:
    st.warning("Please enter your Companies House API key to start scanning.")
elif api_key and not uploaded_file:
    st.info("Please upload a Companies House CSV to continue.")
