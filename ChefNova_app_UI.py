import html
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from app.ingredient_check import check_recipes
from app.recipe_recommendations import GROQ_RECIPE_MODEL, RECIPE_MODEL, Constraints, rank_recipes, recommend_recipes
from app.receipt_extractor import (
    extract_receipt,
    groq_chat_completion_with_schema_fallback,
    groq_extract_items_with_empty_retry,
)
from app.schemas import ReceiptExtraction
from app.storage import PantryStore, StorageError
from app.storage_models import (
    CUISINE_CHOICES,
    DIET_CHOICES,
    MAX_MINUTES_CHOICES,
    PRIORITY_CHOICES,
    PantryItemCreate,
    PreferencesUpdate,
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
# Cards are keyed st.container()s (Streamlit adds a `st-key-<key>` class), because an opening
# <div> in one st.markdown call and its </div> in another render as an empty box.
st.markdown(
    """
<style>
:root {
    --cn-bg: #f8f6f1;
    --cn-surface: #ffffff;
    --cn-border: #e6e0d5;
    --cn-text: #1f1d1a;
    --cn-muted: #6f6a62;
    --cn-accent: #b0602f;   /* 4.6:1 with white text */
    --cn-accent-dark: #8f4a22;
    --cn-accent-soft: #f7e9df;
    --cn-shadow: 0 6px 22px rgba(74,62,45,.06);
}
.stApp { background: var(--cn-bg); color: var(--cn-text); }
[data-testid="stHeader"] { background: rgba(248,246,241,.85); backdrop-filter: blur(8px); }
[data-testid="stMainBlockContainer"] { padding-top: 2.5rem; max-width: 1180px; }

/* ---- Sidebar ---- */
[data-testid="stSidebar"] { background: var(--cn-surface); border-right: 1px solid var(--cn-border); }
[data-testid="stSidebar"] > div:first-child { padding-top: 1.2rem; }
.brand { padding: 0 4px 6px; }
.brand-title { font-size: 24px; font-weight: 700; color: var(--cn-text); letter-spacing: -.01em; }
.brand-sub { font-size: 12px; color: var(--cn-muted); margin-top: 2px; }
.nav-label { font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: #9a9389; margin: 14px 4px 4px; }
[class*="st-key-nav_"] button {
    justify-content: flex-start !important;
    min-height: 40px !important;
    padding-left: 12px !important;
    border-radius: 10px !important;
    font-weight: 500 !important;
}
[class*="st-key-nav_"] button > div { width: 100%; justify-content: flex-start !important; }
[class*="st-key-nav_"] button > div > span { gap: 10px; }
[class*="st-key-nav_"] button[kind="secondary"] {
    background: transparent !important;
    border: 1px solid transparent !important;
    color: #3a342c !important;
}
[class*="st-key-nav_"] button[kind="secondary"]:hover { background: #f4efe7 !important; color: var(--cn-text) !important; }
[class*="st-key-nav_"] button[kind="primary"] {
    background: var(--cn-accent-soft) !important;
    border: 1px solid #efd7c6 !important;
    color: #8d4d2d !important;
    font-weight: 650 !important;
}
.status-badge {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600;
}
.status-badge::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.status-ok { background: #eef7eb; color: #41613b; }
.status-warn { background: #fff4e0; color: #8a6422; }
.status-off { background: #f0efe9; color: #6f6a62; }
.sidebar-row { display: flex; justify-content: space-between; align-items: center; font-size: 13px; color: #3a342c; margin: 6px 4px; }

/* ---- Typography ---- */
.page-title { font-size: 30px; font-weight: 700; color: var(--cn-text); margin-bottom: 3px; letter-spacing: -.02em; }
.hero-accent { display: inline-block; width: 42px; height: 4px; border-radius: 20px; background: var(--cn-accent); margin-bottom: 12px; }
.page-subtitle { color: var(--cn-muted); font-size: 14px; margin-bottom: 18px; max-width: 760px; line-height: 1.5; }
.section-title { font-size: 18px; font-weight: 650; color: var(--cn-text); margin: 2px 0 10px; }
.eyebrow { font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: #8a705f; }
.small-note { font-size: 12.5px; color: var(--cn-muted); line-height: 1.55; }

/* ---- Cards ---- */
[class*="st-key-card"] {
    background: var(--cn-surface);
    border: 1px solid var(--cn-border);
    border-radius: 16px;
    padding: 20px 22px;
    box-shadow: var(--cn-shadow);
}
.st-key-hero {
    background:
        linear-gradient(100deg, rgba(255,255,255,.97) 0%, rgba(255,255,255,.93) 55%, rgba(255,255,255,.6) 100%),
        url("https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=1600&q=80") center / cover;
    border: 1px solid var(--cn-border);
    border-radius: 22px;
    padding: 30px 34px 26px;
    box-shadow: var(--cn-shadow);
}
.st-key-hero [data-testid="stTextArea"] textarea { font-size: 15px; }
.st-key-hero_examples button[kind="tertiary"] {
    background: #f4efe7; border: 1px solid var(--cn-border); border-radius: 999px;
    padding: 4px 12px; min-height: 0; font-size: 12.5px; color: #4a4339;
}
.st-key-hero_examples button[kind="tertiary"]:hover { background: var(--cn-accent-soft); color: #8d4d2d; border-color: #efd7c6; }

/* ---- Step indicator ---- */
.steps { display: flex; gap: 8px; flex-wrap: wrap; margin: 0 0 18px; }
.step {
    display: flex; align-items: center; gap: 8px;
    padding: 5px 12px 5px 5px; border-radius: 999px; font-size: 13px;
    background: var(--cn-surface); border: 1px solid var(--cn-border); color: var(--cn-muted);
}
.step-num {
    width: 22px; height: 22px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
    font-size: 12px; font-weight: 700; background: #f0efe9; color: #6f6a62;
}
.step.done { color: #41613b; }
.step.done .step-num { background: #e3f0de; color: #41613b; }
.step.current { color: #8d4d2d; border-color: #efd7c6; background: var(--cn-accent-soft); font-weight: 600; }
.step.current .step-num { background: var(--cn-accent); color: #fff; }
.step-sep { color: #c5beb3; align-self: center; }

/* ---- Recipe cards ---- */
.recipe-card {
    background: var(--cn-surface);
    border: 1px solid var(--cn-border);
    border-radius: 16px;
    overflow: hidden;
    box-shadow: var(--cn-shadow);
    transition: transform .18s ease, box-shadow .18s ease;
}
.recipe-card:hover { transform: translateY(-3px); box-shadow: 0 12px 32px rgba(74,62,45,.12); }
.recipe-image {
    height: 112px; display: flex; align-items: center; justify-content: center;
    background: linear-gradient(135deg,#f3ede2,#e2d2b9); font-size: 46px;
}
.recipe-body { padding: 16px; }
.recipe-name { font-size: 17px; font-weight: 650; color: var(--cn-text); }
.recipe-meta { font-size: 12px; color: var(--cn-muted); margin: 6px 0 10px; }
.recipe-reason { font-size: 12.5px; color: #5d5850; line-height: 1.5; margin-top: 8px; min-height: 50px; }
.score-badge {
    display: inline-block; padding: 5px 9px; border-radius: 999px;
    background: var(--cn-accent-soft); color: #8d4d2d; font-size: 12px; font-weight: 700; margin-bottom: 8px;
}
.pill {
    display: inline-block; background: #f0efe9; color: #555;
    padding: 5px 10px; border-radius: 20px; margin: 0 5px 7px 0; font-size: 11.5px;
}
.emoji-banner { font-size: 54px; text-align: center; padding: 4px 0 10px; }
.available, .missing { border-radius: 10px; padding: 11px; font-size: 13px; margin-bottom: 8px; }
.available { background: #f2f7f1; border: 1px solid #d5e3d1; color: #41613b; }
.missing { background: #fff5f0; border: 1px solid #efd4c7; color: #8a4a34; }
.status-cook, .status-almost, .status-shop {
    display:inline-block; padding:6px 10px; border-radius:999px; font-size:11px; font-weight:700;
}
.status-cook { background:#eef7eb; color:#41613b; }
.status-almost { background:#fff7e8; color:#8a6422; }
.status-shop { background:#fff0eb; color:#8a4a34; }

/* Compact microphone control */
[data-testid="stAudioInput"] { width: 52px !important; min-width: 52px !important; overflow: hidden !important; margin: 0 !important; }
[data-testid="stAudioInput"] > div { width: 52px !important; min-width: 52px !important; overflow: hidden !important; }

/* ---- Buttons: one filled primary action per area, outlined secondary actions ---- */
button[kind="primary"], button[kind="primaryFormSubmit"] {
    border-radius: 10px; min-height: 42px; font-weight: 600;
    background: var(--cn-accent); border: 1px solid var(--cn-accent); color: #fff;
    transition: background .15s ease, border-color .15s ease;
}
button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover {
    background: var(--cn-accent-dark); border-color: var(--cn-accent-dark); color: #fff;
}
button[kind="secondary"], button[kind="secondaryFormSubmit"] {
    border-radius: 10px; min-height: 42px; font-weight: 550;
    background: var(--cn-surface); border: 1px solid #d9d1c4; color: #3a342c;
}
button[kind="secondary"]:hover, button[kind="secondaryFormSubmit"]:hover {
    border-color: var(--cn-accent); color: var(--cn-accent-dark); background: #fffaf6;
}

/* The page is light. Tab labels and typed fields were inheriting white theme text. */
[data-testid="stTabs"] [data-baseweb="tab"],
[data-testid="stTabs"] [data-baseweb="tab"] p { color: #3a342c !important; }
[data-testid="stTabs"] [aria-selected="true"],
[data-testid="stTabs"] [aria-selected="true"] p { color: var(--cn-text) !important; }
[data-testid="stTextInput"] input,
[data-testid="stTextInput"] input:focus,
[data-testid="stTextArea"] textarea,
[data-baseweb="input"] input {
    color: var(--cn-text) !important;
    -webkit-text-fill-color: var(--cn-text) !important;
    background-color: #fffdf9 !important;
    caret-color: var(--cn-text) !important;
}
[data-testid="stTextInput"] input::placeholder,
[data-testid="stTextArea"] textarea::placeholder,
[data-baseweb="input"] input::placeholder {
    color: #8a847b !important; -webkit-text-fill-color: #8a847b !important; opacity: 1 !important;
}
[data-testid="stTextInput"] label,
[data-testid="stTextInput"] label p,
[data-testid="stWidgetLabel"],
[data-testid="stWidgetLabel"] p { color: #202020 !important; }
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


def merge_inventory_items(items):
    rows = []
    for item in items:
        ingredient = str(item.get("Ingredient", "")).strip()
        if not ingredient:
            continue
        rows.append(
            {
                "name": ingredient.title(),
                "quantity": clean_number(item.get("Quantity", 1), 1),
                "unit": str(item.get("Unit", "count") or "count").strip(),
            }
        )
    return save_pantry(store.add_items, rows)


def extract_groceries_from_text(text, gemini_api_key=None, groq_api_key=None):
    """Groq-first grocery structuring with Gemini as fallback."""
    text = (text or "").strip()
    if not text:
        return None, "No grocery text was provided."

    prompt = f"""You are ChefNova's grocery input parser.
Convert the user's natural-language grocery list into structured grocery items.

Rules:
- Extract every grocery/food item explicitly mentioned.
- Never invent a quantity, unit, package size, or brand.
- If a field is unclear, return null.
- Preserve quantities and package descriptions exactly when stated.
- Ignore cooking instructions and unrelated commentary.
- Return only the requested JSON structure.

User input:
{text}
"""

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
    if st.session_state.conversation_keywords:
        extra = ", ".join(st.session_state.conversation_keywords)
        request = f"{request}\nAlso: {extra}".strip()
    return Constraints(
        diet=st.session_state.diet_pref,
        max_minutes=effective_max_time(),
        avoid=avoid,
        cuisine=st.session_state.cuisine_pref,
        priority=st.session_state.priority_pref,
        high_protein=bool(st.session_state.high_protein_pref),
        request=request,
    )


def refresh_recommendations():
    """Request recipes using Groq first, with Gemini as fallback."""
    if st.session_state.get("recipe_request_active"):
        return
    st.session_state.recipe_request_active = True
    gemini_key = (st.session_state.gemini_api_key or "").strip() or None
    groq_key = (st.session_state.groq_api_key or "").strip() or None
    notices = []
    try:
        result = recommend_recipes(
            st.session_state.inventory,
            current_constraints(),
            api_key=gemini_key,
            groq_api_key=groq_key,
            provider_cooldowns=st.session_state.setdefault("recipe_provider_cooldowns", {}),
        )
        if result.ok and result.candidates and (groq_key or gemini_key):
            # Label each ingredient once (cached), so the diet filter decides from labels, not word lists.
            with st.spinner("Checking ingredients against your diet..."):
                report = check_recipes(result.candidates, store=PantryStore(),
                                       groq_key=groq_key, gemini_key=gemini_key)
            if report.notice:
                notices.append(report.notice)
    finally:
        st.session_state.recipe_request_active = False
    st.session_state.recommendation_candidates = result.candidates
    st.session_state.recommendation_error = result.error
    st.session_state.recommendation_notice = " ".join(filter(None, [result.notice, *notices])) or None
    st.session_state.selected_recipe = None


def visible_recommendations():
    candidates = st.session_state.recommendation_candidates
    if st.session_state.recommendation_error or not candidates:
        return []
    return rank_recipes(candidates, current_constraints(), st.session_state.inventory)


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

# Only the starter rows of a brand-new profile. An emptied pantry stays empty.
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
        user = PantryStore().create_account(
            st.session_state.signup_username,
            st.session_state.signup_email,
            st.session_state.signup_password,
            seed_items=STARTER_ITEMS,
        )
    except (ValueError, *SAVE_ERRORS, OSError) as exc:
        st.session_state.auth_error = str(exc)
        return
    st.session_state.password_user = user.username


def require_login():
    """Show only the sign-in screen until the visitor signs in with Google or a password.

    Nothing from any pantry is read before then. A Google account is created on its first sign-in;
    a password account is created by the Create account form.
    """
    if st.user.get("is_logged_in") or st.session_state.get("password_user"):
        return
    st.markdown("## 🍳 ChefNova")
    st.write("Sign in to open your saved pantry, or create an account.")
    if error := st.session_state.pop("auth_error", None):
        st.error(error)

    # Keyed, so an error from Create account keeps that tab open instead of jumping back to Sign in.
    sign_in_tab, create_tab = st.tabs(["Sign in", "Create account"], key="auth_tab", on_change="rerun")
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
    st.stop()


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
    store.ensure_user(profile, seed_items=STARTER_ITEMS)

    rows = [
        {"Ingredient": item.name, "Quantity": clean_number(item.quantity, 0), "Unit": item.unit}
        for item in store.list_pantry(profile)
    ]
    if rows != st.session_state.get("inventory"):
        st.session_state.inventory = rows
        st.session_state.confirmed = False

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


# ---------- Navigation helpers ----------
NAV_ITEMS = [
    ("Home", ":material/home:"),
    ("My Inventory", ":material/kitchen:"),
    ("Get Recipe", ":material/restaurant_menu:"),
    ("Evaluation Plan", ":material/fact_check:"),
]
# Pages reached from Get Recipe keep that nav item highlighted.
NAV_PARENT = {"Recommendations": "Get Recipe", "Recipe Details": "Get Recipe"}


def set_page(page):
    """Button callback. Runs before the script, so the sidebar highlight is right on the same run."""
    st.session_state.page = page


def go_to(page):
    set_page(page)
    st.rerun()


def has_api_key():
    return bool((st.session_state.groq_api_key or "").strip() or (st.session_state.gemini_api_key or "").strip())


def status_badge(ok, ok_text, warn_text, warn_class="status-warn"):
    css = "status-ok" if ok else warn_class
    return f'<span class="status-badge {css}">{ok_text if ok else warn_text}</span>'


def step_indicator(current):
    """Show the confirm → preferences → pick flow. Step 1 counts as done only once the pantry is confirmed."""
    labels = ["Confirm pantry", "Set preferences", "Pick a recipe"]
    parts = []
    for number, label in enumerate(labels, start=1):
        if number == current:
            state = "current"
        elif number < current and (number != 1 or st.session_state.confirmed):
            state = "done"
        else:
            state = ""
        mark = "✓" if state == "done" else str(number)
        parts.append(f'<span class="step {state}"><span class="step-num">{mark}</span>{label}</span>')
    st.markdown('<div class="steps">' + '<span class="step-sep">›</span>'.join(parts) + "</div>", unsafe_allow_html=True)


# ---------- Sidebar ----------
with st.sidebar:
    st.markdown(
        """
        <div class="brand">
            <div class="brand-title">🍳 ChefNova</div>
            <div class="brand-sub">Your AI kitchen companion</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # The key inputs render below the status badge, so read their latest values first.
    for key_name in ("groq_api_key", "gemini_api_key"):
        if f"{key_name}_input" in st.session_state:
            st.session_state[key_name] = st.session_state[f"{key_name}_input"]

    active = NAV_PARENT.get(st.session_state.page, st.session_state.page)
    st.markdown('<div class="nav-label">Menu</div>', unsafe_allow_html=True)
    for label, icon in NAV_ITEMS:
        st.button(
            label,
            key=f"nav_{label.lower().replace(' ', '_')}",
            icon=icon,
            type="primary" if label == active else "secondary",
            use_container_width=True,
            on_click=set_page,
            args=(label,),
        )

    st.markdown('<div class="nav-label">Kitchen status</div>', unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="sidebar-row"><span>Pantry</span>{status_badge(st.session_state.confirmed, "Confirmed", "Needs review")}</div>
        <div class="sidebar-row"><span>Items</span><b>{len(st.session_state.inventory)}</b></div>
        <div class="sidebar-row"><span>AI provider</span>{status_badge(has_api_key(), "Key added", "No key", "status-off")}</div>
        """,
        unsafe_allow_html=True,
    )

    # Keys live here so every page that calls a model can use them.
    with st.expander("AI keys", icon=":material/key:", expanded=not has_api_key()):
        st.caption("Used only for this session. Not written to the repository, database, or logs. Groq is tried first, Gemini is the fallback; either works alone.")
        st.session_state.groq_api_key = st.text_input(
            "Groq API key",
            value=st.session_state.groq_api_key,
            type="password",
            placeholder="gsk_…",
            key="groq_api_key_input",
        )
        st.session_state.gemini_api_key = st.text_input(
            "Gemini API key",
            value=st.session_state.gemini_api_key,
            type="password",
            placeholder="AIza…",
            key="gemini_api_key_input",
        )

    st.divider()
    st.caption(f"Signed in as **{st.user.get('email') if st.user.get('is_logged_in') else st.session_state.profile}**")
    st.button("Log out", key="logout", icon=":material/logout:", use_container_width=True, on_click=log_out)
    st.markdown(
        '<div class="small-note" style="margin-top:14px;">You control what is actually in your kitchen. ChefNova interprets, recommends, and adapts.</div>',
        unsafe_allow_html=True,
    )


# ---------- Home ----------
EXAMPLE_REQUESTS = [
    "Quick vegetarian dinner, lots of protein",
    "Something spicy in under 20 minutes",
    "A cozy one-pot meal for tonight",
]


def set_request(text):
    """Example-prompt callback. Fills the request box on the next run."""
    st.session_state.request = text


def show_home():
    with st.container(key="hero"):
        st.markdown(
            """
            <div class="hero-accent"></div>
            <div class="eyebrow">Your AI kitchen companion</div>
            <div style="font-size:34px;font-weight:700;color:#1f1d1a;margin-top:8px;line-height:1.15;letter-spacing:-.02em;">What can we cook with what you have?</div>
            <div style="font-size:14.5px;color:#5d5850;margin:10px 0 18px;max-width:620px;line-height:1.5;">ChefNova turns your confirmed grocery inventory into ranked meals that fit your diet, preferences, and time.</div>
            """,
            unsafe_allow_html=True,
        )
        st.session_state.request = st.text_area(
            "What are you in the mood for?",
            value=st.session_state.request,
            placeholder="e.g. I want a quick vegetarian dinner with lots of protein...",
            height=90,
        )
        with st.container(key="hero_examples", horizontal=True, gap="small"):
            for i, example in enumerate(EXAMPLE_REQUESTS):
                st.button(example, key=f"example_{i}", type="tertiary", on_click=set_request, args=(example,))

        if st.button("Find Recipes  →", key="home_find", type="primary", use_container_width=True):
            go_to("Get Recipe" if st.session_state.confirmed else "My Inventory")
        if not st.session_state.confirmed:
            st.caption("You'll confirm your pantry first, so recipes only count what you actually have.")

    st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3, gap="medium")

    with c1:
        with st.container(key="card_home_add"):
            st.markdown(
                """
                <div style="min-height:112px;">
                    <div style="font-size:25px;">🧾</div>
                    <div style="font-size:17px;font-weight:650;margin-top:7px;">Add groceries your way</div>
                    <div class="small-note" style="margin-top:6px;">Upload a receipt, type ingredients, or use your voice. Review everything before it enters the pantry.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button("Manage Inventory", key="home_receipt", use_container_width=True, on_click=set_page, args=("My Inventory",))

    with c2:
        with st.container(key="card_home_inventory"):
            badge = status_badge(st.session_state.confirmed, "Confirmed", "Needs review")
            st.markdown(
                f"""
                <div style="min-height:112px;">
                    <div style="font-size:25px;">🥕</div>
                    <div style="font-size:17px;font-weight:650;margin-top:7px;">My Inventory</div>
                    <div style="margin-top:8px;">{badge}</div>
                    <div class="small-note" style="margin-top:6px;">ChefNova currently knows about {len(st.session_state.inventory)} pantry items.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button("View Inventory  →", key="home_inventory", use_container_width=True, on_click=set_page, args=("My Inventory",))

    with c3:
        with st.container(key="card_home_ranking"):
            st.markdown(
                """
                <div style="min-height:112px;">
                    <div style="font-size:25px;">🎯</div>
                    <div style="font-size:17px;font-weight:650;margin-top:7px;">Explainable ranking</div>
                    <div class="small-note" style="margin-top:6px;">Groq proposes recipes, with Gemini as fallback. Labels separate confirmed stock, missing ingredients, and amounts to check.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button("Set Preferences", key="home_preferences", use_container_width=True, on_click=set_page, args=("Get Recipe",))


# ---------- Inventory ----------
def show_inventory():
    st.markdown('<div class="page-title">My Inventory</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="page-subtitle">Add groceries by receipt, typing, or voice. Review the result before ChefNova treats it as true pantry data.</div>',
        unsafe_allow_html=True,
    )
    step_indicator(1)

    add_tab, pantry_tab = st.tabs(["＋ Add groceries", "🥕 Current pantry"])

    with add_tab:
        left, right = st.columns([1.35, 1], gap="large")

        with left:
            st.markdown('<div class="section-title">1. Choose an input method</div>', unsafe_allow_html=True)
            if not has_api_key():
                st.info("Receipt, typed, and voice input need a Groq or Gemini key. Add one under **AI keys** in the sidebar.", icon=":material/key:")

            receipt_tab, type_tab, voice_tab = st.tabs(["🧾 Receipt", "⌨️ Type", "🎙 Voice"])

            with receipt_tab:
                receipt = st.file_uploader(
                    "Upload a receipt or grocery-order screenshot",
                    type=["png", "jpg", "jpeg", "webp"],
                    help="ChefNova runs local Tesseract OCR, then Groq, with Gemini as the fallback model.",
                )

                if receipt is not None:
                    st.success(f"Receipt ready: {receipt.name}")

                    if st.button(
                        "Extract grocery items",
                        key="extract_receipt",
                        type="primary",
                        use_container_width=True,
                        disabled=not (st.session_state.groq_api_key.strip() or st.session_state.gemini_api_key.strip()),
                    ):
                        temp_path = None
                        try:
                            suffix = "." + receipt.name.rsplit(".", 1)[-1].lower() if "." in receipt.name else ".png"

                            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                                tmp.write(receipt.getvalue())
                                temp_path = tmp.name

                            with st.spinner("Reading receipt and extracting grocery items..."):
                                result = extract_receipt(
                                    temp_path,
                                    gemini_api_key=st.session_state.gemini_api_key.strip(),
                                    groq_api_key=st.session_state.groq_api_key.strip() or None,
                                )

                            st.session_state.receipt_extraction_source = result.source
                            st.session_state.receipt_ocr_text = result.ocr_text

                            if result.extraction is not None:
                                st.session_state.review_items = build_receipt_review_items(result.extraction)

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
                    type="primary",
                    use_container_width=True,
                    disabled=not manual_text.strip(),
                ):
                    with st.spinner("ChefNova is structuring your groceries..."):
                        parsed, source = extract_groceries_from_text(
                            manual_text,
                            gemini_api_key=st.session_state.gemini_api_key.strip() or None,
                            groq_api_key=st.session_state.groq_api_key.strip() or None,
                        )
                    if parsed:
                        st.session_state.review_items = parsed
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
                            groq_api_key=st.session_state.groq_api_key.strip() or None,
                        )
                        st.session_state.last_inventory_audio_hash = audio_hash
                        if error:
                            st.warning(error)
                        elif transcript:
                            st.success(f"Heard: {transcript}")
                            with st.spinner("ChefNova is structuring your groceries..."):
                                parsed, source = extract_groceries_from_text(
                                    transcript,
                                    gemini_api_key=st.session_state.gemini_api_key.strip() or None,
                                    groq_api_key=st.session_state.groq_api_key.strip() or None,
                                )
                            if parsed:
                                st.session_state.review_items = parsed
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

            review_columns = [
                "Ingredient",
                "Quantity",
                "Unit",
                "Package Size",
                "Brand",
                "Confidence",
                "Needs Review",
                "Review Reason",
            ]

            review_df = pd.DataFrame(st.session_state.review_items)
            for column in review_columns:
                if column not in review_df.columns:
                    review_df[column] = ""
            review_df = review_df[review_columns]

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
                    "Package Size": st.column_config.TextColumn("Package Size"),
                    "Brand": st.column_config.TextColumn("Brand"),
                    "Confidence": st.column_config.NumberColumn("Confidence", min_value=0.0, max_value=1.0, step=0.01, disabled=True),
                    "Needs Review": st.column_config.CheckboxColumn("Needs Review", disabled=True),
                    "Review Reason": st.column_config.TextColumn("Review Reason", disabled=True),
                },
            )

            c1, c2 = st.columns(2)
            with c1:
                if st.button("Add reviewed items", type="primary", use_container_width=True, disabled=edited_review_df.empty):
                    reviewed = edited_review_df.fillna("").to_dict("records")
                    reviewed = [
                        {
                            "Ingredient": row.get("Ingredient", ""),
                            "Quantity": row.get("Quantity", ""),
                            "Unit": row.get("Unit", ""),
                        }
                        for row in reviewed
                        if str(row.get("Ingredient", "")).strip()
                    ]
                    if merge_inventory_items(reviewed):
                        st.session_state.review_items = []
                        st.success("Reviewed items were added. Confirm the pantry after checking the final list.")
                        st.rerun()
            with c2:
                if st.button("Clear review", use_container_width=True, disabled=edited_review_df.empty):
                    st.session_state.review_items = []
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

        inventory_df = pd.DataFrame(st.session_state.inventory, columns=["Ingredient", "Quantity", "Unit"])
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
            },
        )

        save_col, confirm_col = st.columns(2)
        with save_col:
            if st.button("Save pantry edits", use_container_width=True):
                cleaned = []
                for row in edited_inventory_df.fillna("").to_dict("records"):
                    if str(row.get("Ingredient", "")).strip():
                        cleaned.append(
                            {
                                "name": str(row["Ingredient"]).strip().title(),
                                "quantity": clean_number(row.get("Quantity", 1), 1),
                                "unit": str(row.get("Unit", "count") or "count").strip(),
                            }
                        )
                if save_pantry(store.replace_pantry, cleaned):
                    st.success("Pantry edits saved. Please confirm the inventory.")
                    st.rerun()

        with confirm_col:
            if st.button("✓ Confirm Inventory", type="primary", use_container_width=True, disabled=len(st.session_state.inventory) == 0):
                st.session_state.confirmed = True
                st.toast("Inventory confirmed. ChefNova will now use it for recipe feasibility.")
                st.rerun()

        count = len(st.session_state.inventory)
        if st.session_state.confirmed:
            st.success(f"Inventory confirmed · {count} item(s). You can rank recipes now.", icon=":material/check_circle:")
            if st.button("Continue to recipes  →", key="inventory_next", type="primary", use_container_width=True):
                go_to("Get Recipe")
        else:
            st.warning(f"Inventory needs review · {count} item(s). Check the table, then choose Confirm Inventory.", icon=":material/pending:")


