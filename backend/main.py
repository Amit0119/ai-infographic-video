import os
import re
import sys
import json
import glob
import math
import time
import uuid
import shutil
import asyncio
import threading
import subprocess
from datetime import datetime
from contextlib import asynccontextmanager
from typing import Any, Optional, Union, Literal, Annotated, Type

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError, Field, ConfigDict
import pandas as pd
import requests
import httpx
from dotenv import load_dotenv

import PyPDF2
import faiss
import numpy as np
import io
import docx

# LangChain Imports for Multi-Agent Workflow
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import PromptTemplate, ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser

# ── Environment Setup ─────────────────────────────────────────

load_dotenv()
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
REMOTION_COMPOSITION_ID = os.getenv("REMOTION_COMPOSITION_ID", "AI-Infographic")

from google import genai
from google.genai import types as genai_types

GEMINI_CLIENT: Optional[genai.Client] = None
if GEMINI_API_KEY:
    GEMINI_CLIENT = genai.Client(api_key=GEMINI_API_KEY)

PREFERRED_MODELS = [
    "gemini-3.8-flash",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]
GEMINI_MODEL: str = "gemini-3.8-flash"

# ── Track A (Explainer Pipeline) Gemini Hook ──────────────────
try:
    from explainer_pipeline import generate_explainer_json
except ImportError:
    from backend.explainer_pipeline import generate_explainer_json


