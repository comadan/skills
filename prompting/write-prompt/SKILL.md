---
name: write-prompt
description: >-
  Principles for writing, tuning, and debugging instructions for an
  LLM: prompts, system prompts, classifiers, scorers, agent instructions, rule
  files, and skills. Use this skill when authoring a new LLM instruction or
  improving the behavior of an existing one, such as when it ignores
  instructions, gives inconsistent output, leans toward a positive label, or
  makes things up.
disable-model-invocation: true
---

Write and tune instructions that an LLM follows reliably and without bias.

## Key concepts

### Structured reasoning

Default to having the LLM reason before it answers, in the logical steps you want it to follow. This makes results more consistent and almost always more accurate.

- Ask for the reasoning directly, especially with smaller models. Reasoning models think on their own but still benefit from being given the steps.
- Make the reasoning a required part of the output, such as a `<reasoning>` element.

#### Give hard rules their own reasoning step

When no wording gets the LLM to follow a rule, add a reasoning step dedicated to that rule instead of rewording it. LLMs skip rules, especially on complex tasks; ordered steps with one for the troublesome rule make the model consider it.

### Keep instructions short

The longer the prompt, the harder it is to follow, especially for weaker LLMs. Length creeps: you repeat instructions to be heard, which makes the prompt longer still. State the rule, leave out explanations the LLM does not need, and keep any rationale short.

### Stay conceptual

Treat individual errors as signs of a broader class of problem, and tune the instructions to handle the class. Keep added rules, exceptions, and examples conceptual so they apply broadly. Conceptual tuning generalizes better and overfits less than example-based tuning, but good conceptual instructions are harder to write and to follow.

### Small language nuances matter

Small wording choices make a big difference. "Follow this output format precisely" gets stricter adherence than "Your output should follow this format." Use direct, imperative phrasing for instructions that must be followed strictly. Your writing style also shapes how the LLM reads the instructions and how it responds and "thinks", so write in the register you want back.

### Instruction sandwiching

LLMs overweight the most recent instructions and context. Wrap templated or user input in instructions so the **first and last** thing the LLM sees are yours, using both the system prompt and the user prompt where available.

### Open-face sandwiches

Place the instructions the LLM struggles to follow or that matter most, such as output format and reasoning steps, at the **very end**. The LLM prefers to follow the last instructions it reads, and they keep earlier input from steering its style or thinking.

### XML output

XML structures LLM output well. Unlike JSON, you can **order the elements to enforce the order of reasoning**. Provider-enforced JSON output is an option, but may not let you do this.

### Avoiding classification or scoring biases

When classifying or scoring, LLMs show clear biases. The usual one is **acquiescence bias** (yea-saying): the model answers yes, or assigns the positive class, because agreeing feels like completing the task. The prompt creates that pull through **demand characteristics**, cues that a finding is expected: asked to classify sensitive information, a model tends to find some, and leaving a class blank feels unfinished. Unlike sycophancy, which agrees with a view the user stated, acquiescence happens even when the user stated no view.

To counteract:

- Frame the task as a decision. Words such as "find" and "identify" are demand characteristics: they make the positive class the goal.
- State that the negative decision is just as important, and that "no" on every class is a complete answer.
- Require an explicit yes or no for every class.
- Run the negative version of the task as its own step or classifier, such as one that looks for evidence the item does not belong in the class, so a finding is not the only expected outcome.
- Add a reasoning step that asks whether the positive class is warranted, or only suggested by demand characteristics, such as the topic appearing or the task seeming to expect a label.
- Structure the analysis with a rule system.
- Give clear criteria. Include negative cases in the examples section, so the positive class is not the only pattern.

### Break complex classifications into smaller steps

A classification with many classes or criteria is harder to follow and more prone to bias. Split it into smaller decisions, each with its own criteria, as ordered reasoning steps or as separate classifiers. Separate classifiers add inference cost but are easier to tune and validate one at a time.

### Avoiding hallucination with an "unknown" option

Some tasks (e.g. classifying websites into types) invite hallucination or overconfidence. Give the model a clear, **preferred** "unknown" option, and a first reasoning step that asks "Do I know this?"

Tradeoff: in two-class classification, a third option grows the decision boundaries from 1 to 3 (true vs false, true vs unknown, false vs unknown), which can increase brittleness. To keep it at 2, **first decide known vs unknown**, then classify only if known. Running that decision as a separate call usually works better but adds inference cost. Beware that "unknown" can blur into "unsure", which is hard to tune.

### Open-ended questions for open-ended thinking

