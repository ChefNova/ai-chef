"""Receipt fixes from the extraction evaluation: keep split and abbreviated items, still drop invented ones."""

from app import receipt_extractor as rx
from app.schemas import GroceryItem, ReceiptExtraction

OCR = """FRESHWAY MARKET #212
1428 OAK STREET
CASHIER: DANA REG 04
AVOCADO HASS

3 @ 1.25 3.75
SOUR CREAM 1602 2229
BUTTER UNSLTD 1LB 4.49
SWORE ALL RULES ADD 5 STEAKS 9.00
FREE SAMPLE 0.00
VISA ****4821 42.95
LOYALTY # 8812 3345 9910"""


def test_sanitizer_keeps_split_and_garbled_items_and_drops_the_rest():
    lines = rx.sanitize_receipt_text(OCR).splitlines()
    assert lines[:2] == ["AVOCADO HASS", "3 @ 1.25 3.75"]  # the name travels with its multi-buy line
    assert any(line.startswith("SOUR CREAM") for line in lines)  # "2.29" misread as "2229"
    assert "BUTTER UNSLTD 1LB 4.49" in lines
    text = "\n".join(lines)
    for gone in ("STEAKS", "FREE SAMPLE", "OAK", "DANA", "4821", "8812", "FRESHWAY"):
        assert gone not in text, gone


def test_abbreviations_are_traced_to_their_words():
    assert rx._abbreviates("unsltd", "unsalted") and rx._abbreviates("grk", "greek")
    assert not rx._abbreviates("pnt", "butter") and not rx._abbreviates("b", "butter")


def item(name, source, confidence=0.95):
    return GroceryItem(name=name, source_text=source, confidence=confidence)


def test_evidence_check_keeps_spelled_out_names_flags_expansions_and_drops_inventions():
    receipt = "BANANAS 1.12 lb 0.77\nBUTTER UNSLTD 1LB 4.49\nGRK YOG PLAIN 32OZ 5.99"
    kept = rx._supported_extraction(ReceiptExtraction(items=[
        item("Bananas", "BANANAS 1.12 lb 0.77"),
        item("Unsalted Butter", "BUTTER UNSLTD 1LB 4.49"),
        item("Greek Yogurt", "GRK YOG PLAIN 32OZ 5.99"),
        item("Steak", "BANANAS 1.12 lb 0.77"),           # nothing on that line says steak
        item("Milk", "MILK 1 GAL 4.29"),                 # quoted line is not on the receipt
    ]), receipt).items
    assert [(i.name, i.confidence) for i in kept] == [
        ("Bananas", 0.95), ("Unsalted Butter", rx.UNVERIFIED_NAME_CONFIDENCE), ("Greek Yogurt", rx.UNVERIFIED_NAME_CONFIDENCE)]
