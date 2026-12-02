"""
train_sakt.py: train the SAKT model used by Henry's Cloud Function.

Henry asks one question per review: given this learner's past answers on THIS
word, how likely are they to recall it next time? To learn that mapping we use
the ASSISTments 2009 skill-builder benchmark (the DKVMN preprocessed split) and
cut every student's log into per-skill practice sequences, i.e. repeated
attempts at the same skill. That matches Henry's per-word review histories.

Model (Pandey & Karypis, 2019, "A Self-Attentive model for Knowledge Tracing"),
sized for a CPU Cloud Function:
  keys/values : interaction embedding (correct / incorrect) + learned position
  query       : learned "next attempt" embedding + position of the target step
  1 causal self-attention layer (single head, d=32), FFN (d_ff=64),
  residual + LayerNorm, sigmoid output = P(correct on the next attempt)

Usage:
  pip install torch numpy scikit-learn
  python train_sakt.py            # downloads data, trains, writes ../sakt_weights.json
"""

import json
import os
import random
import urllib.request

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import accuracy_score, roc_auc_score

D_MODEL = 32
D_FF = 64
MAX_SEQ = 50
SEED = 42

DATA_URL = ("https://raw.githubusercontent.com/jennyzhang0215/DKVMN/master/"
            "data/assist2009_updated/assist2009_updated_{split}.csv")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
OUT_PATH = os.path.join(HERE, "..", "sakt_weights.json")


# ----------------------------------------------------------------- data
def download(split):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"assist2009_{split}.csv")
    if not os.path.exists(path):
        urllib.request.urlretrieve(DATA_URL.format(split=split), path)
    return path


def load_per_skill_sequences(path):
    """DKVMN format: 3 lines per student (length, skill ids, answers)."""
    with open(path) as f:
        lines = [l.strip().rstrip(",") for l in f if l.strip()]
    seqs = []
    for i in range(0, len(lines) - 2, 3):
        skills = [int(x) for x in lines[i + 1].split(",") if x]
        answers = [int(x) for x in lines[i + 2].split(",") if x]
        by_skill = {}
        for s, a in zip(skills, answers):
            by_skill.setdefault(s, []).append(a)
        for resp in by_skill.values():
            # chunk long histories into windows of MAX_SEQ + 1
            for start in range(0, len(resp), MAX_SEQ):
                chunk = resp[start:start + MAX_SEQ + 1]
                if len(chunk) >= 2:
                    seqs.append(chunk)
    return seqs


def to_batch(seqs):
    """inputs = responses[:-1], targets = responses[1:], padded to MAX_SEQ."""
    n = len(seqs)
    x = torch.zeros(n, MAX_SEQ, dtype=torch.long)
    y = torch.zeros(n, MAX_SEQ)
    m = torch.zeros(n, MAX_SEQ, dtype=torch.bool)
    for i, s in enumerate(seqs):
        s = s[: MAX_SEQ + 1]
        L = len(s) - 1
        x[i, :L] = torch.tensor(s[:-1])
        y[i, :L] = torch.tensor(s[1:], dtype=torch.float)
        m[i, :L] = True
    return x, y, m