In conversational prompts (not classifiers or scorers), a closed question ("add `<feature>` to the code") pushes the LLM to do the task with little flexible thinking. An open question ("how might we add `<feature>`?" or "I'm thinking about adding `<feature>`, what do you think?") encourages open-ended thinking.

## Procedure

### 1. Diagnose

For an existing prompt, name the class of problem before changing anything. For a new prompt, go to step 2.

| Symptom | Reach for |
|---------|-----------|
| LLM ignores an instruction | Open-face sandwiches, a reasoning step for the hard rule |
| Output format is inconsistent | XML output, open-face sandwiches, "follow precisely" wording |
| Classifier/scorer is biased one direction | Avoiding classification or scoring biases |
| Classifier/scorer leans toward yes or the positive class | Acquiescence bias; remove demand characteristics |
| Complex classifier is inaccurate or hard to tune | Break complex classifications into smaller steps |
| LLM makes things up / overconfident | "Do I know this?" reasoning step + explicit "unknown" |
| Outputs flip with tiny wording changes | Brittleness; probe with top_p/temperature |
| Inconsistent reasoning quality | Structured reasoning |
| Nothing works no matter the wording | Consider a more powerful model or a different approach |

### 2. Write or change the prompt

Apply the matching key concepts. Follow these style rules precisely:

- Prefer a comma, parentheses, a colon, or a new sentence rather than an em dash.
- Prefer plain wording rather than emojis or exclamation marks to carry emphasis.
- Prefer the plain word rather than the elevated one: "use" rather than "leverage", "improve" rather than "elevate", "build" rather than "harness".
- Prefer the imperative rather than the descriptive: "place the output format last" rather than "it's generally a good idea to place the output format last".
- Write each instruction as the rule itself. Put examples in a dedicated examples section.

### 3. Review pass

Reread the prompt as an editor, not an author. Do a second pass, and a third if the second still leaves bloat or creep. A first draft almost always accumulates extra rules, restated instructions, exposition, and scope that drifted past the task.

On each pass, check:

- Consistency with the key concepts and style rules.
- Instruction issues: conflicts, restatements, buried important rules, missing sandwiches or reasoning steps for hard rules.
- Creep: instructions that grew past the actual task.
- Bloat: exposition, rationale, examples, and repetition that do not change behavior.
- Conciseness: shorter wording that still states the rule.
- Selection rules: floors, caps, rank rules, and "drop if" language still match the goal, and the output schema was not expanded to carry the analysis.
- Acquiescence: no demand characteristics remain, a classifier or scorer is framed as a decision, every class has an explicit yes or no, and a negative answer is a complete result.

### 4. Validate

Results depend on more than wording: which model you run, how you sample from it, and how you validate a change.

#### Choose a level of validation

Trade confidence against cost and iteration time:

1. **Face value**: does the change make sense from experience? Instant and fine for small, low-risk changes, but it assumes the behavior change is straightforward.
2. **Small sample**: a handful of examples. Cheap and fast, so you can try many changes quickly, but easy to overfit.
3. **Large robust sample**: the gold standard. Covers a broad range of cases, but building it and getting ground-truth labels takes time, and each run costs more.

Iterate on small samples, then confirm on a large one before relying on a change, especially a large change.

#### Split labeled examples

When tuning against labeled examples, split them as you would for training a model, so the prompt does not overfit to the examples you study:

- **Train**: the examples whose failures you read and tune against.
- **Validation**: examples you score each candidate prompt on without studying individual failures, to compare changes.
- **Test**: held out and run rarely, such as on the final prompt, to estimate real performance.

If results are much better on train than on validation or test, the prompt is overfit: generalize the rules (see Stay conceptual).

#### Watch out for brittle prompts

If outputs are too susceptible to minor wording changes, the prompt is brittle, prone to overfitting and poor generalization beyond your test data. This usually happens when the instruction set has grown too long. If behavior is brittle, consider an entirely different approach.

#### Probe brittleness with top_p and temperature

Raise `top_p` or `temperature` during generation to probe for brittle behavior. A more robust prompt stays stable as those parameters increase.

### 5. Consider a more powerful model

If tuning stops helping, consider a more powerful model with better instruction-following or reasoning. It is often a better use of time than further tuning.

## Cautions

### Avoid overtuning to randomness

Some LLMs (e.g. certain Bedrock models) aren't deterministic even with `top_p` set to 0. On small samples, be careful not to tune to the noise.

### Don't narrate withheld data

When a result can be withheld or empty, say what to use or omit instead. Do not tell the model to announce the gap in the output. A sentence about what could not be shown is noise next to the finding.
