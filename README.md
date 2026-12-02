# Henry — Vocabulary AI Trainer

A smart, personalized vocabulary learning app powered by spaced repetition and an advanced knowledge tracing algorithm.

## What is Henry?

Henry is a full-stack vocabulary trainer that adapts to your learning pace. It tracks how well you know each word and schedules reviews at the optimal time — right before you're about to forget.

## How It Works

Henry uses **SAKT (Self-Attentive Knowledge Tracing)**, a small transformer that runs as a Firebase Cloud Function. Every time you review a word, the model reads your answer history for that word (up to the last 50 reviews) and predicts the probability that you will recall it next time. That probability, together with your current streak, sets the next review date: a miss brings the word back tomorrow, and each correct review in a row moves it up a 1 → 3 → 7 → 14 → 30 → 60 → 120 → 180-day ladder, stretched or shortened by the predicted recall.

## The SAKT model

| | |
|---|---|
| Architecture | 1 causal self-attention layer (d = 32), feed-forward (64), LayerNorm, sigmoid output |
| Training data | ASSISTments 2009 skill-builder (DKVMN split), cut into per-skill practice sequences to match Henry's per-word histories |
| Test AUC | **0.710** (accuracy 72.1%) |
| Baseline (running share of correct answers) | 0.706 AUC |
| Previous version (random, untrained weights) | 0.405 AUC |
| Inference | Pure Python, no numpy/torch needed at runtime; matches PyTorch to < 1e-7 |

Retrain with:

```bash
cd sakt/training
pip install -r requirements.txt
python train_sakt.py        # downloads the data, trains (~1 min on CPU), writes sakt/sakt_weights.json
```

**Limitations.** The model is trained on maths practice data, not vocabulary reviews, and the dataset has no timestamps, so the model does not yet account for the time between reviews. It only edges out a simple running-average baseline. The next step is to fine-tune it on Henry's own review logs, including time gaps.

## Features

- 🦉 **Adaptive Learning** — Reviews are scheduled based on your personal mastery of each word
- 🧠 **SAKT Model** — Self-attention knowledge tracing model trained on ASSISTments 2009
- 📊 **Progress Tracking** — See your mastery score and streaks for every word
- 🔐 **Authentication** — Sign in with Google or Email/Password
- ☁️ **Cloud Sync** — Your vocabulary data syncs in real time across devices via Firebase
- 📱 **Responsive** — Works on desktop and mobile

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS |
| Backend | Firebase Cloud Functions (Python 3.12) |
| Database | Firebase Firestore |
| Auth | Firebase Authentication |
| ML Model | SAKT (Self-Attentive Knowledge Tracing) |
| Hosting | Firebase Hosting |

## Getting Started

### Prerequisites
- Node.js 18+
- Python 3.12+
- Firebase CLI

### Installation

```bash
# Clone the repo
git clone https://github.com/darren98452/Henry.git
cd Henry

# Install frontend dependencies
npm install

# Set up environment variables
cp .env.example .env
# Add your Firebase config to .env

# Run locally
npm run dev
```

### Deployment

```bash
# Build and deploy to Firebase
npm run build && firebase deploy
```

## Project Structure
```
Henry/
├── components/         # Reusable React UI components
├── views/              # Page-level components
├── services/           # Firebase and API service layers
├── contexts/           # React context providers
├── hooks/              # Custom React hooks
├── database/           # Database schema and helpers
├── sakt/               # Python Cloud Function (SAKT ML model)
│   ├── main.py         # SAKT inference + Firebase Function entry point
│   ├── sakt_weights.json  # Trained weights
│   └── training/       # Training script (PyTorch)
├── public/             # Static assets
├── dist/               # Production build output
├── App.tsx             # Root React component
├── index.tsx           # App entry point
├── constants.ts        # App-wide constants
├── types.ts            # TypeScript type definitions
├── firebase.json       # Firebase configuration
├── firestore.rules     # Firestore security rules
├── vite.config.ts      # Vite build configuration
├── tailwind.config.js  # Tailwind CSS configuration
└── tsconfig.json       # TypeScript configuration
```

## Live App

🌐 [henry-sakt.web.app](https://henry-sakt.web.app)