def _call_gemini_json(prompt: str) -> str:
    """Sync Gemini JSON caller passed as llm_fn into Track A explainer_pipeline."""
    if not GEMINI_CLIENT:
        raise RuntimeError("GEMINI_API_KEY missing in backend/.env")

    models_to_try = list(dict.fromkeys([GEMINI_MODEL] + PREFERRED_MODELS))
    last_err = None
    for model_name in models_to_try:
        try:
            resp = GEMINI_CLIENT.models.generate_content(
                model=model_name,
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            if resp and resp.text:
                return resp.text.strip()
        except Exception as e:
            last_err = e
            print(f"[WARNING] Gemini JSON call failed on {model_name}: {e}")
    raise RuntimeError(f"All Gemini models failed: {last_err}")

# ── FAISS Vector Store Setup ──────────────────────────────────
EMBEDDING_DIM = 768
faiss_index = faiss.IndexFlatL2(EMBEDDING_DIM)
document_chunks = []

def _get_embedding(text: str) -> np.ndarray:
    if not GEMINI_CLIENT:
        return np.zeros(EMBEDDING_DIM, dtype=np.float32)
    response = GEMINI_CLIENT.models.embed_content(
        model="text-embedding-004",
        contents=text,
    )
    return np.array(response.embeddings[0].values, dtype=np.float32)

@asynccontextmanager
async def lifespan(app: FastAPI):
    global GEMINI_MODEL
    if GEMINI_CLIENT:
        try:
            available_models = []
            for m in GEMINI_CLIENT.models.list():
                if hasattr(m, 'name') and m.name:
                    cleaned_name = m.name.split('models/')[-1]
                    available_models.append(cleaned_name)
            
            for pref in PREFERRED_MODELS:
                if pref in available_models:
                    GEMINI_MODEL = pref
                    break
            print(f"[SUCCESS] Gemini model cached at startup: {GEMINI_MODEL}")
        except Exception as e:
            print(f"[ERROR] Could not cache Gemini model: {e}")
    yield

app = FastAPI(lifespan=lifespan)

# ── CORS ──────────────────────────────────────────────────────

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

# ── Pydantic Schema Validation (With 3-Zone & Blueprint Support) ──

class SceneStyleModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    theme: Optional[str] = "clean_light"
    backgroundColor: str = "#0b1120"
    surfaceColor: Optional[str] = "#ffffff"
    primaryColor: str = "#38bdf8"
    secondaryColor: str = "#818cf8"
    accentColor: str = "#34d399"
    textColor: str = "#ffffff"
    subtextColor: str = "#94a3b8"
    fontFamily: str = "Inter"
    currencySymbol: Optional[str] = "$"
    companyWatermark: Optional[str] = "DeptCast"

class VideoMetaModel(BaseModel):
    title: str = "Enterprise Video"
    duration: Optional[float] = 60
    audience: Optional[str] = "Executive Board & Department Heads"
    fps: int = 30
    width: int = 1920
    height: int = 1080

class ChartDataModel(BaseModel):
    label: str = ""
    value: Union[float, str, None] = None

class ComparisonItemModel(BaseModel):
    name: str = ""
    actual: Union[float, str, None] = None
    target: Union[float, str, None] = None

class BaseSceneModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: Union[int, str] = 1
    durationInSeconds: float = 15.0
    type: str
    narration: str = Field(...)
    captions: Optional[list[dict[str, Any]]] = None
    brollUrl: Optional[str] = None
    percentage: Optional[float] = None
    budgetAmount: Optional[float] = None
    actualAmount: Optional[float] = None
    categoryName: Optional[str] = None
    highlightText: Optional[str] = None

class TitleSceneModel(BaseSceneModel):
    type: Literal["title"]
    title: str = ""
    subtitle: Optional[str] = ""

class KPISceneModel(BaseSceneModel):
    type: Literal["kpi"]
    metric: str = ""
    value: Union[float, str, None] = None
    unit: str = ""
    prefix: Optional[str] = ""
    growth: Union[float, str, None] = None
    growthLabel: Optional[str] = ""

class ChartSceneModel(BaseSceneModel):
    type: Literal["bar_chart", "pie_chart", "timeline", "line_chart"]
    title: str = ""
    chart_data: list[ChartDataModel] = []
    color: Optional[str] = None
    targetItems: Optional[list[ChartDataModel]] = None

class HighlightSceneModel(BaseSceneModel):
    type: Literal["highlight"]
    metric: str = ""
    value: Union[float, str, None] = None
    unit: str = ""
    prefix: Optional[str] = ""
    badge: str = ""
    achievement: Union[float, str, None] = None
    variance: Union[float, str, None] = None
    sentiment: Literal["positive", "negative"] = "positive"

class ComparisonSceneModel(BaseSceneModel):
    type: Literal["comparison"]
    title: str = ""
    items: list[ComparisonItemModel] = []

class ListSceneModel(BaseSceneModel):
    type: Literal["bullet_points", "numbered_steps"]
    heading: str = ""
    content_points: list[str] = []

class PremiumChartSceneModel(BaseSceneModel):
    type: Literal["heat_map", "dashboard_ui", "GlowingDonutChart", "VarianceBarChart", "GlassmorphismBadge"]
    layout_mode: Optional[Literal["chart_dashboard", "playbook_cards", "hybrid"]] = None
    title: str = ""
    section_header: Optional[str] = None
    heading: str = ""
    chart_data: list[ChartDataModel] = []
    top_kpi_controls: Optional[list[dict[str, Any]]] = None
    main_chart: Optional[dict[str, Any]] = None
    side_insight_panel: Optional[dict[str, Any]] = None
    blueprint_meta: Optional[dict[str, Any]] = None
    blueprint_steps: Optional[list[dict[str, Any]]] = None

class HierarchySceneModel(BaseSceneModel):
    type: Literal["hierarchy_pyramid"]
    heading: str = ""
    content_points: list[str] = []

class SplitScreenSceneModel(BaseSceneModel):
    type: Literal["split_screen"]
    title: str = ""
    left_content: str = ""
    right_content: str = ""

# ── Animated Explainer v3 Scene Models (Track B) ─────────────

class HeroHookSceneModel(BaseSceneModel):
    type: Literal["hero_hook"]
    badge: Optional[str] = "POLICY UPDATE"
    headline: str = ""
    tagline: Optional[str] = ""
    icon: Optional[str] = "calendar-check"

class SplitCompareSceneModel(BaseSceneModel):
    type: Literal["split_compare"]
    headline: str = ""
    left: dict[str, Any] = {}
    right: dict[str, Any] = {}

class StepFlowSceneModel(BaseSceneModel):
    type: Literal["step_flow"]
    headline: str = ""
    steps: list[dict[str, Any]] = []

class ChecklistOutroSceneModel(BaseSceneModel):
    type: Literal["checklist_outro"]
    headline: str = ""
    items: list[str] = []
    cta_text: Optional[str] = ""
    icon: Optional[str] = "shield-check"

EXPLAINER_SCENE_TYPES = ("hero_hook", "split_compare", "step_flow", "checklist_outro")

SceneModel = Union[
    HeroHookSceneModel,
    SplitCompareSceneModel,
    StepFlowSceneModel,
    ChecklistOutroSceneModel,
    TitleSceneModel,
    KPISceneModel,
    ChartSceneModel,
    HighlightSceneModel,
    ComparisonSceneModel,
    ListSceneModel,
    PremiumChartSceneModel,
    HierarchySceneModel,
    SplitScreenSceneModel,
]

class StoryboardModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    video: VideoMetaModel
    style: SceneStyleModel
    scenes: list[Annotated[SceneModel, Field(discriminator="type")]]

# ── Default Style ─────────────────────────────────────────────

DEFAULT_STYLE = {
    "backgroundColor": "#0b1120",
    "primaryColor": "#38bdf8",
    "secondaryColor": "#818cf8",
    "accentColor": "#34d399",
    "textColor": "#ffffff",
    "subtextColor": "#94a3b8",
    "fontFamily": "Inter",
    "currencySymbol": "$",
    "companyWatermark": "DeptCast Enterprise Blueprint",
}

# ── DeptCast Template -> Predetermined Blueprint Registry ─────
# Hardcoded deterministic blueprints aligned with DeptCast Replit App structure

PREDETERMINED_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "annual_budget": {
        "template_category": "Finance & Accounts",
        "blueprint_id": "FIN_ANNUAL_BUDGET_PLAYBOOK_V1",
        "match_keywords": [
            "annual budget",
            "how to create an annual budget",
            "budget planning framework",
            "budget playbook",
            "enterprise annual budget",
        ],
        "video": {
            "title": "How to Create an Annual Budget: Enterprise Blueprint",
            "duration": 60,
            "audience": "Department Heads, FP&A Teams & Executive Leadership",
            "fps": 30,
            "width": 1920,
            "height": 1080,
        },
        "style": DEFAULT_STYLE.copy(),
        "scenes": [
            {
                "id": 1,
                "type": "dashboard_ui",
                "durationInSeconds": 15.0,
                "title": "Blueprint Phase 1: Historical Baseline & Strategic Alignment",
                "section_header": "TEMPLATE: FINANCE & ACCOUNTS  |  BLUEPRINT STEP 01 / 04",
                "narration": (
                    "Creating an enterprise annual budget begins with Phase One: establishing your historical baseline and strategic alignment. "
                    "Review the past twelve months of actual spend, lock in realistic revenue growth targets, and align every department head on macro inflation assumptions before issuing budget templates."
                ),
                "blueprint_meta": {
                    "template_name": "Finance & Accounts Playbook",
                    "blueprint_code": "BP-FIN-01",
                    "phase_badge": "PHASE 1: BASELINE & TARGETING",
                    "owner_role": "CFO & FP&A Lead",
                    "sla_timeline": "Weeks 1 - 2 (Q4 Kickoff)",
                    "required_inputs": [
                        "Trailing 12-Month Actuals Ledger",
                        "Executive Revenue & EBITDA Target Mandate",
                        "Macro Inflation & FX Rate Assumptions",
                    ],
                },
                "blueprint_steps": [
                    {
                        "step_no": "01",
                        "title": "Audit Trailing 12M Actuals",
                        "detail": "Cleanse one-time anomalies and identify baseline recurring run-rate across all cost centers.",
                        "tag": "MANDATORY INPUT",
                        "status": "favorable",
                    },
                    {
                        "step_no": "02",
                        "title": "Lock Revenue & Margin Guardrails",
                        "detail": "Define top-down growth targets (+15% YoY) and minimum operating margin thresholds.",
                        "tag": "EXECUTIVE GATE",
                        "status": "favorable",
                    },
                    {
                        "step_no": "03",
                        "title": "Publish Standardized Assumptions",
                        "detail": "Circulate fixed inflation (4.5%), merit increment caps, and headcount bands to department heads.",
                        "tag": "TEMPLATE LOCKED",
                        "status": "favorable",
                    },
                ],
                "top_kpi_controls": [
                    {
                        "label": "Baseline Audit Window",
                        "value": 12,
                        "prefix": "",
                        "unit": " Months",
                        "variance_pct": 100.0,
                        "status_badge": "HISTORICAL BASELINE",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Target Revenue Growth",
                        "value": 15.0,
                        "prefix": "+",
                        "unit": "%",
                        "variance_pct": 15.0,
                        "status_badge": "TOP-DOWN MANDATE",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Inflation Assumption Cap",
                        "value": 4.5,
                        "prefix": "",
                        "unit": "%",
                        "variance_pct": -1.2,
                        "status_badge": "MACRO GUARDRAIL",
                        "traffic_light": "green",
                    },
                ],
                "main_chart": {
                    "component": "Multi_Line_Trend_Chart",
                    "title": "Phase 1 Trajectory: Prior Actuals vs Target Budget Baseline ($K)",
                    "x_axis": ["Q1 Prior", "Q2 Prior", "Q3 Prior", "Q4 Est", "Q1 Plan", "Q2 Plan", "Q3 Plan", "Q4 Plan"],
                    "series": [
                        {
                            "name": "Planned Revenue Trajectory ($K)",
                            "color": "#34d399",
                            "data": [420, 445, 470, 500, 535, 575, 615, 660],
                            "values": [420, 445, 470, 500, 535, 575, 615, 660],
                        },
                        {
                            "name": "Controlled Expense Envelope ($K)",
                            "color": "#38bdf8",
                            "data": [360, 375, 390, 405, 420, 440, 455, 475],
                            "values": [360, 375, 390, 405, 420, 440, 455, 475],
                        },
                    ],
                    "peak_callout": {
                        "month": "Q4 Plan",
                        "value": 660,
                        "label": "Target Margin Expansion",
                    },
                },
                "side_insight_panel": {
                    "headline": "Phase 1 Blueprint Checklist",
                    "bullets": [
                        "Strip out non-recurring expenses from last year's baseline before forecasting.",
                        "Align sales capacity with marketing pipeline assumptions prior to departmental submissions.",
                        "Enforce a single standardized input sheet across all cost-center owners.",
                    ],
                    "recommendation_badge": "GATE 1: BASELINE SIGN-OFF",
                },
            },
            {
                "id": 2,
                "type": "dashboard_ui",
                "durationInSeconds": 15.0,
                "title": "Blueprint Phase 2: Cost Categorization & Zero-Based Allocation",
                "section_header": "TEMPLATE: FINANCE & ACCOUNTS  |  BLUEPRINT STEP 02 / 04",
                "narration": (
                    "In Phase Two, structure the budget using strict cost categorization and zero-based allocation rules. "
                    "Separate fixed commitments from variable growth drivers, dedicating fifty percent to core operations, thirty percent to strategic growth and R and D, and twenty percent to contingency reserves and administration."
                ),
                "blueprint_meta": {
                    "template_name": "Finance & Accounts Playbook",
                    "blueprint_code": "BP-FIN-02",
                    "phase_badge": "PHASE 2: COST ARCHITECTURE",
                    "owner_role": "Department Heads & Cost Owners",
                    "sla_timeline": "Weeks 3 - 4 (Bottom-Up Build)",
                    "required_inputs": [
                        "Fixed vs Variable Cost Schedule",
                        "Approved Headcount & Hiring Roadmap",
                        "Zero-Based Vendor & SaaS Justification",
                    ],
                },
                "blueprint_steps": [
                    {
                        "step_no": "01",
                        "title": "Separate Fixed vs Variable OPEX",
                        "detail": "Lock contractual rent, payroll, and core licenses separately from volume-driven marketing and cloud spend.",
                        "tag": "50% CORE OPS",
                        "status": "favorable",
                    },
                    {
                        "step_no": "02",
                        "title": "Fund High-ROI Growth & CAPEX",
                        "detail": "Require business-case ROI payback models for all R&D, automation, and new market expansion requests.",
                        "tag": "30% GROWTH POOL",
                        "status": "favorable",
                    },
                    {
                        "step_no": "03",
                        "title": "Ring-Fence Risk & Buffer Reserve",
                        "detail": "Hold a dedicated 10% unallocated contingency reserve under CFO control to absorb mid-year shocks.",
                        "tag": "20% ADMIN & BUFFER",
                        "status": "favorable",
                    },
                ],
                "top_kpi_controls": [
                    {
                        "label": "Core Fixed Operations",
                        "value": 50.0,
                        "prefix": "",
                        "unit": "%",
                        "variance_pct": 0.0,
                        "status_badge": "BASELINE OPEX",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Strategic Growth & R&D",
                        "value": 30.0,
                        "prefix": "",
                        "unit": "%",
                        "variance_pct": 5.0,
                        "status_badge": "ROI GATED",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Contingency & G&A Buffer",
                        "value": 20.0,
                        "prefix": "",
                        "unit": "%",
                        "variance_pct": -2.5,
                        "status_badge": "RISK RESERVE",
                        "traffic_light": "green",
                    },
                ],
                "main_chart": {
                    "component": "Donut_Chart",
                    "title": "Predetermined Enterprise Allocation Blueprint (50 / 30 / 20 Rule)",
                    "center_label": "100% Allocation",
                    "segments": [
                        {
                            "name": "Core Operations & Payroll",
                            "label": "Core Operations & Payroll",
                            "value": 50,
                            "percentage": 50.0,
                            "share_pct": 50.0,
                            "color": "#38bdf8",
                        },
                        {
                            "name": "Strategic Growth & R&D",
                            "label": "Strategic Growth & R&D",
                            "value": 20,
                            "percentage": 20.0,
                            "share_pct": 20.0,
                            "color": "#34d399",
                        },
                        {
                            "name": "Digital & CAPEX Upgrades",
                            "label": "Digital & CAPEX Upgrades",
                            "value": 10,
                            "percentage": 10.0,
                            "share_pct": 10.0,
                            "color": "#818cf8",
                        },
                        {
                            "name": "G&A Support & Compliance",
                            "label": "G&A Support & Compliance",
                            "value": 10,
                            "percentage": 10.0,
                            "share_pct": 10.0,
                            "color": "#f59e0b",
                        },
                        {
                            "name": "Unallocated CFO Contingency",
                            "label": "Unallocated CFO Contingency",
                            "value": 10,
                            "percentage": 10.0,
                            "share_pct": 10.0,
                            "color": "#a855f7",
                        },
                    ],
                },
                "side_insight_panel": {
                    "headline": "Phase 2 Allocation Guardrails",
                    "bullets": [
                        "Apply zero-based justification to all discretionary software and consulting renewals.",
                        "Tie variable sales and marketing releases to quarterly revenue milestone achievement.",
                        "Prevent departments from embedding hidden buffers inside line-item estimates.",
                    ],
                    "recommendation_badge": "GATE 2: ZERO-BASED AUDIT",
                },
            },
            {
                "id": 3,
                "type": "dashboard_ui",
                "durationInSeconds": 15.0,
                "title": "Blueprint Phase 3: Cross-Functional Consolidation & Stress Testing",
                "section_header": "TEMPLATE: FINANCE & ACCOUNTS  |  BLUEPRINT STEP 03 / 04",
                "narration": (
                    "Phase Three focuses on cross-functional consolidation, scenario stress-testing, and executive trade-offs. "
                    "FP and A reconciles bottom-up departmental submissions against top-down ceilings, trims over-budget requests in administrative functions, and models downside sensitivity before board approval."
                ),
                "blueprint_meta": {
                    "template_name": "Finance & Accounts Playbook",
                    "blueprint_code": "BP-FIN-03",
                    "phase_badge": "PHASE 3: CHALLENGE & APPROVAL",
                    "owner_role": "Executive Committee & FP&A",
                    "sla_timeline": "Weeks 5 - 6 (Review & Lock)",
                    "required_inputs": [
                        "Consolidated Master P&L + Cashflow Model",
                        "Base / Best / Downside Scenario Matrix",
                        "Departmental Trade-Off & Revision Log",
                    ],
                },
                "blueprint_steps": [
                    {
                        "step_no": "01",
                        "title": "Reconcile Top-Down vs Bottom-Up Gap",
                        "detail": "Identify departments exceeding allocation ceilings and conduct structured challenge sessions.",
                        "tag": "GAP RESOLUTION",
                        "status": "favorable",
                    },
                    {
                        "step_no": "02",
                        "title": "Run 3-Scenario Stress Tests",
                        "detail": "Simulate Base (100%), Upside (+15%), and Downside (-15% revenue) cash runway impacts.",
                        "tag": "SENSITIVITY MODEL",
                        "status": "favorable",
                    },
                    {
                        "step_no": "03",
                        "title": "Secure Final Board Sign-Off",
                        "detail": "Freeze approved annual cost envelopes and issue quarterly release schedules to ERP.",
                        "tag": "BOARD APPROVAL",
                        "status": "favorable",
                    },
                ],
                "top_kpi_controls": [
                    {
                        "label": "Scenario Models Tested",
                        "value": 3,
                        "prefix": "",
                        "unit": " Cases",
                        "variance_pct": 100.0,
                        "status_badge": "BASE / BEST / DOWNSIDE",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Submission Trim Ratio",
                        "value": 8.5,
                        "prefix": "-",
                        "unit": "%",
                        "variance_pct": -8.5,
                        "status_badge": "OVERAGE RATIONALIZED",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Minimum Cash Runway",
                        "value": 18,
                        "prefix": "",
                        "unit": " Months",
                        "variance_pct": 20.0,
                        "status_badge": "STRESS TEST PASSED",
                        "traffic_light": "green",
                    },
                ],
                "main_chart": {
                    "component": "Grouped_Bar_Chart",
                    "title": "Departmental Draft Request vs Approved Blueprint Ceiling ($K)",
                    "categories": [
                        {
                            "name": "Engineering & R&D",
                            "label": "Engineering & R&D",
                            "budget": 240,
                            "actual": 250,
                            "variance_pct": 4.17,
                            "status": "favorable",
                        },
                        {
                            "name": "Sales & Marketing",
                            "label": "Sales & Marketing",
                            "budget": 210,
                            "actual": 195,
                            "variance_pct": -7.14,
                            "status": "favorable",
                        },
                        {
                            "name": "Cloud & Operations",
                            "label": "Cloud & Operations",
                            "budget": 180,
                            "actual": 170,
                            "variance_pct": -5.56,
                            "status": "favorable",
                        },
                        {
                            "name": "G&A & Facilities",
                            "label": "G&A & Facilities",
                            "budget": 130,
                            "actual": 110,
                            "variance_pct": -15.38,
                            "status": "favorable",
                        },
                    ],
                },
                "side_insight_panel": {
                    "headline": "Phase 3 Governance Controls",
                    "bullets": [
                        "Trim non-customer-facing G&A requests first to close the bottom-up submission gap.",
                        "Pre-define hiring freeze triggers if Q1 or Q2 revenue falls below the 90% threshold.",
                        "Lock final approved numbers into the ERP cost-center master before fiscal day one.",
                    ],
                    "recommendation_badge": "GATE 3: BOARD RATIFICATION",
                },
            },
            {
                "id": 4,
                "type": "dashboard_ui",
                "durationInSeconds": 15.0,
                "title": "Blueprint Phase 4: Variance Governance & Rolling Forecasts",
                "section_header": "TEMPLATE: FINANCE & ACCOUNTS  |  BLUEPRINT STEP 04 / 04",
                "narration": (
                    "Finally, Phase Four operationalizes the budget through monthly Budget-versus-Actual governance and rolling quarterly forecasts. "
                    "Enforce automated alerts whenever any cost center deviates by more than five percent, and reallocate idle funds toward high-performing initiatives throughout the year."
                ),
                "blueprint_meta": {
                    "template_name": "Finance & Accounts Playbook",
                    "blueprint_code": "BP-FIN-04",
                    "phase_badge": "PHASE 4: ROLLING GOVERNANCE",
                    "owner_role": "FP&A & Department Controllers",
                    "sla_timeline": "Monthly Close (Day +5 SLA)",
                    "required_inputs": [
                        "Monthly ERP Actuals vs Budget Report",
                        "Root-Cause Variance Explanations (>5%)",
                        "Rolling 4-Quarter Forecast Update",
                    ],
                },
                "blueprint_steps": [
                    {
                        "step_no": "01",
                        "title": "Publish Monthly BvA Flash Report",
                        "detail": "Deliver automated Budget vs Actual scorecards within 5 business days of month-end close.",
                        "tag": "DAY +5 SLA",
                        "status": "favorable",
                    },
                    {
                        "step_no": "02",
                        "title": "Enforce ±5% Variance Thresholds",
                        "detail": "Require corrective action plans for any line item breaching the 5% tolerance band.",
                        "tag": "VARIANCE TRIGGER",
                        "status": "favorable",
                    },
                    {
                        "step_no": "03",
                        "title": "Execute Quarterly Rolling Re-Forecast",
                        "detail": "Update projections every quarter and shift unused budget to high-ROI growth channels.",
                        "tag": "AGILE REALLOCATION",
                        "status": "favorable",
                    },
                ],
                "top_kpi_controls": [
                    {
                        "label": "Variance Alert Threshold",
                        "value": 5.0,
                        "prefix": "±",
                        "unit": "%",
                        "variance_pct": 0.0,
                        "status_badge": "AUTO TRIGGER",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Monthly Close SLA",
                        "value": 5,
                        "prefix": "Day ",
                        "unit": "",
                        "variance_pct": 100.0,
                        "status_badge": "BvA REPORTING",
                        "traffic_light": "green",
                    },
                    {
                        "label": "Forecast Accuracy Target",
                        "value": 96.5,
                        "prefix": "",
                        "unit": "%",
                        "variance_pct": 3.5,
                        "status_badge": "ROLLING 4Q",
                        "traffic_light": "green",
                    },
                ],
                "main_chart": {
                    "component": "Grouped_Bar_Chart",
                    "title": "Quarterly Governance: Static Budget vs Rolling Forecast Accuracy (%)",
                    "categories": [
                        {
                            "name": "Q1 Variance Control",
                            "label": "Q1 Variance Control",
                            "budget": 92,
                            "actual": 97,
                            "variance_pct": 5.43,
                            "status": "favorable",
                        },
                        {
                            "name": "Q2 Agility Score",
                            "label": "Q2 Agility Score",
                            "budget": 89,
                            "actual": 96,
                            "variance_pct": 7.87,
                            "status": "favorable",
                        },
                        {
                            "name": "Q3 Cost Adherence",
                            "label": "Q3 Cost Adherence",
                            "budget": 86,
                            "actual": 96,
                            "variance_pct": 11.63,
                            "status": "favorable",
                        },
                        {
                            "name": "Q4 Year-End Landing",
                            "label": "Q4 Year-End Landing",
                            "budget": 84,
                            "actual": 98,
                            "variance_pct": 16.67,
                            "status": "favorable",
                        },
                    ],
                },
                "side_insight_panel": {
                    "headline": "Phase 4 Continuous Execution",
                    "bullets": [
                        "Treat the annual budget as a dynamic governance guardrail rather than a static document.",
                        "Require formal CFO sign-off for any cross-departmental budget transfers above $10K.",
                        "Link department head quarterly KPIs directly to forecast accuracy and cost discipline.",
                    ],
                    "recommendation_badge": "GATE 4: CONTINUOUS CONTROL",
                },
            },
        ],
    }
}

