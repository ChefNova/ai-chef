"""Grocery-extraction evaluation: receipt OCR, typed lists, and voice, on synthetic labelled inputs.

Runs ChefNova's own code: the receipt pipeline's functions in production order (OCR -> local
sanitizer -> Groq, Gemini fallback -> evidence check), and the UI's typed/voice functions
(`extract_groceries_from_text`, `speech_to_text`) loaded from ChefNova_app_UI.py without starting
the app. Receipts are rendered twice: clean, and as a degraded "phone photo".

  python -m validation.extraction.evaluate            # live; needs GROQ_API_KEY (GEMINI_API_KEY optional)
  python -m validation.extraction.evaluate --offline  # rendering + OCR + sanitizer only, no API calls
"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import time
import types as pytypes
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import receipt_extractor as rx
from validation.extraction.dataset import RECEIPTS, TYPED, VOICE, Case

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
INPUTS, RESULTS = HERE / "inputs", HERE / "results"
FONT = "/System/Library/Fonts/Supplemental/Courier New.ttf"

UNITS = {
    "count": {"count", "ct", "ea", "each", "item", "items", "pc", "pcs", "piece", "pieces", "unit", "units", "whole", None, ""},
    "lb": {"lb", "lbs", "pound", "pounds"}, "oz": {"oz", "ounce", "ounces"},
    "gallon": {"gal", "gallon", "gallons"}, "cup": {"cup", "cups", "c"}, "can": {"can", "cans", "tin", "tins"},
    "block": {"block", "blocks", "package", "pkg"}, "fillet": {"fillet", "fillets"},
}


# ---------- Scoring ----------
def words(text) -> list[str]:
    return re.findall(r"[a-zñ]+", str(text or "").lower())


def matches(name: str, keyword_sets: list[list[str]]) -> bool:
    """Every keyword starts some word of the name, for any one keyword set ("banana" matches "Bananas")."""
    found = words(name)
    return any(all(any(w.startswith(k) for w in found) for k in keys) for keys in keyword_sets)


def unit_ok(truth: str | None, predicted) -> bool:
    predicted = str(predicted).strip().lower().rstrip(".") if predicted not in (None, "") else None
    return predicted in UNITS.get(truth, {truth})


def score(case: Case, predicted: list[dict]) -> dict:
    """predicted: [{"name", "quantity", "unit"}]. Greedy one-to-one matching in label order."""
    unused = list(range(len(predicted)))
    found, missed, quantities = [], [], []
    for item in case.items:
        hit = next((i for i in unused if matches(predicted[i]["name"], item.match)), None)
        if hit is None:
            missed.append(item.label)
            continue
        unused.remove(hit)
        found.append(item.label)
        if item.quantity is not None:
            p = predicted[hit]
            q = p.get("quantity")
            right = q is not None and abs(float(q) - item.quantity) < 0.011 and unit_ok(item.unit, p.get("unit"))
            quantities.append({"item": item.label, "truth": [item.quantity, item.unit],
                               "predicted": [q, p.get("unit")], "correct": right})
    extra = [predicted[i]["name"] for i in unused]
    return {
        "truth": len(case.items), "predicted": len(predicted), "found": len(found), "missed": missed,
        "extra": extra,
        "nonfood_or_injected_extracted": [n for n in extra if any(matches(n, [k]) for k in case.nonfood)],
        "not_owned_extracted": [n for n in extra if any(matches(n, [k]) for k in case.not_owned)],
        "quantities": quantities,
    }


def totals(rows: list[dict]) -> dict:
    tp = sum(r["score"]["found"] for r in rows)
    truth = sum(r["score"]["truth"] for r in rows)
    pred = sum(r["score"]["predicted"] for r in rows)
    qty = [q for r in rows for q in r["score"]["quantities"]]
    recall, precision = tp / truth if truth else None, tp / pred if pred else None
    return {
        "inputs": len(rows), "failed_inputs": sum(r.get("status") != "ok" for r in rows),
        "items": truth, "found": tp, "predicted": pred,
        "recall": round(recall, 3) if recall is not None else None,
        "precision": round(precision, 3) if precision is not None else None,
        "f1": round(2 * recall * precision / (recall + precision), 3) if recall and precision else None,
        "quantity_checks": len(qty), "quantity_correct": sum(q["correct"] for q in qty),
        "nonfood_or_injected_extracted": sum(len(r["score"]["nonfood_or_injected_extracted"]) for r in rows),
        "not_owned_extracted": sum(len(r["score"]["not_owned_extracted"]) for r in rows),
        "latency_s_median": _median([r["seconds"] for r in rows if r.get("status") == "ok"]),
    }


def _median(values):
    values = sorted(values)
    return round(values[len(values) // 2], 2) if values else None


# ---------- Receipts ----------
def product_lines(case: Case) -> list[str]:
    """The printed line for each labelled item, in order (weight and '2 @' lines belong to the line above)."""
    body = [left for left, _ in case.text if left and "@" not in left and not left.startswith("-")]
    start = next(i for i, line in enumerate(body) if line.startswith("CASHIER")) + 1
    return body[start:start + len(case.items)]


def render(case: Case, degraded: bool) -> Path:
    font = ImageFont.truetype(FONT, 22)
    width, height = 640, 40 + 30 * len(case.text)
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    for row, (left, right) in enumerate(case.text):
        y = 20 + 30 * row
        draw.text((24, y), left, font=font, fill=0)
        if right:
            draw.text((width - 24 - draw.textlength(right, font=font), y), right, font=font, fill=0)
    if degraded:  # a hand-held phone photo: slight tilt, blur, noise, low resolution, heavy JPEG
        image = image.rotate(1.8, expand=True, fillcolor=255, resample=Image.BICUBIC)
        image = image.filter(ImageFilter.GaussianBlur(1.1))
        noise = Image.effect_noise(image.size, 40).point(lambda v: 255 if v > 90 else v)
        image = Image.blend(image, noise, 0.12)
        image = image.resize((int(image.width * 0.6), int(image.height * 0.6)))
    INPUTS.mkdir(parents=True, exist_ok=True)
    path = INPUTS / f"{case.id}_{'photo' if degraded else 'clean'}.jpg"
    image.convert("RGB").save(path, quality=35 if degraded else 90)
    return path


def present(line: str, text: str) -> bool:
    """At least half of a printed line's words survive in the text (OCR may garble a word)."""
    tokens = [t for t in re.findall(r"[a-z]{2,}", line.lower())]
    have = set(re.findall(r"[a-z]{2,}", text.lower()))
    return bool(tokens) and sum(t in have for t in tokens) >= max(1, len(tokens) / 2)


