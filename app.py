from __future__ import annotations

import io
import os
from datetime import datetime

import pandas as pd
import streamlit as st
import yaml

# Bridge Streamlit secrets (Community Cloud / HF) into env vars for storage.py & connectors.
try:
    for _key in ("DATABASE_URL", "SQLITE_PATH", "PROXIES", "AUTH_CONFIG"):
        if _key in st.secrets and not os.environ.get(_key):
            os.environ[_key] = str(st.secrets[_key])
except Exception:
    pass

import company_connectors
from connectors import ALL_CONNECTORS, ConnectorHealth, fetch_all_sources
from enricher import enrich_and_deduplicate
from fx import FXSnapshot, fetch_fx_to_inr
from registry import store
from storage import (
    STATUS_OPTIONS, attach_tracker_state, get_engine, init_db,
    load_recent_jobs, sync_jobs_with_db, update_job_status,
)

APP_VERSION = "1.6.0"

st.set_page_config(
    page_title="Job Intelligence Hub",
    page_icon="💼",
    layout="wide",
)

INDEED_COUNTRIES = [
    "India", "USA", "UK", "Canada", "Germany", "Australia",
    "Singapore", "UAE", "Netherlands", "Ireland", "Remote / Worldwide",
]

DEFAULT_SOURCES = ["naukri", "linkedin", "indeed", "glassdoor", "himalayas", "jobicy", "remotive", "remoteok", "arbeitnow"]

