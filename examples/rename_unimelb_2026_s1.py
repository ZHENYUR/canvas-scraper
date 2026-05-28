#!/usr/bin/env python3
"""Example post-download renamer for UniMelb COMP30023/30024/30027 (2026 S1).

This file is intentionally semester- and subject-specific. It exists to show
*one* way to clean up the raw filenames Canvas produces into a coherent
naming scheme. Copy this file, edit `AI_MAP`, `ML_MAP`, and `cs_rename()` to
fit your own subjects.

Convention used here:
  AI (flat folder):    W{NN}_{Topic}.pdf
  ML (flat folder):    L{NN}_{Topic}.pdf            (lecture-numbered)
  CS (per-week folder):
        Lec_{Topic}.pdf       lecture slides
        Tut.pdf / Tut_Sol.pdf tutorial
        Prac.pdf / Prac_Sol.pdf practical
        Workshop_{Topic}.pdf  workshop

Usage:
    # dry-run from the directory canvas_scraper.py wrote to:
    python rename_unimelb_2026_s1.py --root /path/to/output

    # apply:
    python rename_unimelb_2026_s1.py --root /path/to/output --apply

Layout expected under --root:
    <root>/
      COMP30024-AI/Lecture-Slides/*.pdf
      COMP30027-ML/Lecture-Slides/*.pdf
      COMP30023-CS/Lecture-Slides/Week*/  *.pdf

This script does not download anything — run canvas_scraper.py first.
"""

import argparse
import re
import sys
from pathlib import Path


# -----------------------------------------------------------------------------
# Explicit mappings (clearest signal: source-of-truth for ambiguous cases)
# -----------------------------------------------------------------------------

AI_MAP = {
    "week01.pdf":                              "W01_Intro_Agents.pdf",
    "week02.pdf":                              "W02_Search.pdf",
    "week2-BFS.pdf":                           "W02_Search_BFS.pdf",
    "week03.pdf":                              "W03_InformedSearch.pdf",
    "week04.pdf":                              "W04_Adversarial.pdf",
    "week04-minimax.pdf":                      "W04_Adversarial_Minimax.pdf",
    "week04-alphabeta.pdf":                    "W04_Adversarial_AlphaBeta.pdf",
    "week05.pdf":                              "W05_MCTS.pdf",
    "week05-old.pdf":                          "W05_MCTS_old.pdf",
    "td.pdf":                                  "W05_TD_Learning.pdf",
    "week06-2.pdf":                            "W06_RL.pdf",
    "feedback-quiz.pdf":                       "W06_FeedbackQuiz.pdf",
    "feedback_quiz_ans.pdf":                   "W06_FeedbackQuiz_Sol.pdf",
    "week7_csp.pdf":                           "W07_CSP.pdf",
    "week8_uncertainty.pdf":                   "W08_Uncertainty.pdf",
    "COMP300024_AI-Probabilities_WarmUp-1.pdf": "W08_Probabilities_Warmup.pdf",
    "Week9_CaseStudy.pdf":                     "W09_CaseStudy.pdf",
    "week9_bayesnet.pdf":                      "W09_BayesNet.pdf",
    "inc-bayes.pdf":                           "W09_BayesNet_Incremental.pdf",
    "3313831.3376771.pdf":                     "W09_Reading_CHI_Paper.pdf",
    "week10_decisions.pdf":                    "W10_DecisionNetworks.pdf",
    "Week10_ExpectedUtility_Umbrella.pdf":     "W10_ExpectedUtility_Umbrella.pdf",
    "week11-1.pdf":                            "W11_Robotics.pdf",
    "week12_advanced.pdf":                     "W12_Advanced.pdf",
    "week12_wrapup.pdf":                       "W12_Wrapup.pdf",
    "example-exam-instructions.pdf":           "Exam_Instructions.pdf",
}

ML_MAP = {
    "Lecture1.pdf":                                  "L01_Intro.pdf",
    "Lecture2.pdf":                                  "L02.pdf",
    "Lecture4.pdf":                                  "L04_NaiveBayes.pdf",
    "Lecture5-NaiveBayes2.pdf":                      "L05_NaiveBayes2.pdf",
    "Lecture6-Evaluation.pdf":                       "L06_Evaluation.pdf",
    "Lecture7.pdf":                                  "L07.pdf",
    "Lecture10-Interpretation.pdf":                  "L10_Interpretation.pdf",
    "Lecture11-LinearRegression.pdf":                "L11_LinearRegression.pdf",
    "COMP30027-12-LogisticRegression.pdf":           "L12_LogisticRegression.pdf",
    "COMP30027-13-ClassifierCombination_v2026.pdf":  "L13_ClassifierCombination.pdf",
    "COMP30027-14-FeatureSelection_v2026.pdf":       "L14_FeatureSelection.pdf",
    "COMP30027-15-EvaluationII_v2026.pdf":           "L15_EvaluationII.pdf",
    "COMP30027-16-HMM_v2026.pdf":                    "L16_HMM.pdf",
    "COMP30027-17-Perceptron_v2026.pdf":             "L17_Perceptron.pdf",
    "COMP30027-18-DeepLearning.pdf":                 "L18_DeepLearning.pdf",
    "COMP30027-20-Unsupervised_v2026.pdf":           "L20_Unsupervised.pdf",
    "COMP30027-20-Generative_v2026.pdf":             "L20_Generative.pdf",
    "COMP30027-21-Data_v2026.pdf":                   "L21_Data.pdf",
    "COMP30027-23-LLMs.pdf":                         "L23_LLMs.pdf",
    "Prac_Exam_2026.pdf":                            "Prac_Exam.pdf",
}