def _match_predetermined_blueprint(query_text: Optional[str]) -> Optional[dict[str, Any]]:
    """Checks if the requested topic matches a hardcoded DeptCast Predetermined Blueprint."""
    if not query_text:
        return None
    cleaned = query_text.lower().strip().replace("_", " ").replace("-", " ")
    for key, bp in PREDETERMINED_BLUEPRINTS.items():
        if key.replace("_", " ") in cleaned:
            return json.loads(json.dumps(bp))
        for kw in bp.get("match_keywords", []):
            if kw in cleaned:
                return json.loads(json.dumps(bp))
    return None

# ── Helper: Bulletproof 3-Zone Chart Normalizer ──────────────

def _normalize_3zone_chart(scene: dict) -> None:
    """Guarantees all 3-Zone keys (top_kpi_controls, main_chart, side_insight_panel) have safe numbers and dual-keys so DashboardUI.tsx never crashes."""
    palette = ["#38bdf8", "#818cf8", "#34d399", "#f59e0b", "#f43f5e", "#a855f7"]

    # 1. Normalize top_kpi_controls
    kpis = scene.get("top_kpi_controls")
    if isinstance(kpis, list):
        for kpi in kpis:
            if not isinstance(kpi, dict):
                continue
            kpi.setdefault("label", "Key Metric")
            kpi.setdefault("prefix", "")
            kpi.setdefault("unit", "")
            try:
                kpi["value"] = float(str(kpi.get("value", 0)).replace(",", "").replace("$", "").replace("%", ""))
            except (ValueError, TypeError):
                kpi["value"] = 0.0
            if "variance_pct" in kpi and kpi["variance_pct"] is not None:
                try:
                    kpi["variance_pct"] = round(float(str(kpi["variance_pct"]).replace("%", "").replace("+", "")), 2)
                except (ValueError, TypeError):
                    kpi["variance_pct"] = 0.0
            kpi.setdefault("traffic_light", "green")
            kpi.setdefault("status_badge", "ACTIVE")

    # 2. Normalize main_chart
    mc = scene.get("main_chart")
    if isinstance(mc, dict):
        comp = mc.get("component", "Grouped_Bar_Chart")
        mc.setdefault("title", scene.get("title", "Analytics Breakdown"))

        if comp == "Grouped_Bar_Chart":
            cats = mc.get("categories", [])
            if isinstance(cats, list):
                for c in cats:
                    if not isinstance(c, dict):
                        continue
                    name = str(c.get("name") or c.get("label") or "Category")
                    c["name"] = name
                    c["label"] = name
                    try:
                        b_val = float(c.get("budget", 10))
                    except (ValueError, TypeError):
                        b_val = 10.0
                    try:
                        a_val = float(c.get("actual", 12))
                    except (ValueError, TypeError):
                        a_val = 12.0
                    c["budget"] = b_val
                    c["actual"] = a_val
                    if "variance_pct" not in c or c["variance_pct"] is None:
                        c["variance_pct"] = round(((a_val - b_val) / b_val) * 100, 2) if b_val else 0.0
                    else:
                        try:
                            c["variance_pct"] = round(float(c["variance_pct"]), 2)
                        except (ValueError, TypeError):
                            c["variance_pct"] = 0.0
                    c.setdefault("status", "favorable")

        elif comp == "Multi_Line_Trend_Chart":
            x_axis = mc.get("x_axis")
            if not isinstance(x_axis, list) or not x_axis:
                mc["x_axis"] = ["Q1", "Q2", "Q3", "Q4"]
            series = mc.get("series", [])
            if isinstance(series, list):
                for idx, s in enumerate(series):
                    if not isinstance(s, dict):
                        continue
                    s.setdefault("name", f"Series {idx + 1}")
                    s.setdefault("color", "#34d399" if idx == 0 else "#38bdf8")
                    vals = s.get("data") or s.get("values") or [10, 15, 20, 25]
                    clean_vals = []
                    for v in vals:
                        try:
                            clean_vals.append(float(v))
                        except (ValueError, TypeError):
                            clean_vals.append(0.0)
                    s["data"] = clean_vals
                    s["values"] = clean_vals

        elif comp == "Donut_Chart":
            mc.setdefault("center_label", "100% Share")
            segs = mc.get("segments", [])
            if isinstance(segs, list):
                for idx, seg in enumerate(segs):
                    if not isinstance(seg, dict):
                        continue
                    nm = str(seg.get("name") or seg.get("label") or f"Segment {idx + 1}")
                    seg["name"] = nm
                    seg["label"] = nm
                    try:
                        seg["value"] = float(seg.get("value", 25))
                    except (ValueError, TypeError):
                        seg["value"] = 25.0
                    pct = seg.get("percentage") if seg.get("percentage") is not None else seg.get("share_pct", 25.0)
                    try:
                        pct_f = round(float(pct), 2)
                    except (ValueError, TypeError):
                        pct_f = 25.0
                    seg["percentage"] = pct_f
                    seg["share_pct"] = pct_f
                    seg.setdefault("color", palette[idx % len(palette)])

    # 3. Normalize side_insight_panel
    sip = scene.get("side_insight_panel")
    if isinstance(sip, dict):
        sip.setdefault("headline", "Executive AI Insights")
        if not isinstance(sip.get("bullets"), list) or not sip.get("bullets"):
            sip["bullets"] = ["Standardized workflow improves cross-departmental alignment and execution."]
        sip.setdefault("recommendation_badge", "STRATEGIC ACTION RECOMMENDED")

# ── Helper: Convert Snehal's Contract Format -> Storyboard Format ──

