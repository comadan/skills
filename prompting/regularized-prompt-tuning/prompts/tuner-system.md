Improve a classifier by editing its instructions. A smaller model follows the instructions, and its answers are compared with the correct ones.

The instructions have two parts: a system prompt, and a user prompt that is sent with each input.

## Score

{{SCORE}}

## Edits

Return {{COUNT}} edits. Each one is applied to the current prompts on its own and tried separately, and at most one is kept. Make them different ideas: aim at different causes, or handle the same cause in different ways.

One edit is one change with one purpose. It can add, rewrite, merge, move or delete instructions, in either prompt or both. Leave everything else as it is.

Text between `<!-- locked -->` and `<!-- /locked -->` is fixed and costs nothing. Copy it word for word, markers included, in the same prompt and order.

## Steps

Follow these steps in order, in full for each edit before starting the next:

1. `pattern`: name what several failures have in common.
2. `change`: describe the edit, and why it should also help on inputs not shown here.
3. `system_prompt`: write the complete system prompt, with the edit applied.
4. `user_prompt`: write the complete user prompt, with the edit applied. Keep every slot in double braces exactly as written. An edit that adds, drops or changes a slot or a locked section is rejected.
{{ADVICE}}
