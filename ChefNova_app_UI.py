import html
import json
import os
import re
import sqlite3
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from pydantic import ValidationError

from app import mailer
from app.cooking import (
    deduction_rows,
    receipt_fingerprints,
    scale_recipe,
    servings_factor,
    shopping_lines,
    step_timers,
    step_visual,
)
from app.grocery_text import GROCERY_PARSER_PROMPT, split_lacking
from app.dish_photos import enabled as dish_photos_enabled
from app.dish_photos import cached_photo, prefetch
from app.ingredient_labels import label_ingredients
from app.meal_cost import money, price_from_line, recipe_cost, unit_cost_from_price, used_cost, week_summary
from app.product_labels import FIELD_NAMES, read_label
from app.recipe_recommendations import (
    GROQ_RECIPE_MODEL,
    RECIPE_MODEL,
    Constraints,
    label_fields,
    label_names,
    needs_labels,
    rank_recipes,
    recommend_recipes,
)
from app.receipt_extractor import (
    extract_receipt,
    extract_text_with_ocr,
    groq_chat_completion_with_schema_fallback,
    groq_extract_items_with_empty_retry,
)
from app.schemas import ReceiptExtraction
from app.shelf_life import estimated_expiry
from app.week_plan import plan_week
from app.storage import (
    ALL_LABEL_FIELDS,
    LABEL_FIELDS,
    LABEL_VALUES,
    LoginLockedError,
    PantryStore,
    StorageError,
    TokenError,
    recipe_key,
)
from app.storage_models import (
    CUISINE_CHOICES,
    DIET_CHOICES,
    MAX_MINUTES_CHOICES,
    NEED_CHOICES,
    PRIORITY_CHOICES,
    PantryItemCreate,
    PreferencesUpdate,
    ShoppingItemCreate,
    normalize_username,
)

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

try:
    from groq import Groq
except ImportError:
    Groq = None




st.set_page_config(page_title="ChefNova", page_icon="🍳", layout="wide")

# ---------- Visual system ----------
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,600;9..144,700&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
html, body, [class*="css"], .stApp, button, input, textarea { font-family: 'Plus Jakarta Sans', Inter, sans-serif; }
.stApp {
    background: linear-gradient(rgba(248,246,241,.91),rgba(248,246,241,.95)),
                url("https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=2200&q=85");
    background-size: cover;
    background-position: center;
    background-attachment: fixed;
    color: #202020;
}
[data-testid="stSidebar"] {
    background: rgba(255,255,255,.94);
    border-right: 1px solid #e3ded5;
    backdrop-filter: blur(12px);
}
[data-testid="stHeader"] { background: rgba(248,246,241,.75); }
[data-testid="stAppViewContainer"] { background: transparent; }
[data-testid="stMainBlockContainer"] { padding-top: 2.5rem; }
[data-testid="stSidebar"] > div:first-child { padding-top: 1.2rem; }