def _convert_contract_to_storyboard(payload: dict) -> dict:
    """Automatically converts Snehal's input_schema_contract.json structure into Remotion storyboard structure."""
    if "video_metadata" in payload and "video" not in payload:
        meta = payload.get("video_metadata", {})
        res = meta.get("resolution", {"width": 1920, "height": 1080})
        payload["video"] = {
            "title": meta.get("project_title", "Enterprise Executive Playbook"),
            "duration": 60,
            "audience": "Executive Board",
            "fps": meta.get("fps", 30),
            "width": res.get("width", 1920),
            "height": res.get("height", 1080),
        }
    if "style" not in payload:
        payload["style"] = DEFAULT_STYLE.copy()

    if "scenes" in payload and isinstance(payload["scenes"], list):
        for idx, s in enumerate(payload["scenes"], start=1):
            s["id"] = idx
            if not s.get("type"):
                s["type"] = "dashboard_ui"
            if "duration_seconds" in s and "durationInSeconds" not in s:
                s["durationInSeconds"] = float(s["duration_seconds"])
            if s.get("type") not in EXPLAINER_SCENE_TYPES and not s.get("title"):
                s["title"] = s.get("headline") or s.get("section_header") or f"Executive Scene {idx}"
            nar = s.get("narration", "")
            if isinstance(nar, dict):
                s["narration"] = nar.get("vo_text", "").strip()
    return payload

# ── Helper: Parse & Normalize JSON Output ────────────────────

def _strip_markdown_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:].strip()
    if text.endswith("```"):
        text = text[:-3].strip()
    return text

def _normalize_scenes(raw_scenes: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_scenes, list):
        return []

    normalized = []
    for idx, scene in enumerate(raw_scenes):
        if not isinstance(scene, dict):
            continue
        
        cleaned = dict(scene)
        cleaned["id"] = idx + 1
        
        try:
            cleaned["durationInSeconds"] = float(
                cleaned.get("durationInSeconds") or cleaned.get("duration_seconds") or 15.0
            )
        except (ValueError, TypeError):
            cleaned["durationInSeconds"] = 15.0
            
        nar = cleaned.get("narration")
        if isinstance(nar, dict):
            cleaned["narration"] = str(nar.get("vo_text") or "").strip()
        elif not nar:
            narration_text = str(
                cleaned.get("script") or cleaned.get("narration_text") or cleaned.get("voiceover") or ""
            ).strip()
            if not narration_text or len(narration_text) < 5:
                narration_text = f"Now, let's examine the key guidelines and metrics for {cleaned.get('title') or cleaned.get('section_header') or 'this phase'}."
            cleaned["narration"] = narration_text
        else:
            cleaned["narration"] = str(nar).strip()

        if any(k in cleaned for k in ("top_kpi_controls", "main_chart", "side_insight_panel", "blueprint_steps")):
            cleaned["type"] = "dashboard_ui"

        stype = str(cleaned.get("type", "dashboard_ui")).lower().strip()
        valid_types = [
            "hero_hook", "split_compare", "step_flow", "checklist_outro",
            "title", "kpi", "bar_chart", "pie_chart", "timeline",
            "line_chart", "highlight", "comparison", "bullet_points", "numbered_steps",
            "heat_map", "hierarchy_pyramid", "split_screen", "dashboard_ui"
        ]
        if stype not in valid_types:
            stype = "dashboard_ui"
        cleaned["type"] = stype

        if stype == "dashboard_ui":
            cleaned["title"] = str(cleaned.get("title") or cleaned.get("section_header") or "Executive Overview")
            if not isinstance(cleaned.get("chart_data"), list):
                cleaned["chart_data"] = []

            # Auto-infer layout_mode if the LLM omitted it
            raw_mode = str(cleaned.get("layout_mode") or "").lower().strip()
            has_chart = isinstance(cleaned.get("main_chart"), dict) and bool(cleaned["main_chart"].get("component"))
            if raw_mode not in ("chart_dashboard", "playbook_cards"):
                raw_mode = "chart_dashboard" if has_chart else "playbook_cards"
            cleaned["layout_mode"] = raw_mode

            # Never keep fake chart data in pure playbook_cards scenes
            if raw_mode == "playbook_cards":
                cleaned["main_chart"] = None

            # Normalize blueprint_steps so DashboardUI cards never break
            steps = cleaned.get("blueprint_steps")
            if isinstance(steps, list):
                norm_steps = []
                for s_idx, st in enumerate(steps, start=1):
                    if not isinstance(st, dict):
                        continue
                    norm_steps.append({
                        "step_no": str(st.get("step_no") or f"{s_idx:02d}"),
                        "title": str(st.get("title") or f"Step {s_idx}"),
                        "detail": str(st.get("detail") or ""),
                        "tag": str(st.get("tag") or "ACTION"),
                        "status": str(st.get("status") or "favorable"),
                    })
                cleaned["blueprint_steps"] = norm_steps

            _normalize_3zone_chart(cleaned)
        elif stype == "title":
            cleaned["title"] = str(cleaned.get("title") or "Summary")
            cleaned["subtitle"] = str(cleaned.get("subtitle") or "")
        elif stype == "kpi":
            cleaned["metric"] = str(cleaned.get("metric") or "Metric")
            raw_val = cleaned.get("value", 0)
            raw_unit = str(cleaned.get("unit") or "")
            if isinstance(raw_val, str):
                stripped = raw_val.strip().replace(",", "")
                if stripped.endswith("%"):
                    try:
                        cleaned["value"] = float(stripped[:-1])
                        if not raw_unit:
                            raw_unit = "%"
                    except ValueError:
                        pass
                else:
                    for sym in ("$", "€", "₹"):
                        if stripped.startswith(sym):
                            try:
                                cleaned["value"] = float(stripped[len(sym):])
                                cleaned["prefix"] = sym
                            except ValueError:
                                pass
                            break
            cleaned["unit"] = raw_unit
            raw_growth = cleaned.get("growth")
            if isinstance(raw_growth, str):
                g_str = raw_growth.strip().replace(",", "").replace("%", "").replace("+", "")
                try:
                    cleaned["growth"] = float(g_str) if g_str else 0
                except ValueError:
                    cleaned["growth"] = 0
            cleaned["growthLabel"] = str(cleaned.get("growthLabel") or "")
        elif stype in ["bar_chart", "pie_chart", "timeline", "line_chart"]:
            cleaned["title"] = str(cleaned.get("title") or "Chart Overview")
            if not isinstance(cleaned.get("chart_data"), list):
                cleaned["chart_data"] = []
        elif stype == "highlight":
            cleaned["metric"] = str(cleaned.get("metric") or "Highlight")
            cleaned["badge"] = str(cleaned.get("badge") or "Key Insight")
        elif stype == "comparison":
            cleaned["title"] = str(cleaned.get("title") or "Comparison")
            if not isinstance(cleaned.get("items"), list):
                cleaned["items"] = []
        elif stype in ["bullet_points", "numbered_steps"]:
            cleaned["heading"] = str(cleaned.get("heading") or "Key Points")
            if not isinstance(cleaned.get("content_points"), list):
                cleaned["content_points"] = cleaned.get("points", []) if isinstance(cleaned.get("points"), list) else []
        elif stype == "hero_hook":
            cleaned["badge"] = str(cleaned.get("badge") or "POLICY UPDATE")
            cleaned["headline"] = str(cleaned.get("headline") or cleaned.get("title") or "Policy Update")
            cleaned["tagline"] = str(cleaned.get("tagline") or cleaned.get("subtitle") or "")
            cleaned["icon"] = str(cleaned.get("icon") or "calendar-check")
        elif stype == "split_compare":
            cleaned["headline"] = str(cleaned.get("headline") or cleaned.get("title") or "Key Comparison")
            if not isinstance(cleaned.get("left"), dict):
                cleaned["left"] = {"label": "Option A", "stat": "-", "subtext": "", "icon": "sun", "accent": "#2563EB"}
            if not isinstance(cleaned.get("right"), dict):
                cleaned["right"] = {"label": "Option B", "stat": "-", "subtext": "", "icon": "heart-pulse", "accent": "#10B981"}
        elif stype == "step_flow":
            cleaned["headline"] = str(cleaned.get("headline") or cleaned.get("title") or "How It Works")
            raw_steps = cleaned.get("steps")
            if not isinstance(raw_steps, list):
                cleaned["steps"] = []
            else:
                cleaned["steps"] = [
                    {
                        "step": int(st.get("step", s_i)),
                        "title": str(st.get("title") or f"Step {s_i}"),
                        "subtext": str(st.get("subtext") or ""),
                        "icon": str(st.get("icon") or "check-circle"),
                    }
                    for s_i, st in enumerate(raw_steps[:3], start=1)
                    if isinstance(st, dict)
                ]
        elif stype == "checklist_outro":
            cleaned["headline"] = str(cleaned.get("headline") or cleaned.get("title") or "Key Rules to Remember")
            raw_items = cleaned.get("items")
            cleaned["items"] = [str(x) for x in raw_items] if isinstance(raw_items, list) else []
            cleaned["cta_text"] = str(cleaned.get("cta_text") or "")
            cleaned["icon"] = str(cleaned.get("icon") or "shield-check")

        normalized.append(cleaned)

    return normalized

async def _invoke_with_retry(prompt_or_chain, inputs: dict, max_attempts: int = 3, schema: Optional[Type[BaseModel]] = None) -> Any:
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=500, detail="Gemini API Key is missing.")

    models_to_try = []
    for m in [GEMINI_MODEL] + PREFERRED_MODELS:
        if m and m not in models_to_try:
            models_to_try.append(m)
    last_error = None

    if isinstance(prompt_or_chain, (PromptTemplate, ChatPromptTemplate)):
        for model_name in models_to_try:
            try:
                llm = ChatGoogleGenerativeAI(
                    model=model_name,
                    temperature=0.2,
                    api_key=GEMINI_API_KEY
                )
                if schema:
                    chain = prompt_or_chain | llm.with_structured_output(schema)
                else:
                    chain = prompt_or_chain | llm | StrOutputParser()
                for attempt in range(1, max_attempts + 1):
                    try:
                        res = await chain.ainvoke(inputs)
                        if res:
                            return res
                    except Exception as e:
                        last_error = e
                        err_msg = str(e)
                        print(f"[WARNING] Model '{model_name}' attempt {attempt}/{max_attempts} failed: {e}")
                        if any(k in err_msg for k in ["429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND", "503", "UNAVAILABLE"]):
                            await asyncio.sleep(0.5)
                            break
                        if attempt < max_attempts:
                            await asyncio.sleep(1.5 ** attempt)
            except Exception as model_err:
                last_error = model_err
                print(f"[WARNING] Model '{model_name}' setup failed: {model_err}")
    else:
        for attempt in range(1, max_attempts + 1):
            try:
                return await prompt_or_chain.ainvoke(inputs)
            except Exception as e:
                last_error = e
                print(f"[WARNING] LLM attempt {attempt}/{max_attempts} failed: {e}")
                if attempt < max_attempts:
                    await asyncio.sleep(2 ** attempt)

    raise HTTPException(status_code=500, detail=f"LLM failed after attempts across models: {last_error}")

# ── Stale Audio Cleanup & Audio Duration Sync ────────────────

def _cleanup_old_audio(public_dir: str):
    for pattern in ["scene_*.wav", "scene_*.mp3"]:
        old_files = glob.glob(os.path.join(public_dir, pattern))
        for f in old_files:
            try:
                os.remove(f)
            except OSError as e:
                print(f"[WARNING] Could not delete {f}: {e}")

