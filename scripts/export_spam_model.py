"""
One-off developer step: turns the Hugging Face spam model into a small ONNX file the app can run offline.

    uv run --group export python scripts/export_spam_model.py

Writes assets/spam_model/{model.onnx, tokenizer.json, labels.json}. Run it before building the app.
The app itself only needs onnxruntime + tokenizers; torch and transformers are used here only.
"""

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import onnxruntime as ort
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import AutoModelForSequenceClassification, AutoTokenizer

MODEL_ID = "tony4194/distilbert-spamEmail"  # Apache-2.0, DistilBERT fine-tuned on SetFit/enron_spam
OUT_DIR = Path(__file__).resolve().parent.parent / "assets" / "spam_model"
MAX_TOKENS = 512

SAMPLES = {
    "spam": "Subject: You have WON $1,000,000!!!\n\nCongratulations! Click here now to claim your prize. "
            "Limited time offer, act now and send your bank details to receive the money.",
    "ham": "Subject: Group project meeting\n\nHi, can we meet on Thursday at 14:00 in the library to "
           "finish the report? I will bring the notes from last week.",
}


class _LogitsOnly(torch.nn.Module):
    """Returns only the logits tensor, so the ONNX graph has one plain output."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, input_ids, attention_mask):
        return self.model(input_ids=input_ids, attention_mask=attention_mask).logits


def _softmax(logits):
    e = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return e / e.sum(axis=-1, keepdims=True)


def main():
    print(f"Downloading {MODEL_ID} …")
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    model = AutoModelForSequenceClassification.from_pretrained(MODEL_ID).eval()
    labels = {int(k): v.lower() for k, v in model.config.id2label.items()}
    if "spam" not in labels.values():
        sys.exit(f"Model labels {labels} have no 'spam' label; pick another model.")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    example = tokenizer("Hello", return_tensors="pt")

    with tempfile.TemporaryDirectory() as tmp:
        full_path = Path(tmp) / "model_fp32.onnx"
        print("Exporting to ONNX …")
        torch.onnx.export(
            _LogitsOnly(model),
            (example["input_ids"], example["attention_mask"]),
            str(full_path),
            input_names=["input_ids", "attention_mask"],
            output_names=["logits"],
            dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"},
                          "logits": {0: "batch"}},
            opset_version=17,
            dynamo=False,
        )
        print("Quantizing to int8 …")
        quantize_dynamic(str(full_path), str(OUT_DIR / "model.onnx"), weight_type=QuantType.QInt8)

    tokenizer.backend_tokenizer.save(str(OUT_DIR / "tokenizer.json"))
    (OUT_DIR / "labels.json").write_text(json.dumps(
        {"model": MODEL_ID, "labels": [labels[i] for i in sorted(labels)], "max_tokens": MAX_TOKENS}, indent=2))

    # Sanity check: the quantized model must agree with the original on obvious cases
    session = ort.InferenceSession(str(OUT_DIR / "model.onnx"), providers=["CPUExecutionProvider"])
    spam_index = [labels[i] for i in sorted(labels)].index("spam")
    ok = True
    for expected, text in SAMPLES.items():
        enc = tokenizer(text, return_tensors="np", truncation=True, max_length=MAX_TOKENS)
        onnx_p = _softmax(session.run(["logits"], {"input_ids": enc["input_ids"].astype(np.int64),
                                                   "attention_mask": enc["attention_mask"].astype(np.int64)})[0])[0]
        with torch.no_grad():
            torch_p = torch.softmax(model(**tokenizer(text, return_tensors="pt", truncation=True,
                                                      max_length=MAX_TOKENS)).logits, -1)[0].numpy()
        p_spam = float(onnx_p[spam_index])
        print(f"  {expected:4}: spam probability {p_spam:.3f} (original model {torch_p[spam_index]:.3f})")
        ok &= (p_spam >= 0.5) == (expected == "spam") and abs(p_spam - torch_p[spam_index]) < 0.1

    size_mb = (OUT_DIR / "model.onnx").stat().st_size / 1e6
    print(f"Wrote {OUT_DIR} (model.onnx {size_mb:.0f} MB)")
    if not ok:
        sys.exit("Sanity check FAILED: the exported model disagrees with the expected labels.")
    print("Sanity check passed.")


if __name__ == "__main__":
    main()