.brand { padding: 0 8px 24px; }
.brand-title { font-size: 25px; font-weight: 700; color: #171717; }
.brand-sub { font-size: 12px; color: #777; margin-top: 3px; }

.page-title { font-size: 31px; font-weight: 700; color: #171717; margin-bottom: 3px; letter-spacing: -.02em; }
.hero-accent { display: inline-block; width: 42px; height: 4px; border-radius: 20px; background: #c9794b; margin-bottom: 12px; }
.page-subtitle { color: #777; font-size: 14px; margin-bottom: 22px; }
.section-title { font-size: 19px; font-weight: 650; color: #202020; margin: 5px 0 13px; }

.card, .chat-card {
    background: rgba(255,255,255,.94);
    border: 1px solid rgba(224,219,209,.95);
    border-radius: 18px;
    padding: 20px;
    box-shadow: 0 8px 30px rgba(74,62,45,.07);
    backdrop-filter: blur(7px);
}

.recipe-card {
    background: rgba(255,255,255,.96);
    border: 1px solid rgba(224,219,209,.95);
    border-radius: 18px;
    overflow: hidden;
    box-shadow: 0 8px 28px rgba(74,62,45,.08);
    transition: transform .18s ease, box-shadow .18s ease;
}
.recipe-card:hover { transform: translateY(-3px); box-shadow: 0 12px 32px rgba(74,62,45,.12); }
.recipe-image {
    height: 118px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(135deg,#eee8dc,#d8c6ab);
    font-size: 48px;
}
.recipe-body { padding: 16px; }
.recipe-name { font-size: 17px; font-weight: 650; color: #202020; }
.recipe-meta { font-size: 12px; color: #777; margin: 6px 0 10px; }
.recipe-reason { font-size: 12px; color: #666; line-height: 1.45; margin-top: 8px; min-height: 50px; }
.score-badge {
    display: inline-block;
    padding: 5px 9px;
    border-radius: 999px;
    background: #f7e9df;
    color: #8d4d2d;
    font-size: 12px;
    font-weight: 700;
    margin-bottom: 8px;
}

.pill {
    display: inline-block;
    background: #f0efe9;
    color: #555;
    padding: 6px 10px;
    border-radius: 20px;
    margin: 0 5px 7px 0;
    font-size: 11px;
}
.small-note { font-size: 12px; color: #7c7c77; line-height: 1.55; }
.available {
    background: #f2f7f1;
    border: 1px solid #d5e3d1;
    color: #41613b;
    border-radius: 10px;
    padding: 11px;
    font-size: 13px;
    margin-bottom: 8px;
}
.missing {
    background: #fff5f0;
    border: 1px solid #efd4c7;
    color: #8a4a34;
    border-radius: 10px;
    padding: 11px;
    font-size: 13px;
    margin-bottom: 8px;
}
.status-cook {
    display:inline-block; padding:6px 10px; border-radius:999px;
    background:#eef7eb; color:#41613b; font-size:11px; font-weight:700;
}
.status-almost {
    display:inline-block; padding:6px 10px; border-radius:999px;
    background:#fff7e8; color:#8a6422; font-size:11px; font-weight:700;
}
.status-shop {
    display:inline-block; padding:6px 10px; border-radius:999px;
    background:#fff0eb; color:#8a4a34; font-size:11px; font-weight:700;
}

/* Compact microphone control */
[data-testid="stAudioInput"] {
    width: 52px !important;
    min-width: 52px !important;
    overflow: hidden !important;
    margin: 0 !important;
}
[data-testid="stAudioInput"] > div {
    width: 52px !important;
    min-width: 52px !important;
    overflow: hidden !important;
}

div.stButton > button {
    border-radius: 12px;
    min-height: 42px;
    font-weight: 600;
    transition: all .15s ease;
}

/* The page is light. Tab labels and typed fields were inheriting white theme text. */
[data-testid="stTabs"] button,
[data-testid="stTabs"] [data-baseweb="tab"],
[data-testid="stTabs"] [data-baseweb="tab"] p {
    color: #3a342c !important;
}
[data-testid="stTabs"] button[aria-selected="true"],
[data-testid="stTabs"] [aria-selected="true"],
[data-testid="stTabs"] [aria-selected="true"] p {
    color: #171717 !important;
}
[data-testid="stTextInput"] input,
[data-testid="stTextInput"] input:focus,
[data-testid="stTextArea"] textarea,
[data-baseweb="input"] input {
    color: #171717 !important;
    -webkit-text-fill-color: #171717 !important;
    background-color: #fffdf9 !important;
    caret-color: #171717 !important;
}
[data-testid="stTextInput"] input::placeholder,
[data-baseweb="input"] input::placeholder {
    color: #6f6a62 !important;
    -webkit-text-fill-color: #6f6a62 !important;
    opacity: 1 !important;
}
[data-testid="stTextInput"] label,
[data-testid="stTextInput"] label p,
[data-testid="stWidgetLabel"],
[data-testid="stWidgetLabel"] p {
    color: #202020 !important;
}
.pill-row { display:flex; align-items:center; gap:4px; flex-wrap:wrap; margin-top:8px; }
.pill-row .pill { margin:0; }
.soon-badge {
    display:inline-block; padding:4px 9px; border-radius:999px; margin-top:6px;
    background:#eef4e8; color:#41613b; font-size:11px; font-weight:700;
}
.rating-badge {
    display:inline-block; padding:4px 9px; border-radius:999px; margin:6px 0 0 4px;
    background:#fbeee6; color:#8d4d2d; font-size:11px; font-weight:700;
}
.step-card {
    background: rgba(255,255,255,.97); border: 1px solid #e3ded5; border-radius: 18px;
    padding: 26px 30px; font-size: 22px; line-height: 1.5; color: #202020;
    box-shadow: 0 8px 28px rgba(74,62,45,.08);
}
/* Cooking mode: where you are, what this step does, what it uses, and what comes next. */
.stepper { display: flex; flex-wrap: wrap; gap: 8px; margin: 6px 0 16px; }
.stepper .dot { width: 34px; height: 34px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    font-size: 14px; font-weight: 700; border: 2px solid #d9cbb8; color: #8a7f70; background: #fffdf9; }
.stepper .dot.done { background: #6E8B5E; border-color: #6E8B5E; color: #fff; }
.stepper .dot.now { background: #c9794b; border-color: #c9794b; color: #fff; transform: scale(1.12); }
.step-head { display: flex; align-items: center; gap: 14px; margin-bottom: 12px; }
.step-icon { width: 58px; height: 58px; border-radius: 16px; background: #F7E9DF; display: flex; align-items: center;
    justify-content: center; font-size: 30px; flex-shrink: 0; }
.step-action { font-size: 13px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: #9A4F25; }
.step-uses { margin-top: 14px; display: flex; flex-wrap: wrap; gap: 6px; }
.step-uses span { font-size: 14px; background: #E9F2E5; color: #41613B; border-radius: 999px; padding: 4px 12px; }
.up-next { margin-top: 12px; font-size: 14px; color: #7c7c77; }
.cook-photo img { width: 100%; height: 180px; object-fit: cover; border-radius: 18px; }
.recipe-image.photo { padding: 0; position: relative; overflow: hidden; }
.recipe-image.photo img { width: 100%; height: 100%; object-fit: cover; display: block; }
.recipe-image.photo span { position: absolute; left: 8px; bottom: 8px; font-size: 11px; color: #fff;
    background: rgba(0,0,0,.45); border-radius: 999px; padding: 2px 8px; }
/* Home's AI key card. */
.st-key-ai_keys_card { background: linear-gradient(135deg, #2A231E 0%, #4A3326 55%, #8F4A22 100%); border-radius: 22px;
    padding: 30px 34px 22px; box-shadow: 0 14px 36px rgba(74,48,26,.22); }
.st-key-ai_keys_card [data-testid="stWidgetLabel"] p { color: #F6EFE4 !important; font-weight: 600; }
.st-key-ai_keys_card [data-testid="stTooltipIcon"] svg { stroke: #E8C2A6; }
.keys-eyebrow { font-size: 12px; font-weight: 700; letter-spacing: .14em; color: #E8A275; }
.keys-title { font-size: 32px; font-weight: 750; color: #FBF5EE; margin-top: 6px; letter-spacing: -.02em; line-height: 1.15; }
.keys-sub { font-size: 15px; color: #E4DACC; margin-top: 8px; max-width: 680px; line-height: 1.5; }
.keys-steps { display: flex; gap: 12px; margin: 18px 0 16px; flex-wrap: wrap; }
.keys-steps div { flex: 1 1 200px; background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.14); border-radius: 14px;
    padding: 12px 14px; font-size: 13px; color: #F1E7DA; line-height: 1.45; }
.keys-steps b { display: inline-flex; width: 22px; height: 22px; border-radius: 50%; background: #E8A275; color: #2A231E;
    align-items: center; justify-content: center; font-size: 12px; margin-right: 8px; }
.st-key-ai_keys_card [data-testid="stLinkButton"] a { background: #FBF5EE; color: #2A231E; border: none; font-weight: 600; }
.keys-privacy { font-size: 12px; color: #D9C9B6; margin-top: 4px; }
.st-key-ai_keys_ok { background: rgba(233,242,229,.92); border: 1px solid #cfe0c6; border-radius: 16px; padding: 10px 16px; }
.keys-ok { font-size: 14px; color: #2F4A2A; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.keys-dot { width: 10px; height: 10px; border-radius: 50%; background: #4C8A3F; box-shadow: 0 0 0 4px rgba(76,138,63,.18); }

/* ==================== Theme: warm, modern kitchen ==================== */
:root {
    --ink: #1F1A17; --muted: #6B625A; --line: #EADFD2; --cream: #FBF7F1;
    --terra: #C8643B; --terra-dark: #A84F2B; --terra-soft: #FBEDE4;
    --sage: #5E7F55; --sage-soft: #EAF2E6; --saffron: #E9A23B;
    --shadow: 0 1px 2px rgba(60,40,20,.04), 0 10px 30px rgba(74,48,26,.07);
}
.stApp {
    background:
        radial-gradient(1100px 560px at 105% -8%, rgba(233,162,59,.20), transparent 62%),
        radial-gradient(900px 520px at -12% 108%, rgba(94,127,85,.16), transparent 60%),
        radial-gradient(700px 420px at 55% 35%, rgba(200,100,59,.05), transparent 70%),
        var(--cream);
    background-attachment: fixed;
    color: var(--ink);
}
[data-testid="stHeader"] { background: rgba(251,247,241,.72); backdrop-filter: blur(10px); }

/* Headings */
.page-title, .hero-title, .section-title, .recipe-name, .keys-title, .brand-title, .feat-title {
    font-family: 'Fraunces', Georgia, serif; letter-spacing: -.01em;
}
.page-title { font-size: 40px; font-weight: 650; line-height: 1.08; color: var(--ink); margin: 2px 0 6px; }
.page-subtitle { font-size: 15.5px; color: var(--muted); line-height: 1.55; max-width: 760px; margin-bottom: 26px; }
.section-title { font-size: 22px; font-weight: 600; color: var(--ink); }
.ph { margin-bottom: 4px; }
.ph-eyebrow { display: inline-flex; align-items: center; gap: 8px; font-size: 12px; font-weight: 800; letter-spacing: .14em;
    text-transform: uppercase; color: var(--terra-dark); background: var(--terra-soft); border-radius: 999px; padding: 5px 12px; }

/* Sidebar */
[data-testid="stSidebar"] { background: rgba(255,253,250,.86); border-right: 1px solid var(--line); backdrop-filter: blur(14px); }
.brand { display: flex; align-items: center; gap: 12px; padding: 4px 6px 18px; }
.brand-mark { width: 44px; height: 44px; border-radius: 14px; display: flex; align-items: center; justify-content: center;
    font-size: 24px; background: linear-gradient(135deg, #E9A23B, #C8643B); box-shadow: 0 8px 18px rgba(200,100,59,.30); }
.brand-title { font-size: 26px; font-weight: 700; color: var(--ink); line-height: 1; }
.brand-sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
.nav-label { font-size: 11px; font-weight: 800; letter-spacing: .14em; color: #A0948A; margin: 14px 8px 6px; }
[class*="st-key-nav_"] div.stButton > button {
    background: transparent; border: none; color: #3B332D; box-shadow: none; justify-content: flex-start;
    min-height: 40px; padding: 0 12px; border-radius: 12px; font-weight: 600;
}
[class*="st-key-nav_"] div.stButton > button > div { justify-content: flex-start; }
[class*="st-key-nav_"] div.stButton > button:hover { background: var(--terra-soft); color: var(--terra-dark); }
.st-key-nav_logout div.stButton > button { color: var(--muted); font-weight: 500; }
.side-status { background: #fff; border: 1px solid var(--line); border-radius: 16px; padding: 14px 16px; font-size: 13px;
    color: var(--muted); line-height: 1.6; box-shadow: var(--shadow); }
.side-status b { color: var(--ink); }

/* Buttons */
div.stButton > button, [data-testid="stFormSubmitButton"] button, [data-testid="stDownloadButton"] button {
    border-radius: 12px; min-height: 42px; font-weight: 650; transition: all .15s ease;
}
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"] {
    background: #fff; color: var(--ink); border: 1px solid var(--line); box-shadow: 0 1px 2px rgba(60,40,20,.05);
}
[data-testid="stBaseButton-secondary"]:hover, [data-testid="stBaseButton-secondaryFormSubmit"]:hover {
    background: var(--terra-soft); color: var(--terra-dark); border-color: #EBC3AA;
}
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {
    background: linear-gradient(135deg, #DB7A43, #C0532E); color: #fff; border: none;
    box-shadow: 0 8px 18px rgba(200,100,59,.28);
}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {
    background: linear-gradient(135deg, #C96A36, #A84F2B); color: #fff; transform: translateY(-1px);
}

/* Cards, containers, tabs, inputs */
.card, .chat-card, .recipe-card { border: 1px solid var(--line); border-radius: 22px; box-shadow: var(--shadow); background: rgba(255,255,255,.92); }
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stExpander"] details {
    border-color: var(--line) !important; border-radius: 20px !important; background: rgba(255,255,255,.82);
    box-shadow: var(--shadow);
}
[data-testid="stExpander"] summary { font-weight: 600; }
[data-baseweb="tab-list"] { gap: 6px; border-bottom: 1px solid var(--line); }
[data-baseweb="tab"] { border-radius: 12px 12px 0 0; padding: 8px 14px !important; }
[data-baseweb="tab-highlight"] { background-color: var(--terra) !important; height: 3px !important; border-radius: 3px; }
[data-testid="stTextInput"] [data-baseweb="input"], [data-testid="stTextArea"] [data-baseweb="textarea"],
[data-testid="stNumberInput"] [data-baseweb="input"], [data-baseweb="select"] > div {
    border-radius: 12px !important; border-color: var(--line) !important;
}
[data-testid="stTextInput"] [data-baseweb="input"]:focus-within, [data-testid="stTextArea"] [data-baseweb="textarea"]:focus-within {
    border-color: var(--terra) !important; box-shadow: 0 0 0 3px rgba(200,100,59,.15);
}
[data-testid="stBaseButton-pills"], [data-testid="stBaseButton-pillsActive"] { border-radius: 999px; font-weight: 600; }
[data-testid="stBaseButton-pills"] { background: #fff; border: 1px solid var(--line); color: #3B332D; }
[data-testid="stBaseButton-pillsActive"] { background: var(--terra-soft); border: 1px solid var(--terra); color: var(--terra-dark); }
.pill { background: #fff; border: 1px solid var(--line); color: var(--muted); font-weight: 600; }

/* Recipe cards */
.recipe-image { height: 170px; }
.recipe-name { font-size: 21px; font-weight: 600; line-height: 1.2; }
.recipe-body { padding: 18px 18px 16px; }
.score-badge { background: var(--terra-soft); color: var(--terra-dark); }

/* Home */
.hero { position: relative; overflow: hidden; border-radius: 28px; padding: 38px 40px 34px;
    background: linear-gradient(120deg, rgba(255,255,255,.96) 0%, rgba(255,250,244,.94) 55%, rgba(251,237,228,.95) 100%);
    border: 1px solid var(--line); box-shadow: 0 18px 50px rgba(74,48,26,.10); }
.hero-greet { font-size: 14px; font-weight: 700; color: var(--terra-dark); }
.hero-title { font-size: 52px !important; font-weight: 650 !important; line-height: 1.03 !important; color: var(--ink) !important;
    margin-top: 10px !important; max-width: 640px; }
.hero-title .hl { color: var(--terra); font-style: italic; }
.hero-sub { font-size: 16px; color: var(--muted); line-height: 1.55; margin-top: 14px; max-width: 560px; }
.hero-stats { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 20px; }
.hero-stats span { font-size: 13px; font-weight: 650; background: #fff; border: 1px solid var(--line); border-radius: 999px;
    padding: 7px 13px; color: #3B332D; }
.hero-stats span.ok { background: var(--sage-soft); border-color: #CFE0C6; color: #35512F; }
.hero-stats span.warn { background: #FFF4E2; border-color: #F1D9AE; color: #7A5314; }
.hero-art { position: absolute; right: 26px; top: 50%; transform: translateY(-50%); width: 300px; }
.hero { padding-right: 350px; }
.ask-label { font-family: 'Fraunces', Georgia, serif; font-size: 21px; font-weight: 600; margin: 22px 0 6px; color: var(--ink); }
.feat-icon { width: 48px; height: 48px; border-radius: 15px; display: flex; align-items: center; justify-content: center;
    font-size: 24px; background: var(--terra-soft); }
.feat-icon.g { background: var(--sage-soft); } .feat-icon.y { background: #FFF1D8; }
.feat-title { font-size: 20px; font-weight: 600; margin-top: 12px; color: var(--ink); }
@media (max-width: 1100px) { .hero-art { display: none; } .hero { padding-right: 40px; } }
@media (max-width: 640px) {
    .page-title { font-size: 30px; }
    .hero { padding: 24px 20px 22px; border-radius: 22px; }
    .hero-title { font-size: 34px !important; }
    .ph-eyebrow { font-size: 11px; }
}

/* Sign-in screen */
.auth-story { padding: 28px 8px 0; }
.auth-title { font-family: 'Fraunces', Georgia, serif; font-size: 50px; font-weight: 650; line-height: 1.05; color: var(--ink);
    margin-top: 34px; letter-spacing: -.01em; }
.auth-title .hl { color: var(--terra); font-style: italic; }
.auth-sub { font-size: 16px; color: var(--muted); line-height: 1.6; margin-top: 14px; max-width: 520px; }
.auth-points { display: grid; gap: 10px; margin-top: 26px; max-width: 520px; }
.auth-points div { display: flex; align-items: center; gap: 12px; background: rgba(255,255,255,.8); border: 1px solid var(--line);
    border-radius: 16px; padding: 12px 14px; font-size: 14px; color: #3B332D; box-shadow: var(--shadow); }
.auth-points span { width: 36px; height: 36px; border-radius: 12px; background: var(--terra-soft); display: flex;
    align-items: center; justify-content: center; font-size: 18px; flex-shrink: 0; }
.auth-form-title { font-family: 'Fraunces', Georgia, serif; font-size: 30px; font-weight: 650; color: var(--ink);
    margin: 40px 0 4px; line-height: 1.2; }
.auth-form-sub { font-size: 14px; color: var(--muted); margin-bottom: 12px; }
@media (max-width: 640px) { .auth-title { font-size: 34px; margin-top: 18px; } .auth-points { display: none; } .auth-form-title { margin-top: 10px; } }
/* The quick navigation bar is for phones, where the sidebar is folded away. */
.st-key-mobile_nav { display: none; }
@media (max-width: 640px) {
    .st-key-mobile_nav { display: block; position: sticky; top: 3.75rem; z-index: 50; background: rgba(248,246,241,.97);
        padding: 6px 0 4px; margin-bottom: 6px; }
    [data-testid="stMainBlockContainer"] { padding: 4rem 0.9rem 4rem; }
    .page-title { font-size: 25px; }
    .page-subtitle { font-size: 13px; margin-bottom: 14px; }
    .hero-title { font-size: 26px !important; }
    .st-key-ai_keys_card { padding: 22px 18px 16px; }
    .keys-title { font-size: 25px; }
    .card, .chat-card { padding: 16px !important; border-radius: 16px; }
    .recipe-card:hover { transform: none; }
    .recipe-reason { min-height: 0; }
    .step-card { padding: 20px 18px; font-size: 20px; }
    .step-icon { width: 48px; height: 48px; font-size: 26px; }
    div.stButton > button, [data-testid="stFormSubmitButton"] button { min-height: 46px; }
    [data-testid="stCheckbox"] label { min-height: 40px; align-items: center; }
    .cook-photo img { height: 140px; }
}
</style>
""",
    unsafe_allow_html=True,
)


# ---------- Demo data ----------
DEFAULT_INVENTORY = [
    {"Ingredient": "Rice", "Quantity": 2, "Unit": "cups"},
    {"Ingredient": "Chickpeas", "Quantity": 2, "Unit": "cans"},
    {"Ingredient": "Spinach", "Quantity": 1, "Unit": "bag"},
    {"Ingredient": "Tomatoes", "Quantity": 4, "Unit": "count"},
    {"Ingredient": "Greek Yogurt", "Quantity": 1, "Unit": "container"},
    {"Ingredient": "Garlic", "Quantity": 1, "Unit": "bulb"},
]

# Original demo recipes. Ranking does not read this list; the configured AI provider proposes recipes.
RECIPE_DB = [
    {
        "id": "spinach_chickpea_bowl",
        "title": "Spinach Chickpea Rice Bowl",
        "emoji": "🥗",
        "time": 18,
        "protein": 24,
        "diet": "Vegetarian",
        "cuisine": "Mediterranean",
        "tags": ["High protein", "Pantry-friendly"],
        "ingredients": ["Rice", "Chickpeas", "Spinach", "Tomatoes", "Garlic", "Greek Yogurt"],
        "instructions": [
            "Sauté chopped garlic and tomatoes for 3–4 minutes.",
            "Add chickpeas, salt, pepper, and your preferred seasoning.",
            "Fold in spinach until just wilted.",
            "Serve over warm rice and finish with Greek yogurt.",
        ],
        "substitutions": {"Spinach": "kale or another leafy green", "Greek Yogurt": "plain yogurt or a dairy-free yogurt"},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "creamy_chickpea_curry",
        "title": "Creamy Spinach Chickpea Curry",
        "emoji": "🍛",
        "time": 20,
        "protein": 22,
        "diet": "Vegetarian",
        "cuisine": "Indian",
        "tags": ["High protein", "One pot"],
        "ingredients": ["Chickpeas", "Spinach", "Tomatoes", "Garlic", "Greek Yogurt", "Rice"],
        "instructions": [
            "Cook garlic and tomatoes until softened.",
            "Add chickpeas and curry spices, then simmer briefly.",
            "Stir in spinach until wilted.",
            "Remove from high heat, fold in yogurt, and serve with rice.",
        ],
        "substitutions": {"Spinach": "kale", "Greek Yogurt": "coconut yogurt"},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "garlic_tomato_chickpea_rice",
        "title": "Garlic Tomato Chickpea Rice",
        "emoji": "🍚",
        "time": 17,
        "protein": 18,
        "diet": "Vegan",
        "cuisine": "Mediterranean",
        "tags": ["Quick", "Vegan"],
        "ingredients": ["Rice", "Chickpeas", "Tomatoes", "Garlic"],
        "instructions": [
            "Sauté garlic in a lightly oiled pan.",
            "Add tomatoes and cook until they break down slightly.",
            "Stir in chickpeas and cooked rice.",
            "Season and cook for another 2–3 minutes before serving.",
        ],
        "substitutions": {},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "yogurt_chickpea_bowl",
        "title": "Garlic Yogurt Chickpea Bowl",
        "emoji": "🥣",
        "time": 12,
        "protein": 21,
        "diet": "Vegetarian",
        "cuisine": "Mediterranean",
        "tags": ["Fast", "High protein"],
        "ingredients": ["Chickpeas", "Greek Yogurt", "Tomatoes", "Garlic"],
        "instructions": [
            "Mix Greek yogurt with finely chopped garlic, salt, and pepper.",
            "Warm chickpeas and chopped tomatoes in a pan.",
            "Spoon the yogurt sauce into a bowl and add the warm chickpeas.",
            "Finish with herbs or chili flakes if available.",
        ],
        "substitutions": {"Greek Yogurt": "plain yogurt or dairy-free yogurt"},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "tomato_garlic_rice",
        "title": "Tomato Garlic Rice",
        "emoji": "🍅",
        "time": 12,
        "protein": 8,
        "diet": "Vegan",
        "cuisine": "Asian",
        "tags": ["Very fast", "Few ingredients"],
        "ingredients": ["Rice", "Tomatoes", "Garlic"],
        "instructions": [
            "Sauté garlic until fragrant.",
            "Add chopped tomatoes and cook until softened.",
            "Add cooked rice and toss until evenly coated.",
            "Season to taste and serve hot.",
        ],
        "substitutions": {},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "spicy_chickpea_rice",
        "title": "Spicy Chickpea Tomato Rice",
        "emoji": "🌶️",
        "time": 16,
        "protein": 19,
        "diet": "Vegan",
        "cuisine": "Indian",
        "tags": ["Spicy", "Quick"],
        "ingredients": ["Rice", "Chickpeas", "Tomatoes", "Garlic"],
        "instructions": [
            "Sauté garlic with chili flakes or chili powder.",
            "Add tomatoes and cook into a quick sauce.",
            "Add chickpeas and rice, then toss well.",
            "Adjust spice level and serve immediately.",
        ],
        "substitutions": {},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "chickpea_spinach_salad",
        "title": "Chickpea Spinach Tomato Salad",
        "emoji": "🥬",
        "time": 10,
        "protein": 17,
        "diet": "Vegan",
        "cuisine": "Mediterranean",
        "tags": ["No-cook", "Fresh"],
        "ingredients": ["Chickpeas", "Spinach", "Tomatoes"],
        "instructions": [
            "Rinse and drain chickpeas.",
            "Combine chickpeas, spinach, and chopped tomatoes.",
            "Season with salt, pepper, and any preferred dressing.",
            "Toss and serve immediately.",
        ],
        "substitutions": {"Spinach": "mixed greens or kale"},
        "source": "ChefNova curated demo recipe dataset",
    },
    {
        "id": "creamy_tomato_rice",
        "title": "Creamy Tomato Yogurt Rice",
        "emoji": "🍲",
        "time": 15,
        "protein": 12,
        "diet": "Vegetarian",
        "cuisine": "Indian",
        "tags": ["Comfort food", "Quick"],
        "ingredients": ["Rice", "Tomatoes", "Greek Yogurt", "Garlic"],
        "instructions": [
            "Cook garlic and tomatoes until soft.",
            "Fold in cooked rice and warm through.",
            "Lower the heat and mix in Greek yogurt.",
            "Season gently and serve warm.",
        ],
        "substitutions": {"Greek Yogurt": "plain yogurt"},
        "source": "ChefNova curated demo recipe dataset",
    },
]


# ---------- Session state ----------
def init_state():
    defaults = {
        "page": "Home",
        "confirmed": False,
        "request": "",
        "review_items": [],
        "messages": [],
        "selected_recipe_id": None,
        "temporary_exclusions": [],
        "conversation_max_time": None,
        "conversation_keywords": [],
        "last_inventory_audio_hash": None,
        "last_refine_audio_hash": None,
        "feedback": {},
        "gemini_api_key": "",
        "groq_api_key": "",
        "receipt_extraction_source": None,
        "receipt_ocr_text": None,
        "recommendation_candidates": None,
        "recommendation_error": None,
        "recommendation_notice": None,
        "selected_recipe": None,
        "servings_wanted": None,
        "cook_step": 0,
        "lacking_items": [],
        "receipt_fingerprints": [],
        "receipt_seen_at": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


init_state()


# ---------- Helpers ----------
def normalize_name(name):
    return re.sub(r"\s+", " ", str(name).strip()).lower()


def inventory_names(include_temporary_exclusions=False):
    names = {normalize_name(item["Ingredient"]) for item in st.session_state.inventory if str(item.get("Ingredient", "")).strip()}
    if include_temporary_exclusions:
        names -= {normalize_name(x) for x in st.session_state.temporary_exclusions}
    return names


def clean_number(value, fallback=1):
    try:
        numeric = float(value)
        return int(numeric) if numeric.is_integer() else numeric
    except (TypeError, ValueError):
        return fallback


def save_pantry(save, rows):
    """Run one store write. On failure, show why and return False with nothing saved."""
    try:
        save(st.session_state.profile, [PantryItemCreate(**row) for row in rows])
    except SAVE_ERRORS as exc:
        st.error(f"Nothing was saved. {describe_save_error(exc)}")
        return False
    st.session_state.confirmed = False
    return True


def describe_save_error(exc):
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        return f"{field}: {first['msg']}" if field else first["msg"]
    return str(exc)


def clean_date(value):
    """A date from a table cell (date, Timestamp, ISO text, or blank), or None."""
    if value is None or value == "" or (isinstance(value, float) and value != value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "date") and callable(value.date):
        try:
            return value.date()
        except (TypeError, ValueError):
            return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def merge_inventory_items(items):
    rows = []
    for item in items:
        ingredient = str(item.get("Ingredient", "")).strip()
        if not ingredient:
            continue
        quantity = clean_number(item.get("Quantity", 1), 1)
        rows.append(
            {
                "name": ingredient.title(),
                "quantity": quantity,
                "unit": str(item.get("Unit", "count") or "count").strip(),
                "expires_on": clean_date(item.get("Expires")),
                # The receipt line's price covers the whole row; the pantry keeps it per unit.
                "unit_cost": unit_cost_from_price(item.get("Price"), quantity),
            }
        )
    return save_pantry(store.add_items, rows)


def clean_cost(value):
    """A unit cost from a table cell: a non-negative number, or None when blank or not a number."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 6) if number >= 0 and number == number else None


def with_expiry_estimates(items):
    """Fill a blank Expires with a typical shelf life the user can change; say it is an estimate."""
    for item in items:
        if clean_date(item.get("Expires")) is None:
            estimate = estimated_expiry(item.get("Ingredient", ""), item.get("Unit") or "")
            item["Expires"] = estimate
            if estimate is not None:
                reason = str(item.get("Review Reason") or "").strip()
                item["Review Reason"] = (reason + " " if reason else "") + "Expiry is an estimate."
    return items


def drop_lacking(items, text):
    """Remove items the user said they do not have; remember them for the shopping list."""
    kept, lacking = split_lacking(items, text)
    st.session_state.lacking_items = lacking
    return kept


def extract_groceries_from_text(text, gemini_api_key=None, groq_api_key=None):
    """Groq-first grocery structuring with Gemini as fallback."""
    text = (text or "").strip()
    if not text:
        return None, "No grocery text was provided."

    prompt = GROCERY_PARSER_PROMPT.replace("{text}", text)

    errors = []
    # PRIMARY: Groq. Grocery structuring does not require a reasoning-heavy call.
    if groq_api_key and Groq is not None:
        try:
            started = time.perf_counter()
            client = Groq(api_key=groq_api_key, timeout=20.0)
            typed_messages = [
                {
                    "role": "system",
                    "content": (
                        "Extract grocery items from the user's text. "
                        "Never invent missing fields. Return every explicitly "
                        "mentioned grocery item, even when quantity is unknown. "
                        "Return valid JSON only."
                    ),
                },
                {"role": "user", "content": prompt},
            ]
            typed_retry_messages = [
                {
                    "role": "system",
                    "content": (
                        "Parse a user's grocery list into JSON. If any grocery items are mentioned, "
                        "the items array must contain each of them. Use null for unknown quantity, "
                        "unit, package size, or brand. Do not return an empty items array unless the "
                        "input contains no groceries. Return only a JSON object with an items array."
                    ),
                },
                {
                    "role": "user",
                    "content": "The prior attempt returned no items. Extract this list now:\n" + text,
                },
            ]
            extraction, response_mode = groq_extract_items_with_empty_retry(
                client,
                model="qwen/qwen3.8-27b",
                messages=typed_messages,
                retry_messages=typed_retry_messages,
                schema=ReceiptExtraction.model_json_schema(),
                task_label="typed/voice grocery structuring",
                max_completion_tokens=700,
                temperature=0,
                reasoning_effort="none",
            )
            print(f"[Groq typed-input] Response format used: {response_mode}")

            elapsed = time.perf_counter() - started
            st.session_state.last_grocery_extraction_time = elapsed

            items = []
            for item in extraction.items:
                items.append({
                    "Ingredient": item.name,
                    "Quantity": item.quantity,
                    "Unit": item.unit,
                    "Package Size": item.package_size,
                    "Brand": item.brand,
                    "Confidence": item.confidence,
                    "Needs Review": item.confidence < 0.80,
                    "Review Reason": "Low extraction confidence" if item.confidence < 0.80 else "",
                })
            return items, "groq"
        except Exception as exc:
            errors.append(f"Groq: {exc}")

    # FALLBACK: Gemini only if Groq failed or was unavailable.
    if gemini_api_key and genai is not None:
        try:
            started = time.perf_counter()
            client = genai.Client(
                api_key=gemini_api_key,
                http_options=types.HttpOptions(timeout=20000),
            )
            try:
                response = None
                for attempt in range(2):  # One retry only for transient deadline errors.
                    try:
                        response = client.models.generate_content(
                            model="gemini-3.8-flash",
                            contents=prompt,
                            config=types.GenerateContentConfig(
                                temperature=0,
                                response_mime_type="application/json",
                                response_schema=ReceiptExtraction,
                            ),
                        )
                        break
                    except Exception as exc:
                        message = str(exc).upper()
                        transient_deadline = (
                            "504" in message
                            or "DEADLINE_EXCEEDED" in message
                            or "DEADLINE EXPIRED" in message
                        )
                        if attempt == 0 and transient_deadline:
                            continue
                        raise
            finally:
                try:
                    client.close()
                except Exception:
                    pass

            extraction = (
                ReceiptExtraction.model_validate(response.parsed)
                if getattr(response, "parsed", None) is not None
                else ReceiptExtraction.model_validate_json(response.text)
            )
            if not extraction.items:
                raise RuntimeError("Gemini returned zero grocery items.")

            elapsed = time.perf_counter() - started
            st.session_state.last_grocery_extraction_time = elapsed

            items = []
            for item in extraction.items:
                items.append({
                    "Ingredient": item.name,
                    "Quantity": item.quantity,
                    "Unit": item.unit,
                    "Package Size": item.package_size,
                    "Brand": item.brand,
                    "Confidence": item.confidence,
                    "Needs Review": item.confidence < 0.80,
                    "Review Reason": "Low extraction confidence" if item.confidence < 0.80 else "",
                })
            return items, "gemini_fallback"
        except Exception as exc:
            errors.append(f"Gemini fallback: {exc}")

    if not gemini_api_key and not groq_api_key:
        return None, "Enter a Gemini or Groq API key first."
    return None, "AI grocery extraction failed. " + " | ".join(errors)

def parse_grocery_text(text):
    """Legacy deterministic parser retained as a fallback if AI extraction is unavailable."""
    if not text or not text.strip():
        return []

    number_words = {
        "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
        "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "twelve": 12,
    }
    unit_map = {
        "can": "cans", "cans": "cans", "bag": "bag", "bags": "bags",
        "cup": "cups", "cups": "cups", "container": "container",
        "containers": "containers", "bulb": "bulb", "bulbs": "bulbs",
        "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb",
        "gallon": "gallon", "gallons": "gallons", "oz": "oz",
        "ounce": "oz", "ounces": "oz", "dozen": "dozen", "count": "count",
    }

    text = re.sub(r"\b(i have|i bought|i got|add|we have|we bought)\b", "", text, flags=re.I)
    parts = [p.strip(" .") for p in re.split(r",|\band\b", text, flags=re.I) if p.strip(" .")]
    results = []
    for part in parts:
        part = re.sub(r"^(some|about)\s+", "", part.strip(), flags=re.I)
        tokens = part.split()
        qty = 1
        unit = "count"
        if tokens:
            first = tokens[0].lower()
            if re.fullmatch(r"\d+(?:\.\d+)?", first):
                qty = clean_number(first)
                tokens = tokens[1:]
            elif first in number_words:
                qty = number_words[first]
                tokens = tokens[1:]
        if tokens and tokens[0].lower() in unit_map:
            unit = unit_map[tokens[0].lower()]
            tokens = tokens[1:]
            if tokens and tokens[0].lower() == "of":
                tokens = tokens[1:]
        ingredient = " ".join(tokens).strip()
        if not ingredient:
            continue
        if qty == 1 and unit == "count" and ingredient.lower() in {"rice", "milk", "yogurt"}:
            unit = "item"
        results.append({"Ingredient": ingredient.title(), "Quantity": qty, "Unit": unit})
    return results


def speech_to_text(audio_file, groq_api_key=None):
    """Transcribe Streamlit microphone audio using Groq Whisper."""
    if audio_file is None:
        return None, None

    if not groq_api_key:
        return None, "Enter a Groq API key to use voice input."

    if Groq is None:
        return None, "Voice transcription requires the Groq Python package."

    try:
        audio_bytes = audio_file.getvalue()
        if not audio_bytes:
            return None, "No audio was captured. Please record your grocery list again."

        client = Groq(api_key=groq_api_key)
        transcription = client.audio.transcriptions.create(
            file=("chefnova_voice.webm", audio_bytes),
            model="whisper-large-v3-turbo",
            language="en",
            response_format="json",
            temperature=0,
            prompt=(
                "Grocery inventory dictation. Preserve food names, quantities, "
                "units, package sizes, and brands exactly when spoken."
            ),
        )

        transcript = (getattr(transcription, "text", None) or "").strip()
        if not transcript:
            return None, "Voice was captured, but Whisper returned an empty transcript."

        return transcript, None

    except Exception as exc:
        return None, f"Voice was captured, but Groq Whisper transcription failed: {exc}"


def prototype_receipt_extraction(filename):
    """Deprecated demo extractor kept for backward compatibility."""
    _ = filename
    return []


def validate_receipt_item(item):
    """Deterministic review checks for suspicious receipt extraction values."""
    warnings = []

    quantity = item.get("Quantity")
    unit = str(item.get("Unit") or "").strip().lower()
    package_size = str(item.get("Package Size") or "").strip().lower()
    confidence = item.get("Confidence")

    try:
        quantity_num = float(quantity) if quantity not in (None, "") else None
    except (TypeError, ValueError):
        quantity_num = None
        warnings.append("Quantity could not be interpreted as a number.")

    # Flag implausible weights/sizes rather than silently correcting them.
    weight_units = {"kg", "g", "lb", "lbs", "oz", "ounce", "ounces", "gram", "grams", "kilogram", "kilograms"}
    if unit in weight_units and quantity_num is not None:
        if unit in {"kg", "kilogram", "kilograms"} and quantity_num > 20:
            warnings.append("Unusually large weight; verify the receipt.")
        elif unit in {"g", "gram", "grams"} and quantity_num > 50000:
            warnings.append("Unusually large weight; verify the receipt.")
        elif unit in {"lb", "lbs"} and quantity_num > 100:
            warnings.append("Unusually large weight; verify the receipt.")
        elif unit in {"oz", "ounce", "ounces"} and quantity_num > 5000:
            warnings.append("Unusually large weight; verify the receipt.")

    if package_size:
        if re.search(r"(?:175|250|500)\s*kg", package_size):
            warnings.append("Package size looks implausibly large; verify the receipt.")

    if confidence not in (None, ""):
        try:
            if float(confidence) < 0.80:
                warnings.append("Low extraction confidence; verify this item.")
        except (TypeError, ValueError):
            warnings.append("Confidence value could not be interpreted.")

    return " ".join(warnings)


SAMPLE_RECEIPT = Path(__file__).resolve().parent / "validation" / "extraction" / "inputs" / "r01_photo.jpg"


class SampleUpload:
    """The sample receipt, shaped like an uploaded file (name and getvalue), so it takes the same path."""

    def __init__(self, path):
        self.path = Path(path)
        self.name = self.path.name

    def getvalue(self):
        return self.path.read_bytes()


def build_receipt_review_items(extraction):
    """Convert structured extractor output into the editable review-table format."""
    items = []
    if extraction is None:
        return items

    for item in extraction.items:
        row = {
            "Ingredient": item.name,
            "Quantity": item.quantity,
            "Unit": item.unit or "",
            "Package Size": item.package_size or "",
            "Brand": item.brand or "",
            "Confidence": round(item.confidence, 2),
        }
        price = price_from_line(item.source_text)
        if price is not None:
            row["Price"] = price  # Only when the line prints one, so other rows keep their shape.
        row["Review Reason"] = validate_receipt_item(row)
        row["Needs Review"] = bool(row["Review Reason"])
        items.append(row)

    return items


def minutes_from_label(label):
    return None if label == NO_TIME_LIMIT else int(label.split()[0])


def label_from_minutes(minutes):
    return NO_TIME_LIMIT if minutes is None else f"{minutes} min"


def parse_avoid_terms(text):
    terms = []
    for part in re.split(r"[,;\n]", text or ""):
        term = part.strip()
        if term and term not in terms:
            terms.append(term)
    return terms


def effective_max_time():
    if st.session_state.conversation_max_time:
        return st.session_state.conversation_max_time
    return minutes_from_label(st.session_state.max_time_pref)


def current_constraints():
    avoid = parse_avoid_terms(st.session_state.avoid_pref)
    for item in st.session_state.temporary_exclusions:
        if item not in avoid:
            avoid.append(item)
    request = (st.session_state.request or "").strip()
    picks = [pick.split(" ", 1)[1] for pick in st.session_state.get("quick_picks") or [] if " " in pick]
    if picks:
        request = f"{request}\nPreferences: {', '.join(picks)}".strip()
    if st.session_state.conversation_keywords:
        extra = ", ".join(st.session_state.conversation_keywords)
        request = f"{request}\nAlso: {extra}".strip()
    ratings = st.session_state.get("user_ratings") or []
    notes = []
    for rating in ratings:
        notes += [f"{tag} ({rating.title})" for tag in rating.tags]
    return Constraints(
        diet=st.session_state.diet_pref,
        max_minutes=effective_max_time(),
        avoid=avoid,
        cuisine=st.session_state.cuisine_pref,
        priority=st.session_state.priority_pref,
        high_protein=bool(st.session_state.high_protein_pref),
        request=request,
        needs=list(st.session_state.get("needs_pref") or []),
        acknowledged=list(st.session_state.get("acknowledged_labels") or []),
        use_soon=[row["Ingredient"] for row in use_soon_items()],
        loved=[rating.title for rating in ratings if rating.rating == "loved"],
        disliked=[rating.title for rating in ratings if rating.rating == "disliked"],
        feedback_notes=notes,
    )


USE_SOON_DAYS = 3


def days_left(row):
    expires = clean_date(row.get("Expires"))
    return None if expires is None else (expires - date.today()).days


def use_soon_items():
    """Pantry rows that expire within USE_SOON_DAYS (not already past), soonest first."""
    rows = [row for row in st.session_state.get("inventory") or [] if days_left(row) is not None]
    return sorted((row for row in rows if 0 <= days_left(row) <= USE_SOON_DAYS), key=days_left)


def expired_items():
    return [row for row in st.session_state.get("inventory") or [] if (days_left(row) or 0) < 0]


def is_admin():
    admins = {name.strip().lower() for name in os.getenv("CHEFNOVA_ADMIN_USERS", "").split(",") if name.strip()}
    return st.session_state.get("profile") in admins


def refresh_recommendations():
    """Request recipes using Groq first, with Gemini as fallback."""
    if st.session_state.get("recipe_request_active"):
        return
    st.session_state.recipe_request_active = True
    try:
        result = recommend_recipes(
            st.session_state.inventory,
            current_constraints(),
            api_key=(st.session_state.gemini_api_key or "").strip() or None,
            groq_api_key=(st.session_state.groq_api_key or "").strip() or None,
            provider_cooldowns=st.session_state.setdefault("recipe_provider_cooldowns", {}),
        )
    finally:
        st.session_state.recipe_request_active = False
    st.session_state.recommendation_candidates = result.candidates
    st.session_state.recommendation_error = result.error
    st.session_state.recommendation_notice = result.notice
    st.session_state.selected_recipe = None


def recipe_labels(recipes, constraints):
    """Saved diet labels for the recipes' ingredients, asking the AI once for unseen names.

    None when no diet or peanut limit applies. A name that still has no label hides its recipe,
    so st.session_state.unlabeled_names records them for a notice.
    """
    if not needs_labels(constraints):
        return None
    fields = label_fields(constraints)
    known = st.session_state.setdefault("ingredient_labels", {})
    tried = st.session_state.setdefault("ingredient_labels_tried", set())
    wanted = {normalize_name(name) for recipe in recipes for name in label_names(recipe) if str(name).strip()}

    def complete(name):
        return all(field in known.get(name, {}) for field in fields)

    new = {name for name in wanted if not complete(name) and (name, tuple(fields)) not in tried}
    if new:
        # One attempt per name and set of limits per session, so a failing provider is not called every rerun.
        tried.update((name, tuple(fields)) for name in new)
        st.session_state.label_error = None
        try:
            known.update(label_ingredients(
                new,
                store,
                (st.session_state.groq_api_key or "").strip() or os.getenv("GROQ_API_KEY"),
                (st.session_state.gemini_api_key or "").strip() or os.getenv("GEMINI_API_KEY"),
                fields=fields,
                passes=2,  # Two labelings; any disagreement becomes "disputed" and warns.
            ))
            store.count_label_use(wanted)
        except SAVE_ERRORS as exc:
            st.session_state.label_error = describe_save_error(exc)
    st.session_state.unlabeled_names = sorted(
        name for name in wanted if not complete(name) and name not in (st.session_state.get("product_checks") or {}))
    return with_product_checks(known)


def with_product_checks(labels):
    """Shared labels, with this user's checked packages answering the fields they settle."""
    checks = st.session_state.get("product_checks") or {}
    if not checks:
        return labels
    merged = dict(labels)
    for name, check in checks.items():
        merged[name] = {**labels.get(name, {}), **check.labels}
    return merged


def visible_recommendations():
    candidates = st.session_state.recommendation_candidates
    st.session_state.unlabeled_names = []
    if st.session_state.recommendation_error or not candidates:
        return []
    constraints = current_constraints()
    return rank_recipes(candidates, constraints, st.session_state.inventory, recipe_labels(candidates, constraints))


def extract_known_ingredient_from_message(text):
    names = {normalize_name(item["Ingredient"]) for item in st.session_state.inventory}
    for recipe in st.session_state.recommendation_candidates or []:
        names.update(normalize_name(ingredient) for ingredient in recipe.get("ingredients") or [])
    names.discard("")
    lower = text.lower()
    for name in sorted(names, key=len, reverse=True):
        if name in lower:
            return name.title()
    return None


def process_refinement(text):
    text = text.strip()
    if not text:
        return

    st.session_state.messages.append({"role": "user", "text": text})
    lower = text.lower()
    reply = (
        "I re-filtered the recipes already returned. "
        "Nothing new was invented, and your confirmed pantry was not changed."
    )

    ingredient = extract_known_ingredient_from_message(text)
    negative_patterns = ["don't have", "do not have", "no ", "without ", "don't want", "do not want"]
    if ingredient and any(pattern in lower for pattern in negative_patterns):
        if ingredient not in st.session_state.temporary_exclusions:
            st.session_state.temporary_exclusions.append(ingredient)
        reply = (
            f"I hid recipes that use {ingredient}. "
            "This only filters the current recipe list. Your confirmed pantry was not changed."
        )
    else:
        minute_match = re.search(r"(\d{1,2})\s*(?:min|minute)", lower)
        if minute_match:
            st.session_state.conversation_max_time = int(minute_match.group(1))
            reply = (
                f"I kept only returned recipes that take {minute_match.group(1)} minutes or less. "
                "Recipes with no listed time are hidden, because they cannot prove the limit."
            )
        elif "spicy" in lower:
            if "spicy" not in st.session_state.conversation_keywords:
                st.session_state.conversation_keywords.append("spicy")
            reply = "I noted spicy for the next recipe request. The cards on screen are still the recipes already returned."
        elif "quick" in lower or "faster" in lower:
            st.session_state.priority_pref = "Fastest"
            reply = "I reordered the current recipes with the fastest listed time first."
        elif "protein" in lower:
            st.session_state.high_protein_pref = True
            st.session_state.priority_pref = "Highest protein"
            reply = "I reordered the current recipes with the highest listed protein first."

    st.session_state.messages.append({"role": "assistant", "text": reply})


# ---------- Saved pantry and preferences ----------
NO_TIME_LIMIT = "No limit"
MAX_TIME_CHOICES = [label_from_minutes(minutes) for minutes in MAX_MINUTES_CHOICES] + [NO_TIME_LIMIT]
SAVE_ERRORS = (StorageError, ValidationError, sqlite3.Error)

# The starter rows of a brand-new profile, as before, so the public demo is unchanged. A real-user
# deployment sets CHEFNOVA_DEMO_PANTRY=0: accounts then start empty and pick staples in onboarding.
# An emptied pantry stays empty either way.
def starter_items():
    return [] if os.getenv("CHEFNOVA_DEMO_PANTRY", "").strip() == "0" else STARTER_ITEMS


STARTER_ITEMS = [
    PantryItemCreate(name=row["Ingredient"], quantity=row["Quantity"], unit=row["Unit"])
    for row in DEFAULT_INVENTORY
]

# Each widget key mapped to how it is read from saved preferences and written back.
PREFERENCE_FIELDS = {
    "diet_pref": (lambda saved: saved.diet, lambda value: {"diet": value}),
    "max_time_pref": (
        lambda saved: label_from_minutes(saved.max_minutes),
        lambda value: {"max_minutes": minutes_from_label(value)},
    ),
    "cuisine_pref": (lambda saved: saved.cuisine, lambda value: {"cuisine": value}),
    "priority_pref": (lambda saved: saved.priority, lambda value: {"priority": value}),
    "high_protein_pref": (lambda saved: saved.high_protein, lambda value: {"high_protein": value}),
    "avoid_pref": (
        lambda saved: ", ".join(saved.dietary_restrictions),
        lambda value: {"dietary_restrictions": parse_avoid_terms(value)},
    ),
    "needs_pref": (lambda saved: list(saved.needs), lambda value: {"needs": list(value or [])}),
}


def google_login_configured():
    try:
        return "auth" in st.secrets
    except FileNotFoundError:
        return False


def password_sign_in():
    """Form callback for an existing username/password account."""
    try:
        user = PantryStore().check_password(st.session_state.signin_username, st.session_state.signin_password)
    except LoginLockedError as exc:
        st.session_state.auth_error = str(exc)
        return
    except (*SAVE_ERRORS, OSError) as exc:
        st.session_state.auth_error = f"Could not check the account. {exc}"
        return
    if user is None:
        # One message for both cases, so the form does not reveal which usernames exist.
        st.session_state.auth_error = "Wrong username or password."
        return
    st.session_state.password_user = user.username


def password_create_account():
    """Form callback. A new account starts with the same pantry and preferences as any new profile."""
    if st.session_state.signup_password != st.session_state.signup_confirm:
        st.session_state.auth_error = "The two passwords do not match."
        return
    try:
        new_store = PantryStore()
        user = new_store.create_account(
            st.session_state.signup_username,
            st.session_state.signup_email,
            st.session_state.signup_password,
            seed_items=starter_items(),
        )
    except (ValueError, *SAVE_ERRORS, OSError) as exc:
        st.session_state.auth_error = str(exc)
        return
    st.session_state.password_user = user.username
    if mailer.email_enabled():
        send_verification_code(new_store, user.username)


def send_verification_code(target_store, username):
    """Email a verification code. Sets a message for the Account page either way."""
    try:
        issued = target_store.issue_code("verify_email", username=username)
        if issued is None:
            return
        mailer.send_code(issued[1], "verify_email", issued[0])
        st.session_state.account_notice = f"We sent a verification code to {issued[1]}."
    except (TokenError, RuntimeError) as exc:
        st.session_state.account_notice = f"No code was sent. {exc}"


def request_password_reset():
    """Form callback. The reply is the same whether or not the email has an account."""
    email = st.session_state.reset_email
    st.session_state.reset_stage = "code"
    st.session_state.reset_for = email
    if not mailer.email_enabled():
        st.session_state.auth_error = "Password reset by email is not set up on this server. Ask the app's administrator."
        st.session_state.reset_stage = None
        return
    try:
        issued = PantryStore().issue_code("reset_password", email=email)
        if issued is not None:
            mailer.send_code(issued[1], "reset_password", issued[0])
    except TokenError as exc:
        st.session_state.auth_error = str(exc)
        return
    except RuntimeError:
        st.session_state.auth_error = "The email could not be sent. Try again later."
        return
    st.session_state.auth_notice = (
        "If that email belongs to a ChefNova account, a reset code is on its way. It works for 30 minutes."
    )


def finish_password_reset():
    if st.session_state.reset_password_new != st.session_state.reset_password_confirm:
        st.session_state.auth_error = "The two passwords do not match."
        return
    try:
        user = PantryStore().reset_password(
            st.session_state.reset_for, st.session_state.reset_code, st.session_state.reset_password_new
        )
    except (ValueError, TokenError, LoginLockedError) as exc:
        st.session_state.auth_error = str(exc)
        return
    except (*SAVE_ERRORS, OSError) as exc:
        st.session_state.auth_error = f"Could not reset the password. {exc}"
        return
    st.session_state.reset_stage = None
    st.session_state.password_user = user.username


def require_login():
    """Show only the sign-in screen until the visitor signs in with Google or a password.

    Nothing from any pantry is read before then. A Google account is created on its first sign-in;
    a password account is created by the Create account form.
    """
    if st.user.get("is_logged_in") or st.session_state.get("password_user"):
        return
    story, forms = st.columns([1.15, 1], gap="large")
    with story:
        st.markdown(
            """
            <div class="auth-story">
                <div class="brand"><div class="brand-mark">🍳</div>
                <div><div class="brand-title">ChefNova</div><div class="brand-sub">Your AI kitchen companion</div></div></div>
                <div class="auth-title">Cook more of what you <span class="hl">already have.</span></div>
                <div class="auth-sub">Snap a receipt, tell ChefNova your diet, and get dinner ideas that fit your fridge,
                your time and your taste.</div>
                <div class="auth-points">
                    <div><span>🧾</span>Receipts, typed lists or your voice become a pantry you confirm.</div>
                    <div><span>🥗</span>Every recipe is checked against your diet and allergens in code.</div>
                    <div><span>🗓</span>Plan the week around what expires first, with one shopping list.</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    forms.markdown('<div class="auth-form-title">Welcome back 👋</div>'
                   '<div class="auth-form-sub">Sign in to open your saved pantry, or create an account.</div>',
                   unsafe_allow_html=True)
    with forms:
        show_auth_forms()
    st.stop()


def show_auth_forms():
    """The sign-in, create-account and reset forms."""
    if error := st.session_state.pop("auth_error", None):
        st.error(error)
    if notice := st.session_state.pop("auth_notice", None):
        st.success(notice)

    # Keyed, so an error from Create account keeps that tab open instead of jumping back to Sign in.
    sign_in_tab, create_tab, reset_tab = st.tabs(
        ["Sign in", "Create account", "Forgot password"], key="auth_tab", on_change="rerun"
    )
    with reset_tab:
        if st.session_state.get("reset_stage") == "code":
            st.caption(f"Enter the code sent to {st.session_state.get('reset_for')}, and choose a new password.")
            with st.form("reset_finish_form"):
                st.text_input("Code from the email", key="reset_code")
                st.text_input("New password", type="password", key="reset_password_new", help="At least 8 characters.")
                st.text_input("Confirm new password", type="password", key="reset_password_confirm")
                st.form_submit_button("Set new password", type="primary", on_click=finish_password_reset)
            if st.button("Use a different email"):
                st.session_state.reset_stage = None
                st.rerun()
        else:
            st.caption("We will email you a code to set a new password. Google accounts sign in with Google instead.")
            with st.form("reset_request_form"):
                st.text_input("Account email", key="reset_email", placeholder="name@example.com")
                st.form_submit_button("Email me a code", type="primary", on_click=request_password_reset)
    with sign_in_tab:
        with st.form("signin_form"):
            st.text_input("Username", key="signin_username")
            st.text_input("Password", type="password", key="signin_password")
            st.form_submit_button("Sign in", type="primary", on_click=password_sign_in)
    with create_tab:
        with st.form("signup_form"):
            st.text_input("Username", key="signup_username", help="Letters, numbers, spaces, '.', '_', or '-'.")
            st.text_input("Email", key="signup_email", placeholder="name@example.com")
            st.text_input("Password", type="password", key="signup_password", help="At least 8 characters.")
            st.text_input("Confirm password", type="password", key="signup_confirm")
            st.form_submit_button("Create account", type="primary", on_click=password_create_account)

    # Without the OAuth client (see app/INSTALL.md) Google sign-in is simply not offered.
    if google_login_configured():
        st.divider()
        st.button("Sign in with Google", on_click=st.login)


def profile_for_signed_in_user():
    if st.user.get("is_logged_in"):
        # Google's `sub` never changes, unlike the email, so the pantry follows the account.
        # Only this id is stored; the email and name are shown from the login but never saved.
        return normalize_username(f"google-{st.user.sub}")
    return st.session_state.password_user


def log_out():
    if st.user.get("is_logged_in"):
        st.logout()
    else:
        # Clear everything, so the next person in this browser sees nothing from this account.
        st.session_state.clear()


def load_saved_state():
    """Sync this session with the database at the start of every run.

    The pantry is read each time, because another tab or the API may have changed it.
    Any real change clears the confirmation, since it no longer describes this pantry.

    Confirmation is never loaded. A saved pantry records what was there last time, so
    each new session must confirm it again before ranking.
    """
    profile = st.session_state.profile
    store.ensure_user(profile, seed_items=starter_items())

    rows = []
    for item in store.list_pantry(profile):
        row = {"Ingredient": item.name, "Quantity": clean_number(item.quantity, 0), "Unit": item.unit}
        if item.expires_on:
            row["Expires"] = item.expires_on  # Only when set, so undated rows keep their original shape.
        if item.unit_cost is not None:
            row["Unit cost"] = item.unit_cost  # Likewise only when known.
        rows.append(row)
    if rows != st.session_state.get("inventory"):
        st.session_state.inventory = rows
        st.session_state.confirmed = False
    st.session_state.account = store.get_account(profile)
    st.session_state.user_ratings = store.list_ratings(profile)
    st.session_state.acknowledged_labels = store.list_acknowledged(profile)
    st.session_state.product_checks = {check.name: check for check in store.list_product_checks(profile)}

    # Streamlit forgets a widget's value once its page is off screen, which silently reset
    # hard filters such as avoid-ingredients. Reassigning each key every run prevents that.
    missing = []
    for key in PREFERENCE_FIELDS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
        else:
            missing.append(key)
    if missing:
        saved = store.get_preferences(profile)
        for key in missing:
            st.session_state[key] = PREFERENCE_FIELDS[key][0](saved)


def save_preference(key):
    """Widget callback. Saves one field, so a temporary chat refinement of another is not stored."""
    try:
        changes = PreferencesUpdate(**PREFERENCE_FIELDS[key][1](st.session_state[key]))
        store.update_preferences(st.session_state.profile, changes)
    except SAVE_ERRORS as exc:
        st.error(f"This preference applies for now but was not saved. {describe_save_error(exc)}")


require_login()
# Logging out clears the browser session, so one session never holds two accounts.
st.session_state.profile = profile_for_signed_in_user()

try:
    store = PantryStore()
    load_saved_state()
except (*SAVE_ERRORS, OSError) as exc:
    st.error(f"ChefNova could not open its saved pantry, so it stopped before changing anything. {exc}")
    st.stop()


# ---------- Sidebar ----------
SIDEBAR_NAV = [("⌂  Home", "Home"), ("▦  My Inventory", "My Inventory"), ("＋  Get Recipe", "Get Recipe"),
               ("🗓  Plan My Week", "Plan My Week"), ("🛒  Shopping List", "Shopping List"),
               ("♡  Saved & History", "Saved & History"), ("⚙  Account", "Account"), ("🏷  Label review", "Label review"),
               ("◎  Evaluation Plan", "Evaluation Plan")]


def sidebar_nav_button(label, target):
    slug = re.sub(r"[^a-z0-9]+", "_", target.lower()).strip("_")
    with st.container(key=f"nav_{slug}"):
        if st.button(label, use_container_width=True, key=f"nav_button_{slug}"):
            st.session_state.page = target
            st.rerun()


with st.sidebar:
    st.markdown(
        """
        <div class="brand">
            <div class="brand-mark">🍳</div>
            <div><div class="brand-title">ChefNova</div><div class="brand-sub">Your AI kitchen companion</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="nav-label">COOK</div>', unsafe_allow_html=True)
    for label, target in SIDEBAR_NAV[:5]:
        sidebar_nav_button(label, target)
    st.markdown('<div class="nav-label">YOU</div>', unsafe_allow_html=True)
    for label, target in SIDEBAR_NAV[5:]:
        if target != "Label review" or is_admin():
            sidebar_nav_button(label, target)
    # The current page's button is highlighted.
    active = re.sub(r"[^a-z0-9]+", "_", st.session_state.page.lower()).strip("_")
    st.markdown(f"<style>section[data-testid='stSidebar'] .st-key-nav_{active} div.stButton > button "
                f"{{ background: var(--terra-soft); "
                f"color: var(--terra-dark); box-shadow: inset 3px 0 0 var(--terra); }}</style>", unsafe_allow_html=True)

    soon_count, expired_count = len(use_soon_items()), len(expired_items())
    lines = [("✓ Pantry confirmed" if st.session_state.confirmed else "● Pantry needs a quick check"),
             f"{len(st.session_state.inventory)} items in your pantry"]
    if soon_count:
        lines.append(f"🕒 {soon_count} to use soon")
    if expired_count:
        lines.append(f"⚠ {expired_count} past its date")
    st.markdown('<div style="height:14px"></div><div class="side-status"><b>Your kitchen</b><br>'
                + "<br>".join(html.escape(line) for line in lines) + "</div>", unsafe_allow_html=True)
    st.caption(f"Signed in as {st.user.get('email') if st.user.get('is_logged_in') else st.session_state.profile}")
    with st.container(key="nav_logout"):
        st.button("Log out", use_container_width=True, on_click=log_out)


# ---------- Onboarding ----------
STAPLES = ["Rice", "Pasta", "Eggs", "Milk", "Butter", "Olive Oil", "Onions", "Garlic", "Tomatoes", "Potatoes",
           "Chickpeas", "Lentils", "Spinach", "Bread", "Cheese", "Chicken", "Tofu", "Flour", "Yogurt", "Frozen Peas"]


def finish_onboarding(skip=False):
    """Form callback: save the first preferences and staples, then never show this again."""
    profile = st.session_state.profile
    try:
        if not skip:
            store.update_preferences(profile, PreferencesUpdate(
                diet=st.session_state.onboard_diet,
                needs=list(st.session_state.onboard_needs or []),
                dietary_restrictions=parse_avoid_terms(st.session_state.onboard_avoid),
            ))
            for key in ("diet_pref", "needs_pref", "avoid_pref"):
                st.session_state.pop(key, None)  # Reloaded from the saved preferences on the next run.
            staples = [
                PantryItemCreate(name=name, quantity=1, unit="count", expires_on=estimated_expiry(name))
                for name in st.session_state.onboard_staples or []
            ]
            if staples:
                store.add_items(profile, staples)
        store.set_onboarded(profile)
    except SAVE_ERRORS as exc:
        st.session_state.onboard_error = describe_save_error(exc)


def show_onboarding():
    with st.container(border=True):
        st.markdown("### 👋 Welcome to ChefNova")
        st.caption("Three quick choices, and you can change all of them later.")
        if error := st.session_state.pop("onboard_error", None):
            st.error(f"Nothing was saved. {error}")
        with st.form("onboarding_form"):
            st.markdown("**1. How do you eat?**")
            c1, c2 = st.columns(2)
            with c1:
                st.selectbox("Diet", DIET_CHOICES, key="onboard_diet",
                             index=DIET_CHOICES.index(st.session_state.get("diet_pref", DIET_CHOICES[0])))
            with c2:
                st.multiselect("Other dietary needs", NEED_CHOICES, key="onboard_needs")
            st.text_input("Allergies or foods to avoid", key="onboard_avoid", placeholder="peanuts, shellfish, sesame",
                          help="Recipes that list these are never shown. ChefNova is not an allergy checker.")
            st.markdown("**2. What do you usually keep at home?** Tick a few to start your pantry.")
            st.multiselect("Staples", STAPLES, key="onboard_staples", label_visibility="collapsed")
            st.markdown("**3. Connect an AI provider**")
            st.caption(
                "ChefNova uses your own free API key. Get one from Groq (console.groq.com/keys) or "
                "Google AI Studio (aistudio.google.com/apikey), then paste it in the key card on Home. "
                "Keys stay in this browser session and are never saved."
            )
            st.form_submit_button("Save and start", type="primary", on_click=finish_onboarding)
        st.button("Skip for now", key="onboard_skip", on_click=finish_onboarding, kwargs={"skip": True})


def page_header(eyebrow, title, subtitle=""):
    """Every page opens the same way: a small label, a headline, and one line on what it is for."""
    sub = f'<div class="page-subtitle">{_esc(subtitle)}</div>' if subtitle else ""
    st.markdown(f'<div class="ph"><span class="ph-eyebrow">{_esc(eyebrow)}</span>'
                f'<div class="page-title">{_esc(title)}</div>{sub}</div>', unsafe_allow_html=True)


def show_freshness():
    soon, expired = use_soon_items(), expired_items()
    if not soon and not expired:
        return
    with st.container(border=True):
        if soon:
            listing = ", ".join(
                f"{row['Ingredient']} ({'today' if days_left(row) == 0 else f'{days_left(row)} day' + ('s' if days_left(row) != 1 else '')})"
                for row in soon
            )
            st.markdown(f"**🕒 Use soon:** {_esc(listing)}")
            st.caption("Recipes that use these are ranked first among equally good matches.")
        if expired:
            st.markdown("**⚠️ Past its date:** " + _esc(", ".join(row["Ingredient"] for row in expired)))
            st.caption("Check these before cooking, and remove them on My Inventory if they are gone.")


# ---------- Home ----------
def server_ai_keys():
    """Providers whose key the server sets (app/.env or secrets). The key itself never reaches the browser."""
    return [name for name, env in (("Groq", "GROQ_API_KEY"), ("Gemini", "GEMINI_API_KEY")) if os.getenv(env, "").strip()]


def groq_key():
    """This session's Groq key, else the server's (app/.env or secrets), else None."""
    return (st.session_state.get("groq_api_key") or "").strip() or os.getenv("GROQ_API_KEY", "").strip() or None


def gemini_key():
    return (st.session_state.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip() or None


def ai_connected():
    return bool((st.session_state.get("groq_api_key") or "").strip() or (st.session_state.get("gemini_api_key") or "").strip()
                or server_ai_keys())


def ai_provider_names():
    names = [name for name, key in (("Groq", "groq_api_key"), ("Gemini", "gemini_api_key"))
             if (st.session_state.get(key) or "").strip()]
    names += [f"{name} (server key)" for name in server_ai_keys() if name not in names]
    return " + ".join(names)


def ai_key_inputs():
    """The two key boxes. A key lives only in this session: never in the database, files, or logs."""
    groq_col, gemini_col = st.columns(2)
    with groq_col:
        st.session_state.groq_api_key = st.text_input(
            "Groq API key · recommended", value=st.session_state.groq_api_key, type="password",
            placeholder="gsk_…", key="groq_api_key_input",
            help="Free at console.groq.com/keys. ChefNova tries Groq first.")
    with gemini_col:
        st.session_state.gemini_api_key = st.text_input(
            "Gemini API key · optional backup", value=st.session_state.gemini_api_key, type="password",
            placeholder="AIza…", key="gemini_api_key_input",
            help="Free at aistudio.google.com/apikey. Used when Groq is busy.")


def show_ai_keys_card():
    """Home's AI key card: a full invitation until a key is added, then a slim status line."""
    # A key typed in the last run is in the box's own state before the box is drawn again; use it now,
    # so the card turns into the status line straight away.
    for name in ("groq_api_key", "gemini_api_key"):
        typed = st.session_state.get(f"{name}_input")
        if typed is not None:
            st.session_state[name] = typed
    if ai_connected():
        with st.container(key="ai_keys_ok"):
            left, right = st.columns([3, 1.2], vertical_alignment="center")
            left.markdown(
                f'<div class="keys-ok"><span class="keys-dot"></span><b>Your AI chef is ready</b> · {_esc(ai_provider_names())}'
                ' connected</div>', unsafe_allow_html=True)
            with right.popover("Change keys", use_container_width=True):
                ai_key_inputs()
        return
    with st.container(key="ai_keys_card"):
        st.markdown(
            """
            <div class="keys-eyebrow">ONE MINUTE SETUP · FREE</div>
            <div class="keys-title">Wake up your AI chef 🔑</div>
            <div class="keys-sub">ChefNova reads your receipts and invents recipes with your own free AI key.
            Bring one, and the whole kitchen comes alive.</div>
            <div class="keys-steps">
                <div><b>1</b>Get a free Groq key: sign in, then <i>Create API key</i>.</div>
                <div><b>2</b>Paste it below. Gemini is an optional backup.</div>
                <div><b>3</b>Start cooking. The key stays in this browser session, never saved.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        link1, link2, _spacer = st.columns([1, 1, 1.4])
        link1.link_button("Get a free Groq key ↗", "https://console.groq.com/keys", use_container_width=True)
        link2.link_button("Get a Gemini key ↗", "https://aistudio.google.com/apikey", use_container_width=True)
        ai_key_inputs()
        st.markdown('<div class="keys-privacy">🔒 Never written to the database, files, or logs. Close the tab and it is gone.</div>',
                    unsafe_allow_html=True)


HERO_ART = """<svg viewBox="0 0 500 390" width="300" height="234" aria-hidden="true">
<circle cx="250" cy="190" r="180" fill="#F7DCC8"/>
<path d="M78 70l5 13 13 5-13 5-5 13-5-13-13-5 13-5z" fill="#E8A275"/>
<path d="M430 48l4 10 10 4-10 4-4 10-4-10-10-4 10-4z" fill="#E8A275"/>
<circle cx="440" cy="150" r="7" fill="#E8C2A6"/><circle cx="60" cy="240" r="9" fill="#E8C2A6"/>
<ellipse cx="250" cy="330" rx="78" ry="14" fill="#E9D8C4"/>
<ellipse cx="250" cy="200" rx="172" ry="42" fill="#EADFCF"/>
<ellipse cx="175" cy="178" rx="52" ry="23" transform="rotate(-24 175 178)" fill="#6E8B5E"/>
<ellipse cx="330" cy="176" rx="54" ry="23" transform="rotate(26 330 176)" fill="#5E7B4E"/>
<ellipse cx="250" cy="158" rx="56" ry="25" transform="rotate(-6 250 158)" fill="#8FA97A"/>
<circle cx="292" cy="190" r="22" fill="#D9573B"/><circle cx="285" cy="183" r="6" fill="#F08A6E"/>
<circle cx="205" cy="196" r="19" fill="#D9573B"/><circle cx="199" cy="190" r="5" fill="#F08A6E"/>
<circle cx="250" cy="200" r="10" fill="#E9C98F"/><circle cx="232" cy="210" r="9" fill="#E9C98F"/>
<circle cx="268" cy="212" r="9" fill="#E9C98F"/><circle cx="335" cy="208" r="9" fill="#E9C98F"/>
<path d="M78 200 A172 42 0 0 0 422 200 Q412 322 250 330 Q88 322 78 200 Z" fill="#FFFDF9" stroke="#D9CBB8" stroke-width="3"/>
<path d="M96 250 Q250 290 404 250" stroke="#C8643B" stroke-width="10" fill="none" stroke-linecap="round"/>
<circle cx="398" cy="300" r="48" fill="#5E7F55" stroke="#FFFDF9" stroke-width="7"/>
<path d="M376 300 l15 15 l29 -30" stroke="#FFFFFF" stroke-width="10" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""


def display_name():
    """A friendly name for the greeting: the Google first name, else the part of the email before @, else the username."""
    if st.user.get("is_logged_in"):
        return st.user.get("given_name") or str(st.user.get("email") or "").split("@")[0] or "chef"
    return st.session_state.get("profile") or "chef"


def show_home():
    if not (st.session_state.get("account") or {}).get("onboarded", True):
        show_onboarding()
    soon = use_soon_items()
    stats = [f"🥕 {len(st.session_state.inventory)} in your pantry"]
    if soon:
        stats.append(f"🕒 {len(soon)} to use soon")
    confirmed = ('<span class="ok">✓ Pantry confirmed</span>' if st.session_state.confirmed
                 else '<span class="warn">● Pantry needs a quick check</span>')
    st.markdown(
        f"""
        <div class="hero">
            <div class="hero-greet">Welcome back, {_esc(display_name())} 👋</div>
            <div class="hero-title">What's cooking <span class="hl">tonight?</span></div>
            <div class="hero-sub">Turn the food you already have into meals that fit your diet, your time and your mood.
            No more staring into the fridge.</div>
            <div class="hero-stats">{"".join(f"<span>{_esc(stat)}</span>" for stat in stats)}{confirmed}</div>
            <div class="hero-art">{HERO_ART}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:16px'></div>", unsafe_allow_html=True)
    show_freshness()
    st.markdown('<div class="ask-label">What are you in the mood for?</div>', unsafe_allow_html=True)

    st.session_state.request = st.text_area(
        "Home meal request",
        value=st.session_state.request,
        placeholder="e.g. I want a quick vegetarian dinner with lots of protein...",
        height=82,
        label_visibility="collapsed",
    )

    st.markdown(
        """
        <div class="pill-row">
            <span class="pill">Inventory-aware</span>
            <span class="pill">Preference-ranked</span>
            <span class="pill">Conversational</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
    if st.button("Find Recipes  →", key="home_find", use_container_width=True, type="primary"):
        if not st.session_state.confirmed:
            st.info("Start by reviewing and confirming your inventory.")
            st.session_state.page = "My Inventory"
        else:
            st.session_state.page = "Get Recipe"
        st.rerun()

    st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)
    show_ai_keys_card()

    st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3, gap="medium")

    with c1:
        with st.container(border=True):
            st.markdown(
                """
                <div style="min-height:115px;">
                    <div class="feat-icon">🧾</div>
                    <div class="feat-title">Add groceries your way</div>
                    <div class="small-note" style="margin-top:6px;">Upload a receipt, type ingredients, or use your voice. Review everything before it enters the pantry.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("Manage Inventory", key="home_receipt", use_container_width=True):
                st.session_state.page = "My Inventory"
                st.rerun()

    with c2:
        status = "Inventory confirmed" if st.session_state.confirmed else "Inventory needs review"
        with st.container(border=True):
            st.markdown(
                f"""
                <div style="min-height:115px;">
                    <div class="feat-icon g">🥕</div>
                    <div class="feat-title">My Inventory</div>
                    <div class="small-note" style="margin-top:6px;">{status}. ChefNova currently knows about {len(st.session_state.inventory)} pantry items.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("View Inventory  →", key="home_inventory", use_container_width=True):
                st.session_state.page = "My Inventory"
                st.rerun()

    with c3:
        with st.container(border=True):
            st.markdown(
                """
                <div style="min-height:115px;">
                    <div class="feat-icon y">🎯</div>
                    <div class="feat-title">Explainable ranking</div>
                    <div class="small-note" style="margin-top:6px;">Groq proposes recipes, with Gemini as fallback. Recipe labels distinguish confirmed stock, missing ingredients, and amounts you need to check.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("Set Preferences", key="home_preferences", use_container_width=True):
                st.session_state.page = "Get Recipe"
                st.rerun()


# ---------- Inventory ----------
def show_inventory():
    page_header("🥕 My Inventory", "What's in your kitchen?",
                "Snap a receipt, type a list, or just say it. You check everything before it counts.")

    add_tab, pantry_tab = st.tabs(["＋ Add groceries", "🥕 Current pantry"])

    with add_tab:
        left, right = st.columns([1.35, 1], gap="large")

        with left:
            st.markdown('<div class="section-title">1. Choose an input method</div>', unsafe_allow_html=True)
            if ai_connected():
                st.caption(f"✓ AI connected ({ai_provider_names()}). Change keys on Home.")
            else:
                st.info("Reading receipts, typed lists and voice needs your free AI key. Add it on Home in a minute.")
                if st.button("🔑 Add my AI key", key="inventory_add_key"):
                    st.session_state.page = "Home"
                    st.rerun()

            receipt_tab, type_tab, voice_tab = st.tabs(["🧾 Receipt", "⌨️ Type", "🎙 Voice"])

            with receipt_tab:
                receipt = st.file_uploader(
                    "Upload a receipt or grocery-order screenshot",
                    type=["png", "jpg", "jpeg", "webp"],
                    help="ChefNova runs local Tesseract OCR, then Groq, with Gemini as the fallback model.",
                )
                if receipt is None and SAMPLE_RECEIPT.exists() and st.toggle(
                        "No receipt at hand? Use a sample one", key="use_sample_receipt",
                        help="A made-up grocery receipt photographed on a counter, from the project's test set."):
                    receipt = SampleUpload(SAMPLE_RECEIPT)

                if receipt is not None:
                    st.success(f"Receipt ready: {receipt.name}")
                    st.image(receipt.getvalue(), caption="What ChefNova will read", width=260)

                    if st.button(
                        "Extract grocery items",
                        key="extract_receipt",
                        use_container_width=True,
                        type="primary",
                        disabled=not ai_connected(),
                    ):
                        temp_path = None
                        try:
                            suffix = "." + receipt.name.rsplit(".", 1)[-1].lower() if "." in receipt.name else ".png"

                            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                                tmp.write(receipt.getvalue())
                                temp_path = tmp.name

                            started = time.perf_counter()
                            with st.status("Reading your receipt…", expanded=True) as status:
                                def show_stage(text):
                                    status.update(label=f"{text}…")
                                    status.write(f"⏳ {text} ({time.perf_counter() - started:.0f} s)")

                                result = extract_receipt(
                                    temp_path,
                                    gemini_api_key=st.session_state.gemini_api_key.strip(),
                                    groq_api_key=st.session_state.groq_api_key.strip() or None,
                                    progress=show_stage,
                                )
                                status.update(
                                    label=f"Done in {time.perf_counter() - started:.0f} s",
                                    state="complete" if result.extraction is not None else "error",
                                    expanded=False,
                                )

                            st.session_state.receipt_extraction_source = result.source
                            st.session_state.receipt_ocr_text = result.ocr_text
                            prints = receipt_fingerprints(receipt.getvalue(), result.ocr_text)
                            st.session_state.receipt_fingerprints = prints
                            st.session_state.receipt_seen_at = store.receipt_added_at(st.session_state.profile, prints)

                            if result.extraction is not None:
                                st.session_state.review_items = with_expiry_estimates(
                                    build_receipt_review_items(result.extraction)
                                )

                                if result.source == "groq":
                                    st.success("Receipt extracted with Groq. Review every item before adding it to your pantry.")
                                elif result.source == "gemini_fallback":
                                    st.warning("Groq was unavailable, so ChefNova used Gemini fallback. Review the extracted items carefully.")

                                flagged = sum(
                                    1 for item in st.session_state.review_items
                                    if item.get("Needs Review")
                                )
                                if flagged:
                                    st.warning(f"{flagged} extracted item(s) need review before being added to your pantry.")
                            else:
                                st.warning("AI extraction was unavailable. Review the OCR text and enter the grocery items manually.")
                                if result.errors:
                                    with st.expander("View AI extraction errors"):
                                        for provider_error in result.errors:
                                            st.code(provider_error, language=None)
                                if result.ocr_text:
                                    with st.expander("View OCR text"):
                                        st.text(result.ocr_text)

                        except Exception as exc:
                            st.error(f"Receipt extraction failed: {exc}")
                        finally:
                            if temp_path:
                                try:
                                    Path(temp_path).unlink(missing_ok=True)
                                except Exception:
                                    pass

            with type_tab:
                st.markdown("### Tell ChefNova what groceries you have")
                st.caption("Write naturally. ChefNova will convert your text into structured grocery items for review.")
                manual_text = st.text_area(
                    "Grocery list",
                    placeholder="e.g. I bought two pounds of chicken, one bag of spinach, 32 oz Greek yogurt, and six tomatoes.",
                    height=150,
                    key="typed_grocery_text",
                )
                if st.button(
                    "✨ Convert to grocery table",
                    key="parse_manual",
                    use_container_width=True,
                    type="primary",
                    # Never disabled: typed text reaches the app when the box loses focus, which this click does.
                    # An empty box gets "No grocery text was provided." instead.
                ):
                    with st.spinner("ChefNova is structuring your groceries..."):
                        parsed, source = extract_groceries_from_text(
                            manual_text,
                            gemini_api_key=gemini_key(),
                            groq_api_key=groq_key(),
                        )
                    if parsed:
                        parsed = drop_lacking(parsed, manual_text)
                        st.session_state.receipt_fingerprints = []
                        st.session_state.receipt_seen_at = None
                        st.session_state.review_items = with_expiry_estimates(parsed)
                        if source == "groq":
                            st.success(f"Groq converted {len(parsed)} grocery item(s). Review the table on the right.")
                        elif source == "gemini_fallback":
                            st.warning(f"Groq failed, so Gemini fallback converted {len(parsed)} item(s). Review carefully.")
                    else:
                        st.error(source)

            with voice_tab:
                st.caption("Say something like: ‘I have rice, two cans of chickpeas, four tomatoes and a bag of spinach.’")
                inventory_audio = st.audio_input("Record grocery list", key="inventory_audio")
                if inventory_audio is not None:
                    audio_hash = hash(inventory_audio.getvalue())
                    if audio_hash != st.session_state.last_inventory_audio_hash:
                        transcript, error = speech_to_text(
                            inventory_audio,
                            groq_api_key=groq_key(),
                        )
                        st.session_state.last_inventory_audio_hash = audio_hash
                        if error:
                            st.warning(error)
                        elif transcript:
                            st.success(f"Heard: {transcript}")
                            with st.spinner("ChefNova is structuring your groceries..."):
                                parsed, source = extract_groceries_from_text(
                                    transcript,
                                    gemini_api_key=gemini_key(),
                                    groq_api_key=groq_key(),
                                )
                            if parsed:
                                parsed = drop_lacking(parsed, transcript)
                                st.session_state.receipt_fingerprints = []
                                st.session_state.receipt_seen_at = None
                                st.session_state.review_items = with_expiry_estimates(parsed)
                                if source == "groq":
                                    st.success(
                                        f"Groq identified {len(parsed)} grocery item(s). "
                                        "Review the table on the right."
                                    )
                                elif source == "gemini_fallback":
                                    st.warning(
                                        f"Groq failed, so Gemini fallback identified {len(parsed)} "
                                        "grocery item(s). Review them carefully."
                                    )
                            else:
                                st.error(source)

        with right:
            st.markdown('<div class="section-title">2. Review before adding</div>', unsafe_allow_html=True)
            st.markdown(
                '<div class="small-note">Nothing becomes part of your pantry until you review it and choose <b>Add reviewed items</b>.</div>',
                unsafe_allow_html=True,
            )

            if st.session_state.lacking_items:
                lacking = st.session_state.lacking_items
                st.info("Not added, because you said you don't have them: " + ", ".join(lacking) + ".")
                if st.button("Add these to my shopping list", key="lacking_to_shopping"):
                    store.add_shopping_items(
                        st.session_state.profile,
                        [ShoppingItemCreate(name=name.title(), note="you said you ran out") for name in lacking],
                    )
                    st.session_state.lacking_items = []
                    st.toast("Added to your shopping list.")
                    st.rerun()

            if st.session_state.receipt_seen_at and st.session_state.review_items:
                st.warning(
                    f"You already added this receipt on {st.session_state.receipt_seen_at[:10]}. "
                    "Adding it again doubles those quantities."
                )
                st.checkbox("Add it again anyway", key="receipt_add_again")

            review_columns = [
                "Ingredient",
                "Quantity",
                "Unit",
                "Expires",
                "Price",
                "Package Size",
                "Brand",
                "Confidence",
                "Needs Review",
                "Review Reason",
            ]

            review_df = pd.DataFrame(st.session_state.review_items)
            for column in review_columns:
                if column not in review_df.columns:
                    review_df[column] = None if column in ("Expires", "Price") else ""
            review_df = review_df[review_columns]
            review_df["Expires"] = review_df["Expires"].map(clean_date)

            edited_review_df = st.data_editor(
                review_df,
                use_container_width=True,
                num_rows="dynamic",
                hide_index=True,
                key="review_editor",
                column_config={
                    "Ingredient": st.column_config.TextColumn("Ingredient", required=True),
                    "Quantity": st.column_config.NumberColumn("Quantity", min_value=0.0, step=1.0),
                    "Unit": st.column_config.TextColumn("Unit"),
                    "Expires": st.column_config.DateColumn("Expires", help="Estimated when blank; change it to match the pack."),
                    "Price": st.column_config.NumberColumn(
                        "Price", min_value=0.0, step=0.01, format="$%.2f",
                        help="What you paid for this line, read from the receipt. Used to show what meals cost."),
                    "Package Size": st.column_config.TextColumn("Package Size"),
                    "Brand": st.column_config.TextColumn("Brand"),
                    "Confidence": st.column_config.NumberColumn("Confidence", min_value=0.0, max_value=1.0, step=0.01, disabled=True),
                    "Needs Review": st.column_config.CheckboxColumn("Needs Review", disabled=True),
                    "Review Reason": st.column_config.TextColumn("Review Reason", disabled=True),
                },
            )

            c1, c2 = st.columns(2)
            with c1:
                duplicate_blocked = bool(st.session_state.receipt_seen_at) and not st.session_state.get("receipt_add_again")
                if st.button("Add reviewed items", use_container_width=True,
                             disabled=edited_review_df.empty or duplicate_blocked):
                    reviewed = edited_review_df.astype(object).where(edited_review_df.notna(), "").to_dict("records")
                    reviewed = [
                        {
                            "Ingredient": row.get("Ingredient", ""),
                            "Quantity": row.get("Quantity", ""),
                            "Unit": row.get("Unit", ""),
                            "Expires": row.get("Expires"),
                            "Price": row.get("Price"),
                        }
                        for row in reviewed
                        if str(row.get("Ingredient", "")).strip()
                    ]
                    if merge_inventory_items(reviewed):
                        if st.session_state.receipt_fingerprints:
                            store.record_receipt(st.session_state.profile, st.session_state.receipt_fingerprints)
                        st.session_state.review_items = []
                        st.session_state.receipt_fingerprints = []
                        st.session_state.receipt_seen_at = None
                        st.session_state.pop("receipt_add_again", None)
                        st.success("Reviewed items were added. Confirm the pantry after checking the final list.")
                        st.rerun()
            with c2:
                if st.button("Clear review", use_container_width=True, disabled=edited_review_df.empty):
                    st.session_state.review_items = []
                    st.session_state.receipt_fingerprints = []
                    st.session_state.receipt_seen_at = None
                    st.rerun()

    with pantry_tab:
        st.markdown('<div class="section-title">Current pantry — source of truth</div>', unsafe_allow_html=True)
        if st.button(
            "Clear pantry",
            disabled=not st.session_state.inventory,
            help="Remove every saved pantry item for this profile. Your preferences are kept.",
        ):
            if save_pantry(store.replace_pantry, []):
                st.session_state.recommendation_candidates = None
                st.session_state.recommendation_error = None
                st.session_state.recommendation_notice = None
                st.session_state.selected_recipe = None
                st.session_state.selected_recipe_id = None
                st.session_state.pop("inventory_editor", None)
                st.toast("Pantry cleared. Add groceries to start again.")
                st.rerun()
        st.markdown(
            '<div class="small-note">Edit names, quantities, or units directly. You can also add/delete rows. Saving changes marks the pantry as needing confirmation.</div>',
            unsafe_allow_html=True,
        )

        inventory_df = pd.DataFrame(st.session_state.inventory,
                                    columns=["Ingredient", "Quantity", "Unit", "Expires", "Unit cost"])
        inventory_df["Expires"] = inventory_df["Expires"].map(clean_date)
        edited_inventory_df = st.data_editor(
            inventory_df,
            use_container_width=True,
            num_rows="dynamic",
            hide_index=True,
            key="inventory_editor",
            column_config={
                "Ingredient": st.column_config.TextColumn("Ingredient", required=True),
                "Quantity": st.column_config.NumberColumn("Quantity", min_value=0.0, step=1.0),
                "Unit": st.column_config.TextColumn("Unit"),
                "Expires": st.column_config.DateColumn("Expires", help="Optional. Food expiring within 3 days is used first."),
                "Unit cost": st.column_config.NumberColumn(
                    "Unit cost", min_value=0.0, step=0.001, format="$%.3f",
                    help="Optional. Price for one unit (one count, one g, one cup...). Filled from receipts; "
                         "used to show what meals cost."),
            },
        )

        save_col, confirm_col = st.columns(2)
        with save_col:
            if st.button("Save pantry edits", use_container_width=True):
                cleaned = []
                edited_rows = edited_inventory_df.astype(object).where(edited_inventory_df.notna(), "")
                for row in edited_rows.to_dict("records"):
                    if str(row.get("Ingredient", "")).strip():
                        cleaned.append(
                            {
                                "name": str(row["Ingredient"]).strip().title(),
                                "quantity": clean_number(row.get("Quantity", 1), 1),
                                "unit": str(row.get("Unit", "count") or "count").strip(),
                                "expires_on": clean_date(row.get("Expires")),
                                "unit_cost": clean_cost(row.get("Unit cost")),
                            }
                        )
                if save_pantry(store.replace_pantry, cleaned):
                    st.success("Pantry edits saved. Please confirm the inventory.")
                    st.rerun()

        with confirm_col:
            if st.button("✓ Confirm Inventory", use_container_width=True, disabled=len(st.session_state.inventory) == 0, type="primary"):
                st.session_state.confirmed = True
                st.toast("Inventory confirmed. ChefNova will now use it for recipe feasibility.")
                st.rerun()

        status = "Confirmed" if st.session_state.confirmed else "Needs review"
        st.info(f"Inventory status: **{status}** · {len(st.session_state.inventory)} item(s)")


# ---------- Get Recipe ----------
QUICK_PICKS = ["⚡ Quick", "💪 High protein", "🌶️ Spicy", "🍲 Comfort food", "🥗 Light", "🕒 Use what expires",
               "👥 Feeds a crowd", "🧺 Few ingredients"]


def show_get_recipe():
    page_header("🍳 Get Recipe", "What are you craving?",
                "Tell us the mood. Your diet, time and avoid list stay locked in as hard limits.")

    if not st.session_state.confirmed:
        st.warning("Your inventory is not confirmed. Confirm it first so ChefNova can accurately label recipes as Cook now / Almost ready.")

    st.markdown('<div class="section-title">What would you like to cook?</div>', unsafe_allow_html=True)

    st.session_state.request = st.text_area(
        "Meal request",
        value=st.session_state.request,
        placeholder="e.g. I want a quick spicy vegetarian dinner with lots of protein...",
        height=100,
        label_visibility="collapsed",
    )

    def keep_quick_picks():
        # The widget's own value is dropped on other pages; recommendations read this copy.
        st.session_state.quick_picks = list(st.session_state.get("quick_picks_input") or [])

    st.session_state.quick_picks_input = list(st.session_state.get("quick_picks") or [])
    st.pills("Quick picks", QUICK_PICKS, selection_mode="multi", key="quick_picks_input", on_change=keep_quick_picks,
             help="Tap to add a preference. These shape the suggestions; the hard filters below stay hard.")

    st.markdown('<div class="section-title" style="font-size:15px;">Hard filters</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        st.selectbox("Diet", DIET_CHOICES, key="diet_pref", on_change=save_preference, args=("diet_pref",))
    with c2:
        st.selectbox(
            "Maximum cooking time",
            MAX_TIME_CHOICES,
            key="max_time_pref",
            on_change=save_preference,
            args=("max_time_pref",),
        )
    st.multiselect(
        "Other dietary needs",
        NEED_CHOICES,
        key="needs_pref",
        help="Each is a hard filter, checked ingredient by ingredient. Halal and kosher meat must be certified, "
             "which ChefNova cannot know, so those recipes warn you to check.",
        on_change=save_preference,
        args=("needs_pref",),
    )
    st.text_input(
        "Avoid ingredients and allergens",
        key="avoid_pref",
        placeholder="peanuts, shellfish, sesame",
        help="Recipes that list these ingredients are dropped. This is a hard filter, not an allergy check.",
        on_change=save_preference,
        args=("avoid_pref",),
    )

    st.markdown('<div class="section-title" style="font-size:15px;">Ranking preferences</div>', unsafe_allow_html=True)
    c3, c4, c5 = st.columns([1, 1.3, 1])
    with c3:
        st.selectbox("Cuisine", CUISINE_CHOICES, key="cuisine_pref", on_change=save_preference, args=("cuisine_pref",))
    with c4:
        st.selectbox(
            "Prioritize",
            PRIORITY_CHOICES,
            key="priority_pref",
            on_change=save_preference,
            args=("priority_pref",),
        )
    with c5:
        st.checkbox(
            "Prefer high protein",
            key="high_protein_pref",
            on_change=save_preference,
            args=("high_protein_pref",),
        )

    st.markdown("<br>", unsafe_allow_html=True)
    if st.button("Rank My Recipes  →", use_container_width=True, type="primary"):
        if not st.session_state.confirmed:
            st.warning("Confirm your inventory first so ChefNova knows what you actually have.")
        else:
            st.session_state.temporary_exclusions = []
            st.session_state.conversation_max_time = None
            st.session_state.conversation_keywords = []
            st.session_state.messages = []
            refresh_recommendations()
            st.session_state.page = "Recommendations"
            st.rerun()


    st.caption(
        "Ranking uses Groq first, with Gemini as fallback. Add either key on Home, or set GROQ_API_KEY / GEMINI_API_KEY. "
        "Diet, time, and avoid are hard filters. An empty pantry or a missing key is not sent."
    )


# ---------- Recommendations ----------
def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _time_label(recipe):
    minutes = recipe.get("time")
    return "time not listed" if minutes is None else f"{minutes} min"


def _protein_label(recipe):
    protein = recipe.get("protein")
    return "protein not listed" if protein is None else f"{protein}g protein"


def recipe_card(result, key):
    recipe = result["recipe"]
    if not result["missing"]:
        missing_note = "Check amounts: " + ", ".join(result["uncertain"]) if result["uncertain"] else "No required ingredients missing"
    else:
        missing_note = "Missing: " + ", ".join(str(item) for item in result["missing"])
    notes = " ".join(result.get("field_notes") or [])
    if notes:
        missing_note = f"{missing_note}. {notes}"
    diet = recipe.get("diet") or "diet not listed"
    tags = "".join(f'<span class="pill">{_esc(tag)}</span>' for tag in recipe.get("tags") or [])
    if result.get("uses_soon"):
        tags += f'<br><span class="soon-badge">🕒 Uses {_esc(", ".join(result["uses_soon"]))} before it expires</span>'
    if result.get("rating") == "loved":
        tags += '<span class="rating-badge">♥ You loved this</span>'
    elif result.get("rating") == "disliked":
        tags += '<span class="rating-badge">You disliked this</span>'
    photo = cached_dish_photo(recipe.get("title"), recipe.get("diet")) if dish_photos_enabled() else None
    if photo:
        image = (f'<div class="recipe-image photo" title="{_esc(photo["name"])} · {_esc(photo["credit"])}">'
                 f'<img src="{_esc(photo["url"])}" alt="A similar dish: {_esc(photo["name"])}"><span>Similar dish</span></div>')
    else:
        image = f'<div class="recipe-image">{_esc(recipe.get("emoji") or "🍽️")}</div>'
    st.markdown(
        f"""
        <div class="recipe-card">
            {image}
            <div class="recipe-body">
                <div class="score-badge">{result['score']}% pantry match</div><br>
                <span class="{result['status_class']}">{_esc(result['status'])}</span>
                <div class="recipe-name" style="margin-top:10px;">{_esc(recipe.get('title'))}</div>
                <div class="recipe-meta">⏱ {_esc(_time_label(recipe))} &nbsp; · &nbsp; 💪 {_esc(_protein_label(recipe))} &nbsp; · &nbsp; {_esc(diet)}</div>
                <div>{tags}</div>
                <div class="recipe-reason"><b>Why this?</b> {_esc(result['reason'])}<br>{_esc(missing_note)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("View recipe", key=key, use_container_width=True):
        st.session_state.details_return = "Recommendations"
        open_recipe(recipe)
        st.rerun()


def show_recommendations():
    page_header("✨ Recommendations", "Picked for your kitchen",
                "Fresh ideas from what you have. Anything that breaks your diet, time or avoid list never shows up, "
                "and the percent on each card is how much of it is already in your pantry.")

    chips = [st.session_state.diet_pref, *(st.session_state.get("needs_pref") or []),
             st.session_state.max_time_pref, st.session_state.priority_pref]
    if st.session_state.cuisine_pref != "Any":
        chips.append(st.session_state.cuisine_pref)
    if st.session_state.high_protein_pref:
        chips.append("High protein preferred")
    if (st.session_state.avoid_pref or "").strip():
        chips.append("Avoid: " + st.session_state.avoid_pref.strip())
    if st.session_state.temporary_exclusions:
        chips.append("Also avoiding: " + ", ".join(st.session_state.temporary_exclusions))
    st.markdown("".join(f'<span class="pill">{_esc(chip)}</span>' for chip in chips), unsafe_allow_html=True)

    if st.session_state.recommendation_error:
        st.error(st.session_state.recommendation_error)
    elif st.session_state.recommendation_notice:
        st.info(st.session_state.recommendation_notice)

    if st.session_state.recommendation_candidates is None and not st.session_state.recommendation_error:
        st.info("Rank recipes from Get Recipe. Recipes appear after an AI provider responds.")
        recipes = []
    else:
        recipes = visible_recommendations()
        if st.session_state.recommendation_error:
            pass
        elif not st.session_state.recommendation_candidates:
            st.warning("The AI provider returned no recipes. No meals were invented to fill the gap.")
        elif not recipes:
            st.warning("No returned recipes satisfy the current hard filters. Try a longer time, a different diet, or a shorter avoid list.")
        if st.session_state.get("unlabeled_names"):
            st.info(
                "Some ingredients could not be checked against your diet, so recipes using them are hidden: "
                + ", ".join(st.session_state.unlabeled_names[:6])
                + (". " + st.session_state.label_error if st.session_state.get("label_error") else ".")
            )

    if recipes:
        st.markdown('<div class="section-title">ChefNova recommends</div>', unsafe_allow_html=True)
        # Track B found the diet filter misses about half of unlisted animal products, so say so where it matters.
        st.caption(
            "Diet and avoid filters are preference filters, not allergy checks. "
            "Always check every ingredient against your own needs before cooking."
        )
        top_results = recipes[:3]
        if dish_photos_enabled():
            with st.spinner("Finding photos…"):
                prefetch((result["recipe"].get("title"), result["recipe"].get("diet")) for result in top_results)
        cols = st.columns(len(top_results), gap="medium")
        for i, (col, result) in enumerate(zip(cols, top_results)):
            with col:
                recipe_card(result, key=f"view_{result['recipe']['id']}_{i}")

        with st.expander("How is the match calculated?"):
            st.markdown(
                f"""
                Groq `{GROQ_RECIPE_MODEL}` proposes up to four recipes from the confirmed pantry,
                with Gemini `{RECIPE_MODEL}` as fallback when a Gemini key is available.
                The app then checks that JSON locally.

                - **Cook now** means all listed amounts fit the confirmed pantry.
                - **Check quantities** means ingredient names match, but some amounts or units could not be verified.
                - **Almost ready** means one or two ingredients are missing.
                - **Needs shopping** means three or more ingredients are missing, or the ingredient list was blank.
                - The percent is that pantry overlap. Diet, maximum time, and avoid ingredients are hard filters.
                - For a vegetarian, vegan, or peanut-free limit, each ingredient is checked against a saved label.
                  The AI labels a new ingredient once; after that the check is a lookup. Items that depend on
                  the brand, such as some cheeses, stay visible with a warning.
                - A missing time or protein stays visible and is marked. It is not filled in.
                - Chat refinements reorder or hide this list. Refresh recipes when you want a new set.
                """
            )

    st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)
    st.markdown('<div style="font-size:19px;font-weight:650;margin-bottom:5px;">Ask ChefNova</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="small-note" style="margin-bottom:9px;">Refine the current results without restarting. Temporary statements do not silently change your confirmed pantry.</div>',
        unsafe_allow_html=True,
    )

    refine_text = st.chat_input("e.g. I don't have spinach · make it under 15 minutes · something spicy")
    if refine_text:
        process_refinement(refine_text)
        st.rerun()

    audio = st.audio_input("Or refine by voice", key="recommendation_audio")
    if audio is not None:
        audio_hash = hash(audio.getvalue())
        if audio_hash != st.session_state.last_refine_audio_hash:
            transcript, error = speech_to_text(
                audio,
                groq_api_key=st.session_state.groq_api_key.strip() or None,
            )
            st.session_state.last_refine_audio_hash = audio_hash
            if error:
                st.warning(error)
            elif transcript:
                process_refinement(transcript)
                st.rerun()

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.write(msg["text"])

    action_left, action_right = st.columns(2)
    with action_left:
        if st.button("Refresh recipes", use_container_width=True, disabled=st.session_state.get("recipe_request_active", False)):
            if not st.session_state.confirmed:
                st.warning("Confirm your inventory before asking again.")
            else:
                refresh_recommendations()
                st.rerun()
    with action_right:
        if st.session_state.temporary_exclusions or st.session_state.conversation_max_time or st.session_state.conversation_keywords:
            if st.button("Reset conversational refinements", use_container_width=True):
                st.session_state.temporary_exclusions = []
                st.session_state.conversation_max_time = None
                st.session_state.conversation_keywords = []
                st.session_state.messages = []
                st.rerun()


# ---------- Recipe details ----------
RATING_TAGS = ["Too spicy", "Too bland", "Took longer than listed", "Too many dishes", "Portion too small",
               "Portion too big", "Would cook again"]
REPORT_RULES = ["Vegetarian", "Vegan", "Peanut-free", *NEED_CHOICES, "An ingredient I avoid", "Something else"]


def open_recipe(recipe, page="Recipe Details"):
    """Show a recipe from anywhere (recommendations, saved, history). The checks run again on the details page."""
    st.session_state.selected_recipe = {"recipe": recipe}
    st.session_state.selected_recipe_id = recipe.get("id")
    st.session_state.servings_wanted = None
    st.session_state.cook_step = 0
    st.session_state.page = page


def current_recipe_view():
    """(recipe scaled to the chosen servings, its checked card) or (None, None) if it no longer passes."""
    selected = st.session_state.selected_recipe
    if not selected or not selected.get("recipe"):
        return None, None
    recipe = selected["recipe"]
    wanted = st.session_state.servings_wanted
    factor = servings_factor(recipe, wanted) if recipe.get("servings") else (wanted or 1.0)
    scaled = scale_recipe(recipe, factor)
    constraints = current_constraints()
    checked = rank_recipes([scaled], constraints, st.session_state.inventory, recipe_labels([scaled], constraints))
    return scaled, (checked[0] if checked else None)


def back_button(label=None, key=None):
    if label is None:
        label = "← Back to " + {"Saved & History": "saved recipes", "Plan My Week": "your week plan"}.get(
            st.session_state.get("details_return"), "recommendations")
    if st.button(label, use_container_width=True, key=key):
        st.session_state.page = st.session_state.get("details_return", "Recommendations")
        st.rerun()


def show_recipe_details():
    recipe, result = current_recipe_view()
    if recipe is None:
        st.warning("Choose a recipe from Recommendations first.")
        back_button()
        return
    if result is None:
        st.warning("This recipe no longer matches your current hard filters, so it is not shown.")
        back_button("Back")
        return
    profile = st.session_state.profile
    ingredients = recipe.get("ingredients") or []
    missing = result["missing"]
    uncertain = result["uncertain"]
    present = [item for item in ingredients if item not in missing and item not in uncertain]
    diet = recipe.get("diet") or "diet not listed"
    field_notes = result["field_notes"]
    key = recipe_key(recipe.get("title"))
    saved_keys = {item.recipe_key for item in store.list_saved_recipes(profile)}

    st.markdown(f'<div class="ph"><span class="ph-eyebrow">🍽 Recipe</span>'
                f'<div class="page-title">{_esc(recipe.get("title"))}</div></div>', unsafe_allow_html=True)
    servings_text = f"serves {recipe['servings']:g}" if recipe.get("servings") else "servings not listed"
    st.markdown(
        f'<div class="page-subtitle">{_esc(_time_label(recipe))} · {_esc(servings_text)} · {_esc(_protein_label(recipe))} · '
        f'{_esc(diet)} · Source: {_esc(recipe.get("source"))}</div>',
        unsafe_allow_html=True,
    )
    if field_notes:
        st.warning(" ".join(field_notes))
    show_label_checks(recipe)

    a1, a2, a3, a4 = st.columns(4)
    with a1:
        if key in saved_keys:
            if st.button("♥ Saved · remove", use_container_width=True):
                store.unsave_recipe(profile, key)
                st.rerun()
        elif st.button("♡ Save recipe", use_container_width=True):
            store.save_recipe(profile, st.session_state.selected_recipe["recipe"])
            st.toast("Saved. Find it under Saved & History.")
            st.rerun()
    with a2:
        lines = shopping_lines(recipe, st.session_state.inventory)
        if st.button(f"🛒 Add {len(lines)} to shopping list", use_container_width=True, disabled=not lines):
            store.add_shopping_items(profile, [ShoppingItemCreate(**line) for line in lines])
            st.toast("Added the missing ingredients to your shopping list.")
    with a3:
        if st.button("👩‍🍳 Start cooking mode", use_container_width=True, disabled=not recipe.get("instructions")):
            st.session_state.cook_step = 0
            st.session_state.page = "Cook"
            st.rerun()
    with a4:
        if st.button("✓ I cooked this", use_container_width=True):
            st.session_state.show_cooked_form = True

    if st.session_state.get("show_cooked_form"):
        show_cooked_form(recipe)

    left, right = st.columns([1.55, 1], gap="large")
    with left:
        show_dish_photo(recipe)
        base = st.session_state.selected_recipe["recipe"]

        def keep_servings():
            # The widget's own key is dropped when the page changes; cooking mode reads this copy.
            st.session_state.servings_wanted = st.session_state.servings_input

        if base.get("servings"):
            st.session_state.servings_input = int(st.session_state.servings_wanted or base["servings"])
            st.number_input("Servings", min_value=1, max_value=50, step=1, key="servings_input",
                            on_change=keep_servings, help="Amounts and the pantry check update for this many people.")
        else:
            st.session_state.servings_input = float(st.session_state.servings_wanted or 1.0)
            st.number_input("Scale amounts", min_value=0.25, max_value=10.0, step=0.25, key="servings_input",
                            on_change=keep_servings,
                            help="The recipe did not say how many it serves, so this multiplies every amount.")
        st.markdown('<div class="section-title">Ingredients</div>', unsafe_allow_html=True)
        if not ingredients:
            st.markdown("- Ingredients were not returned.")
        for ingredient in ingredients:
            symbol = "✓" if ingredient in present else "!"
            amount = result["required_amounts"].get(ingredient)
            label = f"{ingredient} ({amount[0]:g} {amount[1]})" if amount else ingredient
            short = result.get("shortfall", {}).get(ingredient)
            if short:
                label += f" — you need {short[0]:g} {short[1]} more"
            st.markdown(f"- {symbol} {_esc(label)}")

        st.markdown('<div class="section-title">Steps</div>', unsafe_allow_html=True)
        steps = recipe.get("instructions") or []
        if not steps:
            st.markdown("Steps were not returned.")
        for i, step in enumerate(steps, start=1):
            st.markdown(f"**{i}.** {_esc(step)}")

    with right:
        st.markdown(
            f"""
            <div class="card">
                <div class="small-note">WHY CHEFNOVA RECOMMENDED THIS</div>
                <div style="font-size:23px;font-weight:700;margin-top:8px;">{_esc(str(result['score']) + '% pantry match')}</div>
                <div class="small-note" style="margin-top:10px;">{_esc(result["reason"])}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.markdown("<br>", unsafe_allow_html=True)
        show_meal_cost(recipe)
        st.markdown("<br>", unsafe_allow_html=True)
        # A bordered container, not a <div class="card"> opened and closed in separate calls, which
        # renders as an empty box above the content.
        with st.container(border=True):
            st.markdown('<div class="small-note">INVENTORY CHECK</div>', unsafe_allow_html=True)
            st.markdown(
                f'<div class="available">✓ Available: {_esc(", ".join(present) if present else "None of the required ingredients")}</div>',
                unsafe_allow_html=True,
            )
            if missing:
                st.markdown(f'<div class="missing">! Missing: {_esc(", ".join(missing))}</div>', unsafe_allow_html=True)
                substitutions = recipe.get("substitutions") or {}
                lines = [f"**{_esc(item)}:** try {_esc(substitutions[item])}" for item in missing if item in substitutions]
                if lines:
                    st.markdown("**Possible substitutions**")
                    for line in lines:
                        st.markdown(f"- {line}")
            if uncertain:
                st.warning("Check amounts: " + ", ".join(uncertain))
            if result["status"] == "Cook now":
                st.success("Cook now: the listed amounts fit your confirmed pantry.")

        st.markdown("<br>", unsafe_allow_html=True)
        show_rating_form(recipe)
        st.markdown("<br>", unsafe_allow_html=True)
        show_report_form(recipe)
        st.markdown("<br>", unsafe_allow_html=True)
        back_button(key="details_back")


def show_label_checks(recipe):
    """Disputed ingredients warn until the user checks the brand they buy: by reading its package label
    here, or by ticking that they checked it themselves."""
    labels = with_product_checks(st.session_state.get("ingredient_labels") or {})
    checks = st.session_state.get("product_checks") or {}
    acknowledged = set(st.session_state.get("acknowledged_labels") or [])
    names = sorted({normalize_name(name) for name in label_names(recipe) if str(name).strip()})
    disputed = [name for name in names if "disputed" in (labels.get(name) or {}).values()]
    checked = [name for name in names if name in checks]
    if not disputed and not checked:
        return
    reading = st.session_state.get("label_reading")
    with st.expander("Ingredients whose label depends on the brand", expanded=bool(reading)):
        show_package_check(disputed, names, checks)
        if not disputed:
            return
        st.markdown("**Or tick it yourself**")
        st.caption("Tick one once you have checked the product you buy. It stops warning you; nobody else is affected.")
        for name in disputed:
            checked = st.checkbox(f"I checked my {name}", value=name in acknowledged, key=f"ack_{name}")
            if checked and name not in acknowledged:
                store.acknowledge_label(st.session_state.profile, name)
                st.rerun()
            elif not checked and name in acknowledged:
                store.forget_acknowledgement(st.session_state.profile, name)
                st.rerun()


def show_package_check(disputed, names, checks):
    """Read the ingredient list of the package the user buys, and keep the answer for this user."""
    profile = st.session_state.profile
    for name in [name for name in names if name in checks]:
        check = checks[name]
        settled = ", ".join(f"{FIELD_NAMES.get(field, field).lower()}: {value}" for field, value in check.labels.items())
        c1, c2 = st.columns([4, 1])
        c1.caption(f"✓ **{name}** is checked from your package"
                   f"{' (' + check.product + ')' if check.product else ''} on {check.checked_at[:10]}. {settled}.")
        if c2.button("Forget", key=f"forget_check_{name}", use_container_width=True):
            store.forget_product_check(profile, name)
            st.rerun()
    st.markdown("**Check the package you buy**")
    st.caption("Photograph or type its ingredient list. ChefNova finds the words that decide each question, "
               "shows them to you, and uses the answer for you only.")
    options = disputed + [name for name in names if name not in disputed]
    target = st.selectbox("Ingredient", options, key="label_target")
    product = st.text_input("Product (optional)", key="label_product", placeholder="e.g. the brand and product name")
    photo = st.file_uploader("Photo of the ingredient list", type=["png", "jpg", "jpeg", "webp"], key="label_photo")
    typed = st.text_area("Or type the ingredient list", key="label_text", height=90,
                         placeholder="Ingredients: milk, salt, animal rennet. May contain traces of nuts.")
    # Never disabled: typed text only reaches the app when the box loses focus, which this click does.
    if st.button("Read the label", key="read_label"):
        text = typed.strip()
        if not text and photo is not None:
            text = ocr_label_photo(photo)
        elif not text:
            st.warning("Add a photo of the ingredient list, or type it, first.")
        if text:
            with st.spinner("Reading the label…"):
                result = read_label(
                    text,
                    (st.session_state.groq_api_key or "").strip() or os.getenv("GROQ_API_KEY"),
                    (st.session_state.gemini_api_key or "").strip() or os.getenv("GEMINI_API_KEY"),
                )
            st.session_state.label_reading = {"name": target, "product": product.strip(), "text": text,
                                              "reading": result}
    pending = st.session_state.get("label_reading")
    if not pending or pending["name"] != target:
        return
    result = pending["reading"]
    if result.error:
        st.info(result.error)
    if result.labels:
        st.dataframe(
            pd.DataFrame([{"Question": FIELD_NAMES.get(field, field), "Answer": value,
                           "Words on the label": result.evidence.get(field, "")}
                          for field, value in result.labels.items()]),
            hide_index=True, use_container_width=True,
        )
        unsettled = [FIELD_NAMES[field] for field in label_fields(current_constraints())
                     if field in FIELD_NAMES and field not in result.labels]
        if unsettled:
            st.caption("This label did not settle: " + ", ".join(unsettled) + ". Your usual warning stays for those.")
        c1, c2 = st.columns(2)
        if c1.button(f"Use this for my {target}", type="primary", key="save_label_reading", use_container_width=True):
            try:
                store.save_product_check(profile, target, result.labels, result.evidence, pending["product"])
            except SAVE_ERRORS as exc:
                st.error(f"Nothing was saved. {describe_save_error(exc)}")
                return
            st.session_state.label_reading = None
            st.toast(f"Saved. Recipes now use your {target}'s label. If it breaks a limit, they are hidden.")
            st.rerun()
        if c2.button("Discard", key="discard_label_reading", use_container_width=True):
            st.session_state.label_reading = None
            st.rerun()
    with st.expander("Text that was read"):
        st.text(pending["text"])


def ocr_label_photo(photo):
    """Text from a photo of an ingredient list, or "" with an error shown. Only text is sent to the AI."""
    temp_path = None
    try:
        suffix = "." + photo.name.rsplit(".", 1)[-1].lower() if "." in photo.name else ".png"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(photo.getvalue())
            temp_path = tmp.name
        with st.spinner("Reading the photo…"):
            text = extract_text_with_ocr(temp_path)
    except Exception as exc:  # noqa: BLE001 - OCR may be missing or fail; typing still works
        st.error(f"Could not read the photo ({type(exc).__name__}). Type the ingredient list instead.")
        return ""
    finally:
        if temp_path:
            Path(temp_path).unlink(missing_ok=True)
    if not (text or "").strip():
        st.error("No text was found in the photo. Try a closer, sharper photo, or type the list.")
    return (text or "").strip()


def cached_dish_photo(title, diet):
    """Looked up once per title and diet per server process, so reruns and other users reuse it."""
    photo = cached_photo(str(title or ""), diet)
    return None if photo is None else photo.__dict__


def show_dish_photo(recipe):
    """A real photo of a similar dish, clearly labelled, or nothing when no close match exists."""
    if not dish_photos_enabled():
        return
    with st.spinner("Looking for a photo…"):
        photo = cached_dish_photo(str(recipe.get("title") or ""), recipe.get("diet"))
    if not photo:
        return
    st.image(photo["url"], use_container_width=True)
    credit = f" · Photo: {_esc(photo['credit'])}" if photo["credit"] else ""
    st.markdown(
        f'<div class="small-note">Similar dish: {_esc(photo["name"])}, not this exact recipe{credit} · '
        f'<a href="{_esc(photo["page"])}" target="_blank" rel="noopener">{_esc(photo["source"])}</a></div>',
        unsafe_allow_html=True,
    )


def show_meal_cost(recipe):
    """What the recipe costs from the user's own grocery prices; never a guess."""
    cost = recipe_cost(recipe, st.session_state.inventory)
    in_pantry = len(cost["priced"]) + len(cost["unpriced"])
    # One HTML block: a <div class="card"> opened in one st.markdown call and closed in another
    # renders as an empty box, because each call is its own element.
    if cost["cost"] is None:
        headline = '<div style="font-size:18px;font-weight:700;margin-top:8px;">No prices yet</div>'
        notes = ["Prices come from your receipts, or type them in the Unit cost column on My Inventory."]
    else:
        headline = f'<div style="font-size:23px;font-weight:700;margin-top:8px;">≈ {money(cost["cost"])}</div>'
        notes = [f"From your pantry, at the prices you paid · {len(cost['priced'])} of {in_pantry} pantry "
                 f"ingredient{'s' if in_pantry != 1 else ''} priced."]
        if cost["unpriced"]:
            notes.append("No price or amount for: " + ", ".join(cost["unpriced"]) + ".")
    if cost["to_buy"]:
        notes.append(f"Plus {len(cost['to_buy'])} to buy: " + ", ".join(cost["to_buy"]) + ".")
    body = "".join(f'<div class="small-note" style="margin-top:8px;">{_esc(note)}</div>' for note in notes)
    st.markdown(f'<div class="card"><div class="small-note">WHAT IT COSTS YOU</div>{headline}{body}</div>',
                unsafe_allow_html=True)


def show_cooked_form(recipe):
    """Take the cooked amounts out of the pantry, after the user checks them."""
    with st.container(border=True):
        st.markdown("**What did you use?** ChefNova takes these amounts out of your pantry.")
        rows = deduction_rows(recipe, st.session_state.inventory)
        if not rows:
            st.caption("None of this recipe's ingredients are in your pantry, so nothing will be taken out.")
            edited = pd.DataFrame(columns=["Ingredient", "In pantry", "Unit", "Use", "Note"])
        else:
            edited = st.data_editor(
                pd.DataFrame(rows), hide_index=True, use_container_width=True, key="cooked_editor",
                disabled=["Ingredient", "In pantry", "Unit", "Note"],
                column_config={"Use": st.column_config.NumberColumn("Use", min_value=0.0, step=0.25)},
            )
        c1, c2 = st.columns(2)
        if c1.button("Update pantry and log it", type="primary", use_container_width=True):
            uses = [(row["Ingredient"], row["Unit"], float(row["Use"] or 0)) for row in edited.to_dict("records")]
            cost = used_cost(uses, st.session_state.inventory)  # before the pantry changes
            try:
                store.consume(st.session_state.profile, uses)
                servings = recipe.get("servings")
                store.record_cooked(st.session_state.profile, st.session_state.selected_recipe["recipe"],
                                    servings=float(servings) if servings else None, cost=cost)
            except SAVE_ERRORS as exc:
                st.error(f"Nothing was changed. {describe_save_error(exc)}")
                return
            st.session_state.show_cooked_form = False
            st.session_state.confirmed = False
            st.toast("Pantry updated and recipe logged. Confirm the pantry before the next recipe.")
            st.rerun()
        if c2.button("Cancel", use_container_width=True):
            st.session_state.show_cooked_form = False
            st.rerun()


def show_rating_form(recipe):
    title = recipe.get("title") or "Untitled recipe"
    existing = next((r for r in st.session_state.get("user_ratings") or [] if r.recipe_key == recipe_key(title)), None)
    with st.container(border=True):
        st.markdown('<div class="small-note">AFTER COOKING</div>', unsafe_allow_html=True)
        st.markdown("**How was this recipe?**")
        options = {"loved": "👍 Loved", "okay": "😐 Okay", "disliked": "👎 No"}
        with st.form(f"rating_{recipe_key(title)}"):
            choice = st.radio("Rating", list(options), format_func=options.get, horizontal=True,
                              index=list(options).index(existing.rating) if existing else 0, label_visibility="collapsed")
            tags = st.multiselect("Anything to remember?", RATING_TAGS, default=existing.tags if existing else [])
            if st.form_submit_button("Save rating", use_container_width=True):
                store.rate_recipe(st.session_state.profile, title, choice, tags)
                st.toast("Thanks. Future suggestions take this into account.")
                st.rerun()
        if existing:
            st.caption(f"Your rating: {options[existing.rating]}" + (f" · {', '.join(existing.tags)}" if existing.tags else ""))


def show_report_form(recipe):
    with st.expander("⚑ This recipe broke my diet"):
        st.caption("Tell us which ingredient. A reviewer checks its label, and you can stop seeing it right away.")
        with st.form(f"report_{recipe_key(recipe.get('title'))}"):
            ingredient = st.selectbox("Ingredient", list(dict.fromkeys(label_names(recipe))) or ["(not listed)"])
            rule = st.selectbox("Which limit did it break?", REPORT_RULES)
            comment = st.text_area("What is wrong? (optional)", max_chars=1000)
            avoid_now = st.checkbox("Also avoid this ingredient for me from now on", value=True)
            if st.form_submit_button("Send report"):
                store.add_diet_report(st.session_state.profile, recipe.get("title") or "", ingredient, rule, comment)
                if avoid_now and ingredient != "(not listed)":
                    terms = parse_avoid_terms(st.session_state.avoid_pref)
                    if ingredient not in terms:
                        st.session_state.avoid_pref = ", ".join([*terms, ingredient])
                        save_preference("avoid_pref")
                st.toast("Report sent. Thank you.")
                st.rerun()


# ---------- Cooking mode ----------
def timer_widget(seconds, label):
    """A small countdown that runs in the browser, so the page does not have to rerun every second."""
    components.html(
        f"""
        <div style="font-family:Inter,sans-serif;display:flex;align-items:center;gap:10px;">
          <span style="font-size:14px;color:#555;">{html.escape(label)}</span>
          <span id="t" style="font-size:22px;font-weight:700;color:#8d4d2d;min-width:80px;">{seconds // 60}:{seconds % 60:02d}</span>
          <button id="go" style="border:1px solid #c9794b;background:#c9794b;color:#fff;border-radius:8px;padding:6px 12px;cursor:pointer;">Start</button>
          <button id="reset" style="border:1px solid #c9794b;background:#fff;color:#8d4d2d;border-radius:8px;padding:6px 12px;cursor:pointer;">Reset</button>
        </div>
        <script>
          const total = {int(seconds)}; let left = total, timer = null;
          const t = document.getElementById('t'), go = document.getElementById('go');
          const show = () => {{ t.textContent = Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0'); }};
          const beep = () => {{ try {{ const a = new AudioContext(), o = a.createOscillator(); o.connect(a.destination);
            o.frequency.value = 880; o.start(); setTimeout(() => o.stop(), 600); }} catch (e) {{}} }};
          go.onclick = () => {{
            if (timer) {{ clearInterval(timer); timer = null; go.textContent = 'Start'; return; }}
            go.textContent = 'Pause';
            timer = setInterval(() => {{ left -= 1; show();
              if (left <= 0) {{ clearInterval(timer); timer = null; go.textContent = 'Start'; t.textContent = 'Done!'; beep(); left = total; }}
            }}, 1000);
          }};
          document.getElementById('reset').onclick = () => {{ clearInterval(timer); timer = null; left = total; go.textContent = 'Start'; show(); }};
        </script>
        """,
        height=52,
    )


def show_cook_mode():
    recipe, result = current_recipe_view()
    if recipe is None or not recipe.get("instructions"):
        st.warning("Open a recipe first.")
        back_button("Back")
        return
    steps = recipe["instructions"]
    index = min(max(int(st.session_state.cook_step or 0), 0), len(steps) - 1)
    st.markdown(f'<div class="ph"><span class="ph-eyebrow">👩‍🍳 Cooking mode</span>'
                f'<div class="page-title">{_esc(recipe.get("title"))}</div></div>', unsafe_allow_html=True)
    photo = cached_dish_photo(recipe.get("title"), recipe.get("diet")) if dish_photos_enabled() else None
    if photo and index == 0:
        st.markdown(f'<div class="cook-photo"><img src="{_esc(photo["url"])}" alt="A similar dish: '
                    f'{_esc(photo["name"])}"></div><div class="small-note">Similar dish: {_esc(photo["name"])} · '
                    f'{_esc(photo["credit"])}</div>', unsafe_allow_html=True)
    dots = "".join(
        f'<div class="dot {"done" if n < index else "now" if n == index else ""}">{"✓" if n < index else n + 1}</div>'
        for n in range(len(steps)))
    st.markdown(f'<div class="stepper" aria-label="Step {index + 1} of {len(steps)}">{dots}</div>',
                unsafe_allow_html=True)
    ingredients = recipe.get("ingredients") or []
    with st.expander("Ingredients", expanded=index == 0):
        for item in ingredients:
            amount = (recipe.get("ingredient_amounts") or {}).get(normalize_name(item))
            st.markdown(f"- {_esc(item)}" + (f" ({amount[0]:g} {_esc(amount[1])})" if amount else ""))
    visual = step_visual(steps[index], ingredients)
    uses = "".join(f"<span>{_esc(item)}</span>" for item in visual["uses"])
    st.markdown(
        f'<div class="step-card"><div class="step-head"><div class="step-icon">{visual["icon"]}</div>'
        f'<div class="step-action">Step {index + 1} · {_esc(visual["action"])}</div></div>{_esc(steps[index])}'
        + (f'<div class="step-uses">{uses}</div>' if uses else "") + "</div>",
        unsafe_allow_html=True,
    )
    for n, seconds in enumerate(step_timers(steps[index])):
        timer_widget(seconds, f"Timer {n + 1}")
    if index < len(steps) - 1:
        st.markdown(f'<div class="up-next">Up next: {_esc(steps[index + 1])}</div>', unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3)
    if c1.button("← Previous", use_container_width=True, disabled=index == 0):
        st.session_state.cook_step = index - 1
        st.rerun()
    if index < len(steps) - 1:
        if c2.button("Next step →", type="primary", use_container_width=True):
            st.session_state.cook_step = index + 1
            st.rerun()
    elif c2.button("✓ Finished", type="primary", use_container_width=True):
        st.session_state.page = "Recipe Details"
        st.session_state.show_cooked_form = True
        st.rerun()
    if c3.button("Exit cooking mode", use_container_width=True):
        st.session_state.page = "Recipe Details"
        st.rerun()


# ---------- Shopping list ----------
def show_shopping_list():
    profile = st.session_state.profile
    page_header("🛒 Shopping List", "Grab these on your way home",
                "Tick items off as you shop, then move them into your pantry in one tap.")
    with st.form("shopping_add", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
        name = c1.text_input("Item", placeholder="e.g. lemons")
        quantity = c2.number_input("Amount", min_value=0.0, step=1.0, value=0.0, help="0 means not specified.")
        unit = c3.text_input("Unit", placeholder="count")
        c4.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if c4.form_submit_button("Add", use_container_width=True) and name.strip():
            try:
                store.add_shopping_items(profile, [ShoppingItemCreate(name=name.strip(), quantity=quantity or None, unit=unit)])
            except SAVE_ERRORS as exc:
                st.error(describe_save_error(exc))

    items = store.list_shopping(profile)
    if not items:
        st.info("Your shopping list is empty. Open a recipe and choose Add to shopping list, or add items above.")
        return
    for item in items:
        amount = "" if item.quantity is None else f" — {item.quantity:g} {item.unit}".rstrip()
        note = f"  ·  {item.note}" if item.note else ""
        checked = st.checkbox(f"{item.name}{amount}{note}", value=item.checked, key=f"shop_{item.id}")
        if checked != item.checked:
            store.set_shopping_checked(profile, item.id, checked)
            st.rerun()
    checked_ids = [item.id for item in items if item.checked]
    c1, c2, c3 = st.columns(3)
    if c1.button(f"Move {len(checked_ids)} bought item(s) to pantry", type="primary", use_container_width=True,
                 disabled=not checked_ids):
        moved = store.move_checked_to_pantry(profile)
        st.session_state.confirmed = False
        st.toast(f"Added to pantry: {', '.join(moved)}. Check amounts and expiry on My Inventory.")
        st.rerun()
    if c2.button("Remove ticked items", use_container_width=True, disabled=not checked_ids):
        store.delete_shopping_items(profile, checked_ids)
        st.rerun()
    text = "\n".join(
        f"[{'x' if item.checked else ' '}] {item.name}" + ("" if item.quantity is None else f" - {item.quantity:g} {item.unit}")
        for item in items
    )
    c3.download_button("Download list", text, file_name="chefnova-shopping-list.txt", use_container_width=True)


# ---------- Saved recipes and history ----------
def show_saved_and_history():
    profile = st.session_state.profile
    page_header("♡ Saved & History", "Your personal cookbook",
                "The recipes you saved, the meals you cooked, and how you rated them.")
    saved_tab, history_tab, ratings_tab = st.tabs(["♡ Saved", "🍳 Cooked", "★ Ratings"])
    with saved_tab:
        saved = store.list_saved_recipes(profile)
        if not saved:
            st.info("Save a recipe from its page to cook it again without asking the AI.")
        for n, item in enumerate(saved):
            with st.container(border=True):
                c1, c2, c3 = st.columns([3, 1, 1])
                c1.markdown(f"**{_esc(item.recipe.get('emoji') or '🍽️')} {_esc(item.title)}**  \n"
                            f"<span class='small-note'>Saved {item.at[:10]} · {_esc(_time_label(item.recipe))}</span>",
                            unsafe_allow_html=True)
                if c2.button("Open", key=f"open_saved_{n}", use_container_width=True):
                    st.session_state.details_return = "Saved & History"
                    open_recipe(item.recipe)
                    st.rerun()
                if c3.button("Remove", key=f"unsave_{n}", use_container_width=True):
                    store.unsave_recipe(profile, item.recipe_key)
                    st.rerun()
    with history_tab:
        cooked = store.list_cooked(profile)
        if not cooked:
            st.info("When you choose I cooked this, the recipe is logged here.")
        else:
            week = week_summary(cooked)
            line = f"**This week:** {week['meals']} meal{'s' if week['meals'] != 1 else ''} cooked"
            if week["cost"] is not None:
                priced = ("" if week["priced_meals"] == week["meals"]
                          else f" ({week['priced_meals']} of them priced)")
                line += f", about {money(week['cost'])} of groceries{priced}"
            st.markdown(line + ".")
        ratings = {r.recipe_key: r for r in st.session_state.get("user_ratings") or []}
        for n, item in enumerate(cooked):
            rating = ratings.get(item.recipe_key)
            extra = f" · rated {rating.rating}" if rating else ""
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"**{_esc(item.title)}**  \n<span class='small-note'>Cooked {item.at[:10]}"
                        f"{' · ' + format(item.servings, 'g') + ' servings' if item.servings else ''}"
                        f"{' · ' + money(item.cost) if item.cost is not None else ''}{extra}</span>",
                        unsafe_allow_html=True)
            if c2.button("Open", key=f"open_cooked_{n}", use_container_width=True):
                st.session_state.details_return = "Saved & History"
                open_recipe(item.recipe)
                st.rerun()
    with ratings_tab:
        ratings = st.session_state.get("user_ratings") or []
        if not ratings:
            st.info("Rate a recipe after cooking it. Loved recipes are suggested first and disliked ones last.")
        else:
            st.dataframe(
                pd.DataFrame([{"Recipe": r.title, "Rating": r.rating, "Notes": ", ".join(r.tags), "When": r.rated_at[:10]}
                              for r in ratings]),
                hide_index=True, use_container_width=True,
            )


# ---------- Plan my week ----------
PLAN_POOL_LIMIT = 16


def plan_pool():
    """Recipes to plan from: extra ideas fetched on this page, the latest recommendations, and saved recipes."""
    pool = list(st.session_state.get("plan_candidates") or [])
    seen = {recipe_key(recipe.get("title")) for recipe in pool}
    saved = [item.recipe for item in store.list_saved_recipes(st.session_state.profile)]
    for recipe in [*(st.session_state.get("recommendation_candidates") or []), *saved]:
        if recipe_key(recipe.get("title")) not in seen:
            pool.append(recipe)
            seen.add(recipe_key(recipe.get("title")))
    return pool[:PLAN_POOL_LIMIT]


def fetch_plan_ideas():
    """Ask for more recipes, different from the ones already in the pool, under the same hard limits."""
    pool = plan_pool()
    constraints = current_constraints()
    titles = ", ".join(str(recipe.get("title")) for recipe in pool if recipe.get("title"))
    if titles:
        constraints.request = (constraints.request + " " if constraints.request else "") + \
            f"Suggest different dinners from these: {titles}."
    result = recommend_recipes(
        st.session_state.inventory,
        constraints,
        api_key=(st.session_state.gemini_api_key or "").strip() or None,
        groq_api_key=(st.session_state.groq_api_key or "").strip() or None,
        provider_cooldowns=st.session_state.setdefault("recipe_provider_cooldowns", {}),
    )
    st.session_state.plan_error = result.error
    seen = {recipe_key(recipe.get("title")) for recipe in pool}
    new = [recipe for recipe in result.candidates if recipe_key(recipe.get("title")) not in seen]
    st.session_state.plan_candidates = [*pool, *new][:PLAN_POOL_LIMIT]
    return len(new)


def show_week_plan():
    profile = st.session_state.profile
    page_header("🗓 Plan My Week", "Your week, deliciously planned",
                "A few dinners that use up what expires first, with one shopping list for the rest.")
    if not st.session_state.confirmed:
        st.warning("Confirm your inventory first so the plan uses what you actually have.")
        if st.button("Go to My Inventory", key="plan_to_inventory"):
            st.session_state.page = "My Inventory"
            st.rerun()
        return
    soon = use_soon_items()
    if soon:
        st.markdown("🕒 **Use soon:** " + ", ".join(
            f"{row['Ingredient']} ({'today' if days_left(row) == 0 else str(days_left(row)) + ' d'})" for row in soon))
    else:
        st.caption("Nothing in your pantry expires within 3 days. Add expiry dates on My Inventory, "
                   "and the plan will use that food first.")
    c1, c2 = st.columns([2, 1])
    nights = c1.slider("Dinners to plan", min_value=2, max_value=5, value=3, key="plan_nights")
    pool = plan_pool()
    with c2:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        if st.button("Get more recipe ideas" if pool else "Get recipe ideas", use_container_width=True,
                     key="plan_fetch"):
            with st.spinner("Asking for more dinners…"):
                added = fetch_plan_ideas()
            if added:
                st.toast(f"Added {added} new idea{'s' if added != 1 else ''}.")
            st.rerun()
    if st.session_state.get("plan_error"):
        st.error(st.session_state.plan_error)
    if not pool:
        st.info("The plan is built from recipe ideas and your saved recipes that pass your diet, time and avoid "
                "limits. Get some ideas, or save recipes you like, to start.")
        return
    constraints = current_constraints()
    cards = rank_recipes(pool, constraints, st.session_state.inventory, recipe_labels(pool, constraints))
    if not cards:
        st.info("None of the ideas so far pass your limits. Get more ideas, or change your filters on Get Recipe.")
        return
    st.caption(f"Planning from {len(cards)} recipe{'s' if len(cards) != 1 else ''} that pass your limits. "
               "Each night counts only what the nights before it leave in your pantry.")
    plan = plan_week([card["recipe"] for card in cards], st.session_state.inventory,
                     [row["Ingredient"] for row in soon], nights)
    total, priced_nights = 0.0, 0
    for n, night in enumerate(plan["nights"], start=1):
        recipe = night["recipe"]
        cost = recipe_cost(recipe, st.session_state.inventory)
        if cost["cost"] is not None:
            total += cost["cost"]
            priced_nights += 1
        with st.container(border=True):
            left, right = st.columns([4, 1])
            details = [_time_label(recipe), recipe.get("diet") or "diet not listed"]
            if cost["cost"] is not None:
                details.append(f"≈ {money(cost['cost'])} from your pantry")
            left.markdown(f"**Night {n} · {_esc(recipe.get('emoji') or '🍽️')} {_esc(recipe.get('title'))}**  \n"
                          f"<span class='small-note'>{_esc(' · '.join(details))}</span>", unsafe_allow_html=True)
            if night["uses_soon"]:
                left.markdown(f'<span class="soon-badge">🕒 Uses {_esc(", ".join(night["uses_soon"]))}</span>',
                              unsafe_allow_html=True)
            buy = ", ".join(line["name"] for line in night["to_buy"])
            left.caption(f"To buy: {buy}" if buy else "Nothing to buy for this one.")
            if right.button("Open", key=f"plan_open_{n}", use_container_width=True):
                st.session_state.details_return = "Plan My Week"
                open_recipe(recipe)
                st.rerun()
    if len(plan["nights"]) < nights:
        count = len(plan["nights"])
        st.caption(f"Only {count} recipe{'s pass' if count != 1 else ' passes'} your limits so far. "
                   "Get more ideas for a longer plan.")
    if plan["unused_soon"]:
        st.warning("This plan does not use: " + ", ".join(plan["unused_soon"]) +
                   ". Get more ideas, or ask for them on Get Recipe.")
    elif soon:
        st.success("Everything that expires soon is used by this plan.")
    if priced_nights:
        st.markdown(f"**Pantry food used:** about {money(total)}"
                    + (f" for the {priced_nights} priced dinners." if priced_nights != len(plan["nights"]) else "."))
    st.markdown('<div class="section-title">Shopping for the plan</div>', unsafe_allow_html=True)
    if not plan["shopping"]:
        st.caption("Nothing to buy: the plan uses only what you have.")
        return
    st.dataframe(pd.DataFrame([{"Item": line["name"],
                                "Amount": "" if line["quantity"] is None else f"{line['quantity']:g} {line['unit']}".strip(),
                                "For": line["note"].removeprefix("for ")} for line in plan["shopping"]]),
                 hide_index=True, use_container_width=True)
    if st.button(f"🛒 Add {len(plan['shopping'])} to shopping list", key="plan_to_shopping", type="primary"):
        store.add_shopping_items(profile, [ShoppingItemCreate(**line) for line in plan["shopping"]])
        st.toast("Added the plan's shopping to your list.")


# ---------- Account ----------
def show_account():
    profile = st.session_state.profile
    account = store.get_account(profile)
    page_header("⚙ Account", "Your kitchen, your rules",
                "Your profile, password and data, and the packages you have checked.")
    if notice := st.session_state.pop("account_notice", None):
        st.info(notice)

    with st.container(border=True):
        st.markdown("**Profile**")
        if st.user.get("is_logged_in"):
            st.write(f"Signed in with Google as {st.user.get('email')}. Google manages your password and email.")
        else:
            st.write(f"Username: **{account['username']}**")
            state = "✓ verified" if account["email_verified"] else "not verified yet"
            st.write(f"Email: {account['email']} ({state})")
            if not account["email_verified"]:
                if not mailer.email_enabled():
                    st.caption("Email is not set up on this server, so verification codes cannot be sent.")
                else:
                    with st.form("verify_form"):
                        code = st.text_input("Verification code from your email")
                        c1, c2 = st.columns(2)
                        if c1.form_submit_button("Verify", type="primary"):
                            try:
                                store.verify_email(profile, code)
                                st.session_state.account_notice = "Your email is verified."
                            except TokenError as exc:
                                st.session_state.account_notice = str(exc)
                            st.rerun()
                        if c2.form_submit_button("Send a new code"):
                            send_verification_code(store, profile)
                            st.rerun()

    if account["has_password"]:
        with st.container(border=True):
            st.markdown("**Change password**")
            with st.form("change_password_form", clear_on_submit=True):
                current = st.text_input("Current password", type="password")
                new = st.text_input("New password", type="password", help="At least 8 characters.")
                again = st.text_input("Confirm new password", type="password")
                if st.form_submit_button("Change password"):
                    if new != again:
                        st.error("The two new passwords do not match.")
                    else:
                        try:
                            store.change_password(profile, current, new)
                            st.success("Password changed.")
                        except (ValueError, LoginLockedError) as exc:
                            st.error(str(exc))

    checks = store.list_product_checks(profile)
    if checks:
        with st.container(border=True):
            st.markdown("**Packages you checked**")
            st.caption("These answers come from package labels you read, and apply to you only. A recipe that one "
                       "of them rules out stays hidden; forget the check to see it again with the usual warning.")
            for check in checks:
                settled = ", ".join(f"{FIELD_NAMES.get(field, field).lower()}: {value}"
                                    for field, value in check.labels.items())
                c1, c2 = st.columns([4, 1])
                c1.markdown(f"**{_esc(check.name)}**{' · ' + _esc(check.product) if check.product else ''}  \n"
                            f"<span class='small-note'>{_esc(settled)} · checked {check.checked_at[:10]}</span>",
                            unsafe_allow_html=True)
                if c2.button("Forget", key=f"account_forget_{check.name}", use_container_width=True):
                    store.forget_product_check(profile, check.name)
                    st.rerun()

    with st.container(border=True):
        st.markdown("**Your data**")
        st.caption("Download everything ChefNova stores about you: account, preferences, pantry, shopping list, "
                   "saved and cooked recipes, ratings, checked packages, and reports. "
                   "Your password and API keys are not included.")
        st.download_button(
            "Download my data (JSON)",
            json.dumps(store.export_user(profile), indent=2, ensure_ascii=False),
            file_name=f"chefnova-{profile}.json",
            mime="application/json",
        )

    with st.container(border=True):
        st.markdown("**Delete account**")
        st.caption("This permanently deletes your account and everything in it. It cannot be undone.")
        with st.form("delete_account_form"):
            confirm = st.text_input(f"Type your username ({account['username']}) to confirm")
            password = st.text_input("Password", type="password") if account["has_password"] else None
            if st.form_submit_button("Delete my account permanently"):
                if confirm.strip().lower() != account["username"]:
                    st.error("The username does not match, so nothing was deleted.")
                    return
                if account["has_password"]:
                    try:
                        if store.check_password(profile, password or "") is None:
                            st.error("Wrong password, so nothing was deleted.")
                            return
                    except LoginLockedError as exc:
                        st.error(str(exc))
                        return
                store.delete_user(profile)
                log_out()
                st.rerun()


# ---------- Label review (admins) ----------
def show_label_review():
    if not is_admin():
        st.warning("Only reviewers can open this page.")
        return
    page_header("🏷 Label review", "The label review desk",
                "Saved labels decide every recipe that uses a name. Start with user reports, then the most-used "
                "names. A label you save here is never overwritten by the AI.")
    reports = store.list_diet_reports("open")
    st.markdown(f"**Open reports ({len(reports)})**")
    for report in reports:
        c1, c2, c3 = st.columns([4, 1, 1])
        c1.markdown(f"**{_esc(report.ingredient)}** broke *{_esc(report.rule)}* in {_esc(report.recipe_title)}  \n"
                    f"<span class='small-note'>{report.created_at[:10]} · {_esc(report.comment)}</span>",
                    unsafe_allow_html=True)
        if c2.button("Review label", key=f"review_{report.id}", use_container_width=True):
            st.session_state.review_name = report.ingredient
        if c3.button("Resolve", key=f"resolve_{report.id}", use_container_width=True):
            store.resolve_diet_report(report.id)
            st.rerun()

    st.markdown("**Saved labels**")
    search = st.text_input("Search names", key="label_search")
    rows = store.list_ingredient_labels(search)
    if rows:
        st.dataframe(pd.DataFrame(rows)[["name", "use_count", "source", *ALL_LABEL_FIELDS]],
                     hide_index=True, use_container_width=True, height=280)
    names = [row["name"] for row in rows]
    default = st.session_state.get("review_name")
    if default and default not in names:
        names.insert(0, default)
    if not names:
        return
    name = st.selectbox("Edit the label for", names, index=names.index(default) if default in names else 0)
    current = store.get_ingredient_labels([name]).get(name, {})
    with st.form("label_edit"):
        cols = st.columns(3)
        values = {}
        for n, field in enumerate(ALL_LABEL_FIELDS):
            options = list(LABEL_VALUES)
            values[field] = cols[n % 3].selectbox(field.replace("_", " "), options,
                                                  index=options.index(current.get(field, "disputed")))
        if st.form_submit_button("Save as reviewed (human) label", type="primary"):
            store.save_ingredient_labels({name: values}, source="human", model=f"reviewed by {st.session_state.profile}")
            st.session_state.ingredient_labels = {}  # Reload labels so this session uses the new one.
            st.success(f"Saved. Every recipe check now uses this label for {name}.")


# ---------- Evaluation plan ----------
def show_evaluation_plan():
    page_header("◎ Evaluation Plan", "How we test ChefNova",
                "Where our receipts and recipes come from, and the accuracy targets we measure against.")

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown('<div class="section-title">Receipt test set</div>', unsafe_allow_html=True)
        st.markdown(
            """
            **Suggested sources**
            - Walmart
            - Target
            - Costco
            - Aldi
            - Instacart / grocery-order screenshots

            **Suggested conditions**
            - clear digital receipt
            - clear phone photo
            - slightly blurry / folded receipt
            - long receipt
            - mixed grocery + non-food receipt

            Start with **20–30 receipts** so the team can manually create ground-truth labels and calculate precision/recall.
            """
        )

    with c2:
        st.markdown('<div class="section-title">Recipe source</div>', unsafe_allow_html=True)
        st.markdown(
            """
            **Current ranking:** Groq proposes recipes from the confirmed pantry, with Gemini as fallback. The app then applies diet, time, and avoid filters and checks ingredient overlap and verifies quantities when units match. Invalid model output shows an error and no recipes.

            A licensed recipe catalog can still replace free generation later. Until then, every shown recipe comes from an AI response that passed the JSON checks.
            """
        )

    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown('<div class="section-title">Target metrics</div>', unsafe_allow_html=True)
    metric_df = pd.DataFrame(
        [
            ["Grocery item precision", "≥ 90%", "Of extracted grocery items, how many are truly groceries?"],
            ["Grocery item recall", "≥ 85%", "Of true grocery items, how many were extracted?"],
            ["Quantity extraction accuracy", "≥ 80%", "Was the quantity parsed correctly?"],
            ["Manual / voice parsing accuracy", "≥ 90%", "Did natural language become the correct structured items?"],
            ["Dietary compliance", "100% target", "Hard dietary filters should never be violated."],
            ["Cook-now feasibility", "≥ 95%", "Recipes labeled Cook now should truly require no missing core ingredients."],
            ["Top-3 recommendation relevance", "≥ 80% positive", "Users find at least one top recommendation acceptable."],
        ],
        columns=["Metric", "Target", "Meaning"],
    )
    st.dataframe(metric_df, use_container_width=True, hide_index=True)


# ---------- Quick navigation (phones) ----------
MOBILE_NAV = {"🏠 Home": "Home", "🥕 Pantry": "My Inventory", "🍳 Recipes": "Get Recipe", "🗓 Plan": "Plan My Week",
              "🛒 Shopping": "Shopping List", "♡ Saved": "Saved & History"}


def go_from_mobile_nav():
    choice = st.session_state.get("mobile_nav_choice")
    if choice in MOBILE_NAV:
        st.session_state.page = MOBILE_NAV[choice]
    st.session_state.mobile_nav_choice = None


def show_mobile_nav():
    """One row of buttons at the top of every page. CSS shows it only on narrow screens."""
    with st.container(key="mobile_nav"):
        st.pills("Go to", list(MOBILE_NAV), key="mobile_nav_choice", on_change=go_from_mobile_nav,
                 label_visibility="collapsed")


show_mobile_nav()


# ---------- Router ----------
if st.session_state.page == "Home":
    show_home()
elif st.session_state.page == "My Inventory":
    show_inventory()
elif st.session_state.page == "Get Recipe":
    show_get_recipe()
elif st.session_state.page == "Recommendations":
    show_recommendations()
elif st.session_state.page == "Recipe Details":
    show_recipe_details()
elif st.session_state.page == "Cook":
    show_cook_mode()
elif st.session_state.page == "Plan My Week":
    show_week_plan()
elif st.session_state.page == "Shopping List":
    show_shopping_list()
elif st.session_state.page == "Saved & History":
    show_saved_and_history()
elif st.session_state.page == "Account":
    show_account()
elif st.session_state.page == "Label review":
    show_label_review()
elif st.session_state.page == "Evaluation Plan":
    show_evaluation_plan()
else:
    st.session_state.page = "Home"
    st.rerun()