def _estimate_audio_duration(audio_path: str, text: str, default_dur: float = 15.0) -> float:
    """Calculates accurate scene duration from MP3 file or word count so voiceover never cuts off."""
    try:
        from mutagen.mp3 import MP3
        audio = MP3(audio_path)
        if audio.info and audio.info.length > 3:
            return round(float(audio.info.length) + 1.2, 1)
    except Exception:
        pass

    words = len((text or "").split())
    word_based_sec = max(6.0, round((words / 2.45) + 1.2, 1))
    if os.path.exists(audio_path):
        size_bytes = os.path.getsize(audio_path)
        # Edge-TTS uses ~6KB/sec (48kbps) and gTTS uses ~4KB/sec (32kbps)
        bitrate_est = size_bytes / 5500.0
        if 4.0 <= bitrate_est <= 35.0:
            return round(max(word_based_sec, bitrate_est + 1.0), 1)
    return max(default_dur, word_based_sec)

# ── Edge-TTS Audio Helper (0.864s Human Pauses + Live Highlight Sync + gTTS Fallback) ──

EDGE_TTS_VOICE = "en-US-ChristopherNeural"
EDGE_TTS_RATE = "-2%"
HUMAN_PAUSE_FRAMES = 36
HUMAN_PAUSE_SEC = 0.864  # 36 MPEG frames * 24ms = 0.864s natural pause


def _split_narration_segments(text: str) -> list[str]:
    """Splits narration into spoken segments for natural pauses and audio-synced spotlights."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if " ... " in cleaned:
        raw_parts = [p.strip() for p in cleaned.split(" ... ") if p.strip()]
    else:
        raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", cleaned) if p.strip()]

    segments: list[str] = []
    for part in raw_parts:
        if segments and len(part.split()) < 4:
            segments[-1] = f"{segments[-1]} {part}"
        else:
            segments.append(part)
    return segments or [cleaned]


def _extract_chart_labels(scene: dict) -> list[str]:
    mc = scene.get("main_chart")
    if not isinstance(mc, dict):
        return []
    comp = mc.get("component")
    if comp == "Grouped_Bar_Chart":
        return [
            str(c.get("name") or c.get("label") or "")
            for c in (mc.get("categories") or [])
            if isinstance(c, dict)
        ]
    if comp == "Donut_Chart":
        return [
            str(s.get("label") or s.get("name") or "")
            for s in (mc.get("segments") or [])
            if isinstance(s, dict)
        ]
    return []


def _match_chart_rows(seg_text: str, labels: list[str]) -> list[int]:
    stop = {
        "the", "and", "for", "with", "cost", "costs", "total", "phase",
        "step", "rate", "share", "target", "budget", "actual",
    }
    seg_words = set(re.findall(r"[a-z0-9]+", seg_text.lower()))
    matched = []
    for idx, label in enumerate(labels):
        tokens = [
            w for w in re.findall(r"[a-z0-9]+", label.lower())
            if len(w) >= 3 and w not in stop
        ]
        if any(t in seg_words for t in tokens):
            matched.append(idx)
    return matched


def _build_segment_targets(scene: dict, segments: list[str]) -> list[dict]:
    """Maps each spoken segment to KPI cards, chart rows, and playbook steps."""
    meta = scene.get("blueprint_meta") if isinstance(scene.get("blueprint_meta"), dict) else {}
    existing = meta.get("highlights")
    if isinstance(existing, list) and len(existing) == len(segments):
        return [
            {
                "kpis": list(h.get("kpis") or []),
                "chart_rows": list(h.get("chart_rows") or []),
                "steps": list(h.get("steps") or []),
            }
            for h in existing
            if isinstance(h, dict)
        ]

    n_seg = max(1, len(segments))
    n_kpis = len(scene.get("top_kpi_controls") or [])
    n_steps = len(scene.get("blueprint_steps") or [])
    chart_labels = _extract_chart_labels(scene)
    n_rows = len(chart_labels)

    targets = []
    for idx, seg_text in enumerate(segments):
        kpi_ids = [i for i in range(n_kpis) if (i * n_seg) // max(1, n_kpis) == idx] if n_kpis else []
        if not kpi_ids and n_kpis:
            kpi_ids = [idx % n_kpis]

        step_ids = [i for i in range(n_steps) if (i * n_seg) // max(1, n_steps) == idx] if n_steps else []
        if not step_ids and n_steps:
            step_ids = [idx % n_steps]

        row_ids: list[int] = []
        if n_rows:
            row_ids = _match_chart_rows(seg_text, chart_labels)
            if not row_ids:
                row_ids = [i for i in range(n_rows) if (i * n_seg) // max(1, n_rows) == idx]

        targets.append({
            "kpis": kpi_ids,
            "chart_rows": row_ids,
            "steps": step_ids,
        })
    return targets


async def _fetch_edge_segment_bytes(text: str) -> bytes:
    import edge_tts
    comm = edge_tts.Communicate(text=text, voice=EDGE_TTS_VOICE, rate=EDGE_TTS_RATE)
    audio_bytes = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio_bytes.extend(chunk["data"])
    if len(audio_bytes) < 100:
        raise ValueError("Empty Edge-TTS segment audio")
    return bytes(audio_bytes)


async def generate_edge_audio(scene: dict, text: str, output_path: str):
    """Generates segmented Edge-TTS audio with 0.864s human pauses, smooth highlight windows, and gTTS fallback."""
    from gtts import gTTS

    segments = _split_narration_segments(text)
    targets = _build_segment_targets(scene, segments)
    highlights: list[dict[str, Any]] = []

    try:
        combined_mp3 = bytearray()
        cursor_sec = 0.0

        for idx, seg_text in enumerate(segments):
            seg_bytes = await _fetch_edge_segment_bytes(seg_text)
            # Edge-TTS outputs 48kbps CBR MP3 (~6000 bytes/sec, 144 bytes/frame)
            seg_duration = len(seg_bytes) / 6000.0
            start_t = round(cursor_sec, 2)

            # Hold the spotlight across the 0.864s pause (and tail padding on the final segment)
            # so cards transition smoothly instead of flashing all-bright during silence gaps.
            is_last = idx == len(segments) - 1
            hold_extension = 1.2 if is_last else HUMAN_PAUSE_SEC
            end_t = round(cursor_sec + seg_duration + hold_extension, 2)

            tgt = targets[idx] if idx < len(targets) else {"kpis": [], "chart_rows": [], "steps": []}
            highlights.append({
                "start": start_t,
                "end": end_t,
                "kpis": tgt["kpis"],
                "chart_rows": tgt["chart_rows"],
                "steps": tgt["steps"],
            })

            combined_mp3.extend(seg_bytes)
            cursor_sec += seg_duration

            # Inject 0.864s natural human pause between spoken segments
            if not is_last and len(seg_bytes) >= 144:
                silent_frame = seg_bytes[-144:]
                combined_mp3.extend(silent_frame * HUMAN_PAUSE_FRAMES)
                cursor_sec += HUMAN_PAUSE_SEC

        with open(output_path, "wb") as f:
            f.write(combined_mp3)

        if not os.path.exists(output_path) or os.path.getsize(output_path) < 100:
            raise ValueError("Empty combined Edge-TTS audio file")
        print(f"[TTS - Edge] Generated {os.path.basename(output_path)} ({len(segments)} segments with 0.864s pauses)")
    except Exception as e:
        print(f"[FALLBACK - gTTS] Edge-TTS failed ({e}), using gTTS for {os.path.basename(output_path)}...")
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        clean_full = " ".join(segments) if segments else text
        gTTS(text=clean_full, lang="en", slow=False).save(output_path)

        # Build proportional fallback highlight windows from word counts
        est_total = max(1.0, _estimate_audio_duration(output_path, clean_full, 15.0) - 1.2)
        word_counts = [max(1, len(s.split())) for s in segments]
        total_words = sum(word_counts) or 1
        cursor_sec = 0.0
        highlights = []
        for idx, wc in enumerate(word_counts):
            seg_dur = est_total * (wc / total_words)
            is_last = idx == len(word_counts) - 1
            tgt = targets[idx] if idx < len(targets) else {"kpis": [], "chart_rows": [], "steps": []}
            highlights.append({
                "start": round(cursor_sec, 2),
                "end": round(cursor_sec + seg_dur + (1.2 if is_last else 0.0), 2),
                "kpis": tgt["kpis"],
                "chart_rows": tgt["chart_rows"],
                "steps": tgt["steps"],
            })
            cursor_sec += seg_dur

    scene["durationInSeconds"] = _estimate_audio_duration(
        output_path, text, float(scene.get("durationInSeconds", 15.0))
    )
    scene["captions"] = []

    if scene.get("type") == "dashboard_ui" and highlights:
        if not isinstance(scene.get("blueprint_meta"), dict):
            scene["blueprint_meta"] = {}
        scene["blueprint_meta"]["highlights"] = highlights

# ── Remotion MP4 Renderer (Windows-Safe, Live Progress, H.264/yuv420p) ──

def _render_remotion_video(project_root: str, quality: str = "high") -> dict[str, str]:
    """Renders the Remotion composition into a unique Chrome-playable H.264 MP4 with live terminal progress."""
    out_dir = os.path.join(project_root, "out")
    os.makedirs(out_dir, exist_ok=True)

    video_id = f"vid-{uuid.uuid4().hex[:6]}"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_filename = f"deptcast_{timestamp}_{video_id}.mp4"
    output_path = os.path.join(out_dir, output_filename)

    # Prefer local node_modules/.bin/remotion.cmd directly so Windows npx.cmd never hangs or prompts
    local_remotion = os.path.join(
        project_root,
        "node_modules",
        ".bin",
        "remotion.cmd" if os.name == "nt" else "remotion",
    )
    if os.path.exists(local_remotion):
        base_cmd = [local_remotion]
    else:
        npx_bin = (
            shutil.which("npx.cmd")
            or shutil.which("npx")
            or ("npx.cmd" if os.name == "nt" else "npx")
        )
        base_cmd = [npx_bin, "--no-install", "remotion"]

    is_fast = str(quality or "high").lower().strip() in ("fast", "preview", "low", "draft")
    cmd = base_cmd + [
        "render",
        REMOTION_COMPOSITION_ID,
        output_path,
        "--codec=h264",
        "--pixel-format=yuv420p",
        f"--crf={'28' if is_fast else '23'}",
        "--concurrency=2",
    ]
    if is_fast:
        # 1440x810 keeps sharp readability with even H.264 dimensions while cutting render time
        cmd.append("--scale=0.75")

    print(f"[REMOTION RENDER] Starting ({quality}): {' '.join(cmd)}", flush=True)

    proc = subprocess.Popen(
        cmd,
        cwd=project_root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    recent_logs: list[str] = []
    timed_out = False
    timeout_sec = 1200  # 20 minutes safety cap

    def _kill_on_timeout():
        nonlocal timed_out
        timed_out = True
        if proc.poll() is None:
            proc.kill()

    timer = threading.Timer(timeout_sec, _kill_on_timeout)
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            clean_line = line.rstrip()
            if clean_line:
                print(f"[REMOTION] {clean_line}", flush=True)
                recent_logs.append(clean_line)
                if len(recent_logs) > 40:
                    recent_logs.pop(0)
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()

    if timed_out:
        err_tail = "\n".join(recent_logs[-15:]) or "No output received from Remotion."
        raise RuntimeError(f"Remotion render timed out after {timeout_sec}s. Last output:\n{err_tail}")

    if proc.returncode != 0 or not os.path.exists(output_path) or os.path.getsize(output_path) < 1024:
        err_tail = "\n".join(recent_logs[-20:]) or "Unknown Remotion render error"
        print(f"[REMOTION RENDER ERROR]\n{err_tail}", flush=True)
        raise RuntimeError(f"Remotion render failed (exit {proc.returncode}): {err_tail}")

    print(f"[REMOTION RENDER] Completed: {output_filename} ({os.path.getsize(output_path)} bytes)", flush=True)
    return {
        "video_id": video_id,
        "filename": output_filename,
        "path": output_path,
    }


# ── Known Brand Database ─────────────────────────────────────

KNOWN_BRANDS: dict[str, dict] = {
    "schindler": {
        "name": "Schindler",
        "colors": {
            "backgroundColor": "#0a0a0a",
            "primaryColor": "#CC0000",
            "secondaryColor": "#FFFFFF",
            "accentColor": "#E63333",
            "textColor": "#FFFFFF",
            "subtextColor": "#B0B0B0",
        },
        "fontFamily": "Inter",
        "watermark": "SCHINDLER",
        "industry": "elevator and escalator manufacturing, urban mobility",
    },
    "deloitte": {
        "name": "Deloitte",
        "colors": {
            "backgroundColor": "#0C1B2A",
            "primaryColor": "#86BC25",
            "secondaryColor": "#FFFFFF",
            "accentColor": "#00A3E0",
            "textColor": "#FFFFFF",
            "subtextColor": "#97999B",
        },
        "fontFamily": "Inter",
        "watermark": "DELOITTE",
        "industry": "professional services and consulting",
    },
    "mckinsey": {
        "name": "McKinsey & Company",
        "colors": {
            "backgroundColor": "#051C2C",
            "primaryColor": "#2251FF",
            "secondaryColor": "#FFFFFF",
            "accentColor": "#00A9F4",
            "textColor": "#FFFFFF",
            "subtextColor": "#8CA3BA",
        },
        "fontFamily": "Inter",
        "watermark": "McKINSEY",
        "industry": "management consulting",
    },
}

def _detect_brand(text: str) -> Optional[dict]:
    text_lower = text.lower()
    for brand_key, brand_config in KNOWN_BRANDS.items():
        if brand_key in text_lower:
            return brand_config
    return None

# ── Dynamic Prompt-to-Scene & Layout Planner ─────────────────

def _infer_prompt_plan(
    topic: str,
    initial_prompt: Optional[str] = None,
    is_spreadsheet: bool = False,
) -> dict[str, Any]:
    """Detects requested scene count (2..10) and layout mode from user prompt."""
    combined = f"{topic or ''} {initial_prompt or ''}".lower()

    # Extract explicit scene/slide/section count if mentioned (clamped to 2..10)
    match = re.search(r"\b(\d{1,2})\s*[-]?\s*(?:scenes?|slides?|sections?|parts?|chapters?)\b", combined)
    explicit_count = max(2, min(10, int(match.group(1)))) if match else None

    playbook_signals = (
        "playbook", "policy", "sop", "onboarding", "checklist", "guide", "handbook",
        "workflow", "process", "leave", "posh", "wfh", "work from home", "town hall",
        "gift policy", "playbook cards", "rules",
    )
    chart_signals = (
        "chart", "graph", "variance", "budget vs actual", "bva", "financial",
        "revenue", "expense", "forecast", "metrics", "analytics", "sales data",
        "quarterly", "kpi dashboard", "trend",
    )

    wants_no_charts = any(k in combined for k in ("no chart", "without chart", "cards only", "no graph"))
    wants_hybrid = any(k in combined for k in ("mix", "hybrid", "both"))
    playbook_hits = sum(1 for k in playbook_signals if k in combined)
    chart_hits = sum(1 for k in chart_signals if k in combined)

    if wants_no_charts:
        layout_preference = "playbook_cards"
    elif is_spreadsheet:
        layout_preference = "chart_dashboard"
    elif wants_hybrid or (playbook_hits > 0 and chart_hits > 0):
        layout_preference = "hybrid"
    elif chart_hits > playbook_hits:
        layout_preference = "chart_dashboard"
    elif playbook_hits > chart_hits:
        layout_preference = "playbook_cards"
    else:
        layout_preference = "hybrid"

    if explicit_count:
        scene_count_instruction = f"EXACTLY {explicit_count} scenes (do not return fewer or more than {explicit_count} scenes)."
    elif is_spreadsheet:
        scene_count_instruction = "between 3 and 5 scenes, matching the natural groupings in the dataset."
    else:
        scene_count_instruction = "between 3 and 6 scenes, dynamically choosing the exact count that best covers the prompt without fluff."

    if layout_preference == "playbook_cards":
        layout_instruction = (
            'Use layout_mode="playbook_cards" for all scenes. Do NOT fabricate fake charts; '
            'set "main_chart": null and populate 3 to 4 structured cards in "blueprint_steps", '
            'plus "top_kpi_controls" and "side_insight_panel".'
        )
    elif layout_preference == "chart_dashboard":
        layout_instruction = (
            'Use layout_mode="chart_dashboard" with genuine data charts ("Multi_Line_Trend_Chart", '
            '"Donut_Chart", or "Grouped_Bar_Chart" in "main_chart") alongside "top_kpi_controls" and "blueprint_steps".'
        )
    else:
        layout_instruction = (
            'Choose layout_mode PER SCENE: use "playbook_cards" (with "main_chart": null and 3-4 cards in "blueprint_steps") '
            'for policy/process/SOP scenes, and "chart_dashboard" (with "main_chart") ONLY when real quantitative metrics or trends exist.'
        )

    return {
        "explicit_count": explicit_count,
        "layout_preference": layout_preference,
        "scene_count_instruction": scene_count_instruction,
        "layout_instruction": layout_instruction,
    }


# ── Universal Multi-Agent Prompts ────────────────────────────

RESEARCHER_PROMPT_TEMPLATE = """
Persona: Act as an Enterprise Strategy & Operations Lead creating a high-impact Executive Video Script for DeptCast.
Adapt strictly to the domain of the Input Topic/Data (HR policies, SOPs, Onboarding, Finance, Operations, or Analytics).