# ---------- Get Recipe ----------
def show_get_recipe():
    st.markdown('<div class="page-title">Get Recipe</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="page-subtitle">Describe the meal you want, then tell ChefNova which preferences are hard requirements and which should influence ranking.</div>',
        unsafe_allow_html=True,
    )

    step_indicator(2)

    if not st.session_state.confirmed:
        warn_col, go_col = st.columns([3, 1], vertical_alignment="center")
        warn_col.warning("Your inventory is not confirmed. Confirm it first so ChefNova can accurately label recipes as Cook now / Almost ready.")
        if go_col.button("Review pantry", icon=":material/kitchen:", use_container_width=True):
            go_to("My Inventory")
    if not has_api_key():
        st.info("Add a Groq or Gemini key under **AI keys** in the sidebar to rank recipes.", icon=":material/key:")

    with st.container(key="card_request"):
        st.markdown('<div class="section-title">What would you like to cook?</div>', unsafe_allow_html=True)
        st.session_state.request = st.text_area(
            "Meal request",
            value=st.session_state.request,
            placeholder="e.g. I want a quick spicy vegetarian dinner with lots of protein...",
            height=100,
            label_visibility="collapsed",
        )

    with st.container(key="card_filters"):
        st.markdown('<div class="section-title">Hard filters</div>', unsafe_allow_html=True)
        st.markdown('<div class="small-note" style="margin:-6px 0 10px;">Recipes that break any of these are dropped.</div>', unsafe_allow_html=True)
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
        st.text_input(
            "Avoid ingredients",
            key="avoid_pref",
            placeholder="peanuts, shellfish",
            help="Recipes that list these ingredients are dropped. This is a hard filter.",
            on_change=save_preference,
            args=("avoid_pref",),
        )

    with st.container(key="card_ranking"):
        st.markdown('<div class="section-title">Ranking preferences</div>', unsafe_allow_html=True)
        st.markdown('<div class="small-note" style="margin:-6px 0 10px;">These change the order, not what is allowed.</div>', unsafe_allow_html=True)
        c3, c4, c5 = st.columns([1, 1.3, 1], vertical_alignment="bottom")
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

    if st.button("Rank My Recipes  →", type="primary", use_container_width=True):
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
        "Ranking uses Groq first, with Gemini as fallback. Enter either key under AI keys in the sidebar, or set GROQ_API_KEY / GEMINI_API_KEY. "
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
    st.markdown(
        f"""
        <div class="recipe-card">
            <div class="recipe-image">{_esc(recipe.get('emoji') or '🍽️')}</div>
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
        st.session_state.selected_recipe = result
        st.session_state.selected_recipe_id = recipe.get("id")
        st.session_state.page = "Recipe Details"
        st.rerun()


def show_recommendations():
    st.markdown('<div class="page-title">Recommendations</div>', unsafe_allow_html=True)
    step_indicator(3)
    st.markdown(
        '<div class="page-subtitle">Groq proposes recipes from your confirmed pantry, with Gemini as fallback. Diet, time, and avoid ingredients then drop anything that breaks a hard filter. The percent on each card is pantry overlap.</div>',
        unsafe_allow_html=True,
    )

    chips = [st.session_state.diet_pref, st.session_state.max_time_pref, st.session_state.priority_pref]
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

    if recipes:
        st.markdown('<div class="section-title">ChefNova recommends</div>', unsafe_allow_html=True)
        # Track B found the diet filter misses about half of unlisted animal products, so say so where it matters.
        st.caption(
            "Diet and avoid filters are preference filters, not allergy checks. "
            "Always check every ingredient against your own needs before cooking."
        )
        top_results = recipes[:3]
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
                - An AI ingredient check labels each ingredient once for vegetarian, vegan, and peanut, and the label is saved for next time.
                  The diet filter uses those labels. Ingredients whose answer depends on the brand, such as Parmesan, get a "Check before cooking" note.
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
def show_recipe_details():
    selected = st.session_state.selected_recipe
    if not selected or not selected.get("recipe"):
        st.warning("Choose a recipe from Recommendations first.")
        if st.button("← Back to recommendations"):
            st.session_state.page = "Recommendations"
            st.rerun()
        return

    recipe = selected["recipe"]
    checked = rank_recipes([recipe], current_constraints(), st.session_state.inventory)
    if not checked:
        st.warning("This recipe no longer matches the current hard filters.")
        if st.button("Back to recipes"):
            st.session_state.page = "Recommendations"
            st.rerun()
        return
    result = checked[0]
    ingredients = recipe.get("ingredients") or []
    missing = result["missing"]
    uncertain = result["uncertain"]
    present = [item for item in ingredients if item not in missing and item not in uncertain]
    diet = recipe.get("diet") or "diet not listed"
    field_notes = result["field_notes"]

    st.markdown(f'<div class="page-title">{_esc(recipe.get("title"))}</div>', unsafe_allow_html=True)
    st.markdown(
        f'<div class="page-subtitle">{_esc(_time_label(recipe))} · {_esc(_protein_label(recipe))} · {_esc(diet)} · Source: {_esc(recipe.get("source"))}</div>',
        unsafe_allow_html=True,
    )
    if field_notes:
        st.warning(" ".join(field_notes))

    left, right = st.columns([1.55, 1], gap="large")
    with left:
        with st.container(key="card_recipe"):
            st.markdown(f'<div class="emoji-banner">{_esc(recipe.get("emoji") or "🍽️")}</div>', unsafe_allow_html=True)
            st.markdown('<div class="section-title">Ingredients</div>', unsafe_allow_html=True)
            if not ingredients:
                st.markdown("- Ingredients were not returned.")
            for ingredient in ingredients:
                symbol = "✓" if ingredient in present else "!"
                amount = result["required_amounts"].get(ingredient)
                label = f"{ingredient} ({amount[0]:g} {amount[1]})" if amount else ingredient
                st.markdown(f"- {symbol} {_esc(label)}")

            st.markdown('<div class="section-title" style="margin-top:14px;">Steps</div>', unsafe_allow_html=True)
            steps = recipe.get("instructions") or []
            if not steps:
                st.markdown("Steps were not returned.")
            for i, step in enumerate(steps, start=1):
                st.markdown(f"**{i}.** {_esc(step)}")

    with right:
        score_text = f"{result['score']}% pantry match"
        reason = result["reason"]
        with st.container(key="card_why"):
            st.markdown(
                f"""
                <div class="eyebrow">Why ChefNova recommended this</div>
                <div style="font-size:23px;font-weight:700;margin-top:8px;">{_esc(score_text)}</div>
                <div class="small-note" style="margin-top:10px;">{_esc(reason)}</div>
                """,
                unsafe_allow_html=True,
            )

        with st.container(key="card_inventory_check"):
            st.markdown('<div class="eyebrow" style="margin-bottom:8px;">Inventory check</div>', unsafe_allow_html=True)
            st.markdown(
                f'<div class="available">✓ Available: {_esc(", ".join(present) if present else "None of the required ingredients")}</div>',
                unsafe_allow_html=True,
            )
            if missing:
                st.markdown(
                    f'<div class="missing">! Missing: {_esc(", ".join(missing))}</div>',
                    unsafe_allow_html=True,
                )
                substitutions = recipe.get("substitutions") or {}
                substitution_lines = []
                for item in missing:
                    if item in substitutions:
                        substitution_lines.append(f"**{_esc(item)}:** try {_esc(substitutions[item])}")
                if substitution_lines:
                    st.markdown("**Possible substitutions**")
                    for line in substitution_lines:
                        st.markdown(f"- {line}")
            if uncertain:
                st.warning("Check amounts: " + ", ".join(uncertain))
            if result["status"] == "Cook now":
                st.success("Cook now: the listed amounts fit your confirmed pantry.")

        with st.container(key="card_feedback"):
            st.markdown('<div class="eyebrow">After cooking</div>', unsafe_allow_html=True)
            st.markdown('<div style="font-size:18px;font-weight:650;margin:6px 0 4px;">How was this recipe?</div>', unsafe_allow_html=True)
            recipe_id = recipe.get("id") or "recipe"
            f1, f2, f3 = st.columns(3)
            if f1.button("👍 Loved", key=f"love_{recipe_id}", use_container_width=True):
                st.session_state.feedback[recipe_id] = "Loved"
            if f2.button("😐 Okay", key=f"okay_{recipe_id}", use_container_width=True):
                st.session_state.feedback[recipe_id] = "Okay"
            if f3.button("👎 No", key=f"no_{recipe_id}", use_container_width=True):
                st.session_state.feedback[recipe_id] = "Disliked"
            if recipe_id in st.session_state.feedback:
                st.caption(f"Saved feedback: {st.session_state.feedback[recipe_id]}. This can be used for future personalization.")

        if st.button("← Back to recommendations", use_container_width=True):
            st.session_state.page = "Recommendations"
            st.rerun()


# ---------- Evaluation plan ----------
def show_evaluation_plan():
    st.markdown('<div class="page-title">Evaluation Plan</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="page-subtitle">A concrete testing plan addresses the feedback asking us to define receipt sources, recipe sources, and measurable accuracy targets.</div>',
        unsafe_allow_html=True,
    )

    c1, c2 = st.columns(2, gap="large")
    with c1:
        with st.container(key="card_eval_1"):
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
        with st.container(key="card_eval_2"):
            st.markdown('<div class="section-title">Recipe source</div>', unsafe_allow_html=True)
            st.markdown(
                """
                **Current ranking:** Groq proposes recipes from the confirmed pantry, with Gemini as fallback. The app then applies diet, time, and avoid filters and checks ingredient overlap and verifies quantities when units match. Invalid model output shows an error and no recipes.

                A licensed recipe catalog can still replace free generation later. Until then, every shown recipe comes from an AI response that passed the JSON checks.
                """
            )

    with st.container(key="card_eval_3"):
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
elif st.session_state.page == "Evaluation Plan":
    show_evaluation_plan()
else:
    st.session_state.page = "Home"
    st.rerun()
