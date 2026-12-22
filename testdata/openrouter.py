"""Modell-Liste von OpenRouter für Tests und Verify."""

from pathlib import Path


def model_list():
    """Die Einträge von OpenRouter in Form, Zahl und Größe wie echt (testdata, Stand 22.12.2026)."""
    entries = []
    for line in Path(__file__).with_name("openrouter_modelle.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        name, output, thinks, price = line.split("\t")
        entries.append({
            "id": name, "canonical_slug": name, "name": name.title(), "created": 1764681560, "description": "x" * 1500,
            "context_length": 131072,
            "architecture": {"modality": "text->text", "input_modalities": ["text"], "output_modalities": output.split(","),
                             "tokenizer": "Other", "instruct_type": None},
            "pricing": dict(zip(("prompt", "completion", "request"), price.split("/"), strict=False)),
            "per_request_limits": None,
            "supported_parameters": ["max_tokens", "temperature"] + ["reasoning"] * (thinks != "-"),
            "reasoning": None if thinks == "-" else {"mandatory": thinks == "pflicht"}})
    return entries
