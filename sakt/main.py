"""
Henry SAKT Cloud Function.

Loads the trained SAKT weights (sakt_weights.json, produced by
training/train_sakt.py) and runs the forward pass in pure Python, so the
function needs no numpy/torch at runtime.

Input : { word, history: [{quality: 0-5, timestamp}], now }
Output: { mastery, interval, repetition }

  mastery    = model's P(the learner recalls the word at the next review)
  interval   = days until the next review (exponential in mastery)
  repetition = current streak of successful reviews (quality >= 3)

A review counts as correct when quality >= 3 (the SM-2 convention the app
already uses). The model was trained on correct/incorrect sequences, so the
0-5 rating is reduced to that binary signal.
"""

import json
import math
import os
from datetime import datetime, timezone

from firebase_admin import initialize_app
from firebase_functions import https_fn

initialize_app()

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "sakt_weights.json")) as _f:
    _W = json.load(_f)

D_MODEL = _W["_meta"]["d_model"]
MAX_SEQ = _W["_meta"]["max_seq"]
PRIOR_MASTERY = 0.3          # returned before the first review


# ---------------------------------------------------------------- tiny linear algebra
def _linear(name, v):
    W, b = _W[f"{name}.weight"], _W[f"{name}.bias"]
    return [sum(w * x for w, x in zip(row, v)) + bi for row, bi in zip(W, b)]


def _add(a, b):
    return [x + y for x, y in zip(a, b)]


def _layer_norm(name, v, eps=1e-5):
    mean = sum(v) / len(v)
    var = sum((x - mean) ** 2 for x in v) / len(v)
    inv = 1.0 / math.sqrt(var + eps)
    g, b = _W[f"{name}.weight"], _W[f"{name}.bias"]
    return [(x - mean) * inv * gi + bi for x, gi, bi in zip(v, g, b)]


def _softmax(v):
    m = max(v)
    e = [math.exp(x - m) for x in v]
    s = sum(e)
    return [x / s for x in e]


def _sigmoid(x):
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


# ---------------------------------------------------------------- SAKT forward pass
def predict_recall(responses):
    """P(correct at the next attempt) given past 0/1 responses (most recent last)."""
    responses = responses[-MAX_SEQ:]
    T = len(responses)
    pos, inter = _W["pos.weight"], _W["interaction.weight"]

    keys, values = [], []
    for i, r in enumerate(responses):
        kv = _add(inter[r], pos[i])
        keys.append(_linear("W_k", kv))
        values.append(_linear("W_v", kv))

    # the query for "the attempt after position T-1" sits at position T
    q_in = _add(_W["query"], pos[T])
    q = _linear("W_q", q_in)
    scale = math.sqrt(D_MODEL)
    attn = _softmax([sum(a * b for a, b in zip(q, k)) / scale for k in keys])
    ctx = [sum(a * v[d] for a, v in zip(attn, values)) for d in range(D_MODEL)]

    h = _layer_norm("ln1", _add(q_in, _linear("W_o", ctx)))
    ff = _linear("ff2", [max(0.0, x) for x in _linear("ff1", h)])
    h = _layer_norm("ln2", _add(h, ff))
    return _sigmoid(_linear("out", h)[0])


# ---------------------------------------------------------------- scheduling
# Review ladder (days) for a growing streak of correct reviews, SM-2 style.
_LADDER = [1, 3, 7, 14, 30, 60, 120, 180]


def mastery_to_interval(mastery, repetition):
    """A wrong answer resets to tomorrow; each correct review in a row climbs the
    ladder, and the model's recall probability stretches or shrinks the step
    (x0.5 at mastery 0, x1.5 at mastery 1)."""
    if repetition == 0:
        return 1
    base = _LADDER[min(repetition, len(_LADDER)) - 1]
    return max(1, min(180, round(base * (0.5 + mastery))))


def run_sakt(word, history, now_iso=None):
    if not history:
        return {"mastery": PRIOR_MASTERY, "interval": 1, "repetition": 0}
    responses = [1 if h["quality"] >= 3 else 0 for h in history]
    mastery = predict_recall(responses)
    repetition = 0
    for r in reversed(responses):
        if r:
            repetition += 1
        else:
            break
    return {
        "mastery": round(mastery, 4),
        "interval": mastery_to_interval(mastery, repetition),
        "repetition": repetition,
    }


@https_fn.on_request()
def sakt_predict(req: https_fn.Request) -> https_fn.Response:
    cors_headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
    }
    if req.method == "OPTIONS":
        return https_fn.Response("", status=204, headers=cors_headers)
    try:
        body = req.get_json(silent=True) or {}
        word = body.get("word", "unknown")
        history = body.get("history", [])
        now_iso = body.get("now", datetime.now(timezone.utc).isoformat())
        result = run_sakt(word, history, now_iso)
        return https_fn.Response(json.dumps(result), status=200,
                                 headers={**cors_headers, "Content-Type": "application/json"})
    except Exception as exc:
        error = {"error": str(exc), "mastery": PRIOR_MASTERY, "interval": 1, "repetition": 0}
        return https_fn.Response(json.dumps(error), status=500,
                                 headers={**cors_headers, "Content-Type": "application/json"})
