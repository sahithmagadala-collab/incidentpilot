import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

try:
    from hindsight_client import Hindsight
except ImportError:
    Hindsight = None

HINDSIGHT_BASE_URL = "https://api.hindsight.vectorize.io"

DEMO_PRESETS: Dict[str, Dict[str, str]] = {
    "Redis Pool Timeout (Payment)": {
        "service": "payment-service",
        "error_log": "RedisTimeoutError: Connection pool exhausted while acquiring client (timeout=500ms) during nightly settlement batch",
    },
    "JWT 502 After Deploy (Auth)": {
        "service": "auth-service",
        "error_log": "502 Bad Gateway: upstream JWT signature verification failed immediately after Terraform key rotation",
    },
    "OOMKilled Export Job (Billing)": {
        "service": "billing-worker",
        "error_log": "Container killed: OOMKilled (exit code 137) while generating enterprise monthly invoice PDF export",
    },
    "504 Gateway Timeout (New Incident)": {
        "service": "order-service",
        "error_log": "504 Gateway Timeout: upstream read timed out after 30s on POST /v2/orders/bulk-confirm",
    },
}


# ---------------------------------------------------------------------------
# Hindsight Memory Layer (Live SDK + Local Demo Fallback)
# ---------------------------------------------------------------------------
class HindsightMemoryStore:
    """
    Connects to Hindsight Cloud via `hindsight_client.Hindsight` when an API key
    is supplied, and falls back cleanly to local session-state memories if offline.
    """

    def __init__(
        self,
        api_key: str = "",
        bank_id: str = "incidentpilot-prod",
        base_url: str = HINDSIGHT_BASE_URL,
    ):
        self.api_key = api_key.strip()
        self.bank_id = bank_id.strip() or "incidentpilot-prod"
        self.base_url = base_url
        self._client = (
            Hindsight(base_url=self.base_url, api_key=self.api_key)
            if (self.api_key and Hindsight is not None)
            else None
        )
        if "memories" not in st.session_state:
            st.session_state.memories = self._seed_data()
        if "hindsight_status" not in st.session_state:
            st.session_state.hindsight_status = "Local Demo Store (add Hindsight API key for Cloud)"

    @staticmethod
    def _seed_data() -> List[Dict[str, Any]]:
        return [
            {
                "id": "INC-101",
                "timestamp": "2026-11-18T02:15:00Z",
                "service": "checkout-service",
                "error_signature": "RedisTimeoutError: Connection pool exhausted",
                "failed_attempts": ["Restarting Redis alone did not stop connection retries"],
                "root_cause": "Nightly analytics cron opened unpooled connections and saturated Redis connections.",
                "resolution": "Raised pool max_connections from 50 to 200 and moved cron jobs to a read replica.",
                "mttr_saved_min": 38,
            },
            {
                "id": "INC-102",
                "timestamp": "2026-11-24T14:40:00Z",
                "service": "auth-service",
                "error_signature": "502 Bad Gateway / JWT signature verification failed",
                "failed_attempts": ["Restarting auth pods without clearing gateway cache"],
                "root_cause": "Key rotation updated signing keys while the edge gateway cached stale JWKS.",
                "resolution": "Flushed gateway JWKS cache and configured an overlap window for key rotations.",
                "mttr_saved_min": 29,
            },
            {
                "id": "INC-103",
                "timestamp": "2026-12-02T09:10:00Z",
                "service": "billing-worker",
                "error_signature": "OOMKilled (exit code 137) during invoice export",
                "failed_attempts": ["Bumping pod RAM from 512Mi to 1Gi (delayed crash by 20 mins)"],
                "root_cause": "Export job loaded 50,000+ rows into memory before rendering PDF/CSV.",
                "resolution": "Streamed export rows in batches of 500 with cursor pagination.",
                "mttr_saved_min": 34,
            },
        ]

    @staticmethod
    def _extract_items(raw: Any) -> List[Any]:
        if raw is None:
            return []
        if isinstance(raw, list):
            return raw
        for attr in ("results", "memories", "items", "data"):
            val = getattr(raw, attr, None)
            if isinstance(val, list):
                return val
        if isinstance(raw, dict):
            for key in ("results", "memories", "items", "data"):
                if isinstance(raw.get(key), list):
                    return raw[key]
        return []

    def _local_recall(self, query: str, service: str = "", top_k: int = 3) -> List[Dict[str, Any]]:
        tokens = set(
            f"{service} {query}".lower().replace(":", " ").replace(",", " ").replace("/", " ").split()
        )
        scored: List[tuple[int, Dict[str, Any]]] = []

        for mem in st.session_state.memories:
            text = " ".join([
                mem.get("service", ""),
                mem.get("error_signature", ""),
                mem.get("root_cause", ""),
                mem.get("resolution", ""),
                " ".join(mem.get("failed_attempts", [])),
            ]).lower()
            score = sum(1 for tok in tokens if len(tok) > 2 and tok in text)
            if service and mem.get("service", "").lower() == service.strip().lower():
                score += 3
            if score > 0:
                scored.append((score, mem))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item[1] for item in scored[:top_k]]

    def recall(self, query: str, service: str = "", top_k: int = 3) -> List[Dict[str, Any]]:
        local_matches = self._local_recall(query=query, service=service, top_k=top_k)

        if self._client is None:
            st.session_state.hindsight_status = "Local Demo Store (no Hindsight API key set)"
            return local_matches

        try:
            raw = self._client.recall(
                bank_id=self.bank_id,
                query=f"{service} {query}".strip(),
                limit=top_k,
            )
            items = self._extract_items(raw)
            cloud_memories: List[Dict[str, Any]] = []
            for idx, item in enumerate(items[:top_k], start=1):
                if isinstance(item, dict):
                    content = item.get("text") or item.get("content") or str(item)
                    mem_id = item.get("id") or f"HS-{idx}"
                else:
                    content = getattr(item, "text", None) or getattr(item, "content", None) or str(item)
                    mem_id = getattr(item, "id", None) or f"HS-{idx}"
                cloud_memories.append({
                    "id": str(mem_id),
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "service": service.strip() or "hindsight-cloud",
                    "error_signature": content[:140],
                    "failed_attempts": [],
                    "root_cause": content,
                    "resolution": content,
                    "mttr_saved_min": 25,
                })

            st.session_state.hindsight_status = f"Connected to Hindsight Cloud (`{self.bank_id}`)"
            return cloud_memories if cloud_memories else local_matches
        except Exception as exc:
            st.session_state.hindsight_status = f"Cloud fallback ({exc})"
            return local_matches

    def retain(
        self,
        service: str,
        error_signature: str,
        root_cause: str,
        resolution: str,
        failed_attempts: Optional[List[str]] = None,
        mttr_saved_min: int = 25,
    ) -> Dict[str, Any]:
        clean_failed = [a.strip() for a in (failed_attempts or []) if a.strip()]
        record = {
            "id": f"INC-{str(uuid.uuid4())[:5].upper()}",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "service": service.strip(),
            "error_signature": error_signature.strip(),
            "failed_attempts": clean_failed,
            "root_cause": root_cause.strip(),
            "resolution": resolution.strip(),
            "mttr_saved_min": int(mttr_saved_min),
        }
        st.session_state.memories.insert(0, record)

        if self._client is not None:
            summary = (
                f"[{record['id']}] Service: {record['service']} | "
                f"Error: {record['error_signature']} | "
                f"Avoid / Failed Attempts: {', '.join(clean_failed) or 'None'} | "
                f"Root Cause: {record['root_cause']} | "
                f"Verified Fix: {record['resolution']}"
            )
            try:
                self._client.retain(
                    bank_id=self.bank_id,
                    content=summary,
                    context="sre-incident-postmortem",
                    timestamp=record["timestamp"],
                )
                st.session_state.hindsight_status = f"Retained to Hindsight Cloud (`{self.bank_id}`)"
            except Exception as exc:
                st.session_state.hindsight_status = f"Saved locally; Cloud retain warning: {exc}"

        return record

    def reflect(self, query: str) -> str:
        """Synthesize higher-level reliability patterns across stored incidents."""
        if self._client is not None:
            try:
                res = self._client.reflect(bank_id=self.bank_id, query=query)
                text = getattr(res, "text", None) or (res.get("text") if isinstance(res, dict) else str(res))
                if text:
                    return text
            except Exception:
                pass

        # Clean local synthesis fallback
        services = sorted({m["service"] for m in st.session_state.memories})
        dead_ends = [d for m in st.session_state.memories for d in m.get("failed_attempts", [])]
        return (
            f"**Recurring Pattern Summary ({len(st.session_state.memories)} incidents across "
            f"`{', '.join(services)}`):**\n\n"
            "- **Shared Root Themes:** Resource saturation (Redis connection pools, unpaginated exports) "
            "and configuration drift after automated deploys.\n"
            f"- **Known Dead Ends to Avoid ({len(dead_ends)}):** "
            + ("; ".join(dead_ends) if dead_ends else "None recorded yet.")
        )