st.markdown(
    """
    <style>
      .block-container { padding-top: 2rem; }
      .job-card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 14px 16px; margin-bottom: 10px; background: #fff; }
      .job-card:hover { border-color: #2563EB; box-shadow: 0 2px 8px rgba(37,99,235,.08); }
      .job-title { font-weight: 600; font-size: 1.02rem; color: #111827; }
      .job-company { color: #6b7280; font-size: .9rem; }
      .salary-badge { display: inline-block; background: #ecfdf5; color: #047857; border-radius: 999px;
                      padding: 2px 10px; font-size: .78rem; font-weight: 600; margin: 4px 0; }
      .salary-badge.below { background: #fef2f2; color: #b91c1c; }
      .salary-badge.undisclosed { background: #f3f4f6; color: #6b7280; }
      .tag-pill { display: inline-block; background: #eff6ff; color: #1d4ed8; border-radius: 6px;
                  padding: 1px 7px; font-size: .74rem; margin: 1px 2px 1px 0; }
      .kanban-col { background: #f9fafb; border-radius: 12px; padding: 10px; min-height: 200px; }
      .kanban-header { font-weight: 700; text-align: center; padding: 6px 0; border-radius: 8px; margin-bottom: 8px; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ==========================================
# AUTH (optional — enabled when auth_config.yaml exists)
# ==========================================
def require_auth() -> None:
    raw = os.environ.get("AUTH_CONFIG", "").strip()
    cfg_path = "auth_config.yaml"
    if not raw and not os.path.exists(cfg_path):
        return
    if raw:
        config = yaml.safe_load(raw)
    else:
        with open(cfg_path) as f:
            config = yaml.safe_load(f)
    import streamlit_authenticator as stauth

    authenticator = stauth.Authenticate(
        config["credentials"],
        config["cookie"],
        config["preauthorized"],
        config.get("options", {}),
    )
    name, auth_status, username = authenticator.login("Login", "main")
    if auth_status:
        st.session_state["auth_user"] = username
    if st.session_state.get("authentication_status") is False:
        st.error("Invalid username or password")
    if st.session_state.get("authentication_status") is None:
        st.stop()
    if st.session_state.get("authentication_status"):
        authenticator.logout("Logout", "sidebar")
    else:
        st.stop()


require_auth()


# ==========================================
# OWNER ID — scopes tracker data per user/browser
# ==========================================
def get_owner_id() -> str:
    """Logged-in users get 'user:<name>'; anonymous visitors get a stable
    per-browser UUID stored in localStorage (falls back to a shared bucket)."""
    auth_user = st.session_state.get("auth_user")
    if auth_user:
        return f"user:{auth_user}"
    if "anon_uid" in st.session_state:
        return f"anon:{st.session_state['anon_uid']}"

    import streamlit.components.v1 as components

    uid = components.html(
        """
        <script src="https://unpkg.com/streamlit-component-lib@1.1.0/dist/index.js"></script>
        <script>
        (function () {
          var uid = localStorage.getItem('jobhub_uid');
          if (!uid) {
            uid = (window.crypto && crypto.randomUUID)
              ? crypto.randomUUID()
              : 'u' + Date.now() + Math.random().toString(36).slice(2);
            localStorage.setItem('jobhub_uid', uid);
          }
          if (window.Streamlit) {
            window.Streamlit.setComponentReady();
            window.Streamlit.setComponentValue(uid);
          }
        })();
        </script>
        """,
        height=0,
        scrolling=False,
    )
    if uid:
        st.session_state["anon_uid"] = uid
        return f"anon:{uid}"
    return "anon:shared"


OWNER_ID = get_owner_id()


# ==========================================
# HELPERS
# ==========================================
@st.cache_data(ttl=43200, show_spinner=False)
def get_cached_fx() -> FXSnapshot:
    return fetch_fx_to_inr()


@st.cache_data(ttl=1800, show_spinner=False)
def run_cached_pipeline(
    search_terms: tuple[str, ...],
    selected_sources: tuple[str, ...],
    location: str,
    country_indeed: str,
    remote_only: bool,
    results_per_query: int,
    hours_old: int | None,
    fetch_descriptions: bool,
    target_monthly_inr: float,
    proxies: tuple[str, ...],
    fx_snapshot: FXSnapshot,
    include_company_careers: bool = False,
) -> tuple[pd.DataFrame, list[ConnectorHealth]]:
    raw_rows, health = fetch_all_sources(
        search_terms=list(search_terms),
        selected_sources=list(selected_sources),
        location=location,
        country_indeed=country_indeed,
        remote_only=remote_only,
        results_per_query=results_per_query,
        hours_old=hours_old,
        fetch_descriptions=fetch_descriptions,
        proxies=list(proxies),
        include_company_careers=include_company_careers,
    )
    enriched = enrich_and_deduplicate(
        raw_jobs=raw_rows,
        fx=fx_snapshot,
        target_monthly_inr=target_monthly_inr,
        user_terms=list(search_terms),
    )
    return enriched, health


def get_secret_proxies() -> list[str]:
    try:
        raw = st.secrets.get("PROXIES", "")
    except Exception:
        raw = ""
    if not raw:
        raw = os.environ.get("PROXIES", "")
    if isinstance(raw, list):
        return [str(p).strip() for p in raw if str(p).strip()]
    return [line.strip() for line in str(raw).splitlines() if line.strip()]


def to_excel_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Jobs")
    return buf.getvalue()


def salary_badge(row) -> str:
    status = row.get("salary_status", "")
    if "Meets" in status:
        cls = "salary-badge"
        label = f"₹{row['est_lpa']:.1f} LPA" if pd.notna(row.get("est_lpa")) else "Meets target"
    elif "Below" in status:
        cls = "salary-badge below"
        label = f"₹{row['est_lpa']:.1f} LPA" if pd.notna(row.get("est_lpa")) else "Below target"
    else:
        cls = "salary-badge undisclosed"
        label = row.get("original_salary") or "Salary undisclosed"
    return f'<span class="{cls}">{label}</span>'


def tag_pills(skills: str, limit: int = 5) -> str:
    if not skills:
        return ""
    parts = [s.strip() for s in str(skills).split(",") if s.strip()][:limit]
    return " ".join(f'<span class="tag-pill">{p}</span>' for p in parts)


@st.dialog("Job Details", width="large")
def show_job_detail(row) -> None:
    logo_col, info_col = st.columns([1, 5])
    with logo_col:
        if row.get("company_logo"):
            st.image(row["company_logo"], width=72)
    with info_col:
        st.subheader(f"{row['title']}")
        st.caption(
            f"**{row['company']}** · {row['location']} · {row['work_mode']} · "
            f"{row['employment_type']} · {row['seniority']}"
        )
        if row.get("timezone_info"):
            st.caption(f"Timezone: {row['timezone_info']}")
        if row.get("also_listed_on"):
            st.caption(f"Also on: {row['also_listed_on']} ({row.get('sources_count', 1)} boards)")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Posted Salary", row.get("original_salary") or "Undisclosed")
    c2.metric("Est. Monthly", f"₹{row['est_monthly_inr']:,.0f}" if pd.notna(row.get("est_monthly_inr")) else "N/A")
    c3.metric("Est. LPA", f"₹{row['est_lpa']:.1f} L" if pd.notna(row.get("est_lpa")) else "N/A")
    c4.metric("Salary Source", str(row.get("salary_source", "")).replace("_", " ").title())

    if row.get("skills"):
        st.markdown(f"**Skills:** {tag_pills(row['skills'], 12)}", unsafe_allow_html=True)
    if row.get("must_have_skills") or row.get("nice_to_have_skills"):
        st.markdown("**Requirements:**", unsafe_allow_html=True)
        if row.get("must_have_skills"):
            st.markdown(f"Must-have: {tag_pills(row['must_have_skills'], 10)}", unsafe_allow_html=True)
        if row.get("nice_to_have_skills"):
            st.markdown(f"Nice-to-have: {tag_pills(row['nice_to_have_skills'], 10)}", unsafe_allow_html=True)

    detail_bits = []
    if row.get("job_function"):
        detail_bits.append(f"**Function:** {row['job_function']}")
    if row.get("min_exp_years") is not None and not pd.isna(row.get("min_exp_years")):
        max_e = row.get("max_exp_years")
        max_s = "" if (max_e is None or pd.isna(max_e)) else f"–{int(max_e)}"
        detail_bits.append(f"**Experience:** {int(row['min_exp_years'])}{max_s}+ yrs")
    if row.get("notice_period"):
        detail_bits.append(f"**Notice period:** {row['notice_period']}")
    if row.get("education"):
        detail_bits.append(f"**Education:** {row['education']}")
    if row.get("visa_note"):
        detail_bits.append(f"**Visa:** {row['visa_note']}")
    if row.get("relocation"):
        detail_bits.append(f"**Relocation:** {row['relocation']}")
    if row.get("apply_deadline"):
        detail_bits.append(f"**Apply by:** {row['apply_deadline']}")
    if detail_bits:
        st.markdown(" · ".join(detail_bits))
    if row.get("benefits"):
        st.caption(f"Benefits: {row['benefits']}")

    st.markdown("#### Description")
    st.write(row.get("description") or "No description provided. Open the apply link for full details.")

    b1, b2 = st.columns([1, 4])
    if row.get("company_url"):
        b1.link_button("Company Page ↗", row["company_url"])
    b2.link_button("Apply on " + str(row.get("source", "board")).title() + " ↗", row["apply_url"], type="primary")


# ==========================================
# HEADER & FX BANNER
# ==========================================
fx = get_cached_fx()

h_left, h_right = st.columns([3, 1])
with h_left:
    st.title("💼 Job Intelligence Hub")
    st.caption(
        f"v{APP_VERSION} · Aggregates openings across job boards, normalizes salaries to INR, "
        "deduplicates cross-board matches, and tracks your pipeline."
    )
with h_right:
    usd_rate = fx.rates_to_inr.get("USD", 85.0)
    eur_rate = fx.rates_to_inr.get("EUR", 92.0)
    st.caption(f"**FX ({fx.provider})**\n\n1 USD = ₹{usd_rate:.2f} | 1 EUR = ₹{eur_rate:.2f}")

# ==========================================
# SIDEBAR — SEARCH CONTROLS
# ==========================================
with st.sidebar:
    st.header("Search")
    keywords_raw = st.text_input(
        "Job titles / skills (comma-separated)",
        value="",
        placeholder="e.g., .NET MAUI, Python Backend, Product Manager",
    )
    location = st.text_input("Location (regional boards)", value="India")
    country_choice = st.selectbox("Indeed / Glassdoor country", options=INDEED_COUNTRIES, index=0)
    remote_only = st.toggle("Remote-only", value=True)

    selected_sources = st.multiselect(
        "Job portals & APIs",
        options=ALL_CONNECTORS,
        default=DEFAULT_SOURCES,
    )

    include_company_careers = st.checkbox(
        "Include company career pages",
        value=True,
        help="Scrapes registered IT companies' own career pages via their ATS (Greenhouse, Lever, Ashby, SmartRecruiters). First run detects each company's ATS; results are cached in the DB.",
    )
    try:
        from registry import store as registry_store
        _stats = registry_store.coverage_stats()
        if _stats:
            st.caption(
                f"Career pages: **{_stats.get('detected', 0)}** adapter-ready · "
                f"{_stats.get('unsupported', 0)} unsupported ATS · "
                f"{_stats.get('no_careers', 0)} no careers found"
            )
    except Exception:
        pass

    st.divider()
    st.header("Salary Target (INR)")
    target_mode = st.radio("Target input", ["Monthly (₹)", "Annual (LPA)"], horizontal=True)
    if target_mode == "Monthly (₹)":
        target_monthly_inr = st.number_input(
            "Min monthly gross (₹)", min_value=10_000, max_value=5_000_000,
            value=100_000, step=10_000,
        )
    else:
        target_lpa = st.number_input("Min annual (LPA ₹)", min_value=1.0, max_value=300.0, value=12.0, step=1.0)
        target_monthly_inr = (target_lpa * 100_000) / 12.0

    st.divider()
    with st.expander("Advanced"):
        results_per_query = st.slider("Results per board / keyword", 5, 50, 20, step=5)
        freshness_days = st.selectbox(
            "Max posting age (non-remote)",
            [None, 1, 3, 7, 14, 30],
            format_func=lambda d: "Any" if d is None else f"Last {d} day(s)",
        )
        fetch_descriptions = st.toggle(
            "Fetch full LinkedIn descriptions",
            value=False,
            help="Richer data but raises HTTP 429 risk on cloud IPs.",
        )
        secret_proxies = get_secret_proxies()
        if secret_proxies:
            st.success(f"{len(secret_proxies)} proxy(ies) loaded from secrets.")
        manual_proxies_raw = st.text_area("Override proxies (one per line)", placeholder="user:pass@host:port", height=70)

    c1, c2 = st.columns(2)
    run_btn = c1.button("Search Jobs", type="primary", width="stretch")
    if c2.button("Clear cache", width="stretch"):
        st.cache_data.clear()
        st.session_state.pop("jobs_df", None)
        st.session_state.pop("health_reports", None)
        st.session_state.pop("searched", None)
        st.rerun()

    st.divider()
    st.caption(f"Job Intelligence Hub v{APP_VERSION}")

# ==========================================
# EXECUTE PIPELINE
# ==========================================
if run_btn:
    terms = tuple(t.strip() for t in keywords_raw.split(",") if t.strip())
    if not terms:
        st.error("Enter at least one job title or skill in the sidebar.")
        st.stop()
    if not selected_sources:
        st.error("Select at least one job portal or API.")
        st.stop()

    manual_proxies = [p.strip() for p in manual_proxies_raw.splitlines() if p.strip()]
    active_proxies = tuple(manual_proxies if manual_proxies else secret_proxies)
    country_param = "India" if country_choice == "Remote / Worldwide" else country_choice

    with st.spinner(f"Querying {len(selected_sources)} sources concurrently and normalizing to INR..."):
        try:
            df_enriched, health_reports = run_cached_pipeline(
                search_terms=terms,
                selected_sources=tuple(selected_sources),
                location=location.strip() or "India",
                country_indeed=country_param,
                remote_only=remote_only,
                results_per_query=results_per_query,
                hours_old=freshness_days * 24 if freshness_days else None,
                fetch_descriptions=fetch_descriptions,
                target_monthly_inr=float(target_monthly_inr),
                proxies=active_proxies,
                fx_snapshot=fx,
                include_company_careers=include_company_careers,
            )
            df_synced = sync_jobs_with_db(df_enriched, owner_id=OWNER_ID)
            st.session_state["jobs_df"] = df_synced
            st.session_state["health_reports"] = health_reports
            st.session_state["searched"] = {
                "terms": terms, "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
        except Exception as exc:
            st.error(f"Pipeline failed: {exc}")
            st.stop()

# ==========================================
# MAIN DASHBOARD
# ==========================================
if "jobs_df" not in st.session_state:
    try:
        warm = load_recent_jobs(limit=500)
        if not warm.empty:
            warm = attach_tracker_state(warm, owner_id=OWNER_ID)
            st.session_state["jobs_df"] = warm
            st.session_state["health_reports"] = []
            st.session_state["warm_start"] = True
    except Exception:
        pass

if "jobs_df" not in st.session_state:
    st.info(
        "Enter a job title or skill in the sidebar (e.g., `.NET MAUI`, `Staff Backend Engineer`, "
        "`Data Scientist`) and click **Search Jobs**."
    )
    st.stop()

df: pd.DataFrame = st.session_state["jobs_df"]
# Guarantee enrichment-v2 columns exist even for warm-start frames loaded
# before the schema migration ran.
for _col in ("max_exp_years", "notice_period", "must_have_skills", "nice_to_have_skills",
             "education", "relocation", "visa_note", "job_function", "benefits", "apply_deadline"):
    if _col not in df.columns:
        df[_col] = "" if _col != "max_exp_years" else pd.NA
health_reports: list[ConnectorHealth] = st.session_state.get("health_reports", [])

if st.session_state.get("warm_start"):
    st.info("Showing your **last saved results**. Run a new search to refresh from the boards.")

if df.empty:
    st.warning("No matching jobs returned. Check the **Connector Health** tab to see if portals rate-limited the request.")
    if health_reports:
        st.dataframe(pd.DataFrame([h.__dict__ for h in health_reports]), width="stretch", hide_index=True)
    st.stop()

# KPI Row
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Unique Jobs", len(df))
k2.metric("New Since Last Run", int(df["is_new"].sum()) if "is_new" in df else 0)
k3.metric("Meets INR Target", int((df["salary_status"] == "1 - Meets Target").sum()))
k4.metric("Salary Disclosed", int(df["est_annual_inr"].notna().sum()))
k5.metric("Multi-Board Matches", int((df["sources_count"] > 1).sum()))

tab_explore, tab_tracker, tab_analytics, tab_health = st.tabs(
    ["💼 Explore", "🗂️ Pipeline Tracker", "📊 Analytics", "🩺 Health & FX"]
)

# ------------------------------------------
# TAB 1: EXPLORE — filter bar + job cards
# ------------------------------------------
with tab_explore:
    f1, f2, f3, f4, f5r = st.columns([2, 2, 2, 2, 1.6])
    rel_values = sorted(df["relevance"].fillna("Medium").unique()) if "relevance" in df else ["High", "Medium", "Low"]
    rel_default = [r for r in ("High", "Medium") if r in rel_values] or rel_values
    sel_relevance = f5r.multiselect("Relevance", rel_values, default=rel_default,
                                    help="High = term in title, Medium = in tags/company, Low = only in description")
    sel_sal_status = f1.multiselect("Salary match", sorted(df["salary_status"].unique()), default=sorted(df["salary_status"].unique()))
    sel_work_modes = f2.multiselect("Work mode", sorted(df["work_mode"].unique()), default=sorted(df["work_mode"].unique()))
    sel_seniority = f3.multiselect("Seniority", sorted(df["seniority"].unique()), default=sorted(df["seniority"].unique()))
    sel_sources = f4.multiselect("Board", sorted(df["source"].unique()), default=sorted(df["source"].unique()))

    f5, f6, f7, f8 = st.columns([3, 2, 1.5, 1.5])
    text_q = f5.text_input("Search title, company, skills, description", placeholder="e.g., Azure, fintech, visa")
    sel_app_status = f6.multiselect("Status", STATUS_OPTIONS, default=STATUS_OPTIONS)
    only_disclosed = f7.checkbox("Salary disclosed only", value=False)
    only_new = f8.checkbox("New only", value=False)

    with st.expander("More filters — experience, notice period, visa, function"):
        m1, m2, m3, m4 = st.columns(4)
        exp_min, exp_max = m1.slider("Required experience (yrs)", 0, 15, (0, 15),
                                     help="Jobs whose required range overlaps this band")
        sel_emp_type = m2.multiselect("Employment type", sorted(df["employment_type"].fillna("").unique()),
                                      default=sorted(df["employment_type"].fillna("").unique()))
        sel_job_func = m3.multiselect("Job function", sorted(df["job_function"].fillna("").replace("", "Unspecified").unique()),
                                      default=sorted(df["job_function"].fillna("").replace("", "Unspecified").unique()))
        posted_days = m4.selectbox("Posted within", ["Any time", "7 days", "14 days", "30 days", "60 days"])

        m5, m6, m7, m8 = st.columns(4)
        sel_notice = m5.multiselect("Notice period", sorted(df["notice_period"].fillna("").unique()),
                                    default=sorted(df["notice_period"].fillna("").unique()))
        sel_visa = m6.multiselect("Visa note", sorted(df["visa_note"].fillna("").unique()),
                                  default=sorted(df["visa_note"].fillna("").unique()))
        sel_reloc = m7.multiselect("Relocation", sorted(df["relocation"].fillna("").unique()),
                                   default=sorted(df["relocation"].fillna("").unique()))
        sel_edu = m8.multiselect("Education", sorted(df["education"].fillna("").unique()),
                                 default=sorted(df["education"].fillna("").unique()))

    rel_series = df["relevance"].fillna("Medium") if "relevance" in df else pd.Series("Medium", index=df.index)
    filtered = df[
        rel_series.isin(sel_relevance)
        & df["salary_status"].isin(sel_sal_status)
        & df["work_mode"].isin(sel_work_modes)
        & df["seniority"].isin(sel_seniority)
        & df["source"].isin(sel_sources)
        & df["app_status"].isin(sel_app_status)
    ].copy()

    # Overlap logic: a job fits if its required exp range intersects [exp_min, exp_max].
    # Jobs with unknown bounds are kept only when the band covers the full slider range.
    if (exp_min, exp_max) != (0, 15) and "min_exp_years" in filtered:
        min_ok = filtered["min_exp_years"].isna() | (filtered["min_exp_years"] <= exp_max)
        max_col = filtered["max_exp_years"] if "max_exp_years" in filtered else pd.Series(pd.NA, index=filtered.index)
        max_ok = max_col.isna() | (max_col >= exp_min)
        filtered = filtered[min_ok & max_ok]
    for col, sel in (("employment_type", sel_emp_type), ("job_function", sel_job_func),
                     ("notice_period", sel_notice), ("visa_note", sel_visa),
                     ("relocation", sel_reloc), ("education", sel_edu)):
        if col in filtered:
            norm = filtered[col].fillna("")
            if "job_function" in (col,):
                norm = norm.replace("", "Unspecified")
            sel_norm = ["Unspecified" if v == "" and col == "job_function" else v for v in sel]
            filtered = filtered[norm.isin(sel_norm)]
    if posted_days != "Any time" and "date_posted" in filtered:
        try:
            days = int(posted_days.split()[0])
            cutoff = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
            filtered = filtered[filtered["date_posted"].fillna("") >= cutoff]
        except Exception:
            pass

    if only_disclosed:
        filtered = filtered[filtered["est_annual_inr"].notna()]
    if only_new and "is_new" in filtered:
        filtered = filtered[filtered["is_new"]]
    if text_q.strip():
        q = text_q.strip().lower()
        mask = (
            filtered["title"].str.lower().str.contains(q, regex=False)
            | filtered["company"].str.lower().str.contains(q, regex=False)
            | filtered["skills"].str.lower().str.contains(q, regex=False)
            | filtered["description"].str.lower().str.contains(q, regex=False)
        )
        filtered = filtered[mask]

    st.caption(f"**{len(filtered)}** jobs match the current filters")

    CARD_LIMIT = 60
    for _, row in filtered.head(CARD_LIMIT).iterrows():
        with st.container(border=True):
            left, mid, right = st.columns([4, 2, 1.4])
            with left:
                st.markdown(
                    f'<div class="job-title">{row["title"]}</div>'
                    f'<div class="job-company">{row["company"]} · {row["location"]} · {row["work_mode"]} · '
                    f'{row["seniority"]}</div>',
                    unsafe_allow_html=True,
                )
                st.markdown(salary_badge(row), unsafe_allow_html=True)
                st.markdown(tag_pills(row.get("skills", ""), 6), unsafe_allow_html=True)
            with mid:
                st.caption(f"Board: **{row['source']}**" + (f" (+{row['sources_count']-1})" if row.get('sources_count', 1) > 1 else ""))
                if row.get("relevance"):
                    st.caption(f"Match: **{row['relevance']}**")
                st.caption(f"Posted: **{str(row.get('date_posted', ''))[:10] or '—'}**")
                if str(row.get("app_status")) != "New":
                    st.caption(f"Status: **{row['app_status']}**")
            with right:
                if st.button("Details", key=f"det_{row['job_id']}", width="stretch"):
                    st.session_state["detail_job_id"] = row["job_id"]
                st.link_button("Apply ↗", row["apply_url"], width="stretch")

    if len(filtered) > CARD_LIMIT:
        st.caption(f"Showing first {CARD_LIMIT} of {len(filtered)} — refine filters or search to narrow down.")

    if "detail_job_id" in st.session_state:
        match = filtered[filtered["job_id"] == st.session_state.pop("detail_job_id")]
        if not match.empty:
            show_job_detail(match.iloc[0])

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    d1, d2, d3, _ = st.columns([1, 1, 1, 3])
    d1.download_button("CSV", filtered.to_csv(index=False).encode("utf-8"), f"jobs_{stamp}.csv", "text/csv", width="stretch")
    d2.download_button("Excel", to_excel_bytes(filtered), f"jobs_{stamp}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
    d3.download_button("JSON", filtered.to_json(orient="records", indent=2).encode("utf-8"), f"jobs_{stamp}.json", "application/json", width="stretch")

# ------------------------------------------
# TAB 2: PIPELINE TRACKER — kanban board
# ------------------------------------------
with tab_tracker:
    tracker_df = df
    if tracker_df.empty:
        st.info("No jobs to track yet.")
    else:
        st.caption("Update each card's status — changes save to the database immediately.")
        cols = st.columns(len(STATUS_OPTIONS))
        for col, status in zip(cols, STATUS_OPTIONS):
            with col:
                subset = tracker_df[tracker_df["app_status"] == status]
                st.markdown(f'<div class="kanban-header">{status} · {len(subset)}</div>', unsafe_allow_html=True)
                for _, row in subset.head(25).iterrows():
                    with st.container(border=True):
                        st.markdown(
                            f'<div class="job-title" style="font-size:.9rem">{row["title"]}</div>'
                            f'<div class="job-company">{row["company"]}</div>'
                            f'{salary_badge(row)}',
                            unsafe_allow_html=True,
                        )
                        new_status = st.selectbox(
                            "Move to", STATUS_OPTIONS,
                            index=STATUS_OPTIONS.index(status) if status in STATUS_OPTIONS else 0,
                            key=f"mv_{row['job_id']}",
                            label_visibility="collapsed",
                        )
                        if new_status != status and st.button("Save", key=f"sv_{row['job_id']}", width="stretch"):
                            update_job_status(row["job_id"], new_status, row.get("notes", ""), owner_id=OWNER_ID)
                            st.session_state["jobs_df"].loc[
                                st.session_state["jobs_df"]["job_id"] == row["job_id"], "app_status"
                            ] = new_status
                            st.rerun()

# ------------------------------------------
# TAB 3: ANALYTICS
# ------------------------------------------
with tab_analytics:
    a1, a2 = st.columns(2)
    with a1:
        st.subheader("Listings by Board")
        st.bar_chart(df["source"].value_counts())
        st.subheader("Work Mode Split")
        st.bar_chart(df["work_mode"].value_counts())
    with a2:
        st.subheader("Top Extracted Skills")
        all_skills = [s.strip() for cell in df["skills"].dropna() for s in str(cell).split(",") if s.strip()]
        if all_skills:
            st.bar_chart(pd.Series(all_skills).value_counts().head(15))
        else:
            st.info("No skills extracted yet.")
        st.subheader("Median Annual Salary by Seniority (LPA ₹)")
        sal_df = df[df["est_lpa"].notna()]
        if not sal_df.empty:
            st.bar_chart(sal_df.groupby("seniority")["est_lpa"].median().sort_values(ascending=False))
        else:
            st.info("No disclosed salaries in this batch to chart.")

# ------------------------------------------
# TAB 4: CONNECTOR HEALTH & FX AUDIT
# ------------------------------------------
with tab_health:
    st.subheader("Company Career Pages")
    try:
        stats = store.coverage_stats()
        st.caption(
            f"**{stats.get('detected', 0)}** adapter-ready · "
            f"**{stats.get('unsupported', 0)}** unsupported ATS · "
            f"**{stats.get('no_careers', 0)}** no careers found · "
            f"**{stats.get('unknown', 0)}** unchecked"
        )
        if st.button("Re-detect career pages", help="Re-probe up to 100 companies with stale detection results"):
            with st.spinner("Re-probing career pages (this can take a minute)..."):
                summary = company_connectors.redetect_companies(limit=100)
            st.success(
                f"Probed {summary['probed']} companies → "
                + ", ".join(f"{k}: {v}" for k, v in summary["results"].items())
            )
            st.caption(
                f"Coverage: {summary['before'].get('detected', 0)} → {summary['after'].get('detected', 0)} adapter-ready"
            )
            st.rerun()
    except Exception as exc:
        st.caption(f"Company registry unavailable: {exc}")

    st.subheader("Connector Telemetry")
    if health_reports:
        st.dataframe(pd.DataFrame([h.__dict__ for h in health_reports]), width="stretch", hide_index=True)
    else:
        st.info("No run telemetry for the currently displayed results.")

    st.subheader("FX Rates Used (1 unit → INR)")
    st.caption(f"Provider: {fx.provider} | Updated: {fx.updated_utc}")
    major_codes = ["USD", "EUR", "GBP", "CAD", "AUD", "SGD", "AED", "CHF", "JPY", "PLN", "SEK"]
    fx_rows = [{"Currency": c, "INR": round(fx.rates_to_inr[c], 2)} for c in major_codes if c in fx.rates_to_inr]
    st.dataframe(pd.DataFrame(fx_rows), width="stretch", hide_index=True)
