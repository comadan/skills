<current_system_prompt>
{{SYSTEM}}
</current_system_prompt>

<current_user_prompt>
{{USER}}
</current_user_prompt>

<current_score>
{{SCORE}}
</current_score>

<failures>
{{FAILURES}}
</failures>

<correct_answers>
{{SUCCESSES}}
</correct_answers>

<edits_tried>
{{TRIED}}
</edits_tried>

The edits tried are in order, without the older rejected ones. Those after the last accepted edit were tried on the current prompts, and the others on earlier ones.

Prefer the causes behind the most failures, unless the rejected edits show that a cause is hard to fix. If a rejected edit fixed many answers but broke others, consider a new version that keeps the gains and avoids the losses. A few answers change by chance.

Return {{COUNT}} different edits. Do not repeat a rejected edit. Retry one from before the last accepted edit only if a later change gives it a better chance. Give each edit's pattern, change and both complete prompts, with every slot and locked section kept.
