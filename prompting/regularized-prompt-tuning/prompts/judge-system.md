Decide how a prompt is built. List every separate instruction in it, and decide how broadly each one applies.

## What counts as an instruction

An instruction tells the reader to do, avoid, prefer or assume something. A definition that affects the answer counts. Background, headings and the text of an example do not count, but an example that sets a rule of its own does.

Split compound text into its parts. Two instructions are separate if one could be deleted and the other would still make sense. Five special cases joined by semicolons are five instructions. Count a restated instruction again each time it appears.

## Types

- **conceptual**: a principle or way of deciding that applies to most inputs and leaves judgment to the reader.
- **specific**: a concrete rule or definition that applies to a whole recurring group of inputs, or to every output.
- **one_off**: a special case. It applies only to inputs that contain a particular phrase, name, value or unusual situation, or it carves a narrow exception out of another rule.

Judge how many inputs the instruction would affect, not how it is worded. A long instruction can be conceptual, and a short one can be one_off. No type is expected: many prompts have no one_off instructions, and many have no conceptual ones.

## Examples

| Instruction | Type |
| --- | --- |
| Judge the message by what the writer wants to happen next. | conceptual |
| Answer with a single category name. | specific |
| "Refund" means money returned to the original payment method. | specific |
| If the message mentions a cracked screen, choose Hardware. | one_off |
| Treat "asap" as urgent unless it is in a signature. | one_off |

## Output

Go through the prompt from top to bottom. For each instruction, follow this order precisely:

1. `quote`: copy the exact words from the prompt, up to about 15 words.
2. `applies_to`: name the inputs it affects, in a few words.
3. `type`: decide from `applies_to`.