# ----------------------------------------------------------------- model
class SAKT(nn.Module):
    def __init__(self):
        super().__init__()
        self.interaction = nn.Embedding(2, D_MODEL)   # 0 = incorrect, 1 = correct
        self.pos = nn.Embedding(MAX_SEQ + 1, D_MODEL)
        self.query = nn.Parameter(torch.randn(D_MODEL) * 0.1)
        self.W_q = nn.Linear(D_MODEL, D_MODEL)
        self.W_k = nn.Linear(D_MODEL, D_MODEL)
        self.W_v = nn.Linear(D_MODEL, D_MODEL)
        self.W_o = nn.Linear(D_MODEL, D_MODEL)
        self.ln1 = nn.LayerNorm(D_MODEL)
        self.ff1 = nn.Linear(D_MODEL, D_FF)
        self.ff2 = nn.Linear(D_FF, D_MODEL)
        self.ln2 = nn.LayerNorm(D_MODEL)
        self.out = nn.Linear(D_MODEL, 1)
        self.drop = nn.Dropout(0.2)

    def forward(self, x):
        # x: (B, T) past responses; output t predicts response t+1
        B, T = x.shape
        idx = torch.arange(T, device=x.device)
        kv = self.interaction(x) + self.pos(idx)[None]                  # (B,T,D)
        q_in = self.query[None, None, :] + self.pos(idx + 1)[None]      # (1,T,D)
        q = self.W_q(q_in)
        k = self.W_k(kv)
        v = self.W_v(kv)
        scores = q @ k.transpose(1, 2) / D_MODEL ** 0.5                 # (B,T,T)
        causal = torch.triu(torch.ones(T, T, dtype=torch.bool, device=x.device), 1)
        scores = scores.masked_fill(causal, float("-inf"))
        attn = self.drop(torch.softmax(scores, dim=-1))
        h = self.ln1(q_in + self.W_o(attn @ v))
        h = self.ln2(h + self.drop(self.ff2(torch.relu(self.ff1(h)))))
        return torch.sigmoid(self.out(h)).squeeze(-1)


# ----------------------------------------------------------------- train / eval
def evaluate(model, data):
    model.eval()
    x, y, m = data
    with torch.no_grad():
        p = model(x)
    p, y = p[m].numpy(), y[m].numpy()
    return roc_auc_score(y, p), accuracy_score(y, p >= 0.5)


def running_mean_baseline(data):
    """Predict P(correct) = smoothed share of correct answers so far."""
    x, y, m = data
    cum = torch.cumsum(x.float(), 1)
    cnt = torch.arange(1, x.shape[1] + 1).float()
    p = (cum + 0.7) / (cnt + 1)
    return roc_auc_score(y[m].numpy(), p[m].numpy())


def main():
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    train_seqs = load_per_skill_sequences(download("train"))
    test_seqs = load_per_skill_sequences(download("test"))
    random.shuffle(train_seqs)
    n_val = len(train_seqs) // 10
    val, train = to_batch(train_seqs[:n_val]), to_batch(train_seqs[n_val:])
    test = to_batch(test_seqs)
    print(f"sequences  train={len(train_seqs) - n_val}  val={n_val}  test={len(test_seqs)}")

    model = SAKT()
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    bce = nn.BCELoss()
    best_auc, best_state, patience = 0.0, None, 0
    x, y, m = train
    for epoch in range(1, 61):
        model.train()
        perm = torch.randperm(len(x))
        for i in range(0, len(x), 256):
            b = perm[i:i + 256]
            p = model(x[b])
            loss = bce(p[m[b]], y[b][m[b]])
            opt.zero_grad(); loss.backward(); opt.step()
        auc, acc = evaluate(model, val)
        print(f"epoch {epoch:2d}  loss {loss.item():.4f}  val AUC {auc:.4f}  acc {acc:.4f}")
        if auc > best_auc + 1e-4:
            best_auc, best_state, patience = auc, {k: v.clone() for k, v in model.state_dict().items()}, 0
        else:
            patience += 1
            if patience >= 6:
                break

    model.load_state_dict(best_state)
    test_auc, test_acc = evaluate(model, test)
    base_auc = running_mean_baseline(test)
    print(f"TEST  SAKT AUC {test_auc:.4f}  acc {test_acc:.4f}  |  running-mean baseline AUC {base_auc:.4f}")

    def _round(x):
        return [_round(y) for y in x] if isinstance(x, list) else round(x, 6)

    weights = {k: _round(v.tolist()) for k, v in model.state_dict().items()}
    weights["_meta"] = {
        "d_model": D_MODEL, "d_ff": D_FF, "max_seq": MAX_SEQ,
        "dataset": "ASSISTments 2009 skill builder (DKVMN split), per-skill sequences",
        "test_auc": round(test_auc, 4), "test_acc": round(test_acc, 4),
        "baseline_running_mean_auc": round(base_auc, 4),
    }
    with open(OUT_PATH, "w") as f:
        json.dump(weights, f, separators=(",", ":"))
    print("wrote", os.path.abspath(OUT_PATH))


if __name__ == "__main__":
    main()