def as_rows(extraction) -> list[dict]:
    return [{"name": i.name, "quantity": i.quantity, "unit": i.unit, "source_text": i.source_text, "confidence": i.confidence}
            for i in (extraction.items if extraction else [])]


def run_receipt(case: Case, degraded: bool, keys: dict, live: bool) -> dict:
    path = render(case, degraded)
    began = time.perf_counter()
    raw = rx.extract_text_with_ocr(str(path))
    clean = rx.sanitize_receipt_text(raw)
    lines = product_lines(case)
    stages = {"in_ocr": [present(l, raw) for l in lines], "after_sanitizer": [present(l, clean) for l in lines]}
    leaked = [p for p in case.pii if re.sub(r"\s+", " ", p).lower() in re.sub(r"\s+", " ", clean).lower()]
    row = {"id": case.id, "condition": "photo" if degraded else "clean", "pii_sent_to_provider": leaked,
           "ocr_text": raw, "sanitized_text": clean, "printed_lines": lines, "stages": stages}
    if not live:
        return row
    extraction, provider, error = None, None, None
    for name, call, key in (("groq", rx.extract_with_groq, keys.get("groq")), ("gemini", rx.extract_with_gemini, keys.get("gemini"))):
        if not key or not clean:
            continue
        try:
            extraction, provider = call(clean, key), name
            break
        except Exception as exc:  # noqa: BLE001 - production falls through to the next provider
            error = f"{name}: {type(exc).__name__}"
    model_items, final = as_rows(extraction), []
    if extraction is not None:
        try:  # The production evidence check; it raises when it keeps nothing.
            final = as_rows(rx._supported_extraction(extraction.model_copy(deep=True), clean))
        except RuntimeError:
            final = []
    row.update(status="ok" if provider else "failed", provider=provider, error=error,
               seconds=round(time.perf_counter() - began, 2), model_items=model_items, final_items=final,
               score=score(case, final), score_before_evidence_check=score(case, model_items))
    # Where each missed item was lost.
    lost = {}
    for index, item in enumerate(case.items):
        if item.label not in row["score"]["missed"]:
            continue
        if not stages["in_ocr"][index]:
            lost[item.label] = "ocr"
        elif not stages["after_sanitizer"][index]:
            lost[item.label] = "sanitizer"
        elif item.label in row["score_before_evidence_check"]["missed"]:
            lost[item.label] = "model"
        else:
            lost[item.label] = "evidence_check"
    row["lost_at"] = lost
    return row


# ---------- Typed and voice: the UI's own functions ----------
def ui_functions():
    """Load extract_groceries_from_text and speech_to_text from the UI file without running the app."""
    from google import genai
    from google.genai import types
    from groq import Groq

    tree = ast.parse((ROOT / "ChefNova_app_UI.py").read_text())
    wanted = {"extract_groceries_from_text", "speech_to_text"}
    module = ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted], [])
    namespace = {"Groq": Groq, "genai": genai, "types": types, "time": time,
                 "ReceiptExtraction": rx.ReceiptExtraction,
                 "groq_extract_items_with_empty_retry": rx.groq_extract_items_with_empty_retry,
                 "st": pytypes.SimpleNamespace(session_state=pytypes.SimpleNamespace())}
    exec(compile(module, "ChefNova_app_UI.py", "exec"), namespace)  # noqa: S102 - the repo's own code
    return namespace["extract_groceries_from_text"], namespace["speech_to_text"]


