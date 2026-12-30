# How regularized prompt tuning works

This page is for people. Claude follows [SKILL.md](SKILL.md).

A tool that keeps fixing a prompt's mistakes tends to make the prompt longer and full of special cases. This skill treats a prompt like a model being trained: every addition can have a price, and the result is judged on examples the tuning never saw.

Penalties are not always worth it. They help when plain tuning overfits, and can hold a prompt back when it does not. So the skill tunes without them first.

## The machine learning analogy

Each part of classical training has a counterpart here.

```mermaid
flowchart TB
  subgraph inner["Inner loop, on training data"]
    direction LR
    w["Model weights"] -.- p["The prompt"]
    f["Forward pass"] -.- c["Classifier labels the examples"]
    l["Training loss"] -.- e["Error rate"]
    r["Regularization"] -.- n["Penalties for length, wording and narrow rules"]
    g["Gradient"] -.- a["Tuner studies the failures"]
    o["Optimizer step"] -.- d["One edit, kept only if the cost falls"]
  end
  subgraph outer["Outer loop, on validation data"]
    direction LR
    h["Hyperparameters"] -.- k["Penalty weights and free length"]
    s["Hyperparameter search"] -.- t["Random search"]
  end
  subgraph final["Once, on test data"]
    direction LR
    u["Test set"] -.- v["Winning prompt"]
  end
  inner --> outer --> final
```

## The two loops

Three LLM roles do the work, shown with rounded corners. Scripts do everything else, including deciding which edits to keep.

```mermaid
flowchart TB
  draw["Draw penalty weights and a free length"] --> tuner
  subgraph inner["Inner loop: tune the prompt on training data"]
    tuner(["Tuner: sorts the failures by cause, proposes several edits"]) --> check["Check: slots and locked sections unchanged, under the hard cap"]
    check --> first["Try each edit on 100 examples, and take the best"]
    first --> classifier(["Classifier: runs the prompt on all the examples"])
    first --> judge(["Judge, five times: lists and types each instruction"])
    classifier --> cost["Cost: errors plus penalties"]
    judge --> cost
    cost --> keep{"Lower cost, and still lower after a second scoring?"}
    keep -->|"keep or undo, then repeat"| tuner
  end
  keep -->|"each kept prompt"| validation["Score on validation data, no penalties: keep the best, stop when it no longer improves"]
  validation -->|"next settings"| draw
  validation -->|"settings with the best score"| test["Score on test data, once"]
```

The tuner also sees every accepted edit, and those rejected in the last 5 steps, with how it moved the score and how many answers it fixed and broke, so that it can build on what worked and not repeat what failed.

Without a search, the inner loop runs once, first with every weight at 0, and again with the default weights if that run overfits.

## What a prompt costs

The cost is in accuracy points, and a lower cost is better.

| Part | Price by default |
| --- | --- |
| Wrong answers | 1 point per percentage point |
| Length | 1 point per 300 words over the free length |
| Unnatural wording | 0.4 points per unit of added surprise under GPT-2 Large |
| Specific instruction | 0.05 points each |
| One-off special case | 0.2 points each |
| Conceptual instruction | Free |
| Answers that change between runs | Free, unless you set a price |

The judge's counts vary a little from one reading to the next. So it reads each prompt five times, and the reading with the median price counts.

Three optional settings shape this:

- **Free length** (recommended): words that cost nothing, so a short prompt can grow.
- **Locked sections** (recommended): text the tuner cannot change, which costs nothing. Use them for safety rules and other fixed wording.
- **Hard cap**: a length the prompt can never pass, for a real limit such as a token budget.