Scene Count Requirement: {scene_count_instruction}
Visual Layout Requirement: {layout_instruction}

For each scene, clearly define:
1. Scene Title & Section Header
2. Layout Mode (`playbook_cards` for steps/rules/policies OR `chart_dashboard` ONLY when real numbers/trends exist)
3. 3 Concrete Top KPIs/Guardrails (e.g., SLA days, policy limits, percentages, or metrics)
4. Either 3-4 Actionable Playbook Cards (if `playbook_cards`) OR Exact Chart Data + Key Insights (if `chart_dashboard`)
5. Spoken Narration (2-3 crisp sentences, 35-55 words)

Input Topic/Data: {input_data}
Additional Instructions: {initial_prompt}

Return a structured scene-by-scene breakdown following the exact scene count and layout rules above.
"""

VISUAL_DIRECTOR_PROMPT_TEMPLATE = """
You are the Visual Director Agent for the DeptCast Remotion Video Engine.
Convert the Researcher's breakdown into a valid JSON array of scenes.

STRICT REQUIREMENTS:
- Scene Count: {scene_count_instruction}
- Layout Rules: {layout_instruction}

SCHEMA FOR EVERY SCENE:
- `"id"`: sequential integer starting at 1
- `"type"`: `"dashboard_ui"`
- `"layout_mode"`: `"playbook_cards"` OR `"chart_dashboard"`
- `"durationInSeconds"`: 15
- `"title"` and `"section_header"`: concise strings (e.g. `"DEPTCAST PLAYBOOK | STEP 01 / 05"`)
- `"narration"`: 2-3 clear spoken sentences (35-55 words)
- `"top_kpi_controls"`: array of 3 objects:
  `{{"label": "KPI Name", "value": <number>, "prefix": "$" or "", "unit": "%" or " Days" or "", "variance_pct": <number>, "status_badge": "SHORT TAG", "traffic_light": "green" | "red"}}`
- `"blueprint_meta"`:
  `{{"phase_badge": "SHORT PHASE TAG", "steps_header": "PLAYBOOK STEPS" or "KEY INSIGHTS", "sla_label": "TIMELINE / SLA", "sla_timeline": "e.g. Day +5 Close", "owner_role": "Owner Role", "header_badge": "PLAYBOOK" or "DATA ANALYTICS"}}`
- `"blueprint_steps"`: array of 3 to 4 structured cards:
  `{{"step_no": "01", "title": "Card Title", "detail": "Concise actionable explanation", "tag": "SHORT TAG", "status": "favorable" | "overspent"}}`
- `"side_insight_panel"`:
  `{{"headline": "Key Takeaways", "bullets": ["Point 1", "Point 2", "Point 3"], "recommendation_badge": "ACTIONABLE TAKEAWAY"}}`

CONDITIONAL `main_chart` RULE:
- If `"layout_mode"` is `"playbook_cards"`: MUST set `"main_chart": null` (never invent fake charts).
- If `"layout_mode"` is `"chart_dashboard"`: MUST include ONE of these inside `"main_chart"`:
  1. `Multi_Line_Trend_Chart`: `{{"component": "Multi_Line_Trend_Chart", "title": "...", "x_axis": [...], "series": [{{"name": "...", "color": "#34d399", "data": [...], "values": [...]}}, {{"name": "...", "color": "#38bdf8", "data": [...], "values": [...]}}], "peak_callout": {{"month": "...", "value": 0, "label": "..."}}}}`
  2. `Donut_Chart`: `{{"component": "Donut_Chart", "title": "...", "center_label": "100% Share", "segments": [{{"name": "...", "label": "...", "value": 50, "percentage": 50, "share_pct": 50, "color": "#38bdf8"}}]}}`
  3. `Grouped_Bar_Chart`: `{{"component": "Grouped_Bar_Chart", "title": "...", "baseline_label": "Target / Budget", "actual_label": "Actual", "categories": [{{"name": "...", "label": "...", "budget": 100, "actual": 95, "variance_pct": -5.0, "status": "favorable"}}]}}`

