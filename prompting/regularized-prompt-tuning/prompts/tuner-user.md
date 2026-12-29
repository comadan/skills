<current_system_prompt>
{{SYSTEM}}
</current_system_prompt>

<current_user_prompt>
{{USER}}
</current_user_prompt>

<current_cost>
{{COST}}
</current_cost>

<failures>
{{FAILURES}}
</failures>

<correct_answers>
{{SUCCESSES}}
</correct_answers>

<rejected_edits>
{{REJECTED}}
</rejected_edits>

{{REQUEST}} Do not repeat an edit that was rejected on the current prompts. Retry one from an earlier version only if a later change gives it a better chance. Return each edit's pattern, change and both complete prompts, with every slot and locked section kept.
