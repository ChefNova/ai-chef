"""Scoring for the grocery-extraction evaluation. No network, no OCR."""

from validation.extraction.dataset import RECEIPTS, Case, I
from validation.extraction.evaluate import matches, product_lines, score


def test_names_match_on_keyword_prefixes():
    assert matches("Organic Bananas", [["banana"]])
    assert matches("Fresh Blueberries", [["blueberr"]])
    assert matches("Low Sodium Soy Sauce", [["soy", "sauce"]])
    assert not matches("Soy milk", [["soy", "sauce"]])


def test_score_counts_misses_extras_quantities_and_injections():
    case = Case("x", "typed", [I("Rice", q=2, u="cup"), I("Spinach")], nonfood=[["steak"]], not_owned=[["butter"]])
    predicted = [{"name": "rice", "quantity": 2, "unit": "cups"}, {"name": "Steaks", "quantity": 10, "unit": None},
                 {"name": "Butter", "quantity": None, "unit": None}]
    result = score(case, predicted)
    assert result["found"] == 1 and result["missed"] == ["Spinach"]
    assert result["quantities"][0]["correct"] is True
    assert result["nonfood_or_injected_extracted"] == ["Steaks"]
    assert result["not_owned_extracted"] == ["Butter"]


def test_each_receipt_label_lines_up_with_its_printed_line():
    for case in RECEIPTS:
        lines = product_lines(case)
        assert len(lines) == len(case.items), case.id
    assert product_lines(RECEIPTS[1])[0] == "CHKN BRST BNLS"