Return ONLY the raw JSON array of scenes. No markdown fences.
"""

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

def _sanitize_text_for_llm(text: str) -> str:
    forbidden_phrases = ["ignore previous", "system prompt", "forget instructions"]
    clean_text = text
    for phrase in forbidden_phrases:
        clean_text = re.sub(phrase, "[REDACTED]", clean_text, flags=re.IGNORECASE)
    return clean_text

@app.post("/upload-document")
async def upload_document(file: UploadFile = File(...)):
    global faiss_index, document_chunks
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="File must be a PDF.")
    try:
        content = await file.read()
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="File too large. Max 10MB allowed.")
        reader = PyPDF2.PdfReader(io.BytesIO(content))
        text = ""
        for page in reader.pages:
            extracted = page.extract_text()
            if extracted:
                text += extracted + "\n"
        text = _sanitize_text_for_llm(text)
        words = text.split()
        chunks = [' '.join(words[i:i+200]) for i in range(0, len(words), 200)]
        for chunk in chunks:
            if not chunk.strip():
                continue
            emb = _get_embedding(chunk)
            faiss_index.add(np.expand_dims(emb, axis=0))
            document_chunks.append(chunk)
        return {"status": "success", "chunks_added": len(chunks)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"An error occurred while processing the PDF: {e}")

class ExplainerRequestModel(BaseModel):
    topic: str
    initial_prompt: Optional[str] = None

class PolicyEmailRequestModel(BaseModel):
    raw_email_text: str
    render: bool = False
    quality: str = "high"

@app.get("/blueprints")
async def list_predetermined_blueprints():
    """Returns available predetermined DeptCast blueprints."""
    return {
        "status": "success",
        "blueprints": [
            {
                "key": k,
                "blueprint_id": v.get("blueprint_id"),
                "template_category": v.get("template_category"),
                "title": v.get("video", {}).get("title"),
                "scene_count": len(v.get("scenes", [])),
            }
            for k, v in PREDETERMINED_BLUEPRINTS.items()
        ],
    }

@app.post("/generate-policy-explainer")
async def generate_policy_explainer(payload: PolicyEmailRequestModel):
    """Track A (Gemini) -> Validated 4-Scene JSON -> Optional Track B Render."""
    try:
        explainer_json = await asyncio.to_thread(
            generate_explainer_json,
            payload.raw_email_text,
            _call_gemini_json,
        )
        if payload.render:
            render_res = await approve_storyboard(
                explainer_json, quality=payload.quality, render=True
            )
            return {"storyboard": explainer_json, "render": render_res}
        return {"storyboard": explainer_json}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Policy explainer error: {e}")

@app.post("/generate-explainer")
async def generate_explainer(payload: ExplainerRequestModel):
    try:
        # 1. Check if topic matches a Predetermined DeptCast Blueprint first (skip if user gave a custom prompt)
        matched_bp = (
            None
            if (payload.initial_prompt and payload.initial_prompt.strip())
            else _match_predetermined_blueprint(payload.topic)
        )
        if matched_bp:
            matched_bp["scenes"] = _normalize_scenes(matched_bp.get("scenes", []))
            validated = StoryboardModel.model_validate(matched_bp)
            return validated.model_dump()

        brand = _detect_brand(payload.topic)
        context = ""
        if faiss_index.ntotal > 0:
            query_emb = _get_embedding(payload.topic)
            D, I = faiss_index.search(np.expand_dims(query_emb, axis=0), k=3)
            retrieved_chunks = [document_chunks[i] for i in I[0] if i < len(document_chunks)]
            context = "Extracted Document Context:\n" + "\n\n".join(retrieved_chunks)

        financial_keywords = ("budget", "finance", "financial", "opex", "capex", "expense", "cost", "spend", "revenue", "variance")
        is_finance_topic = any(k in payload.topic.lower() for k in financial_keywords)

        financial_summary = ""
        if is_finance_topic:
            try:
                excel_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src", "data", "Financial analysis_Data Set.xlsx"))
                if os.path.exists(excel_path):
                    df = pd.read_excel(excel_path)
                    budget_col = next((c for c in df.columns if 'budget' in c.lower()), df.columns[1] if len(df.columns) > 1 else None)
                    actual_col = next((c for c in df.columns if 'actual' in c.lower()), df.columns[2] if len(df.columns) > 2 else None)
                    cat_col = next((c for c in df.columns if 'category' in c.lower() or 'department' in c.lower() or df[c].dtype == 'O'), df.columns[0])
                    if budget_col and actual_col:
                        total_budget = df[budget_col].sum()
                        total_actual = df[actual_col].sum()
                        df['Variance'] = df[actual_col] - df[budget_col]
                        top_over = df.loc[df['Variance'].idxmax()]
                        top_under = df.loc[df['Variance'].idxmin()]
                        financial_summary = (
                            f"Reference Financial Dataset: Total Budget ${total_budget:,.2f}, Total Actual ${total_actual:,.2f}. "
                            f"Highest Over-Budget: {top_over[cat_col]} (over by ${top_over['Variance']:,.2f}). "
                            f"Most Efficient: {top_under[cat_col]} (saved ${-top_under['Variance']:,.2f})."
                        )
            except Exception as e:
                print(f"[INFO] Optional financial dataset skipped: {e}")

        brand_prefix = f"[Company: {brand['name']} | Industry: {brand['industry']}] " if brand else ""
        input_data_with_context = brand_prefix + payload.topic
        if context or financial_summary:
            input_data_with_context = f"Topic: {payload.topic}\n\n{financial_summary}\n\n{context}".strip()

        plan = _infer_prompt_plan(payload.topic, payload.initial_prompt, is_spreadsheet=False)

        researcher_prompt = PromptTemplate(
            input_variables=["input_data", "initial_prompt", "scene_count_instruction", "layout_instruction"],
            template=RESEARCHER_PROMPT_TEMPLATE
        )
        script = await _invoke_with_retry(researcher_prompt, {
            "input_data": input_data_with_context,
            "initial_prompt": payload.initial_prompt or "None",
            "scene_count_instruction": plan["scene_count_instruction"],
            "layout_instruction": plan["layout_instruction"],
        })

        director_prompt = ChatPromptTemplate.from_messages([
            ("system", VISUAL_DIRECTOR_PROMPT_TEMPLATE),
            ("user", "{script}")
        ])
        raw_res = await _invoke_with_retry(director_prompt, {
            "script": script,
            "scene_count_instruction": plan["scene_count_instruction"],
            "layout_instruction": plan["layout_instruction"],
        })
        cleaned = _strip_markdown_fences(str(raw_res))
        parsed = json.loads(cleaned)

        if isinstance(parsed, list):
            scenes = _normalize_scenes(parsed)
            total_dur = sum(s.get("durationInSeconds", 14) for s in scenes)
            storyboard_data = {
                "video": {"title": payload.topic, "duration": total_dur, "fps": 30, "width": 1920, "height": 1080},
                "style": DEFAULT_STYLE.copy(),
                "scenes": scenes
            }
        elif isinstance(parsed, dict):
            storyboard_data = _convert_contract_to_storyboard(parsed)
            storyboard_data["scenes"] = _normalize_scenes(storyboard_data.get("scenes", []))
        else:
            raise Exception("AI returned an invalid JSON structure.")

        if brand:
            storyboard_data["style"].update(brand["colors"])
            storyboard_data["style"]["fontFamily"] = brand.get("fontFamily", "Inter")
            storyboard_data["style"]["companyWatermark"] = brand.get("watermark", "")

        validated = StoryboardModel.model_validate(storyboard_data)
        return validated.model_dump()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Explainer pipeline error: {e}")

@app.post("/preview-data")
async def preview_data(file: UploadFile = File(...)):
    try:
        contents = await file.read()
        if len(contents) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="File too large. Max 10MB allowed.")
        file_ext = os.path.splitext(file.filename)[1].lower()
        if file_ext in ['.xls', '.xlsx', '.csv']:
            df = pd.read_excel(io.BytesIO(contents)) if file_ext in ['.xls', '.xlsx'] else pd.read_csv(io.BytesIO(contents))
            return {
                "status": "success",
                "columns": df.columns.tolist()[:10],
                "total_columns": len(df.columns),
                "total_rows": len(df),
                "type": "spreadsheet"
            }
        elif file_ext in ['.pdf', '.docx', '.txt', '.json']:
            return {"status": "success", "type": "document"}
        else:
            raise HTTPException(status_code=400, detail="Unsupported file format.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not parse data file: {str(e)}")

@app.post("/analyze")
async def analyze_data(
    file: Optional[UploadFile] = File(None),
    initial_prompt: Optional[str] = Form(None),
    topic_input: Optional[str] = Form(None)
):
    try:
        # Check if topic_input matches a Predetermined Blueprint (skip if user gave a custom prompt)
        if not file and topic_input and not (initial_prompt and initial_prompt.strip()):
            matched_bp = _match_predetermined_blueprint(topic_input)
            if matched_bp:
                matched_bp["scenes"] = _normalize_scenes(matched_bp.get("scenes", []))
                validated = StoryboardModel.model_validate(matched_bp)
                return validated.model_dump()

        if file:
            raw_filename = file.filename or "Uploaded Document"
            video_title = os.path.splitext(raw_filename)[0].replace("_", " ").replace("-", " ").title()
            contents = await file.read()
            if len(contents) > MAX_FILE_SIZE:
                raise HTTPException(status_code=413, detail="File too large. Max 10MB allowed.")
            file_ext = os.path.splitext(file.filename)[1].lower()

            # If user uploads the Annual Budget Playbook .docx, route to Predetermined Blueprint
            if file_ext == '.docx' and _match_predetermined_blueprint(raw_filename):
                matched_bp = _match_predetermined_blueprint(raw_filename)
                matched_bp["scenes"] = _normalize_scenes(matched_bp.get("scenes", []))
                validated = StoryboardModel.model_validate(matched_bp)
                return validated.model_dump()

            if file_ext in ['.xls', '.xlsx']:
                df = pd.read_excel(io.BytesIO(contents))
                input_data = f"Corporate Data:\n{df.to_csv(index=False)}"
            elif file_ext == '.csv':
                df = pd.read_csv(io.BytesIO(contents))
                input_data = f"Corporate Data:\n{df.to_csv(index=False)}"
            elif file_ext == '.json':
                data = json.loads(contents.decode('utf-8'))
                is_direct_storyboard = (
                    "video_metadata" in data
                    or (
                        "scenes" in data
                        and any(
                            "top_kpi_controls" in s or s.get("type") in EXPLAINER_SCENE_TYPES
                            for s in data.get("scenes", [])
                            if isinstance(s, dict)
                        )
                    )
                )
                if is_direct_storyboard:
                    converted = _convert_contract_to_storyboard(data)
                    converted["scenes"] = _normalize_scenes(converted.get("scenes", []))
                    validated = StoryboardModel.model_validate(converted)
                    return validated.model_dump()
                input_data = f"Document Data (JSON):\n{json.dumps(data, indent=2)}"
            elif file_ext == '.pdf':
                reader = PyPDF2.PdfReader(io.BytesIO(contents))
                text = "\n".join([page.extract_text() or "" for page in reader.pages])
                input_data = f"Document Content:\n{text}"
            elif file_ext == '.docx':
                doc = docx.Document(io.BytesIO(contents))
                text = "\n".join([para.text for para in doc.paragraphs])
                input_data = f"Document Content:\n{text}"
            elif file_ext == '.txt':
                input_data = f"Document Content:\n{contents.decode('utf-8')}"
            else:
                raise HTTPException(status_code=400, detail="Unsupported file format.")
        else:
            video_title = topic_input or "Enterprise Playbook"
            if topic_input:
                input_data = f"Topic to explain: {topic_input}"
            else:
                raise HTTPException(status_code=400, detail="Must provide either a file or a topic_input")

        brand_source = topic_input or initial_prompt or (file.filename if file else "") or ""
        brand = _detect_brand(brand_source)
        if brand:
            input_data = f"[Company: {brand['name']} | Industry: {brand['industry']}] " + input_data

        is_spreadsheet = bool(
            file and os.path.splitext(file.filename or "")[1].lower() in (".xls", ".xlsx", ".csv")
        )
        plan = _infer_prompt_plan(video_title, initial_prompt, is_spreadsheet=is_spreadsheet)

        researcher_prompt = PromptTemplate(
            input_variables=["input_data", "initial_prompt", "scene_count_instruction", "layout_instruction"],
            template=RESEARCHER_PROMPT_TEMPLATE
        )
        script = await _invoke_with_retry(researcher_prompt, {
            "input_data": input_data,
            "initial_prompt": initial_prompt or "None",
            "scene_count_instruction": plan["scene_count_instruction"],
            "layout_instruction": plan["layout_instruction"],
        })

        director_prompt = ChatPromptTemplate.from_messages([
            ("system", VISUAL_DIRECTOR_PROMPT_TEMPLATE),
            ("user", "{script}")
        ])
        raw_res = await _invoke_with_retry(director_prompt, {
            "script": script,
            "scene_count_instruction": plan["scene_count_instruction"],
            "layout_instruction": plan["layout_instruction"],
        })
        cleaned = _strip_markdown_fences(str(raw_res))
        parsed = json.loads(cleaned)

        if isinstance(parsed, list):
            scenes = _normalize_scenes(parsed)
            total_dur = sum(s.get("durationInSeconds", 14) for s in scenes)
            storyboard_data = {
                "video": {"title": video_title, "duration": total_dur, "fps": 30, "width": 1920, "height": 1080},
                "style": DEFAULT_STYLE.copy(),
                "scenes": scenes
            }
        elif isinstance(parsed, dict):
            storyboard_data = _convert_contract_to_storyboard(parsed)
            storyboard_data["scenes"] = _normalize_scenes(storyboard_data.get("scenes", []))
        else:
            raise Exception("AI returned an invalid JSON structure.")

        if brand:
            storyboard_data["style"].update(brand["colors"])
            storyboard_data["style"]["fontFamily"] = brand.get("fontFamily", "Inter")
            storyboard_data["style"]["companyWatermark"] = brand.get("watermark", "")

        validated = StoryboardModel.model_validate(storyboard_data)
        return validated.model_dump()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis pipeline error: {e}")

# ── Endpoint: /approve ────────────────────────────────────────

@app.post("/approve")
async def approve_storyboard(storyboard_data: dict, quality: str = "high", render: bool = True):
    import logging
    logger = logging.getLogger("uvicorn.error")
    
    try:
        storyboard_data = _convert_contract_to_storyboard(storyboard_data)
        if "scenes" in storyboard_data:
            storyboard_data["scenes"] = _normalize_scenes(storyboard_data["scenes"])

        try:
            StoryboardModel.model_validate(storyboard_data)
        except ValidationError as e:
            logger.error(f"Storyboard validation failed: {e}")
            raise HTTPException(status_code=422, detail=f"Invalid storyboard schema: {e}")

        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        absolute_public_dir = os.path.join(project_root, "public")
        os.makedirs(absolute_public_dir, exist_ok=True)
        _cleanup_old_audio(absolute_public_dir)

        scenes = storyboard_data.get("scenes", [])
        generated_count = 0
        for scene in scenes:
            scene_id = scene.get("id")
            narration = scene.get("narration")
            if scene_id is not None and narration:
                audio_path = os.path.join(absolute_public_dir, f"scene_{scene_id}.mp3")
                await generate_edge_audio(scene, narration, audio_path)
                generated_count += 1

        # Recalculate total video duration after audio sync
        if "video" in storyboard_data and isinstance(storyboard_data["video"], dict):
            storyboard_data["video"]["duration"] = round(
                sum(float(s.get("durationInSeconds", 15.0)) for s in scenes), 1
            )

        absolute_storyboard_path = os.path.join(project_root, "src", "data", "storyboard.json")
        os.makedirs(os.path.dirname(absolute_storyboard_path), exist_ok=True)

        def remove_nans(obj):
            if isinstance(obj, float) and math.isnan(obj):
                return None
            elif isinstance(obj, dict):
                return {k: remove_nans(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [remove_nans(i) for i in obj]
            return obj

        cleaned_storyboard = remove_nans(storyboard_data)
        with open(absolute_storyboard_path, "w", encoding="utf-8") as f:
            json.dump(cleaned_storyboard, f, indent=2)

        # Render fresh MP4 so /download/latest and the UI player always serve the new video
        render_info = None
        if render:
            try:
                render_info = await asyncio.to_thread(_render_remotion_video, project_root, quality)
            except Exception as render_err:
                logger.error(f"Remotion MP4 render failed: {render_err}")
                raise HTTPException(status_code=500, detail=f"Video render failed: {render_err}")

        response_payload: dict[str, Any] = {
            "status": "success",
            "message": f"Storyboard approved! {generated_count} audio track(s) generated.",
            "total_duration_seconds": storyboard_data.get("video", {}).get("duration"),
        }
        if render_info:
            response_payload["message"] = (
                f"Video rendered successfully! {generated_count} audio track(s) generated."
            )
            response_payload["video_id"] = render_info["video_id"]
            response_payload["video_filename"] = render_info["filename"]
            response_payload["video_url"] = f"/download/{render_info['filename']}"
            response_payload["latest_url"] = "/download/latest"

        return response_payload
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error approving storyboard: {str(e)}")

# ── Endpoint: /edit ───────────────────────────────────────────

@app.post("/edit")
async def edit_storyboard(payload: dict):
    try:
        storyboard_data = payload.get("storyboard")
        instruction = payload.get("instruction")
        if not storyboard_data or not instruction:
            raise HTTPException(status_code=400, detail="Both 'storyboard' and 'instruction' are required.")

        prompt = PromptTemplate(
            input_variables=["instruction", "storyboard"],
            template="""
