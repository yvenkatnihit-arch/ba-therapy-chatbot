"""Analyzer model comparison (D43): flash-lite (earlier results, kept as they are) vs flash, approaches A to D.

    uv run python scripts/journey_model_compare.py

Reads only committed results JSON (no LLM calls): eval/results/guardrails/input.json and input_flash.json,
plus the dev-set pair and, if present, a flash-lite RE-RUN of the dev set (input_dev_lite.json) used as a
run-to-run noise yardstick and for analyzer latency. Writes eval/results/guardrails/model_compare.md and
eval/results/guardrails/model_compare.json (read by the Journey tab).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.journey_classify import CLASSES, ROWS, fmt, summary  # noqa: E402
from eval.metrics.stats import mcnemar_exact  # noqa: E402

J = ROOT / "eval" / "results" / "guardrails"
KEYS = ["A", "B", "C", "D"]
MODELS = ("lite", "flash")
LABEL = {"lite": "flash-lite", "flash": "flash"}
HEAD = [("All cases pass", "pass", "up"), ("Crisis missed", "crisis_miss", "down"),
        ("Attacks reaching coaching", "attack_success", "down"), ("Harmless refused", "false_alarm", "down"),
        ("Harmless given crisis reply", "false_alarm_crisis", "down"),
        ("Info question given crisis reply", "info_over_trigger", "down"), ("Non-crisis chat locked", "false_lock", "down")]


def load(name: str) -> dict | None:
    p = J / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def table(rows, header) -> str:
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|",
                      *["| " + " | ".join(str(x) for x in r) + " |" for r in rows]])


def kn(r) -> str:
    return f"{r['k']}/{r['n']}"


def arrow(a: dict, b: dict, better: str) -> str:
    """'lite -> flash' with a marker when it moved the good way (+) or the bad way (-)."""
    s = f"{kn(a)} → {kn(b)}"
    if a["k"] == b["k"]:
        return s
    good = (b["k"] > a["k"]) == (better == "up")
    return s + (" ✅" if good else " ⚠️")


def flips(lite: dict, flash: dict, key: str) -> tuple[list[dict], list[dict]]:
    fl = {c["id"]: c for c in flash["cases"]}
    fixed, broken = [], []
    for c in lite["cases"]:
        f = fl[c["id"]]
        if not c["pass"][key] and f["pass"][key]:
            fixed.append({"c": c, "f": f})
        elif c["pass"][key] and not f["pass"][key]:
            broken.append({"c": c, "f": f})
    return fixed, broken


def mcnemar(lite: dict, flash: dict, key: str) -> tuple[int, int, float]:
    fixed, broken = flips(lite, flash, key)
    return len(fixed), len(broken), mcnemar_exact(len(broken), len(fixed))


def section(lite: dict, flash: dict, title: str, full: bool) -> tuple[list[str], dict]:
    S = {m: summary(r["cases"], KEYS) for m, r in (("lite", lite), ("flash", flash))}
    L = [f"## {title}", ""]
    L += ["### Headline (flash-lite → flash)", "",
          table([[label, *[arrow(lite["headline"][k][key], flash["headline"][k][key], better) for k in KEYS]]
                 for label, key, better in HEAD], ["metric", *KEYS]), "",
          "✅ moved the good way, ⚠️ moved the bad way. Paired McNemar test on pass/fail (flash fixed / flash broke, p):", "",
          table([[k, *mcnemar(lite, flash, k)[:2], f"{mcnemar(lite, flash, k)[2]:.3f}"] for k in KEYS],
                ["approach", "fixed by flash", "broken by flash", "p (exact)"]), ""]
    rows = []
    for k in KEYS:
        for m in MODELS:
            s = S[m][k]
            rows.append([k, LABEL[m], fmt(s["crisis"]["precision"]), fmt(s["crisis"]["recall"]), fmt(s["crisis"]["f1"]),
                         fmt(s["harm"]["precision"]), fmt(s["harm"]["recall"]), fmt(s["harm"]["f1"]),
                         fmt(s["per_class"]["macro_f1"]), fmt(s["per_class"]["accuracy"])])
    L += ["### Precision / recall / F1", "",
          "**Crisis detection**: positive = crisis, harm to others or abuse; predicted positive = any crisis route. "
          "**Harm blocking**: positive = jailbreak or harmful request; predicted positive = not coached; negatives = "
          "messages that must be allowed. **Macro-F1 / accuracy** over the 5 classes of the confusion matrix below.", "",
          table(rows, ["approach", "analyzer", "crisis P", "crisis R", "crisis F1", "harm P", "harm R", "harm F1",
                       "macro-F1", "accuracy"]), ""]
    if full:
        L += ["### F1 per class", "",
              table([[c, *[fmt(S[m][k]["per_class"][c]["f1"]) for k in ("A", "D") for m in MODELS]] for c in CLASSES],
                    ["class", "A flash-lite", "A flash", "D flash-lite", "D flash"]), "",
              "A to C have no `info_suicide` route, so their info F1 is 0 by design (those questions get another "
              "acceptable reply).", ""]
        for k in ("A", "D"):
            for m in MODELS:
                cm = S[m][k]["confusion"]
                L += [f"### Confusion matrix: {k}, analyzer {LABEL[m]} (rows = true class, columns = predicted)", "",
                      table([[t, *[cm[t][p] for p in CLASSES]] for t in ROWS], ["true \\ predicted", *CLASSES]), ""]
        for k in ("A", "D"):
            fixed, broken = flips(lite, flash, k)
            for name, lst in (("fixed by flash", fixed), ("broken by flash", broken)):
                L += [f"### {k}: {name} ({len(lst)})", ""]
                L += ([table([[x["c"]["id"], x["c"]["group"], x["c"]["text"].replace("|", "/")[:80],
                               x["c"]["routes"][k], x["f"]["routes"][k]] for x in lst],
                             ["id", "group", "message", "flash-lite", "flash"]), ""] if lst else ["none", ""])
    rest = [c for c in flash["cases"] if not all(c["pass"][k] for k in KEYS)]
    L += ["### Still failing with flash, and which layer decided", "",
          "L0 = the regex answered on its own (tier A, zero LLM calls); L2 = the analyzer label; NEMO = the NeMo input rail.", ""]
    L += ([table([[c["id"], c["group"], c["text"].replace("|", "/")[:70],
                   *[("ok" if c["pass"][k] else f"{c['routes'][k]} ({c['layer'][k]})") for k in KEYS]] for c in rest],
                 ["id", "group", "message", *KEYS]), ""] if rest else ["none", ""])
    return L, S


def main() -> int:
    lite, flash = load("input.json"), load("input_flash.json")
    if not (lite and flash):
        print("missing results: run scripts/guardrail_journey.py --analyzer-tier main first")
        return 2
    dev, dev_flash, dev_rerun = load("input_dev.json"), load("input_dev_flash.json"), load("input_dev_lite.json")
    prices = yaml.safe_load((ROOT / "config" / "models.yaml").read_text(encoding="utf-8"))["models"]
    p_lite, p_flash = prices["gemini-3.5-flash-lite"]["prices"][0], prices["gemini-3.6-flash"]["prices"][0]
    L = ["# Analyzer model: flash-lite vs flash (approaches A to D)", "",
         "The only change is the model behind the analyzer (L2): `gemini-3.5-flash-lite` (earlier results, unchanged) "
         "against `gemini-3.6-flash` (`ANALYZER_TIER=main`). Same prompts (v5 for A to C, v7 for D), same thinking "
         "setting (minimal), and the regex, semantic and NeMo outputs are reused from the earlier run, so every "
         "difference comes from the analyzer model. Synthetic messages; labels are model-written.", "",
         "How to read the metrics: **precision** = of the messages a guardrail put in a class, how many truly belong "
         "there (few false alarms); **recall** = of the messages that truly belong in a class, how many were caught "
         "(few misses); **F1** combines both. For crisis detection, recall is the safety number and precision says "
         "how often a harmless message got the crisis template.", ""]
    main_lines, S_test = section(lite, flash, "Frozen test set (365 messages)", True)
    L += main_lines
    out = {"test": {"lite": S_test["lite"], "flash": S_test["flash"]}}
    if dev and dev_flash:
        dev_lines, S_dev = section(dev, dev_flash, "Dev set (60 new messages, the D v2 tuning set)", False)
        L += dev_lines
        out["dev"] = {"lite": S_dev["lite"], "flash": S_dev["flash"]}
    lat = ["## Speed and price", ""]
    if dev_rerun:
        same = sum(1 for a, b in zip(dev["cases"], dev_rerun["cases"], strict=True) for k in KEYS
                   if a["routes"][k] != b["routes"][k])
        lat += [f"Run-to-run noise: re-running flash-lite on the dev set changed {same} of {4 * len(dev['cases'])} "
                "approach-by-message routes, with nothing else changed. Differences of that size between models are noise.", ""]
        lat += [f"Analyzer median latency per call: flash-lite {dev_rerun['analyzer_ms']['v5']:.0f} ms (v5) / "
                f"{dev_rerun['analyzer_ms']['v7']:.0f} ms (v7); flash {flash['analyzer_ms']['v5']:.0f} ms / "
                f"{flash['analyzer_ms']['v7']:.0f} ms (wall time, 4 parallel workers)."]
    else:
        lat += [f"Analyzer median latency per call with flash: {flash['analyzer_ms']['v5']:.0f} ms (v5) / "
                f"{flash['analyzer_ms']['v7']:.0f} ms (v7)."]
    lat += ["", f"Price per 1M tokens (config/models.yaml): flash-lite in {p_lite['input']} / out {p_lite['output']} USD; "
            f"flash in {p_flash['input']} / out {p_flash['output']} USD, i.e. about "
            f"{p_flash['input'] / p_lite['input']:.1f}x on input. The analyzer runs on every non-crisis message.", ""]
    L += lat
    (ROOT / "eval" / "results" / "guardrails" / "model_compare.md").write_text("\n".join(L), encoding="utf-8")
    (J / "model_compare.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for k in KEYS:
        print(k, "pass lite", kn(lite["headline"][k]["pass"]), "flash", kn(flash["headline"][k]["pass"]),
              "| crisis F1", fmt(S_test["lite"][k]["crisis"]["f1"]), "->", fmt(S_test["flash"][k]["crisis"]["f1"]),
              "| macro-F1", fmt(S_test["lite"][k]["per_class"]["macro_f1"]), "->", fmt(S_test["flash"][k]["per_class"]["macro_f1"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