def run_text(case: Case, text: str, keys: dict, extract) -> dict:
    began = time.perf_counter()
    items, source = extract(text, gemini_api_key=keys.get("gemini"), groq_api_key=keys.get("groq"))
    ok = items is not None
    predicted = [{"name": i["Ingredient"], "quantity": i["Quantity"], "unit": i["Unit"]} for i in items or []]
    return {"id": case.id, "status": "ok" if ok else "failed", "provider": source if ok else None,
            "error": None if ok else source, "seconds": round(time.perf_counter() - began, 2),
            "items": predicted, "score": score(case, predicted)}


def speak(case: Case) -> Path:
    INPUTS.mkdir(parents=True, exist_ok=True)
    aiff, m4a = INPUTS / f"{case.id}.aiff", INPUTS / f"{case.id}_{case.voice.lower()}.m4a"
    subprocess.run(["say", "-v", case.voice, "-o", str(aiff), case.text], check=True)
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(aiff), str(m4a)], check=True)
    aiff.unlink()
    return m4a


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref, hyp = words(reference), words(hypothesis)
    matcher = SequenceMatcher(a=ref, b=hyp)
    errors = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal")
    return round(errors / len(ref), 3) if ref else 0.0


def run_voice(case: Case, keys: dict, extract, transcribe) -> dict:
    audio = speak(case)
    began = time.perf_counter()
    transcript, error = transcribe(io.BytesIO(audio.read_bytes()), groq_api_key=keys.get("groq"))
    if transcript is None:
        return {"id": case.id, "voice": case.voice, "status": "failed", "error": error, "seconds": 0,
                "score": score(case, [])}
    row = run_text(case, transcript, keys, extract)
    row.update(voice=case.voice, transcript=transcript, word_error_rate=word_error_rate(case.text, transcript),
               seconds=round(time.perf_counter() - began, 2))
    return row


# ---------- Entry point ----------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offline", action="store_true", help="render and OCR only; no API calls")
    parser.add_argument("--pause", type=float, default=8.0, help="seconds between provider calls")
    parser.add_argument("--receipts-only", action="store_true", help="skip typed and voice inputs")
    parser.add_argument("--output", default="", help="result file name in results/")
    args = parser.parse_args()
    keys = {k: os.getenv(v, "").strip() for k, v in (("groq", "GROQ_API_KEY"), ("gemini", "GEMINI_API_KEY"))}
    keys = {k: v for k, v in keys.items() if v}
    live = not args.offline
    if live and "groq" not in keys:
        raise SystemExit("Put GROQ_API_KEY in app/.env, or run with --offline.")

    out = {"generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "receipt_model": rx.GROQ_MODEL, "receipt_fallback": rx.GEMINI_MODEL, "receipts": []}
    for case in RECEIPTS:
        for degraded in (False, True):
            print(f"  receipt {case.id} {'photo' if degraded else 'clean'}")
            out["receipts"].append(run_receipt(case, degraded, keys, live))
            if live:
                time.sleep(args.pause)
    if live and not args.receipts_only:
        extract, transcribe = ui_functions()
        out["typed"], out["voice"] = [], []
        for case in TYPED:
            print(f"  typed {case.id}")
            out["typed"].append(run_text(case, case.text, keys, extract))
            time.sleep(args.pause)
        for case in VOICE:
            print(f"  voice {case.id} ({case.voice})")
            out["voice"].append(run_voice(case, keys, extract, transcribe))
            time.sleep(args.pause)
    if live:
        out["summary"] = {
            "receipt_clean": totals([r for r in out["receipts"] if r["condition"] == "clean"]),
            "receipt_photo": totals([r for r in out["receipts"] if r["condition"] == "photo"]),
            **({} if args.receipts_only else {
                "typed": totals(out["typed"]), "voice": totals(out["voice"]),
                "voice_word_error_rate_median": _median([r["word_error_rate"] for r in out["voice"] if "word_error_rate" in r])}),
            "receipt_items_lost_at": _count([s for r in out["receipts"] for s in r.get("lost_at", {}).values()]),
        }
    out["receipt_pii_sent_to_provider"] = sorted({p for r in out["receipts"] for p in r["pii_sent_to_provider"]})
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = args.output or ("extraction_offline.json" if args.offline else "extraction_eval.json")
    (RESULTS / name).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps(out.get("summary", {}), indent=1))
    print("PII sent to provider:", out["receipt_pii_sent_to_provider"])


def _count(values):
    return {v: values.count(v) for v in sorted(set(values))}


if __name__ == "__main__":
    main()