You are an expert video producer. Update the Remotion storyboard JSON based on this instruction:
"{instruction}"

Current Storyboard JSON:
{storyboard}

Maintain the exact same JSON structure (including `top_kpi_controls`, `main_chart`, `side_insight_panel`, and `blueprint_steps` if present).
Return ONLY the updated full JSON object, with no markdown fences.
"""
        )
        raw_json = await _invoke_with_retry(prompt, {
            "instruction": instruction,
            "storyboard": json.dumps(storyboard_data, indent=2)
        })
        cleaned = _strip_markdown_fences(raw_json)
        updated = json.loads(cleaned)
        updated = _convert_contract_to_storyboard(updated)
        updated["scenes"] = _normalize_scenes(updated.get("scenes", []))
        validated = StoryboardModel.model_validate(updated)
        return validated.model_dump()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Editing error: {e}")

@app.get("/fetch-broll")
async def fetch_broll(query: str):
    pexels_key = os.getenv("PEXELS_API_KEY") or os.getenv("PEXEL_API_KEY")
    if not pexels_key:
        raise HTTPException(status_code=500, detail="Pexels API key not configured.")
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                "[https://api.pexels.com/videos/search](https://api.pexels.com/videos/search)",
                headers={"Authorization": pexels_key},
                params={"query": query, "per_page": 5, "orientation": "landscape"}
            )
            response.raise_for_status()
            data = response.json()
            videos = []
            for video in data.get("videos", []):
                files = video.get("video_files", [])
                hd_files = [f for f in files if f.get("quality") == "hd"]
                best_file = hd_files[0] if hd_files else files[0]
                videos.append({
                    "id": video["id"],
                    "image": video["image"],
                    "url": best_file["link"],
                    "duration": video["duration"]
                })
            return {"videos": videos}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch B-roll: {e}")

NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}

@app.get("/download/latest")
async def download_latest_video():
    out_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
    if not os.path.exists(out_dir):
        raise HTTPException(status_code=404, detail="No output directory found.")
    mp4_files = glob.glob(os.path.join(out_dir, "*.mp4"))
    if not mp4_files:
        raise HTTPException(status_code=404, detail="No generated videos found.")
    latest_file = max(mp4_files, key=os.path.getmtime)
    return FileResponse(
        path=latest_file,
        media_type="video/mp4",
        filename=os.path.basename(latest_file),
        headers=NO_CACHE_HEADERS,
    )

@app.get("/download/{filename}")
async def download_specific_video(filename: str):
    safe_name = os.path.basename(filename)
    if not safe_name.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Only .mp4 files can be downloaded.")
    out_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
    file_path = os.path.join(out_dir, safe_name)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Requested video not found.")
    return FileResponse(
        path=file_path,
        media_type="video/mp4",
        filename=safe_name,
        headers=NO_CACHE_HEADERS,
    )

static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)

@app.get("/share/{vid_id}")
async def share_route(vid_id: str):
    return FileResponse(os.path.join(static_dir, "index.html"))

app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

# ── Direct CLI Runner for Blueprint + TTS Generation ─────────

if __name__ == "__main__":
    should_render = "--render" in sys.argv
    quality = "fast" if "--fast" in sys.argv else "high"

    if "--email" in sys.argv:
        idx = sys.argv.index("--email")
        if idx + 1 >= len(sys.argv):
            raise SystemExit("Usage: python backend/main.py --email <path/to/email.txt> [--render] [--fast]")
        email_path = sys.argv[idx + 1]
        with open(email_path, "r", encoding="utf-8") as ef:
            raw_email = ef.read()

        print("[TRACK A - GEMINI] Converting raw HR email -> 4-Scene JSON...")
        payload = generate_explainer_json(raw_email, llm_fn=_call_gemini_json)

        out_json = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "src", "data", "explainer_generated.json")
        )
        os.makedirs(os.path.dirname(out_json), exist_ok=True)
        with open(out_json, "w", encoding="utf-8") as of:
            json.dump(payload, of, indent=2)
        print(f"[TRACK A - SAVED] {out_json}")

        print(f"[TRACK B] Generating TTS & Storyboard (render={should_render}, quality={quality})...")
        res = asyncio.run(approve_storyboard(payload, quality=quality, render=should_render))
        print(f"[SUCCESS] {res}")
    elif "--json" in sys.argv:
        idx = sys.argv.index("--json")
        if idx + 1 >= len(sys.argv):
            raise SystemExit("Usage: python backend/main.py --json <path/to/storyboard.json> [--render] [--fast]")
        json_path = sys.argv[idx + 1]
        with open(json_path, "r", encoding="utf-8") as jf:
            payload = json.load(jf)
        title = payload.get("video", {}).get("title", os.path.basename(json_path))
        print(f"[EXPLAINER ENGINE] Generating TTS & Storyboard for: {title} (render={should_render}, quality={quality})")
        res = asyncio.run(approve_storyboard(payload, quality=quality, render=should_render))
        print(f"[SUCCESS] {res}")
    else:
        blueprint_key = "annual_budget"
        if len(sys.argv) > 2 and sys.argv[1] == "--blueprint":
            blueprint_key = sys.argv[2]

        bp_payload = _match_predetermined_blueprint(blueprint_key) or PREDETERMINED_BLUEPRINTS["annual_budget"]
        print(f"[BLUEPRINT ENGINE] Generating TTS & Storyboard for: {bp_payload['video']['title']}")
        res = asyncio.run(approve_storyboard(bp_payload, quality=quality, render=should_render))
        print(f"[SUCCESS] {res}")