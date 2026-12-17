# 🚨 IncidentPilot

**An AI-powered SRE incident response agent that learns from every outage — built with [Hindsight Memory](https://api.hindsight.vectorize.io) and the [Gemini API](https://ai.google.dev/).**

> **HackwithHyderabad 4.0** — *AI Agents That Learn Using Hindsight* Track

**🌐 Live Demo:** [https://incidentpilot-u7et22hsfuk3i7heww2tm5.streamlit.app/](https://incidentpilot-u7et22hsfuk3i7heww2tm5.streamlit.app/)  
**💻 GitHub Repo:** [https://github.com/sahithmagadala-collab/incidentpilot](https://github.com/sahithmagadala-collab/incidentpilot)
---

## 🎯 The Problem

Engineering teams lose hours fighting the **same outages twice**. Standard AI copilots are stateless: every time an alert fires, they return generic textbook troubleshooting steps, forget which fixes already failed, and miss recurring patterns across microservices.

## 💡 The Solution

**IncidentPilot** closes the learning loop by pairing **Gemini 2.5 Flash** with persistent **Hindsight** agent memory:

- **Avoids past dead ends:** Explicitly warns engineers away from troubleshooting steps that already failed in previous incidents.
- **Cites real history:** Recalls matching root causes and verified fixes across services (e.g., applying a `checkout-service` Redis pool fix to `payment-service`).
- **Gets smarter after every outage:** Clicking **Mark Resolved & Retain** saves postmortems directly into Hindsight Cloud—improving the very next triage in real time.
- **Tracks measurable impact:** Live executive KPIs display stored memories, cumulative **MTTR saved**, and **dead ends avoided**, with one-click exportable Markdown postmortems.

---

## 🧠 Architecture & Hindsight Memory Loop

```text
Incoming Alert Log
       │
       ▼
Hindsight recall() ──► Fetches matching past incidents & failed attempts
       │
       ▼
Gemini 2.5 Flash ────► Generates targeted root-cause triage & avoids dead ends
       │
       ▼
Engineer Resolves ───► Hindsight retain() saves verified fix + failed attempts
       │
       ▼
Hindsight reflect() ─► Synthesizes cross-service reliability patterns
