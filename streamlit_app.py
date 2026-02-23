#!/usr/bin/env python3
"""Small Streamlit UI for the LinkedIn Networker workflow."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import streamlit as st


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"
DATA = ROOT / "Data"
STATE = OUTPUT / "state" / "post_pipeline_state.json"


def _run_command(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        args,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return proc.returncode, proc.stdout


def _csv_row_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return max(sum(1 for _ in f) - 1, 0)


def _show_status() -> None:
    st.subheader("Current State")
    cols = st.columns(4)
    cols[0].metric("Post_Engagement rows", _csv_row_count(OUTPUT / "Post_Engagement.csv"))
    cols[1].metric("Post_Comments rows", _csv_row_count(OUTPUT / "Post_Comments.csv"))
    cols[2].metric("Post_Metrics rows", _csv_row_count(OUTPUT / "Post_Metrics.csv"))
    cols[3].metric("Engaged people rows", _csv_row_count(OUTPUT / "engaged_people.csv"))

    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
        scrape = state.get("scrape_status", {})
        st.json(
            {
                "generated_at": state.get("generated_at", ""),
                "posts_scraped": scrape.get("posts_scraped", 0),
                "last_scraped_at": scrape.get("last_scraped_at", ""),
                "last_scraped_post_urn": scrape.get("last_scraped_post_urn", ""),
                "first_scraped_post_date": scrape.get("first_scraped_post_date", ""),
            }
        )
    else:
        st.info(f"No state file yet: {STATE}")


def _run_section() -> None:
    st.subheader("Run Workflow Steps")
    st.caption("Commands run in project root.")

    with st.expander("1) Scrape posts"):
        mode = st.selectbox("Mode", ["new", "old", "all", "skip"], index=0, key="mode")
        activity_url = st.text_input(
            "Activity URL",
            value="https://www.linkedin.com/in/alina-krasnobrizha-ph-d-854a08b9/recent-activity/all/",
        )
        max_posts = st.number_input("Max posts", min_value=1, max_value=500, value=30, step=1)
        if st.button("Run post_pipeline.py", key="run_posts"):
            args = [
                sys.executable,
                "src/post_pipeline.py",
                "--mode",
                mode,
                "--max-posts",
                str(max_posts),
            ]
            if mode in {"new", "all"}:
                args.extend(["--activity-url", activity_url.strip()])
            code, out = _run_command(args)
            st.code(out, language="text")
            if code == 0:
                st.success("Post pipeline finished.")
            else:
                st.error(f"Post pipeline failed (exit {code}).")

    with st.expander("2) Build engaged people"):
        if st.button("Run build_engaged_people.py", key="run_engaged"):
            code, out = _run_command([sys.executable, "build_engaged_people.py"])
            st.code(out, language="text")
            if code == 0:
                st.success("Built output/engaged_people.csv")
            else:
                st.error(f"Build failed (exit {code}).")

    with st.expander("3) Enrich engaged profiles"):
        max_profiles = st.number_input("Max profiles", min_value=1, max_value=5000, value=100, step=1)
        headless = st.checkbox("Headless browser", value=False)
        if st.button("Run enrich_engaged_profiles.py", key="run_enrich"):
            args = [
                sys.executable,
                "src/enrich_engaged_profiles.py",
                "--max-profiles",
                str(max_profiles),
            ]
            if headless:
                args.append("--headless")
            code, out = _run_command(args)
            st.code(out, language="text")
            if code == 0:
                st.success("Enrichment finished.")
            else:
                st.error(f"Enrichment failed (exit {code}).")

    with st.expander("4) Analytics modules"):
        if st.button("Run who_reads_me.py", key="run_who"):
            code, out = _run_command([sys.executable, "src/who_reads_me.py"])
            st.code(out, language="text")
            st.success("Done.") if code == 0 else st.error(f"Failed (exit {code}).")
        if st.button("Run crowd_profile.py", key="run_crowd"):
            code, out = _run_command([sys.executable, "src/crowd_profile.py"])
            st.code(out, language="text")
            st.success("Done.") if code == 0 else st.error(f"Failed (exit {code}).")
        if st.button("Run tribe.py", key="run_tribe"):
            code, out = _run_command([sys.executable, "src/tribe.py"])
            st.code(out, language="text")
            st.success("Done.") if code == 0 else st.error(f"Failed (exit {code}).")
        if st.button("Run content_resonance.py", key="run_resonance"):
            code, out = _run_command([sys.executable, "src/content_resonance.py"])
            st.code(out, language="text")
            st.success("Done.") if code == 0 else st.error(f"Failed (exit {code}).")


def _preview_section() -> None:
    st.subheader("Preview Outputs")
    csv_files = sorted(OUTPUT.glob("*.csv"))
    md_files = sorted(OUTPUT.glob("*.md"))

    if csv_files:
        selected_csv = st.selectbox("CSV file", [str(p.relative_to(ROOT)) for p in csv_files], key="csv_pick")
        csv_path = ROOT / selected_csv
        limit = st.slider("Rows to display", min_value=10, max_value=500, value=100, step=10)
        rows: list[dict[str, str]] = []
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for i, row in enumerate(reader):
                if i >= limit:
                    break
                rows.append(row)
        st.dataframe(rows, use_container_width=True)
    else:
        st.info("No CSV outputs found in output/.")

    if md_files:
        selected_md = st.selectbox("Markdown report", [str(p.relative_to(ROOT)) for p in md_files], key="md_pick")
        md_text = (ROOT / selected_md).read_text(encoding="utf-8")
        st.markdown(md_text)
    else:
        st.info("No markdown reports found in output/.")


def _value_counts_df(df: pd.DataFrame, column: str, top_n: int = 10) -> pd.DataFrame:
    if column not in df.columns:
        return pd.DataFrame(columns=[column, "count"])
    counts = (
        df[column]
        .fillna("unknown")
        .astype(str)
        .replace("", "unknown")
        .value_counts()
        .head(top_n)
        .reset_index()
    )
    counts.columns = [column, "count"]
    return counts


def _analytics_who_reads_me() -> None:
    path = OUTPUT / "who_reads_me.csv"
    st.markdown("### who_reads_me")
    if not path.exists():
        st.info("Missing output/who_reads_me.csv. Run `who_reads_me.py` first.")
        return
    df = pd.read_csv(path, encoding="utf-8-sig")
    if df.empty:
        st.info("who_reads_me.csv is empty.")
        return

    populations = sorted(df["population"].dropna().unique().tolist())
    population = st.selectbox("Population", populations, key="who_population")
    d = df[df["population"] == population].copy()

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Rows", len(d))
    k2.metric("Unique profiles", d["profile_url"].astype(str).replace("", pd.NA).dropna().nunique())
    k3.metric("Unknown seniority", int((d["seniority"] == "unknown_profile").sum()))
    k4.metric("Unknown country", int((d["country"] == "unknown").sum()))

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Seniority**")
        st.bar_chart(_value_counts_df(d, "seniority", 12).set_index("seniority"))
    with c2:
        st.markdown("**Function**")
        st.bar_chart(_value_counts_df(d, "function", 12).set_index("function"))

    c3, c4 = st.columns(2)
    with c3:
        st.markdown("**Country**")
        st.bar_chart(_value_counts_df(d, "country", 12).set_index("country"))
    with c4:
        st.markdown("**Follower tier**")
        st.bar_chart(_value_counts_df(d, "follower_tier", 10).set_index("follower_tier"))


def _analytics_crowd_profile() -> None:
    path = OUTPUT / "crowd_profile.csv"
    st.markdown("### crowd_profile")
    if not path.exists():
        st.info("Missing output/crowd_profile.csv. Run `crowd_profile.py` first.")
        return
    df = pd.read_csv(path, encoding="utf-8-sig")
    if df.empty:
        st.info("crowd_profile.csv is empty.")
        return

    for col in ["engagement_depth", "reaction_events", "comment_events", "reacted_posts_count", "commented_posts_count"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    c1, c2, c3 = st.columns(3)
    c1.metric("People", len(df))
    c2.metric("Superfans", int((df["tier"] == "superfan").sum()))
    c3.metric("Outside network", int((df["in_network"].astype(str) != "1").sum()))

    left, right = st.columns(2)
    with left:
        st.markdown("**Tier distribution**")
        st.bar_chart(_value_counts_df(df, "tier", 8).set_index("tier"))
    with right:
        st.markdown("**Avg engagement depth by tier**")
        tier_depth = (
            df.groupby("tier", dropna=False)["engagement_depth"]
            .mean()
            .sort_values(ascending=False)
            .to_frame("avg_depth")
        )
        st.bar_chart(tier_depth)

    # ICP over-index: superfan vs passerby.
    sf = df[df["tier"] == "superfan"]
    pb = df[df["tier"] == "passerby"]
    sf_total = max(len(sf), 1)
    pb_total = max(len(pb), 1)

    def _over_index(dimension: str) -> pd.DataFrame:
        sf_counts = sf[dimension].fillna("unknown").value_counts() / sf_total
        pb_counts = pb[dimension].fillna("unknown").value_counts() / pb_total
        all_labels = set(sf_counts.index) | set(pb_counts.index)
        rows = []
        for label in all_labels:
            if label in ("unknown", "unknown_profile", "other"):
                continue
            sf_pct = sf_counts.get(label, 0.0)
            pb_pct = pb_counts.get(label, 0.0)
            ratio = sf_pct / pb_pct if pb_pct > 0 else (10.0 if sf_pct > 0 else 0.0)
            if ratio >= 1.3:
                rows.append({"label": label, "over_index": round(ratio, 1),
                             "superfan_pct": round(sf_pct * 100), "passerby_pct": round(pb_pct * 100)})
        return pd.DataFrame(rows).sort_values("over_index", ascending=True) if rows else pd.DataFrame()

    oi1, oi2 = st.columns(2)
    with oi1:
        st.markdown("**ICP Signal — Seniority (superfan vs passerby)**")
        oi_sen = _over_index("seniority")
        if not oi_sen.empty:
            st.bar_chart(oi_sen.set_index("label")["over_index"])
        else:
            st.info("Not enough data.")
    with oi2:
        st.markdown("**ICP Signal — Function (superfan vs passerby)**")
        oi_fn = _over_index("function")
        if not oi_fn.empty:
            st.bar_chart(oi_fn.set_index("label")["over_index"])
        else:
            st.info("Not enough data.")

    st.markdown("**Top 20 by engagement depth**")
    top = df.sort_values("engagement_depth", ascending=False).head(20)[
        ["full_name", "tier", "in_network", "engagement_depth", "reaction_events", "comment_events", "seniority", "function"]
    ]
    st.dataframe(top, use_container_width=True)


def _analytics_tribe() -> None:
    path = OUTPUT / "tribe.csv"
    st.markdown("### tribe")
    if not path.exists():
        st.info("Missing output/tribe.csv. Run `tribe.py` first.")
        return
    df = pd.read_csv(path, encoding="utf-8-sig")
    if df.empty:
        st.info("tribe.csv is empty.")
        return

    for col in ["engagement_depth", "reaction_events", "comment_events", "posts_engaged"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    c1, c2, c3 = st.columns(3)
    c1.metric("Tribe size", len(df))
    c2.metric("Superfans", int((df["tier"] == "superfan").sum()))
    c3.metric("Regulars", int((df["tier"] == "regular").sum()))

    l1, l2 = st.columns(2)
    with l1:
        st.markdown("**Tier split**")
        st.bar_chart(_value_counts_df(df, "tier", 8).set_index("tier"))
    with l2:
        st.markdown("**In/Out network**")
        net_df = df.assign(network=df["in_network"].astype(str).map(lambda x: "in_network" if x == "1" else "outside"))
        st.bar_chart(_value_counts_df(net_df, "network", 3).set_index("network"))

    st.markdown("**Favorite topics (top 12)**")
    topics: list[str] = []
    if "favorite_topics" in df.columns:
        for raw in df["favorite_topics"].fillna("").astype(str):
            for t in [x.strip() for x in raw.split(",") if x.strip()]:
                topics.append(t)
    topic_df = pd.DataFrame({"topic": topics}) if topics else pd.DataFrame({"topic": []})
    if not topic_df.empty:
        st.bar_chart(_value_counts_df(topic_df, "topic", 12).set_index("topic"))
    else:
        st.info("No favorite topics available yet.")

    st.markdown("**Top tribe members (by depth)**")
    top = df.sort_values("engagement_depth", ascending=False).head(20)[
        ["full_name", "tier", "engagement_depth", "posts_engaged", "reaction_events", "comment_events", "favorite_topics"]
    ]
    st.dataframe(top, use_container_width=True)


def _analytics_content_resonance() -> None:
    path = OUTPUT / "content_resonance.csv"
    st.markdown("### content_resonance")
    if not path.exists():
        st.info("Missing output/content_resonance.csv. Run `content_resonance.py` first.")
        return
    df = pd.read_csv(path, encoding="utf-8-sig")
    if df.empty:
        st.info("content_resonance.csv is empty.")
        return

    for col in ["impressions", "reactions", "comments", "total_reactors", "outside_reactors"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    for col in ["engagement_rate", "depth_ratio", "outside_pull"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    # KPIs
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Posts", len(df))
    k2.metric("Avg Engagement Rate", f"{df['engagement_rate'].mean() * 100:.1f}%")
    k3.metric("Avg Depth Ratio", f"{df['depth_ratio'].mean():.2f}")
    k4.metric("Avg Outside Pull", f"{df['outside_pull'].mean() * 100:.0f}%")

    # Topic performance
    topic_rows = []
    for _, row in df.iterrows():
        for t in str(row.get("topics", "")).split(","):
            t = t.strip()
            if t:
                topic_rows.append({
                    "topic": t,
                    "engagement_rate": row["engagement_rate"],
                    "depth_ratio": row["depth_ratio"],
                    "outside_pull": row["outside_pull"],
                })
    if topic_rows:
        tdf = pd.DataFrame(topic_rows)
        topic_agg = tdf.groupby("topic").agg(
            posts=("engagement_rate", "count"),
            avg_eng_rate=("engagement_rate", "mean"),
            avg_depth=("depth_ratio", "mean"),
            avg_outside=("outside_pull", "mean"),
        ).sort_values("avg_eng_rate", ascending=False)

        t1, t2 = st.columns(2)
        with t1:
            st.markdown("**Avg Engagement Rate by Topic**")
            chart_data = (topic_agg["avg_eng_rate"] * 100).round(1)
            chart_data.name = "eng_rate_%"
            st.bar_chart(chart_data)
        with t2:
            st.markdown("**Avg Outside Pull by Topic**")
            chart_data = (topic_agg["avg_outside"] * 100).round(0)
            chart_data.name = "outside_%"
            st.bar_chart(chart_data)

        st.markdown("**Topic Performance Table**")
        display_agg = topic_agg.copy()
        display_agg["avg_eng_rate"] = (display_agg["avg_eng_rate"] * 100).round(1).astype(str) + "%"
        display_agg["avg_depth"] = display_agg["avg_depth"].round(2)
        display_agg["avg_outside"] = (display_agg["avg_outside"] * 100).round(0).astype(int).astype(str) + "%"
        st.dataframe(display_agg, use_container_width=True)

    # Top posts by engagement rate
    st.markdown("**Top 10 Posts by Engagement Rate**")
    top_eng = df.sort_values("engagement_rate", ascending=False).head(10).copy()
    top_eng["eng_%"] = (top_eng["engagement_rate"] * 100).round(1)
    top_eng["outside_%"] = (top_eng["outside_pull"] * 100).round(0).astype(int)
    st.dataframe(
        top_eng[["content_preview", "primary_topic", "eng_%", "impressions", "reactions", "comments", "depth_ratio", "outside_%"]],
        use_container_width=True,
    )

    # Conversation starters
    st.markdown("**Top 5 Conversation Starters (by depth ratio)**")
    top_depth = df.sort_values("depth_ratio", ascending=False).head(5).copy()
    top_depth["eng_%"] = (top_depth["engagement_rate"] * 100).round(1)
    st.dataframe(
        top_depth[["content_preview", "primary_topic", "depth_ratio", "comments", "reactions", "eng_%"]],
        use_container_width=True,
    )


def _analytics_section() -> None:
    st.subheader("Analytics Visualizations")
    st.caption("Visual dashboards from crowd_profile, content_resonance, tribe, and who_reads_me outputs.")
    module = st.radio("Select module", ["crowd_profile", "content_resonance", "tribe", "who_reads_me"], horizontal=True)
    if module == "crowd_profile":
        _analytics_crowd_profile()
    elif module == "content_resonance":
        _analytics_content_resonance()
    elif module == "tribe":
        _analytics_tribe()
    else:
        _analytics_who_reads_me()


def main() -> None:
    st.set_page_config(page_title="LinkedIn Networker", page_icon=":bar_chart:", layout="wide")
    st.title("LinkedIn Networker")
    st.caption("Small UI for scraping, enrichment, and audience analytics.")

    tab_status, tab_run, tab_analytics, tab_preview = st.tabs(["Status", "Run", "Analytics", "Outputs"])
    with tab_status:
        _show_status()
    with tab_run:
        _run_section()
    with tab_analytics:
        _analytics_section()
    with tab_preview:
        _preview_section()

    st.divider()
    st.caption(f"Project root: {ROOT}")
    st.caption(f"Data dir: {DATA}")


if __name__ == "__main__":
    main()