# ---------------------------------------------------------------------------
# Gemini API Helper
# ---------------------------------------------------------------------------
def run_triage(
    api_key: str,
    model_id: str,
    service: str,
    error_log: str,
    memories: List[Dict[str, Any]],
    with_memory: bool,
) -> str:
    if not api_key:
        return (
            "⚠️ **GEMINI_API_KEY not set.** Add it in the sidebar or `.env` file to run live Gemini triage.\n\n"
            + (
                f"**Preview (Memory ON):** Recalled `{', '.join(m['id'] for m in memories)}`."
                if with_memory and memories
                else "**Preview (Memory OFF):** Cold-start triage."
            )
        )

    if with_memory and memories:
        memory_block = "\n".join(
            [
                f"- [{m['id']}] Service: {m['service']} | Error: {m['error_signature']} | "
                f"Avoid: {', '.join(m['failed_attempts']) or 'None'} | "
                f"Root Cause: {m['root_cause']} | Fix: {m['resolution']}"
                for m in memories
            ]
        )
        system_instruction = (
            "You are IncidentPilot, a senior SRE incident response assistant using Hindsight memory. "
            "Use the recalled past incidents to give targeted root-cause analysis, explicitly warn against "
            "approaches that failed before, and provide actionable fixes.\n\n"
            f"PAST INCIDENT MEMORIES:\n{memory_block}"
        )
    else:
        system_instruction = (
            "You are IncidentPilot, an SRE incident response assistant running in stateless cold-start mode "
            "without historical incident memory. Provide a concise, structured initial triage."
        )

    prompt = (
        f"Service: {service}\n"
        f"Error Log:\n{error_log}\n\n"
        "Provide:\n"
        "1. Likely Root Cause\n"
        "2. Immediate Diagnostic Command / Check\n"
        "3. Recommended Resolution (cite past incident IDs if memory was used)\n"
        "4. Dead Ends to Avoid (if known from memory)"
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.25,
                max_output_tokens=900,
            ),
        )
        return response.text or "No response text returned."
    except Exception as exc:
        return f"⚠️ **Gemini API error:** `{exc}`"