def cs_rename(original: str) -> str:
    """For CS, strip the 2026-WKn- lecture prefix and unify tut/prac names."""
    s = original
    # Drop date/week prefix on main slide deck
    s = re.sub(r"^2026-WK\d+-", "Lec_", s)
    # -MR suffix (instructor initials)
    s = re.sub(r"-MR(\.pdf)$", r"\1", s)
    # Tutorial / Practical / Workshop normalisations
    s = re.sub(r"^tutorial-\d+(?:-questions?)?\.pdf$", "Tut.pdf", s)
    s = re.sub(r"^tutorial-\d+-solutions?\.pdf$", "Tut_Sol.pdf", s)
    s = re.sub(r"^practical-\d+\.pdf$", "Prac.pdf", s)
    s = re.sub(r"^practical-\d+[-_]solutions?\.pdf$", "Prac_Sol.pdf", s)
    s = re.sub(r"^practical-\d+-socket\(1\)\.pdf$", "Prac_Socket.pdf", s)
    s = re.sub(r"^prac-\d+-([\w-]+)\.pdf$", r"Prac_\1.pdf", s)
    s = re.sub(r"^prac-\d+-([\w-]+)-solutions?\.pdf$", r"Prac_\1_Sol.pdf", s)
    s = re.sub(r"^Workshop \d+ (.+)\.pdf$", r"Workshop_\1.pdf", s)
    s = re.sub(r"^Tutorial \d+ (.+) Slides\.pdf$", r"Tut_\1.pdf", s)
    # Spaces → underscores
    s = s.replace(" ", "_")
    return s


def collect_plan(root: Path):
    ai = root / "COMP30024-AI/Lecture-Slides"
    cs = root / "COMP30023-CS/Lecture-Slides"
    ml = root / "COMP30027-ML/Lecture-Slides"

    plan = []  # list of (src_path, dst_path)

    if ai.is_dir():
        for f in sorted(ai.iterdir()):
            if f.is_file() and f.name.endswith(".pdf"):
                new = AI_MAP.get(f.name)
                if new and new != f.name:
                    plan.append((f, f.parent / new))

    if ml.is_dir():
        for f in sorted(ml.iterdir()):
            if f.is_file() and f.name.endswith(".pdf"):
                new = ML_MAP.get(f.name)
                if new and new != f.name:
                    plan.append((f, f.parent / new))

    if cs.is_dir():
        for week_dir in sorted(cs.iterdir()):
            if not week_dir.is_dir():
                continue
            for f in sorted(week_dir.iterdir()):
                if f.is_file() and f.name.endswith(".pdf"):
                    new = cs_rename(f.name)
                    if new != f.name:
                        plan.append((f, f.parent / new))

    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--root", required=True,
        help="Output dir produced by canvas_scraper.py "
             "(must contain COMP30024-AI/, COMP30023-CS/, COMP30027-ML/)",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="Actually rename. Without this flag, prints a dry-run plan.",
    )
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"✗ --root does not exist or is not a directory: {root}")

    plan = collect_plan(root)
    if not plan:
        print("No renames needed.")
        return

    # Detect collisions
    seen_dst = {}
    collisions = []
    for src, dst in plan:
        if dst in seen_dst:
            collisions.append((src, seen_dst[dst], dst))
        if dst.exists() and dst != src:
            collisions.append((src, dst, dst))
        seen_dst[dst] = src

    print(f"Plan: {len(plan)} renames under {root}\n")
    for src, dst in plan:
        rel_src = src.relative_to(root)
        rel_dst = dst.relative_to(root)
        print(f"  {rel_src}")
        print(f"  → {rel_dst}\n")

    if collisions:
        print("\n⚠ Collisions detected — aborting:")
        for a, b, dst in collisions:
            print(f"  Both {a.name} and {b.name} want {dst}")
        sys.exit(1)

    if not args.apply:
        print("\n(dry-run) Pass --apply to execute.")
        return

    for src, dst in plan:
        src.rename(dst)
    print(f"\n✅ Renamed {len(plan)} files.")


if __name__ == "__main__":
    main()
