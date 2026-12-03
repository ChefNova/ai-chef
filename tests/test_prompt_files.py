"""The prompt files in app/prompts show exactly what the code sends (Checkpoint 3 feedback)."""

import re
from pathlib import Path

import pytest

from app.grocery_text import GROCERY_PARSER_PROMPT
from app.ingredient_labels import LABEL_PROMPT
from app.product_labels import PROMPT as PRODUCT_PROMPT
from app.receipt_extractor import SYSTEM_PROMPT
from app.recipe_recommendations import RECIPE_PROMPT

PROMPTS = Path(__file__).resolve().parent.parent / "app" / "prompts"


@pytest.mark.parametrize("file_name, prompt", [
    ("receipt_extraction.md", SYSTEM_PROMPT),
    ("recipe_recommendations.md", RECIPE_PROMPT),
    ("ingredient_labels.md", LABEL_PROMPT),
    ("product_label_check.md", PRODUCT_PROMPT),
    ("grocery_text_parser.md", GROCERY_PARSER_PROMPT),
])
def test_each_prompt_file_matches_the_prompt_in_code(file_name, prompt):
    text = (PROMPTS / file_name).read_text(encoding="utf-8")
    blocks = re.findall(r"```text\n(.*?)\n```", text, flags=re.S)
    assert blocks, f"{file_name} has no ```text block"
    assert blocks[0] == prompt.strip("\n"), f"{file_name} no longer matches the code; update it from the code."