# ---------------------------------------------------------------------------
# Streamlit UI
# ---------------------------------------------------------------------------
st.set_page_config(page_title="IncidentPilot — Hindsight SRE Agent", page_icon="🚨", layout="wide")

if "current_alert" not in st.session_state:
    st.session_state.current_alert = DEMO_PRESETS["Redis Pool Timeout (Payment)"].copy()
if "last_recalled" not in st.session_state:
    st.session_state.last_recalled = []
if "last_output" not in st.session_state:
    st.session_state.last_output = ""
if "compare_outputs" not in st.session_state:
    st.session_state.compare_outputs = None
if "reflect_summary" not in st.session_state:
    st.session_state.reflect_summary = ""

with st.sidebar:
    st.header("Configuration")
    gemini_key = st.text_input("Gemini API Key", value=os.getenv("GEMINI_API_KEY", ""), type="password")
    hindsight_key = st.text_input("Hindsight API Key (`hsk_...`)", value=os.getenv("HINDSIGHT_API_KEY", ""), type="password")
    bank_id = st.text_input("Hindsight Bank ID", value=os.getenv("HINDSIGHT_BANK_ID", "incidentpilot-prod"))
    model_id = st.selectbox("Gemini Model", ["gemini-2.5-flash", "gemini-2.5-pro"], index=0)

    store = HindsightMemoryStore(api_key=hindsight_key, bank_id=bank_id)
    if "Connected" in st.session_state.hindsight_status or "Retained" in st.session_state.hindsight_status:
        st.success(st.session_state.hindsight_status)
    else:
        st.info(st.session_state.hindsight_status)

    st.divider()
    st.subheader("Quick Demo Presets")
    preset_choice = st.selectbox("Load realistic alert", list(DEMO_PRESETS.keys()))
    if st.button("Load Preset", use_container_width=True):
        st.session_state.current_alert = DEMO_PRESETS[preset_choice].copy()
        st.rerun()

    st.divider()
    st.subheader("Recalled Hindsight Memories")
    if not st.session_state.last_recalled:
        st.caption("Run a triage to view matched memories.")
    else:
        for m in st.session_state.last_recalled:
            with st.container(border=True):
                st.markdown(f"**`{m['id']}` · `{m['service']}`**")
                st.caption(m["error_signature"])
                st.markdown(f"**Fix:** {m['resolution']}")

# ---------------------------------------------------------------------------
# Header + Executive KPIs
# ---------------------------------------------------------------------------
st.title("🚨 IncidentPilot")
st.caption("Enterprise SRE Incident Agent that learns from every outage — powered by **Hindsight Memory** + **Gemini API**")

total_memories = len(st.session_state.memories)
total_mttr_saved = sum(int(m.get("mttr_saved_min", 0)) for m in st.session_state.memories)
total_dead_ends = sum(len(m.get("failed_attempts", [])) for m in st.session_state.memories)

k1, k2, k3 = st.columns(3)
k1.metric("Stored Postmortem Memories", f"{total_memories}")
k2.metric("Cumulative MTTR Saved", f"{total_mttr_saved} mins")
k3.metric("Known Dead Ends Avoided", f"{total_dead_ends}")

tab1, tab2, tab3 = st.tabs(["Triage & Resolve", "Before vs. After (Judge Mode)", "Memory Bank & Insights"])

with tab1:
    left, right = st.columns([1.3, 1.0], gap="large")

    with left:
        st.subheader("1. Incident Triage")
        svc = st.text_input("Service Name", value=st.session_state.current_alert["service"])
        err = st.text_area("Error Log", value=st.session_state.current_alert["error_log"], height=120)
        use_mem = st.checkbox("Use Hindsight Memory Recall", value=True)

        if st.button("🔍 Run Diagnosis", type="primary", use_container_width=True):
            st.session_state.current_alert = {"service": svc, "error_log": err}
            recalled = store.recall(query=err, service=svc, top_k=3) if use_mem else []
            st.session_state.last_recalled = recalled
            st.session_state.last_output = run_triage(
                api_key=gemini_key,
                model_id=model_id,
                service=svc,
                error_log=err,
                memories=recalled,
                with_memory=use_mem,
            )

        if st.session_state.last_output:
            with st.container(border=True):
                st.markdown(st.session_state.last_output)

            report_md = (
                f"# IncidentPilot Postmortem Draft — {svc}\n\n"
                f"**Error Log:** `{err}`\n\n"
                f"**Memory Used:** {'Yes' if use_mem else 'No (Cold Start)'}\n\n"
                f"---\n\n{st.session_state.last_output}\n"
            )
            st.download_button(
                label="Download Postmortem Report (.md)",
                data=report_md,
                file_name=f"postmortem-{svc or 'incident'}.md",
                mime="text/markdown",
            )

    with right:
        st.subheader("2. Mark Resolved & Teach Hindsight")
        with st.form("resolve_form", clear_on_submit=True):
            f_svc = st.text_input("Service", value=svc)
            f_sig = st.text_input("Error Signature", value=err[:100])
            f_failed = st.text_input("Failed Attempts (comma-separated)")
            f_cause = st.text_area("Root Cause", height=75)
            f_fix = st.text_area("Verified Resolution", height=75)
            f_saved = st.number_input("Estimated MTTR Saved (mins)", min_value=1, max_value=480, value=25)

            if st.form_submit_button("✅ Mark Resolved & Retain", use_container_width=True):
                if f_cause.strip() and f_fix.strip():
                    saved_rec = store.retain(
                        service=f_svc,
                        error_signature=f_sig,
                        root_cause=f_cause,
                        resolution=f_fix,
                        failed_attempts=[x.strip() for x in f_failed.split(",") if x.strip()],
                        mttr_saved_min=int(f_saved),
                    )
                    st.session_state.last_recalled = store.recall(query=f_sig, service=f_svc, top_k=3)
                    st.success(f"Saved `{saved_rec['id']}` to Hindsight memory.")
                else:
                    st.error("Enter both Root Cause and Verified Resolution.")

with tab2:
    st.subheader("Side-by-Side Learning Curve Proof")
    st.caption("One click compares a stateless cold-start response against Hindsight-powered recall on the exact same alert.")
    if st.button("⚡ Run Side-by-Side Comparison", type="primary"):
        recalled = store.recall(query=err, service=svc, top_k=3)
        st.session_state.last_recalled = recalled
        no_mem_res = run_triage(gemini_key, model_id, svc, err, [], with_memory=False)
        with_mem_res = run_triage(gemini_key, model_id, svc, err, recalled, with_memory=True)
        st.session_state.compare_outputs = (no_mem_res, with_mem_res, recalled)

    if st.session_state.compare_outputs:
        no_mem_res, with_mem_res, recalled = st.session_state.compare_outputs
        avg_saved = int(sum(m.get("mttr_saved_min", 20) for m in recalled) / len(recalled)) if recalled else 0
        if avg_saved:
            st.metric("Estimated MTTR Reduction from Recalled Incidents", f"-{avg_saved} mins")

        c1, c2 = st.columns(2, gap="large")
        with c1:
            st.markdown("### Without Hindsight (Cold Start)")
            with st.container(border=True):
                st.markdown(no_mem_res)
        with c2:
            st.markdown("### With Hindsight Memory")
            with st.container(border=True):
                st.markdown(with_mem_res)

with tab3:
    st.subheader("Hindsight Reflect: Cross-Incident Patterns")
    if st.button("Synthesize Reliability Patterns"):
        st.session_state.reflect_summary = store.reflect(
            "What recurring root causes and failed troubleshooting steps appear across our services?"
        )
    if st.session_state.reflect_summary:
        with st.container(border=True):
            st.markdown(st.session_state.reflect_summary)

    st.divider()
    st.subheader("Stored Postmortem Memories")
    for m in st.session_state.memories:
        with st.container(border=True):
            st.markdown(f"**`{m['id']}`** — `{m['service']}` — *{m['error_signature']}*")
            st.markdown(f"- **Root Cause:** {m['root_cause']}")
            st.markdown(f"- **Resolution:** {m['resolution']}")
            if m.get("failed_attempts"):
                st.markdown(f"- **Avoided Dead Ends:** {', '.join(m['failed_attempts'])}")